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

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,os;urllib.request.urlopen(f'http://localhost:{os.getenv(\"PORT\",\"8501\")}/_stcore/health')" || exit 1

CMD ["sh", "-c", "streamlit run Home.py --server.port=${PORT:-8501} --server.address=0.0.0.0"]
