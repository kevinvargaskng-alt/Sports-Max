from django.apps import AppConfig


class UsuariosConfig(AppConfig):
    name = 'usuarios'

    def ready(self):
        from core.security.audit_signals import connect_audit_signals
        connect_audit_signals()
