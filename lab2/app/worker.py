"""Фоновый воркер (Consumer): забирает задачи из Redis, скачивает обложку
из MinIO, считает размер и SHA-256 и записывает результат в PostgreSQL."""
import hashlib
import json
import os

import boto3
import psycopg2
import redis

DB_CFG = {
    "dbname": os.getenv("POSTGRES_DB", "boardgames_db"),
    "user": os.getenv("POSTGRES_USER", "boardgames_user"),
    "password": os.getenv("POSTGRES_PASSWORD", "boardgames_pass_local"),
    "host": os.getenv("POSTGRES_HOST", "db"),
    "port": int(os.getenv("POSTGRES_PORT", "5432")),
}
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


def process(job):
    obj = s3.get_object(Bucket=job["bucket"], Key=job["key"])
    data = obj["Body"].read()
    size = len(data)
    digest = hashlib.sha256(data).hexdigest()
    status = "checked" if size > 0 else "empty"

    conn = psycopg2.connect(**DB_CFG)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE games SET cover_status=%s, cover_size=%s, cover_sha256=%s WHERE id=%s;",
                (status, size, digest, job["game_id"]),
            )
    finally:
        conn.close()
    return status, size, digest


def main():
    print(f"[worker] Ожидание задач в очереди '{REDIS_QUEUE}'...", flush=True)
    while True:
        _, payload = rds.brpop(REDIS_QUEUE)
        job = json.loads(payload)
        print(f"[worker] Проверка обложки «{job['title']}» (key={job['key']})", flush=True)
        try:
            status, size, digest = process(job)
            print(f"[worker] Готово: game_id={job['game_id']} status={status} "
                  f"size={size}B sha256={digest[:12]}…", flush=True)
        except Exception as exc:  # задача не должна ронять воркер
            print(f"[worker] Ошибка game_id={job['game_id']}: {exc}", flush=True)


if __name__ == "__main__":
    main()
