"""Общая конфигурация и логирование для API и воркера."""
import json
import logging
import os
import socket
import sys
from datetime import datetime, timezone

import boto3
import redis

INSTANCE_ID = os.getenv("INSTANCE_ID", socket.gethostname())

DB_CFG = {
    "dbname": os.getenv("POSTGRES_DB", "boardgames_db"),
    "user": os.getenv("POSTGRES_USER", "boardgames_user"),
    "password": os.getenv("POSTGRES_PASSWORD", ""),
    "host": os.getenv("POSTGRES_HOST", "db"),
    "port": int(os.getenv("POSTGRES_PORT", "5432")),
}

S3_BUCKET = os.getenv("MINIO_BUCKET", "covers")
s3 = boto3.client(
    "s3",
    endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
    aws_access_key_id=os.getenv("MINIO_ROOT_USER", ""),
    aws_secret_access_key=os.getenv("MINIO_ROOT_PASSWORD", ""),
)

REDIS_QUEUE = os.getenv("REDIS_QUEUE", "cover_jobs")
rds = redis.Redis(
    host=os.getenv("REDIS_HOST", "redis"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    decode_responses=True,
    socket_connect_timeout=2,
)

# Значения, которые ни при каких условиях не должны попасть в лог
_SECRETS = [v for v in (os.getenv("POSTGRES_PASSWORD"), os.getenv("MINIO_ROOT_PASSWORD"))
            if v and len(v) >= 4]


class JsonFormatter(logging.Formatter):
    def format(self, record):
        msg = record.getMessage()
        for secret in _SECRETS:
            msg = msg.replace(secret, "***")
        payload = {
            "ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "instance": INSTANCE_ID,
            "logger": record.name,
            "msg": msg,
        }
        if getattr(record, "request_id", None):
            payload["request_id"] = record.request_id
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class MaxLevelFilter(logging.Filter):
    def __init__(self, level):
        super().__init__()
        self.level = level

    def filter(self, record):
        return record.levelno < self.level


def get_logger(name):
    """INFO/WARNING -> stdout, ERROR и выше -> stderr."""
    root = logging.getLogger()
    if not root.handlers:
        fmt = JsonFormatter()
        out = logging.StreamHandler(sys.stdout)
        out.setFormatter(fmt)
        out.addFilter(MaxLevelFilter(logging.ERROR))
        err = logging.StreamHandler(sys.stderr)
        err.setFormatter(fmt)
        err.setLevel(logging.ERROR)
        root.addHandler(out)
        root.addHandler(err)
        root.setLevel(logging.INFO)
        # встроенный access-лог werkzeug не в JSON — заменён своим
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
        logging.getLogger("botocore").setLevel(logging.WARNING)
    return logging.getLogger(name)
