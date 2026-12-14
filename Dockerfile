# ═══════════════════════════════════════════════════════════
#  SPORTS-MAX SENA — Imagen Docker (Django + Gunicorn + WhiteNoise)
#  Base de datos por defecto: SQLite (persistida en el volumen /data)
# ═══════════════════════════════════════════════════════════
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Herramientas de compilación (necesarias solo si algún paquete no trae wheel).
# --- MySQL (descomentar si usas mysqlclient en vez de PyMySQL) ---
# RUN apt-get update && apt-get install -y --no-install-recommends \
#     default-libmysqlclient-dev pkg-config && rm -rf /var/lib/apt/lists/*
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /app/
RUN pip install -r requirements.txt

COPY . /app/

# Carpetas persistentes: base de datos SQLite, archivos subidos y logs
RUN mkdir -p /data /app/media /app/logs /app/staticfiles \
    && chmod +x /app/docker-entrypoint.sh

ENV SQLITE_PATH=/data/db.sqlite3

EXPOSE 8000

ENTRYPOINT ["/app/docker-entrypoint.sh"]
# Render define $PORT (por defecto 10000); en local se usa 8000.
CMD ["sh", "-c", "exec gunicorn core.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-3} --timeout 120"]
