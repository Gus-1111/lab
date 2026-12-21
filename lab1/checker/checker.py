"""Второй контейнер: обращается к API по имени сервиса во внутренней сети
Compose и печатает подборку игр в лог."""
import json
import os
import time
import urllib.request

API_URL = os.getenv("API_URL", "http://boardgame-api:8000")
PLAYERS = os.getenv("PLAYERS", "4")

url = f"{API_URL}/recommend?players={PLAYERS}"

# API может стартовать чуть позже — несколько попыток
for attempt in range(1, 11):
    try:
        with urllib.request.urlopen(url, timeout=3) as resp:
            data = json.loads(resp.read())
        break
    except OSError as exc:
        print(f"[checker] попытка {attempt}: API ещё не готов ({exc})", flush=True)
        time.sleep(1)
else:
    raise SystemExit("[checker] API недоступен")

print(f"[checker] Запрос: {url}", flush=True)
print(f"[checker] Игр на {data['players']} игроков "
      f"(до {data['max_playtime_min']} мин): {data['count']}", flush=True)
for game in data["games"]:
    print(f"[checker]  - {game['title']} ({game['minutes']} мин)", flush=True)
