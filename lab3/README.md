# Часть 3 — каталог настольных игр, зачётная версия

Это стек из Части 2, к которому добавлены логи, healthcheck, ограничения прав, CI/CD и манифесты Kubernetes.
**Эту папку нужно сделать корнем Git-репозитория**, иначе GitHub не найдёт `.github/workflows/ci.yml`.

```
app/        common.py (конфиг + JSON-логи), app.py (API), worker.py, Dockerfile (non-root)
nginx/      балансировка + JSON access-лог + X-Request-ID
k8s/        Namespace, ConfigMap, Secret, Postgres, MinIO, Redis, API (2 реплики), воркер
scripts/    defense.sh — сценарий защиты одной командой (он же smoke-тест в CI)
.github/    workflows/ci.yml
```

## 1. Безопасность и логи

- **Non-root**: в Dockerfile `USER 10001:10001`. `docker compose exec game-api-1 id` выведет `uid=10001(appuser)`.
- **Ограничения** (`x-hardening` в compose): `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true` + `tmpfs /tmp`.
- **Сеть**: наружу открыт только Nginx `:8080`. Консоль MinIO доступна лишь на `127.0.0.1:9001`. Порты БД, Redis и S3 API не публикуются.
- **Healthcheck**: `/live` — liveness, процесс жив. `/health` — readiness: проверяет PostgreSQL, MinIO и Redis и отвечает 200 или 503 с перечнем того, что сломалось. Nginx стартует только после `service_healthy` обеих реплик.
- **Логи**: каждая строка — JSON с полями `ts`, `level`, `instance`, `logger`, `msg`, `request_id`. INFO идёт в stdout, ERROR — в stderr. Значения паролей маскируются на уровне форматтера (`***`). Nginx пробрасывает `X-Request-ID`, поэтому один запрос прослеживается через nginx → API → воркер.

## 2. CI/CD (`.github/workflows/ci.yml`)

| Задача | Когда | Что делает |
|---|---|---|
| `validate-and-build` | каждый push и PR | `py_compile`, `docker compose config -q`, `kubectl kustomize k8s`, сборка образа через Buildx с кэшем `type=gha` |
| `smoke-test` | после сборки | поднимает весь стек и прогоняет `scripts/defense.sh` |
| `publish` (CD) | только push в `main` | публикует образ в GHCR (`:latest` и `:<sha>`) через `GITHUB_TOKEN`; для PR из форков не запускается |

Чтобы запустить: `git init && git add . && git commit -m "final" && git branch -M main && git remote add origin … && git push -u origin main`, затем откройте вкладку Actions.

## 3. Сценарий защиты

```bash
./scripts/defense.sh
```

Скрипт по шагам показывает:
1. чистый старт `docker compose up -d --build` и статус healthy;
2. `id` → `uid=10001`, а запись в `/app` запрещена;
3. загрузку обложки через `POST /games`: объект появляется в MinIO, запись — в БД, а воркер проставляет `cover_status=checked`;
4. пересоздание контейнера `db`, после которого запись остаётся на месте;
5. чередование `api-1` и `api-2` через Nginx;
6. логи в JSON без паролей.

## 4. Kubernetes (kind / minikube / Docker Desktop)

```bash
docker build -t boardgames-api:1.0 ./app
kind load docker-image boardgames-api:1.0        # для minikube: minikube image load boardgames-api:1.0
kubectl apply -k k8s/
kubectl -n boardgames get deploy,pods,svc
kubectl -n boardgames port-forward svc/boardgames-api-svc 8080:80
curl http://localhost:8080/health
kubectl -n boardgames scale deploy/boardgames-api --replicas=4   # масштабирование одной командой
```

**Что сказать на защите (Compose → Kubernetes):**
- В Compose реплики `game-api-1` и `game-api-2` описаны вручную двумя копиями сервиса. В Kubernetes их заменяет один **Deployment** с `replicas: 2`. Масштабирование выполняется одной командой `kubectl scale`, а упавший или удалённый Pod контроллер пересоздаёт сам, в том числе на другом узле.
- `upstream` в Nginx заменяет **Service** `boardgames-api-svc`. Это стабильное DNS-имя, и трафик идёт только на Pod, у которых прошла `readinessProbe` (`/health`). `livenessProbe` (`/live`) перезапускает зависший процесс.
- `.env` разделён на **ConfigMap** (несекретные параметры) и **Secret** (пароли). Secret закодирован в base64, а не зашифрован.
- `cap_drop`, `no-new-privileges` и `read_only` из Compose соответствуют полю `securityContext` в манифесте (`drop: [ALL]`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, `runAsNonRoot`).
- Обновление идёт через `RollingUpdate` с `maxUnavailable: 0`: новые Pod поднимаются раньше, чем гасятся старые, поэтому простоя нет.
