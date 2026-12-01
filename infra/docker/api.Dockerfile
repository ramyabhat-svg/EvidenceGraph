FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt requirements-api.txt ./
RUN --mount=type=cache,target=/root/.cache/pip pip install --retries 8 -r requirements.txt -r requirements-api.txt \
    && useradd --create-home --uid 10001 app

COPY alembic.ini ./
COPY --chown=app:app apps ./apps
COPY --chown=app:app eg_common ./eg_common
COPY --chown=app:app persistence ./persistence
COPY --chown=app:app worker ./worker
COPY evaluation/baselines/configs ./evaluation/baselines/configs
COPY --chown=app:app domain ./domain
COPY --chown=app:app domain_packs ./domain_packs

RUN mkdir -p /app/storage /app/model-cache && chown app:app /app/storage /app/model-cache

USER app

CMD ["uvicorn", "apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
