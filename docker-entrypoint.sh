#!/bin/sh
# Prepara variables, base de datos y estáticos antes de iniciar el servidor.
set -e

mkdir -p /data

# Si no se configuró SECRET_KEY (p. ej. en Render), se genera una y se guarda en /data
# para reutilizarla. Lo ideal es definirla en el panel de la nube.
if [ -z "$SECRET_KEY" ]; then
    if [ ! -s /data/.secret_key ]; then
        python -c "import secrets; print(secrets.token_urlsafe(60))" > /data/.secret_key
        echo ">> SECRET_KEY no definida: se generó una automáticamente."
    fi
    export SECRET_KEY="$(cat /data/.secret_key)"
fi

# Igual para la clave de cifrado de respaldos.
if [ -z "$BACKUP_ENCRYPTION_KEY" ]; then
    if [ ! -s /data/.backup_key ]; then
        python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" > /data/.backup_key
        echo ">> BACKUP_ENCRYPTION_KEY no definida: se generó una automáticamente."
    fi
    export BACKUP_ENCRYPTION_KEY="$(cat /data/.backup_key)"
fi

echo ">> Aplicando migraciones..."
python manage.py migrate --noinput

# Primera vez (base vacía): carga los datos iniciales exportados de tu base de datos.
if [ -f /app/seed/datos_iniciales.json ]; then
    USUARIOS=$(python -c "import os,django; os.environ.setdefault('DJANGO_SETTINGS_MODULE','core.settings'); django.setup(); from usuarios.models import Usuario; print(Usuario.objects.count())")
    if [ "$USUARIOS" = "0" ]; then
        echo ">> Base vacía: cargando datos iniciales..."
        python manage.py loaddata /app/seed/datos_iniciales.json
    fi
fi

echo ">> Recolectando archivos estáticos..."
python manage.py collectstatic --noinput

exec "$@"
