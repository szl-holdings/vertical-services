# Per-service compatibility image without an immutable source witness.
# Canonical Finance builds use tools/export_finance_artifact.py and the exported
# services/finance/Dockerfile; the Space itself builds deploy/Dockerfile.
# The base image is pinned by the immutable digest below.
FROM python:3.15-slim@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a
ARG SERVICE
ENV SERVICE=${SERVICE} PYTHONPATH=/app/deploy PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --require-hashes -r requirements.txt \
    && python -m pip check
COPY services/${SERVICE}/ ./
# Compatibility wrappers reuse the canonical, fail-closed engine package.
COPY deploy/ ./deploy/
EXPOSE 7860
CMD ["uvicorn","app:app","--host","0.0.0.0","--port","7860"]
