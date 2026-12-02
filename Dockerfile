# syntax=docker/dockerfile:1
#
# Loki Freelance Assistant
#
# Two runtime modes (override CMD to switch):
#   python run.py            standard pipeline (default)
#   python run_guarded.py    standard pipeline + Notification Guard

FROM python:3.11-slim AS builder

WORKDIR /build

COPY requirements.txt .

# Install into a separate prefix so the runtime stage can copy exactly
# what pip resolved, leaving no build toolchain in the final image.
# requirements.txt also carries the in-container LinkedIn/Wuzzuf scraper
# deps (scrapling + curl_cffi import chain) and pytest; the scraper is
# driven by app.scraper_scheduler (no host-side cron/script).
RUN pip install --no-cache-dir --prefix=/install -r requirements.txt

# Neonize ships its Go core as a separately downloaded native library.
# Importing the package triggers a lazy loader that only raises OSError
# when the binary is absent (it does not reliably auto-download in a
# non-interactive container), so fetch the release asset explicitly into
# the installed package directory while the builder has network access.
RUN python -c "import platform, urllib.request; arch={'x86_64':'amd64','aarch64':'arm64'}.get(platform.machine().lower(), platform.machine().lower()); name=f'neonize-linux-{arch}.so'; dest=f'/install/lib/python3.11/site-packages/neonize/{name}'; urllib.request.urlretrieve(f'https://github.com/krypton-byte/neonize/releases/download/0.12.4/{name}', dest); print('downloaded', name, '->', dest)"


FROM python:3.11-slim AS runtime

LABEL org.opencontainers.image.title="Loki Freelance Assistant"
LABEL org.opencontainers.image.description="Freelance job monitor: Telegram, FreeHub and WhatsApp (Neonize) ingestion, keyword classifier, Gemini/Groq review, Postgres audit log, Redis stream publish to a separate notification service."
LABEL org.opencontainers.image.source="https://github.com/Mohamed-Basem87/loki-freelance-assistant"

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# python-magic (a Neonize dependency) loads libmagic at runtime. FFmpeg is
# intentionally omitted: Neonize only logs a warning when it is missing,
# and this ingestion path never sends/generates media.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmagic1 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /install /usr/local

COPY . /app

# migrate_postgres.py is a runtime dependency: the Postgres repository
# imports it by file path to apply schema migrations at startup
# (app/adapters/repositories/postgres.py). The rest of scripts/ stays
# out of the image (see .dockerignore).
COPY scripts/migrate_postgres.py /app/scripts/migrate_postgres.py

# Runtime data dirs: Telethon session, JSON dedup/read-state. The
# audit log itself lives in Postgres (DATABASE_URL), not on this
# filesystem -- see docker-compose.yml for the postgres service.
RUN mkdir -p /app/sessions /app/database \
    && useradd --create-home --uid 1000 loki \
    && chown -R loki:loki /app

USER loki

# Mount volumes (named volumes recommended) so the session and state
# survive container restarts / rebuilds.
VOLUME ["/app/sessions", "/app/database"]

# The deploy workflow (docker.yml) gates on .State.Health.Status ==
# "healthy", and the host-side compose file is a stale manual copy that
# does not declare a healthcheck. Bake it into the image so every
# container has one regardless of how it was brought up. app.infra.healthcheck
# verifies Postgres/Redis reachability plus per-worker heartbeat liveness.
# Interval/retries are tuned so a fresh container reaches "healthy"
# well inside the deploy gate's 60s polling window.
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "-m", "app.infra.healthcheck"]

CMD ["python", "run_guarded.py"]
