# syntax=docker/dockerfile:1
FROM python:3.12-slim-bookworm AS app
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    DAYTRADER_DATA_DIR=/data \
    DAYTRADER_MODE=production
WORKDIR /app
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 daytrader \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin daytrader \
    && mkdir -p /data /tr-data \
    && chown 10001:10001 /data /tr-data
# A single copy keeps image layers small, including on VFS storage drivers.
# .dockerignore allowlists runtime sources and excludes every local secret.
COPY --chown=10001:10001 . /app
RUN chmod 0555 /app/deploy/entrypoint.sh
USER 10001:10001
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "/app/deploy/healthcheck.py", "app"]
ENTRYPOINT ["/app/deploy/entrypoint.sh"]
CMD ["server"]

# Only the optional broker-read worker gets its websocket dependency.
FROM app AS tr-sync
USER root
RUN pip install --no-cache-dir websockets==15.0.1
USER 10001:10001
CMD ["tr-sync"]
