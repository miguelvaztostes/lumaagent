# Luma API and worker image. Runs as an unprivileged user; no secrets are baked in.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml README.md alembic.ini ./
COPY src ./src
COPY migrations ./migrations
COPY scripts ./scripts
RUN pip install ".[llm]" && useradd --system --uid 10001 --home /app luma && mkdir -p /lab && chown luma /lab
USER luma
EXPOSE 8000
CMD ["uvicorn", "luma.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
