# Python runtime for Cloud Run.
# Base image resolved 2026-12-24 with:
#   docker buildx imagetools inspect python:3.13.5-slim-bookworm
# (OCI multi-arch index digest; linux/amd64 manifest is
#  sha256:a7cb177dc60dfa77b223192cd0d9e6ce1aac7cf9a569023d68e7c91b6371a718).
FROM python:3.13.5-slim-bookworm@sha256:4c2cf9917bd1cbacc5e9b07320025bdb7cdf2df7b0ceaccb55e9dd7e30987419

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src \
    HOME=/tmp

WORKDIR /app

# Deterministic unprivileged runtime identity; application files stay root-owned.
RUN groupadd --gid 10001 appuser \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin appuser

COPY --chown=root:root requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

COPY --chown=root:root src/ /app/src
COPY --chown=root:root static/ /app/static
RUN chmod -R a+rX /app

# App code writes only to /tmp (mode 1777 in Debian slim), which Starlette's
# SpooledTemporaryFile uses after its 1 MiB in-memory threshold for PDF uploads.
USER 10001:10001

EXPOSE 8080

# exec keeps uvicorn as PID 1 so Cloud Run's SIGTERM reaches it directly.
# --workers 1 avoids multiplying 20 MiB upload buffers across processes inside
# the 1 GiB Cloud Run container.
# --proxy-headers --forwarded-allow-ips=* preserves HTTPS scheme/client metadata
# behind the Cloud Run proxy boundary.
# --timeout-graceful-shutdown 10 aligns with Cloud Run's ~10 s SIGTERM grace window.
CMD ["sh", "-c", "exec python -m uvicorn ograph.adapters.api.app:app --host 0.0.0.0 --port ${PORT:-8080} --workers 1 --proxy-headers --forwarded-allow-ips=* --timeout-graceful-shutdown 10"]
