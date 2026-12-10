FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Run as a normal user, not root (safer)
RUN useradd --create-home --uid 1000 appuser

# Test tools are installed only when INSTALL_DEV=true (local development), never in production
ARG INSTALL_DEV=false

# Install packages first so Docker can cache this slow step
COPY requirements.txt requirements-dev.txt ./
RUN if [ "$INSTALL_DEV" = "true" ]; then pip install -r requirements-dev.txt; \
    else pip install -r requirements.txt; fi

COPY --chown=appuser:appuser . .
USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://localhost:{os.getenv(\"PORT\",\"8000\")}/health')" || exit 1

# Production start (docker-compose.yml replaces this command locally):
# 1. bring the database schema up to date (does nothing when it already is),
# 2. create the first admin if ADMIN_EMAIL is set (an existing admin is left alone),
# 3. start the API; "exec" lets uvicorn receive the host's stop signal directly.
# If step 1 or 2 fails, the API does not start, so a broken schema is never served.
# Render gives a PORT value; locally we use 8000.
CMD ["sh", "-c", "alembic upgrade head && if [ -n \"$ADMIN_EMAIL\" ]; then python -m app.seed_admin; fi && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]