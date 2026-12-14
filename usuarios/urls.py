from django.urls import path
from django.contrib.auth import views as auth_views
from django.conf import settings
from . import views

urlpatterns = [
    path('login/',    views.login_view,    name='login'),
    path('registro/', views.registro_view, name='registro'),
    path('logout/',   views.logout_view,   name='logout'),
    path('perfil/',   views.perfil_view,   name='perfil'),
    path('perfil/programas-formacion/', views.gestionar_programas_formacion_view, name='gestionar_programas_formacion'),
    path('desbloquear/', views.desbloquear_cuenta_view, name='desbloquear_cuenta'),
    path('notificaciones/marcar-leidas/', views.marcar_notificaciones_leidas, name='marcar_notificaciones_leidas'),
    path('manual/', views.manual_usuario_view, name='manual_usuario'),

    # ─── GESTIÓN DE USUARIOS (página propia, solo admin) ───────────────────────
    path('usuarios/', views.gestionar_usuarios_view, name='gestionar_usuarios'),
    # CP-16: Gestión de Roles dedicada
    # path('roles/', views.gestion_roles_view, name='gestion_roles'),

    # ─── COPIAS DE SEGURIDAD (módulo independiente, solo admin) ───────────────
    path('backups/', views.gestionar_backups_view, name='gestionar_backups'),
    path('backup/', views.export_database_backup, name='database_backup'),
    path('backup/restore/', views.restore_database_backup, name='database_restore'),

    # ─── AUDITORÍA DEL SISTEMA (módulo independiente, solo admin) ─────────────
    path('auditoria/', views.auditoria_sistema_view, name='auditoria_sistema'),

    # ─── ACCIONES DE USUARIO (llamadas desde gestionar_usuarios) ───────────────
    path('perfil/toggle/<int:user_id>/',
         views.toggle_usuario_estado, name='toggle_usuario'),
    path('perfil/rol/<int:user_id>/',
         views.cambiar_rol_usuario,   name='cambiar_rol'),
    path('perfil/editar-usuario/<int:user_id>/',
         views.admin_editar_usuario,  name='admin_editar_usuario'),

    # ─── RECUPERACIÓN DE CONTRASEÑA ─────────────────────────────────────────────
    # 1. Formulario donde el usuario ingresa su correo
    path('password-reset/',
         views.LocalAwarePasswordResetView.as_view(
             template_name='usuarios/registration/password_reset.html',
             email_template_name='usuarios/registration/password_reset_email.html',
             subject_template_name='usuarios/registration/password_reset_subject.txt',
             success_url='/password-reset/enviado/',
             extra_context={
                 'local_recovery_available': settings.DEBUG,
             },
         ),
         name='password_reset'),

    # 2. Confirmación: "Te enviamos el correo"
    path('password-reset/enviado/',
         views.LocalAwarePasswordResetDoneView.as_view(
             template_name='usuarios/registration/password_reset_sent.html',
         ),
         name='password_reset_done'),

    # 3. El enlace del correo llega aquí → formulario nueva contraseña
    path('password-reset/confirmar/<uidb64>/<token>/',
         auth_views.PasswordResetConfirmView.as_view(
             template_name='usuarios/registration/password_reset_confirm.html',
             success_url='/password-reset/listo/',
         ),
         name='password_reset_confirm'),

    # 4. Éxito: contraseña cambiada
    path('password-reset/listo/',
         auth_views.PasswordResetCompleteView.as_view(
             template_name='usuarios/registration/password_reset_complete.html',
         ),
         name='password_reset_complete'),
]
