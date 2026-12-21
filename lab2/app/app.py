"""Каталог настольных игр (Часть 2).

PostgreSQL хранит карточки игр, MinIO (S3) — обложки коробок,
Redis — очередь фоновых задач на проверку обложек.
"""
import json
import os
import re
import socket
import time
import uuid

import boto3
import psycopg2
import redis
from flask import Flask, jsonify, request

app = Flask(__name__)
app.json.ensure_ascii = False  # кириллица в ответах без \uXXXX

INSTANCE_ID = os.getenv("INSTANCE_ID", socket.gethostname())

DB_CFG = {
    "dbname": os.getenv("POSTGRES_DB", "boardgames_db"),
    "user": os.getenv("POSTGRES_USER", "boardgames_user"),
    "password": os.getenv("POSTGRES_PASSWORD", "boardgames_pass_local"),
    "host": os.getenv("POSTGRES_HOST", "db"),
    "port": int(os.getenv("POSTGRES_PORT", "5432")),
}

S3_BUCKET = os.getenv("MINIO_BUCKET", "covers")
s3 = boto3.client(
    "s3",
    endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
    aws_access_key_id=os.getenv("MINIO_ROOT_USER", "minioadmin"),
    aws_secret_access_key=os.getenv("MINIO_ROOT_PASSWORD", "minioadmin123"),
)

REDIS_QUEUE = os.getenv("REDIS_QUEUE", "cover_jobs")
rds = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    decode_responses=True,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS games (
    id           SERIAL PRIMARY KEY,
    title        TEXT NOT NULL,
    players      TEXT,
    cover_key    TEXT NOT NULL,
    cover_status TEXT NOT NULL DEFAULT 'queued',
    cover_size   BIGINT,
    cover_sha256 TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""


def db():
    return psycopg2.connect(**DB_CFG)


def init_db(retries=30):
    """Создаёт таблицу один раз при старте.

    Advisory lock не даёт двум репликам одновременно выполнять CREATE TABLE
    (иначе PostgreSQL может упасть с ошибкой уникальности в pg_type).
    """
    for attempt in range(1, retries + 1):
        try:
            conn = db()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(4242);")
                    cur.execute(SCHEMA_SQL)
            finally:
                conn.close()
            print(f"[{INSTANCE_ID}] схема БД готова", flush=True)
            return
        except psycopg2.OperationalError as exc:
            print(f"[{INSTANCE_ID}] БД недоступна (попытка {attempt}): {exc}", flush=True)
            time.sleep(1)
    raise SystemExit("БД так и не стала доступна")


def safe_key(filename):
    """Уникальный ключ объекта: одинаковые имена файлов не перезаписывают друг друга."""
    name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "cover.bin")
    return f"covers/{uuid.uuid4().hex[:12]}-{name}"


def row_to_dict(r):
    return {
        "id": r[0], "title": r[1], "players": r[2], "cover_key": r[3],
        "cover_status": r[4], "cover_size": r[5], "cover_sha256": r[6],
    }


@app.get("/health")
def health():
    return jsonify({"status": "ok", "instance": INSTANCE_ID}), 200


@app.get("/games")
def list_games():
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, title, players, cover_key, cover_status, cover_size, cover_sha256 "
                "FROM games ORDER BY id DESC;"
            )
            rows = [row_to_dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return jsonify({"handled_by": INSTANCE_ID, "games": rows}), 200


@app.get("/games/<int:game_id>")
def get_game(game_id):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, title, players, cover_key, cover_status, cover_size, cover_sha256 "
                "FROM games WHERE id = %s;", (game_id,)
            )
            r = cur.fetchone()
    finally:
        conn.close()
    if not r:
        return jsonify({"error": "игра не найдена"}), 404
    return jsonify({"handled_by": INSTANCE_ID, "game": row_to_dict(r)}), 200


@app.post("/games")
def create_game():
    title = request.form.get("title", "").strip()
    players = request.form.get("players", "")
    file = request.files.get("cover")
    if not title:
        return jsonify({"error": "Укажите название в поле title"}), 400
    if not file:
        return jsonify({"error": "Передайте обложку в поле cover"}), 400

    key = safe_key(file.filename)
    s3.upload_fileobj(file, S3_BUCKET, key)

    conn = db()
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "INSERT INTO games (title, players, cover_key) VALUES (%s, %s, %s) RETURNING id;",
                (title, players, key),
            )
            game_id = cur.fetchone()[0]
    finally:
        conn.close()

    # Producer: кладём задачу в очередь и сразу отвечаем клиенту
    job = {"game_id": game_id, "title": title, "bucket": S3_BUCKET, "key": key}
    rds.lpush(REDIS_QUEUE, json.dumps(job, ensure_ascii=False))

    return jsonify({"handled_by": INSTANCE_ID, "game_id": game_id,
                    "cover_key": key, "queued_job": job}), 201


init_db()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000)
