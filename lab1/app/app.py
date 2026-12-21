"""Сервис подбора настольных игр на вечер (Часть 1).

Вся конфигурация читается из переменных окружения (12-Factor: Config),
состояние на диске не хранится (12-Factor: Processes).
"""
import os

from flask import Flask, jsonify, request

app = Flask(__name__)
app.json.ensure_ascii = False  # кириллица в ответах без \uXXXX

SERVICE_NAME = os.getenv("SERVICE_NAME", "boardgame-picker")
APP_ENV = os.getenv("APP_ENV", "local")
PORT = int(os.getenv("APP_PORT", "8000"))
# Лимит: игры длиннее этого времени (в минутах) в подборку не попадают
MAX_PLAYTIME_MIN = int(os.getenv("MAX_PLAYTIME_MIN", "90"))
# Секрет для служебного эндпоинта; значения по умолчанию нет намеренно
API_TOKEN = os.getenv("API_TOKEN")

GAMES = [
    {"title": "Каркассон", "min_players": 2, "max_players": 5, "minutes": 35},
    {"title": "Кодовые имена", "min_players": 4, "max_players": 8, "minutes": 15},
    {"title": "Билет на поезд", "min_players": 2, "max_players": 5, "minutes": 60},
    {"title": "Серп", "min_players": 1, "max_players": 5, "minutes": 115},
    {"title": "Диксит", "min_players": 3, "max_players": 6, "minutes": 30},
    {"title": "Покорение Марса", "min_players": 1, "max_players": 5, "minutes": 120},
]


@app.get("/health")
def health():
    return jsonify({"status": "ok", "service": SERVICE_NAME, "env": APP_ENV}), 200


@app.get("/games")
def games():
    return jsonify({"service": SERVICE_NAME, "games": GAMES}), 200


@app.get("/recommend")
def recommend():
    """Подбор игр под число игроков с учётом лимита времени из .env."""
    try:
        players = int(request.args.get("players", "2"))
    except ValueError:
        return jsonify({"error": "players должен быть числом"}), 400

    picked = [
        g for g in GAMES
        if g["min_players"] <= players <= g["max_players"]
        and g["minutes"] <= MAX_PLAYTIME_MIN
    ]
    return jsonify({
        "players": players,
        "max_playtime_min": MAX_PLAYTIME_MIN,
        "count": len(picked),
        "games": picked,
    }), 200


@app.get("/admin/stats")
def admin_stats():
    """Служебный эндпоинт, закрытый токеном из окружения."""
    if not API_TOKEN or request.headers.get("X-API-Token") != API_TOKEN:
        return jsonify({"error": "unauthorized"}), 401
    return jsonify({"games_total": len(GAMES), "env": APP_ENV}), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
