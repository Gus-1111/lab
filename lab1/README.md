# Часть 1 — сервис подбора настольных игр

Небольшой Flask-сервис: по числу игроков подбирает настольные игры, которые укладываются в лимит времени.

| Задание | Где сделано |
|---|---|
| 1. Контейнеризация | `app/Dockerfile`: `python:3.12-slim`, сначала зависимости, потом код (кэш слоёв), `.dockerignore` |
| 2. Конфигурация через `.env` | 5 параметров: `SERVICE_NAME`, `APP_ENV`, `APP_PORT`/`HOST_PORT`, `MAX_PLAYTIME_MIN` (лимит), `API_TOKEN` (секрет). В коде секретов нет, у `API_TOKEN` нет значения по умолчанию |
| 3. Внутренняя сеть | контейнер `game-night-checker` обращается к `http://boardgame-api:8000` по имени сервиса в сети `game-net` и пишет подборку в лог |

## Запуск

```bash
cp .env.example .env
docker compose up -d --build
docker compose ps
docker compose logs game-night-checker       # подборка игр, полученная по имени сервиса
curl "http://localhost:8080/recommend?players=4"
curl -H "X-API-Token: change-me" http://localhost:8080/admin/stats   # без токена будет 401
docker compose down
```

Эндпоинты: `/health`, `/games`, `/recommend?players=N`, `/admin/stats` (с заголовком `X-API-Token`).

Как показать, что работает `.env`: поменяйте `MAX_PLAYTIME_MIN=40` и выполните `docker compose up -d`. В ответе `/recommend` станет меньше игр.
