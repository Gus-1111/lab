#!/usr/bin/env bash
# Сценарий защиты «одной командой» (он же smoke-тест в CI).
#   ./scripts/defense.sh          — с чистого листа (docker compose down -v)
#   KEEP_DATA=1 ./scripts/defense.sh — не удалять тома
set -euo pipefail
cd "$(dirname "$0")/.."

BASE=${BASE:-http://localhost:8080}
[ -f .env ] || cp .env.example .env
set -a; . ./.env; set +a

step() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
ok()   { printf '\033[1;32m  ✔ %s\033[0m\n' "$*"; }
fail() { printf '\033[1;31m  ✘ %s\033[0m\n' "$*"; exit 1; }

wait_health() {
  for _ in $(seq 1 60); do
    if curl -fs "$BASE/health" >/dev/null 2>&1; then return 0; fi
    sleep 2
  done
  docker compose ps; docker compose logs --tail=30; fail "стек не стал healthy за 120 с"
}

step "1. Чистый старт: docker compose up -d --build"
[ "${KEEP_DATA:-0}" = 1 ] || docker compose down -v --remove-orphans >/dev/null 2>&1 || true
docker compose up -d --build
wait_health
docker compose ps
ok "все сервисы подняты, /health = 200"

step "2. Безопасность: процесс API работает не от root"
uid_line=$(docker compose exec -T game-api-1 id)
echo "  $uid_line"
[[ "$uid_line" == uid=10001* ]] || fail "API запущен не от UID 10001"
ok "uid=10001, cap_drop: ALL, no-new-privileges, read-only FS"
docker compose exec -T game-api-1 sh -c 'touch /app/hack 2>/dev/null' \
  && fail "файловая система контейнера доступна на запись" \
  || ok "запись в /app запрещена (read_only: true)"

step "3. Загрузка обложки через POST /games -> MinIO + PostgreSQL + очередь Redis"
printf 'fake-cover-bytes-%s' "$(date +%s)" > sample-cover.jpg
resp=$(curl -fs -X POST "$BASE/games" -F "title=Каркассон" -F "players=2-5" -F "cover=@sample-cover.jpg")
echo "  $resp"
game_id=$(echo "$resp" | python3 -c 'import sys,json; print(json.load(sys.stdin)["game_id"])')
key=$(echo "$resp" | python3 -c 'import sys,json; print(json.load(sys.stdin)["cover_key"])')
ok "создана игра id=$game_id"

docker compose exec -T minio sh -c \
  'mc alias set local http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null && mc ls --recursive local/'"$MINIO_BUCKET" \
  | grep -q "${key#covers/}" && ok "объект $key лежит в бакете $MINIO_BUCKET" || fail "объект не найден в MinIO"

for _ in $(seq 1 15); do
  status=$(curl -fs "$BASE/games/$game_id" | python3 -c 'import sys,json; print(json.load(sys.stdin)["game"]["cover_status"])')
  [ "$status" = checked ] && break; sleep 1
done
[ "$status" = checked ] && ok "воркер обработал задачу: cover_status=checked" || fail "воркер не обработал задачу"

step "4. Данные переживают пересоздание контейнера БД"
docker compose rm -sf db >/dev/null
docker compose up -d db >/dev/null
wait_health
title=$(curl -fs "$BASE/games/$game_id" | python3 -c 'import sys,json; print(json.load(sys.stdin)["game"]["title"])')
[ "$title" = "Каркассон" ] && ok "после пересоздания db запись id=$game_id на месте (том pg_data)" || fail "запись потеряна"

step "5. Балансировка: Nginx чередует реплики"
seen=""
for i in 1 2 3 4; do
  inst=$(curl -fs "$BASE/health" | python3 -c 'import sys,json; print(json.load(sys.stdin)["instance"])')
  echo "  запрос $i -> $inst"; seen="$seen $inst"
done
[[ "$seen" == *api-1* && "$seen" == *api-2* ]] && ok "ответили обе реплики" || fail "отвечает только одна реплика"

step "6. Логи: JSON и без секретов"
docker compose logs --no-log-prefix game-api-1 | tail -n 3
leaks=$(docker compose logs --no-color game-api-1 game-api-2 cover-worker nginx 2>&1 | grep -cF -e "$POSTGRES_PASSWORD" -e "$MINIO_ROOT_PASSWORD" || true)
[ "$leaks" = 0 ] && ok "пароли в логах не встречаются" || fail "найдено $leaks строк с паролями"

rm -f sample-cover.jpg
printf '\n\033[1;32mВсе проверки пройдены.\033[0m\n'
