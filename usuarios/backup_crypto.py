"""Cifrado y descifrado de copias de seguridad JSON de SportMax."""

import json

from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from dotenv import dotenv_values


ENCRYPTED_BACKUP_FORMAT = "sportmax-encrypted-backup"


class BackupEncryptionError(Exception):
    """Error seguro y legible al cifrar o abrir un respaldo."""


def _configured_key():
    key = getattr(settings, "BACKUP_ENCRYPTION_KEY", "")
    if key:
        return key
    # Settings se cargan al iniciar Django. Leer solo esta variable permite
    # activar una clave añadida a .env sin tener que reiniciar el servidor.
    env_path = settings.BASE_DIR / ".env"
    return dotenv_values(env_path).get("BACKUP_ENCRYPTION_KEY", "").strip()


def backup_encryption_is_configured():
    return bool(_configured_key())


def _fernet():
    key = _configured_key()
    if not key:
        raise BackupEncryptionError(
            "Falta configurar BACKUP_ENCRYPTION_KEY. Genera una clave Fernet y agrégala al archivo .env."
        )
    try:
        return Fernet(key.encode("ascii"))
    except (UnicodeEncodeError, TypeError, ValueError) as exc:
        raise BackupEncryptionError(
            "BACKUP_ENCRYPTION_KEY no tiene un formato Fernet válido. Genera una clave nueva y actualiza .env."
        ) from exc


def encrypt_backup_json(json_text):
    """Cifra el JSON completo y devuelve un sobre JSON con el contenido cifrado."""
    token = _fernet().encrypt(json_text.encode("utf-8")).decode("ascii")
    envelope = {
        "format": ENCRYPTED_BACKUP_FORMAT,
        "cipher": "Fernet",
        "version": 1,
        "ciphertext": token,
    }
    return json.dumps(envelope, indent=2, ensure_ascii=False)


def decrypt_backup_if_needed(parsed_json):
    """Descifra respaldos SportMax cifrados y deja pasar JSON legado sin cifrar."""
    if not isinstance(parsed_json, dict) or parsed_json.get("format") != ENCRYPTED_BACKUP_FORMAT:
        return parsed_json

    token = parsed_json.get("ciphertext")
    if not isinstance(token, str) or not token:
        raise BackupEncryptionError("El archivo cifrado está incompleto o dañado.")

    try:
        plaintext = _fernet().decrypt(token.encode("ascii"))
        return json.loads(plaintext.decode("utf-8"))
    except (InvalidToken, UnicodeDecodeError, json.JSONDecodeError, UnicodeEncodeError) as exc:
        raise BackupEncryptionError(
            "No se pudo descifrar el respaldo. La clave no coincide o el archivo fue alterado."
        ) from exc
