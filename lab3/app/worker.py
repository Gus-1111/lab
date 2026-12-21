"""Фоновый воркер: проверяет обложку (размер + SHA-256) и пишет результат в БД."""
import hashlib
import json
import signal
import sys

import psycopg2

from common import DB_CFG, REDIS_QUEUE, get_logger, rds, s3

log = get_logger("cover-worker")
running = True


def stop(signum, _frame):
    """Корректное завершение по SIGTERM (docker stop / удаление Pod)."""
    global running
    log.info(f"shutdown_requested signal={signum}")
    running = False


signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)


def process(job):
    data = s3.get_object(Bucket=job["bucket"], Key=job["key"])["Body"].read()
    size = len(data)
    digest = hashlib.sha256(data).hexdigest()
    status = "checked" if size > 0 else "empty"
    conn = psycopg2.connect(**DB_CFG, connect_timeout=3)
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
    log.info(f"worker_started queue={REDIS_QUEUE}")
    while running:
        try:
            item = rds.brpop(REDIS_QUEUE, timeout=5)  # таймаут, чтобы проверять флаг остановки
        except Exception as exc:
            log.error(f"redis_unavailable error={exc}")
            continue
        if item is None:
            continue
        job = json.loads(item[1])
        rid = {"request_id": job.get("request_id")}
        try:
            status, size, digest = process(job)
            log.info(f"cover_checked game_id={job['game_id']} status={status} "
                     f"size={size} sha256={digest[:12]}", extra=rid)
        except Exception as exc:
            log.error(f"cover_check_failed game_id={job['game_id']} error={exc}", extra=rid)
    log.info("worker_stopped")
    sys.exit(0)


if __name__ == "__main__":
    main()
