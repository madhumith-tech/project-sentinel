FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=8001

WORKDIR /app

RUN groupadd --system demoshop \
    && useradd --system --gid demoshop --create-home demoshop

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
    && pip install --no-cache-dir -r requirements.txt

COPY --chown=demoshop:demoshop app ./app
COPY --chown=demoshop:demoshop alembic ./alembic
COPY --chown=demoshop:demoshop alembic.ini ./alembic.ini
COPY --chown=demoshop:demoshop scripts ./scripts

USER demoshop

EXPOSE 8001

# Fault state lives in process memory; run strictly with a single worker.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8001} --workers 1"]
