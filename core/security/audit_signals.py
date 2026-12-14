"""
core/security/audit_signals.py
Motor automático de auditoría de cambios en base de datos para Sports-Max.

Captura automáticamente creaciones, modificaciones (con detalle campo por campo
"Antes -> Después") y eliminaciones en todos los modelos de negocio del sistema,
asociando cada evento al usuario autenticado, ruta HTTP e IP de origen.
"""

from contextlib import contextmanager
from contextvars import ContextVar
import logging

from django.db.models.signals import post_delete, post_save, pre_save

logger = logging.getLogger('security')

# Contexto por petición HTTP (thread-safe y async-safe)
_current_request: ContextVar = ContextVar('smax_audit_current_request', default=None)
_in_audit_handler: ContextVar = ContextVar('smax_audit_in_handler', default=False)
_audit_suspended: ContextVar = ContextVar('smax_audit_suspended', default=False)
_audit_override_ctx: ContextVar = ContextVar('smax_audit_override_ctx', default=None)

# Apps del sistema que se auditan automáticamente
AUDITED_APP_LABELS = frozenset({
    'usuarios',
    'gimnasio',
    'inventario',
    'interfichas',
    'habitos_saludables',
    'inicio',
})

# Modelos excluidos para evitar recursión o ruido interno
EXCLUDED_MODELS = frozenset({
    'usuarios.historialaccion',
    'usuarios.notificacion',
    'habitos_saludables.suscripcionpush',
})

# Nombres legibles por módulo (app_label -> Módulo mostrado en la auditoría)
MODULE_LABELS = {
    'usuarios': 'Usuarios',
    'gimnasio': 'Gimnasio',
    'inventario': 'Inventario',
    'interfichas': 'Inter-Fichas',
    'habitos_saludables': 'Hábitos Saludables',
    'inicio': 'Inicio',
}

# Campos sensibles cuyo valor jamás debe quedar en texto plano
SENSITIVE_MODEL_FIELDS = frozenset({
    'password',
    'contrasena',
    'contraseña',
    'token',
    'access_token',
    'refresh_token',
    'secret',
    'secret_key',
    'api_key',
    'p256dh',
    'auth',
})

# Campos técnicos que cambian automáticamente y no representan una edición de negocio por sí solos
IGNORED_DIFF_FIELDS = frozenset({
    'last_login',
    'fecha_actualizacion',
    'actualizado_en',
    'public_id',
    'descargas',
})

_SIGNALS_CONNECTED = False


def set_current_request(request):
    """Guarda el objeto request actual en el ContextVar y devuelve el token para restaurarlo."""
    return _current_request.set(request)


def reset_current_request(token):
    """Restaura el ContextVar de request al finalizar la petición."""
    try:
        _current_request.reset(token)
    except Exception:
        pass


def get_current_request():
    """Retorna el request HTTP activo o None si se ejecuta fuera de una petición web."""
    return _current_request.get()


@contextmanager
def suspend_audit():
    """Desactiva temporalmente la auditoría automática (p. ej. durante restauración masiva)."""
    token = _audit_suspended.set(True)
    try:
        yield
    finally:
        _audit_suspended.reset(token)


@contextmanager
def audit_context(user=None, ip='127.0.0.1', path=''):
    """Permite habilitar explícitamente la auditoría fuera de una petición HTTP (scripts/tests)."""
    token = _audit_override_ctx.set({'user': user, 'ip': ip, 'path': path})
    try:
        yield
    finally:
        _audit_override_ctx.reset(token)


def _get_client_ip(request):
    if not request:
        return None
    x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded:
        return x_forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR', '0.0.0.0')


def _is_audited_model(sender):
    meta = getattr(sender, '_meta', None)
    if not meta:
        return False
    app_label = meta.app_label
    if app_label not in AUDITED_APP_LABELS:
        return False
    full_label = f"{app_label}.{meta.model_name}"
    if full_label in EXCLUDED_MODELS:
        return False
    return True


def _get_active_context():
    """Retorna (user, ip, path) si existe contexto de auditoría activo; None si no aplica."""
    if _audit_suspended.get() or _in_audit_handler.get():
        return None

    override = _audit_override_ctx.get()
    if override is not None:
        return override.get('user'), override.get('ip'), override.get('path', '')

    request = _current_request.get()
    if request is None:
        return None

    user = getattr(request, 'user', None)
    if user is not None and not getattr(user, 'is_authenticated', False):
        user = None
    ip = _get_client_ip(request)
    path = getattr(request, 'path', '') or ''
    return user, ip, path


def _format_value(value, field_name=''):
    """Convierte cualquier valor de campo de modelo a texto legible y seguro."""
    if field_name.lower() in SENSITIVE_MODEL_FIELDS:
        return '***PROTEGIDO***'
    if value is None or value == '':
        return '—'
    if isinstance(value, bool):
        return 'Sí' if value else 'No'
    text = str(value).replace('\r', ' ').replace('\n', ' ').strip()
    if len(text) > 140:
        text = text[:137] + '...'
    return text or '—'


def _extract_field_snapshot(instance):
    """Obtiene un dict {field_name: (verbose_label, raw_value, display_value)} de los campos concretos."""
    snapshot = {}
    for field in instance._meta.concrete_fields:
        if field.primary_key:
            continue
        fname = field.name
        label = str(getattr(field, 'verbose_name', fname) or fname).strip()
        if label:
            label = label[0].upper() + label[1:]
        try:
            if field.is_relation:
                raw_val = getattr(instance, field.attname, None)
                # Evitar queries extra si el objeto relacionado no está cargado en caché
                if raw_val is None:
                    display_val = '—'
                else:
                    try:
                        rel_obj = getattr(instance, fname, None)
                        display_val = _format_value(rel_obj, fname)
                    except Exception:
                        display_val = f"#{raw_val}"
            else:
                raw_val = getattr(instance, fname, None)
                if getattr(field, 'choices', None):
                    display_method = getattr(instance, f"get_{fname}_display", None)
                    shown = display_method() if callable(display_method) else raw_val
                    display_val = _format_value(shown, fname)
                else:
                    display_val = _format_value(raw_val, fname)
        except Exception:
            raw_val = None
            display_val = '—'

        snapshot[fname] = (label, raw_val, display_val)
    return snapshot


def _model_verbose_name(sender):
    name = str(sender._meta.verbose_name or sender._meta.object_name).strip()
    return name[0].upper() + name[1:] if name else sender._meta.object_name


def _safe_instance_str(instance):
    try:
        text = str(instance).strip()
        if len(text) > 120:
            text = text[:117] + '...'
        return text
    except Exception:
        return f"#{instance.pk}"


def _build_header(sender, instance, path=''):
    model_label = _model_verbose_name(sender)
    obj_str = _safe_instance_str(instance)
    pk = instance.pk
    header = f"{model_label} #{pk} ({obj_str})" if pk is not None else f"{model_label} ({obj_str})"
    if path:
        header += f" | Ruta: {path}"
    return header


def _save_audit_record(user, modulo, accion, descripcion, ip):
    from usuarios.models import HistorialAccion

    token = _in_audit_handler.set(True)
    try:
        user_obj = user if (user is not None and getattr(user, 'pk', None)) else None
        HistorialAccion.objects.create(
            usuario=user_obj,
            modulo=modulo[:50],
            accion=accion[:100],
            descripcion=descripcion,
            ip_origen=ip or None,
        )
    except Exception as exc:
        logger.error("Error registrando auditoría automática: %s", exc)
    finally:
        _in_audit_handler.reset(token)


def audit_pre_save(sender, instance, raw=False, **kwargs):
    if raw or not _is_audited_model(sender):
        return
    if _get_active_context() is None:
        return
    if instance.pk is None:
        instance._audit_pre_state = None
        return

    try:
        previous = sender._default_manager.filter(pk=instance.pk).first()
        instance._audit_pre_state = _extract_field_snapshot(previous) if previous else None
    except Exception:
        instance._audit_pre_state = None


def audit_post_save(sender, instance, created, raw=False, **kwargs):
    if raw or not _is_audited_model(sender):
        return
    ctx = _get_active_context()
    if ctx is None:
        return

    user, ip, path = ctx
    modulo = MODULE_LABELS.get(sender._meta.app_label, sender._meta.app_label.capitalize())
    pre_state = getattr(instance, '_audit_pre_state', None)
    if hasattr(instance, '_audit_pre_state'):
        try:
            delattr(instance, '_audit_pre_state')
        except Exception:
            pass

    post_state = _extract_field_snapshot(instance)
    header = _build_header(sender, instance, path)

    # Si un usuario se acaba de auto-registrar (sin sesión aún), atribuir la acción al nuevo usuario si aplica
    if user is None and sender._meta.app_label == 'usuarios' and sender._meta.model_name == 'usuario' and created:
        user = instance

    if created or pre_state is None:
        lines = [header]
        count = 0
        for fname, (label, raw_val, disp_val) in post_state.items():
            if fname in IGNORED_DIFF_FIELDS:
                continue
            if fname.lower() in SENSITIVE_MODEL_FIELDS:
                continue
            if disp_val == '—':
                continue
            lines.append(f'- {label}: "{disp_val}"')
            count += 1
            if count >= 12:
                break
        _save_audit_record(user, modulo, 'CREAR', '\n'.join(lines), ip)
        return

    # Comparar campo por campo para detectar únicamente modificaciones reales
    changes = []
    for fname, (label, new_raw, new_disp) in post_state.items():
        if fname in IGNORED_DIFF_FIELDS:
            continue
        old_entry = pre_state.get(fname)
        if not old_entry:
            continue
        _, old_raw, old_disp = old_entry
        if old_raw == new_raw:
            continue
        if fname.lower() in SENSITIVE_MODEL_FIELDS:
            changes.append(f'- {label}: "••••••••" → "Actualizada (protegida)"')
        else:
            changes.append(f'- {label}: "{old_disp}" → "{new_disp}"')

    if not changes:
        return

    # Si solo cambió intentos_fallidos sin bloqueo durante un intento de login, evitar ruido
    changed_field_names = {
        fname for fname, (_, new_raw, _) in post_state.items()
        if fname not in IGNORED_DIFF_FIELDS
        and fname in pre_state
        and pre_state[fname][1] != new_raw
    }
    if (
        sender._meta.app_label == 'usuarios'
        and sender._meta.model_name == 'usuario'
        and changed_field_names <= {'intentos_fallidos'}
    ):
        return

    lines = [header] + changes
    _save_audit_record(user, modulo, 'ACTUALIZAR', '\n'.join(lines), ip)


def audit_post_delete(sender, instance, **kwargs):
    if not _is_audited_model(sender):
        return
    ctx = _get_active_context()
    if ctx is None:
        return

    user, ip, path = ctx
    modulo = MODULE_LABELS.get(sender._meta.app_label, sender._meta.app_label.capitalize())
    header = _build_header(sender, instance, path)
    snapshot = _extract_field_snapshot(instance)

    lines = [header]
    count = 0
    for fname, (label, _, disp_val) in snapshot.items():
        if fname in IGNORED_DIFF_FIELDS or fname.lower() in SENSITIVE_MODEL_FIELDS:
            continue
        if disp_val == '—':
            continue
        lines.append(f'- {label}: "{disp_val}"')
        count += 1
        if count >= 10:
            break

    _save_audit_record(user, modulo, 'ELIMINAR', '\n'.join(lines), ip)


def connect_audit_signals():
    """Conecta los signals globales de auditoría una sola vez al arrancar Django."""
    global _SIGNALS_CONNECTED
    if _SIGNALS_CONNECTED:
        return
    pre_save.connect(audit_pre_save, dispatch_uid='smax_global_audit_pre_save')
    post_save.connect(audit_post_save, dispatch_uid='smax_global_audit_post_save')
    post_delete.connect(audit_post_delete, dispatch_uid='smax_global_audit_post_delete')
    _SIGNALS_CONNECTED = True
