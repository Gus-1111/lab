FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore

WORKDIR /app

# Отдельный непривилегированный пользователь с фиксированным UID
# (тот же UID указан в securityContext Kubernetes)
RUN groupadd --gid 10001 appuser \
 && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin appuser

# Слой зависимостей кэшируется, пока не меняется requirements.txt
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Код принадлежит root и доступен appuser только на чтение
COPY common.py app.py worker.py ./

USER 10001:10001
EXPOSE 8000

# HEALTHCHECK задан в docker-compose.yml: этот же образ запускает и воркер,
# у которого нет HTTP-порта.
CMD ["python", "app.py"]
