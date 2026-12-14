#!/bin/sh
# Prepara la base de datos y los estáticos antes de iniciar el servidor.
set -e

echo ">> Aplicando migraciones..."
python manage.py migrate --noinput

echo ">> Recolectando archivos estáticos..."
python manage.py collectstatic --noinput

exec "$@"
