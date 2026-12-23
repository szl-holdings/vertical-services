# Per-service compatibility image without an immutable source witness.
# Canonical Finance builds use tools/export_finance_artifact.py and the exported
# services/finance/Dockerfile; the Space itself builds deploy/Dockerfile.
# The base image is pinned by the immutable digest below.
FROM python:3.15-slim@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e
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
