# Часть 2 — каталог настольных игр: S3, балансировка, очередь

Стек: PostgreSQL (том `pgdata`), MinIO (бакет `covers` для обложек коробок), две реплики API за Nginx, Redis и воркер `cover-worker`.

| Задание | Где сделано |
|---|---|
| 1. Постоянный том для БД | `db` → именованный том `pgdata:/var/lib/postgresql/data` |
| 2. Загрузка файлов в MinIO | `POST /games` (поля `title`, `players`, файл `cover`) → объект `covers/<uuid>-<имя>` в бакете |
| 3. Балансировка и очередь | `game-api-1` и `game-api-2` за `nginx` (round robin). Каждая загрузка кладёт задачу в Redis (`LPUSH`). `cover-worker` забирает её (`BRPOP`), скачивает обложку из MinIO, считает размер и SHA-256 и записывает `cover_status=checked` в БД |

Исправления относительно примера из методички:
- healthcheck MinIO сделан через `mc ready local`, потому что `curl` в образе нет;
- API стартует только после `service_healthy` / `service_completed_successfully`;
- уникальные ключи объектов, поэтому одинаковые имена файлов не перезаписываются;
- схема создаётся один раз под `pg_advisory_lock`, так что две реплики не мешают друг другу.

## Проверка

```bash
cp .env.example .env
docker compose up -d --build

# 1. Балансировка: instance чередуется
for i in 1 2 3 4; do curl -s http://localhost:8080/health; echo; done

# 2. Загрузка обложки и очередь
echo "fake-cover-bytes" > sample-cover.jpg
curl -s -X POST http://localhost:8080/games -F "title=Каркассон" -F "players=2-5" -F "cover=@sample-cover.jpg"; echo
docker compose logs --tail=5 cover-worker            # «Готово: game_id=1 status=checked …»
curl -s http://localhost:8080/games; echo             # cover_status = checked

# 3. Объект в MinIO: консоль http://localhost:9001 (minioadmin / minioadmin123) или
docker compose exec minio sh -c \
  'mc alias set local http://localhost:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null; mc ls -r local/covers'

# 4. Данные переживают пересоздание БД
docker compose down && docker compose up -d
curl -s http://localhost:8080/games; echo             # запись на месте
```

Для MS SQL Server вместо PostgreSQL: образ `mcr.microsoft.com/mssql/server:2022-latest`, `ACCEPT_EULA=Y`, `MSSQL_SA_PASSWORD`, том `mssql_data:/var/opt/mssql`. Код при этом пришлось бы перевести на `pyodbc`.
