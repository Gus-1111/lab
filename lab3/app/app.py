"""Каталог настольных игр — зачётная версия (Часть 3).

Что добавлено к Части 2:
  * структурированные JSON-логи в stdout/stderr с маскировкой секретов;
  * /live (liveness) и /health (readiness: PostgreSQL + MinIO + Redis);
  * request_id из Nginx в каждой строке access-лога;
  * бакет создаётся приложением, если его нет (нужно для Kubernetes).
"""
import json
import os
import re
import time
import uuid

import flask.cli
import psycopg2
from botocore.exceptions import ClientError
from flask import Flask, g, jsonify, request

from common import (DB_CFG, INSTANCE_ID, REDIS_QUEUE, S3_BUCKET, get_logger,
                    rds, s3)

log = get_logger("boardgames-api")
app = Flask(__name__)
app.json.ensure_ascii = False                        # кириллица в ответах без \uXXXX
flask.cli.show_server_banner = lambda *a, **k: None  # убрать не-JSON баннер Flask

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
COLUMNS = "id, title, players, cover_key, cover_status, cover_size, cover_sha256"


def db(timeout=3):
    return psycopg2.connect(**DB_CFG, connect_timeout=timeout)


def init_db(retries=30):
    """Создать схему при старте. Advisory lock сериализует реплики."""
    for attempt in range(1, retries + 1):
        try:
            conn = db()
            try:
                with conn, conn.cursor() as cur:
                    cur.execute("SELECT pg_advisory_xact_lock(4242);")
                    cur.execute(SCHEMA_SQL)
            finally:
                conn.close()
            log.info("db_schema_ready")
            return
        except psycopg2.OperationalError as exc:
            log.warning(f"db_not_ready attempt={attempt} error={exc}")
            time.sleep(1)
    raise SystemExit("database is unavailable")


def ensure_bucket(retries=30):
    for attempt in range(1, retries + 1):
        try:
            existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
            if S3_BUCKET not in existing:
                try:
                    s3.create_bucket(Bucket=S3_BUCKET)
                    log.info(f"bucket_created bucket={S3_BUCKET}")
                except ClientError as exc:
                    # вторая реплика могла успеть создать бакет первой
                    if exc.response["Error"]["Code"] not in ("BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
                        raise
            return
        except Exception as exc:
            log.warning(f"s3_not_ready attempt={attempt} error={exc}")
            time.sleep(1)
    raise SystemExit("object storage is unavailable")


def safe_key(filename):
    name = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "cover.bin")
    return f"covers/{uuid.uuid4().hex[:12]}-{name}"


def row_to_dict(r):
    keys = [c.strip() for c in COLUMNS.split(",")]
    return dict(zip(keys, r))


# ---------- access-лог ----------
@app.before_request
def _start_timer():
    g.t0 = time.perf_counter()
    g.request_id = request.headers.get("X-Request-ID", uuid.uuid4().hex)


@app.after_request
def _access_log(resp):
    # healthcheck дёргается каждые 10 с — не засоряем им логи
    if request.path not in ("/live", "/health") or resp.status_code >= 400:
        ms = (time.perf_counter() - g.t0) * 1000
        log.info(
            f"http_request method={request.method} path={request.path} "
            f"status={resp.status_code} duration_ms={ms:.1f}",
            extra={"request_id": g.request_id},
        )
    resp.headers["X-Request-ID"] = g.request_id
    resp.headers["X-Served-By"] = INSTANCE_ID
    return resp


# ---------- проверки состояния ----------
@app.get("/live")
def live():
    """Liveness: процесс жив и отвечает. Зависимости НЕ проверяем,
    иначе падение БД вызовет бессмысленный перезапуск всех реплик."""
    return jsonify({"status": "alive", "instance": INSTANCE_ID}), 200


@app.get("/health")
def health():
    """Readiness: готовы ли зависимости принимать запросы."""
    checks = {}
    try:
        conn = db(timeout=2)
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1;")
        finally:
            conn.close()
        checks["postgres"] = "ok"
    except Exception as exc:
        checks["postgres"] = "fail"
        log.error(f"healthcheck_failed dependency=postgres error={exc}")
    try:
        s3.head_bucket(Bucket=S3_BUCKET)
        checks["minio"] = "ok"
    except Exception as exc:
        checks["minio"] = "fail"
        log.error(f"healthcheck_failed dependency=minio error={exc}")
    try:
        rds.ping()
        checks["redis"] = "ok"
    except Exception as exc:
        checks["redis"] = "fail"
        log.error(f"healthcheck_failed dependency=redis error={exc}")

    ok = all(v == "ok" for v in checks.values())
    body = {"status": "ok" if ok else "degraded", "instance": INSTANCE_ID, "checks": checks}
    return jsonify(body), 200 if ok else 503


# ---------- бизнес-эндпоинты ----------
@app.get("/games")
def list_games():
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {COLUMNS} FROM games ORDER BY id DESC;")
            rows = [row_to_dict(r) for r in cur.fetchall()]
    finally:
        conn.close()
    return jsonify({"handled_by": INSTANCE_ID, "games": rows}), 200


@app.get("/games/<int:game_id>")
def get_game(game_id):
    conn = db()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT {COLUMNS} FROM games WHERE id = %s;", (game_id,))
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

    job = {"game_id": game_id, "title": title, "bucket": S3_BUCKET, "key": key,
           "request_id": g.request_id}
    rds.lpush(REDIS_QUEUE, json.dumps(job, ensure_ascii=False))
    log.info(f"game_created id={game_id} key={key}", extra={"request_id": g.request_id})

    return jsonify({"handled_by": INSTANCE_ID, "game_id": game_id, "cover_key": key}), 201


init_db()
ensure_bucket()

if __name__ == "__main__":
    port = int(os.getenv("APP_PORT", "8000"))
    log.info(f"service_started port={port}")
    app.run(host="0.0.0.0", port=port)
