# Imagen de producción del Agente DAOP (Flask + gunicorn).
# Tablas y superadmin, una vez:  docker run --rm --env-file .env agente python app.py --bootstrap
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# git: el SDK daop-core-client se instala desde su repositorio (público)
RUN apt-get update && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app.py .
COPY jarvis ./jarvis
COPY scripts ./scripts
COPY templates ./templates
COPY static ./static

# Usuario sin privilegios; los logos subidos van a un volumen montado en static/uploads
RUN useradd --create-home --uid 10001 agente \
    && mkdir -p static/uploads/logos && chown -R agente:agente static/uploads
USER agente

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status == 200 else 1)"

# WEB_CONCURRENCY = procesos de gunicorn. Con más de uno, el rate limit debe ir en Redis
# (RATELIMIT_STORAGE_URI=redis://...): memory:// es por proceso.
CMD ["sh", "-c", "exec gunicorn app:app --bind 0.0.0.0:8000 --workers ${WEB_CONCURRENCY:-2} --threads 4 --timeout 60 --access-logfile -"]
