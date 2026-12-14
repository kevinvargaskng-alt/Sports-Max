from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.views import PasswordResetDoneView, PasswordResetView
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.views.decorators.http import require_POST
from django.http import JsonResponse
from django.contrib import messages
from django.core.paginator import Paginator
from django.db import IntegrityError
from django.core.exceptions import ValidationError
from django.conf import settings
from django.utils import timezone
from django.utils.text import slugify

# ── Módulos de seguridad ──────────────────────────────────────
from core.security.audit import log_login_attempt, log_logout_event, log_admin_action, log_suspicious_request
from core.security.audit_signals import suspend_audit
from core.security.sanitizers import sanitize_html, sanitize_input
from core.security.validators import validate_email_strict, validate_text_safe
from core.validators import existe_nombre_duplicado
from core.validators import validar_letras, normalizar_espacios
from core.security.file_upload import validate_uploaded_file
from core.security.decorators import role_required, allowed_fields

# Importaciones de modelos de otras apps
from .models import Usuario, Sugerencia, Notificacion, ProgramaFormacion
from .forms import LoginForm, RegistroUsuarioForm, ValidatingPasswordResetForm
from .backup_crypto import (
    BackupEncryptionError,
    backup_encryption_is_configured,
    decrypt_backup_if_needed,
    encrypt_backup_json,
)
from inventario.models import Prestamo
from gimnasio.models import Reserva, GimnasioConfig
from interfichas.models import EquipoInterfichas, TorneoInterfichas


class LocalAwarePasswordResetView(PasswordResetView):
    """Exige autorización extra y entrega el enlace en el navegador local."""
    form_class = ValidatingPasswordResetForm

    def get_form_kwargs(self):
        kwargs = super().get_form_kwargs()
        kwargs['request'] = self.request
        kwargs['local_email_mode'] = (
            settings.DEBUG
            and self.request.method == 'POST'
            and self.request.POST.get('local_recovery') == '1'
        )
        return kwargs

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        context['local_email_mode'] = (
            settings.DEBUG
            and self.request.method == 'POST'
            and self.request.POST.get('local_recovery') == '1'
        )
        return context

    def form_valid(self, form):
        # No reutilizar un enlace anterior si esta solicitud no encuentra usuario.
        self.request.session.pop('local_password_reset_link', None)
        self.request.session.pop('local_password_reset_mode', None)
        if form.local_email_mode:
            self.request.session['local_password_reset_mode'] = True
        return super().form_valid(form)


class LocalAwarePasswordResetDoneView(PasswordResetDoneView):
    """Consume el enlace local una sola vez y lo entrega a su navegador."""

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        if settings.DEBUG and self.request.session.pop('local_password_reset_mode', False):
            context['local_email_mode'] = True
            context['local_reset_link'] = self.request.session.pop(
                'local_password_reset_link', None
            )
        else:
            context['local_email_mode'] = False
        return context


def login_view(request):
    """Procesa el inicio de sesión con soporte para documento o correo, AJAX y POST estándar."""
    if request.method == 'POST':
        login_form = LoginForm(request.POST)
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')
        next_url = request.POST.get('next') or request.GET.get('next') or '/perfil/'

        if not login_form.is_valid():
            field_errors = {f: errs[0] for f, errs in login_form.errors.items()}
            msg = next(iter(field_errors.values())) if field_errors else 'Por favor ingrese su documento/correo y contraseña.'
            if is_ajax:
                return JsonResponse({'status': 'error', 'success': False, 'message': msg, 'errors': field_errors}, status=400)
            messages.error(request, msg)
            return redirect('home')

        doc = login_form.cleaned_data['username']
        password = login_form.cleaned_data['password']

        # Intentar obtener el usuario por username, numero_documento o email
        from django.utils import timezone as _tz
        import datetime as _dt
        from django.db.models import Q

        try:
            usuario_obj = Usuario.objects.get(
                Q(username__iexact=doc) | Q(numero_documento__iexact=doc) | Q(email__iexact=doc)
            )
        except Usuario.DoesNotExist:
            usuario_obj = None
        except Usuario.MultipleObjectsReturned:
            usuario_obj = Usuario.objects.filter(
                Q(username__iexact=doc) | Q(numero_documento__iexact=doc) | Q(email__iexact=doc)
            ).first()

        es_admin = bool(usuario_obj and (usuario_obj.is_superuser or usuario_obj.rol == 'admin' or usuario_obj.is_staff))

        # Verificar si la cuenta está inactiva (a administradores NUNCA se les bloquea)
        if usuario_obj and not es_admin and (not usuario_obj.is_active or usuario_obj.estado == 'inactivo'):
            msg = 'Tu cuenta se encuentra inactiva. Comunícate con un administrador para activarla.'
            if is_ajax:
                return JsonResponse({'status': 'error', 'success': False, 'message': msg}, status=403)
            messages.error(request, msg)
            return redirect('home')

        # Verificar si la cuenta está bloqueada temporalmente por intentos fallidos (a administradores NUNCA se les bloquea)
        if usuario_obj and usuario_obj.bloqueado_hasta:
            if es_admin:
                usuario_obj.bloqueado_hasta = None
                usuario_obj.intentos_fallidos = 0
                usuario_obj.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])
            else:
                ahora = _tz.localtime(_tz.now())
                if ahora < usuario_obj.bloqueado_hasta:
                    minutos_restantes = int(
                        (usuario_obj.bloqueado_hasta - ahora).total_seconds() / 60) + 1
                    msg = f'Cuenta bloqueada. Intente de nuevo en {minutos_restantes} minuto(s).'
                    if is_ajax:
                        return JsonResponse({
                            'status': 'blocked',
                            'success': False,
                            'bloqueado': True,
                            'minutos': minutos_restantes,
                            'message': msg
                        }, status=403)
                    messages.error(request, msg)
                    return redirect('home')
                else:
                    # Tiempo de bloqueo expirado — resetear
                    usuario_obj.intentos_fallidos = 0
                    usuario_obj.bloqueado_hasta = None
                    usuario_obj.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])

        username_auth = usuario_obj.username if usuario_obj else doc
        user = authenticate(request, username=username_auth, password=password)
        if user:
            # Login exitoso: resetear intentos
            if usuario_obj:
                usuario_obj.intentos_fallidos = 0
                usuario_obj.bloqueado_hasta = None
                usuario_obj.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])
            login(request, user)
            # ── Auditoría: login exitoso ──
            log_login_attempt(request, user.username, success=True)
            if is_ajax:
                return JsonResponse({
                    'status': 'success',
                    'success': True,
                    'redirect': next_url,
                    'message': 'Bienvenido al sistema'
                })
            messages.success(request, 'Bienvenido al sistema')
            return redirect(next_url)

        # Fallo de autenticación
        log_login_attempt(request, doc, success=False, reason='credenciales_invalidas')
        if usuario_obj:
            if es_admin:
                # Al administrador NUNCA se le bloquea por intentos fallidos
                msg = 'Documento/correo o contraseña incorrectos.'
                if is_ajax:
                    return JsonResponse({
                        'status': 'error',
                        'success': False,
                        'message': msg,
                        'errors': {
                            'username': 'Verifica tu documento o correo.',
                            'password': 'La contraseña no coincide con la cuenta.'
                        }
                    }, status=401)
                messages.error(request, msg)
                return redirect('home')

            usuario_obj.intentos_fallidos += 1
            intentos = usuario_obj.intentos_fallidos

            if intentos >= 6:
                # Bloqueo de 24 horas
                usuario_obj.bloqueado_hasta = _tz.now() + _dt.timedelta(hours=24)
                usuario_obj.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])
                msg = 'Cuenta bloqueada por 24 horas por múltiples intentos fallidos.'
                if is_ajax:
                    return JsonResponse({
                        'status': 'blocked',
                        'success': False,
                        'bloqueado': True,
                        'minutos': 1440,
                        'message': msg
                    }, status=403)
                messages.error(request, msg)
                return redirect('home')
            elif intentos >= 3:
                # Bloqueo de 5 minutos
                usuario_obj.bloqueado_hasta = _tz.now() + _dt.timedelta(minutes=5)
                usuario_obj.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])
                msg = f'Cuenta bloqueada por 5 minutos. Intento {intentos}/6.'
                if is_ajax:
                    return JsonResponse({
                        'status': 'blocked',
                        'success': False,
                        'bloqueado': True,
                        'minutos': 5,
                        'message': msg
                    }, status=403)
                messages.error(request, msg)
                return redirect('home')
            else:
                usuario_obj.save(update_fields=['intentos_fallidos'])
                msg = 'Documento/correo o contraseña incorrectos.'
                if is_ajax:
                    return JsonResponse({
                        'status': 'error',
                        'success': False,
                        'message': msg,
                        'errors': {
                            'username': 'Verifica tu documento o correo.',
                            'password': 'La contraseña no coincide con la cuenta.'
                        }
                    }, status=401)
                messages.error(request, msg)
                return redirect('home')

        msg = 'Documento/correo o contraseña incorrectos.'
        if is_ajax:
            return JsonResponse({
                'status': 'error',
                'success': False,
                'message': msg,
                'errors': {
                    'username': 'Verifica tu documento o correo.',
                    'password': 'La contraseña no coincide con la cuenta.'
                }
            }, status=401)
        messages.error(request, msg)
        return redirect('home')

    return redirect('home')


@require_POST
def desbloquear_cuenta_view(request):
    """Permite desbloquear la cuenta ingresando datos de validación."""
    import re
    doc = request.POST.get('numero_documento', '').strip()
    correo = request.POST.get('email', '').strip().lower()
    telefono = request.POST.get('telefono', '').strip()

    if not doc or not correo or not telefono:
        return JsonResponse({'status': 'error', 'message': 'Todos los campos son obligatorios.'}, status=400)

    if not re.match(r'^\d{7,10}$', doc):
        return JsonResponse({
            'status': 'error',
            'message': 'El número de documento es obligatorio y debe tener entre 7 y 10 dígitos numéricos.',
            'errors': {'numero_documento': 'El número de documento es obligatorio y debe tener entre 7 y 10 dígitos numéricos.'}
        }, status=400)

    try:
        validate_email_strict(correo)
    except ValidationError:
        return JsonResponse({'status': 'error', 'message': 'Formato de correo electrónico inválido.', 'errors': {'email': 'Correo inválido.'}}, status=400)

    if not re.fullmatch(r'3\d{9}', telefono):
        return JsonResponse({
            'status': 'error',
            'message': 'El teléfono debe tener 10 dígitos y comenzar por 3.',
            'errors': {'telefono': 'El teléfono debe tener 10 dígitos y comenzar por 3.'}
        }, status=400)

    try:
        from django.db.models import Q
        u = Usuario.objects.get(
            Q(username=doc) | Q(numero_documento=doc),
            email__iexact=correo,
            telefono=telefono
        )
        u.intentos_fallidos = 0
        u.bloqueado_hasta = None
        u.save(update_fields=['intentos_fallidos', 'bloqueado_hasta'])
        return JsonResponse({'status': 'success', 'message': 'Cuenta desbloqueada. Ya puedes iniciar sesión.'})
    except (Usuario.DoesNotExist, Usuario.MultipleObjectsReturned):
        return JsonResponse({'status': 'error', 'message': 'Los datos no coinciden con ningún usuario registrado.'}, status=400)


@login_required
def gimnasio_list(request):
    """
    Controla el acceso al gimnasio y muestra el historial personal.
    """
    # 1. DEFINIR IDENTIDAD PARA FILTRADO
    # Filtramos por el objeto usuario para cumplir con la ForeignKey (MER)
    mis_reservas = Reserva.objects.filter(
        usuario_solicitante=request.user
    ).order_by('-fecha_entrada', '-hora_entrada')

    # 2. LÓGICA DE CONTROL DE ACCESO
    ahora = timezone.localtime(timezone.now())
    horario_ok = 7 <= ahora.hour < 17
    dia_semana = ahora.weekday()
    es_fin_de_semana = dia_semana in [5, 6]

    festivos_2026 = [
        "01-01", "01-06", "03-23", "04-02", "04-03", "05-01",
        "05-18", "06-08", "06-15", "06-29", "07-20", "08-07",
        "08-17", "10-12", "11-02", "11-16", "12-08", "12-25"
    ]
    es_festivo = ahora.strftime("%m-%d") in festivos_2026

    config = GimnasioConfig.get_config()
    estado_manual = config.estado == 'abierta'

    esta_abierto = (
        horario_ok
        and not es_fin_de_semana
        and not es_festivo
        and estado_manual
    )

    # 3. PROCESAR REGISTRO DE ENTRADA (POST)
    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion == 'crear_reserva':
            if not esta_abierto:
                messages.error(
                    request, "Acceso denegado: El sistema de registro está bloqueado en este momento.")
                return redirect('gimnasio')

            try:
                from datetime import timedelta as _td
                _hora_salida = (ahora + _td(hours=1)).time()
                Reserva.objects.create(
                    usuario_solicitante=request.user,
                    fecha_entrada=ahora.date(),
                    hora_entrada=ahora.time(),
                    tiempo_permanencia=60,
                    hora_salida=_hora_salida,
                    fecha_salida=ahora.date(),
                    estado='Activa'
                )
                messages.success(
                    request, f"¡Entrada registrada! Bienvenido(a), {request.user.first_name}.")
            except Exception as e:
                messages.error(
                    request, f"Error técnico al registrar asistencia: {e}")

            request.session['abrir_admin'] = True
            request.session['seccion_admin'] = 'reservas'
            return redirect('gimnasio')

    # 4. RENDERIZADO
    abrir_admin = request.session.pop('abrir_admin', False)
    seccion_admin = request.session.pop('seccion_admin', '')

    context = {
        'abrir_admin': abrir_admin,
        'seccion_activa': seccion_admin,
        'reservas': mis_reservas,
        'esta_abierto': esta_abierto,
        'ahora': ahora,
        'es_fin_de_semana': es_fin_de_semana,
        'es_festivo': es_festivo,
        'config': config,
        'admin_reservas': Reserva.objects.all().order_by('-fecha_entrada', '-hora_entrada')
    }
    return render(request, 'gimnasio/gimnasio.html', context)


def registro_view(request):
    """Procesa el registro unificado con RegistroUsuarioForm y validaciones de seguridad."""
    if request.method == 'POST':
        form = RegistroUsuarioForm(request.POST)
        if not form.is_valid():
            field_errors = {f: errs[0] for f, errs in form.errors.items()}
            first_msg = next(iter(field_errors.values())) if field_errors else 'Por favor corrige los campos señalados.'
            return JsonResponse({
                'status': 'error',
                'message': first_msg,
                'errors': field_errors
            }, status=400)

        cd = form.cleaned_data
        try:
            user = Usuario(
                username=cd['numero_documento'],
                email=cd['email'],
                first_name=cd['nombres'],
                last_name=cd['apellidos'],
                numero_documento=cd['numero_documento'],
                tipo_documento=cd['tipo_documento'],
                telefono=cd['telefono'],
                genero=cd['genero'],
                ficha=cd['ficha'],
                programa_formacion=cd['programa_formacion'],
                rol='aprendiz'
            )
            user.set_password(cd['contrasena'])
            user.save()

            login(request, user)
            return JsonResponse({
                'status': 'success',
                'redirect': '/perfil/',
                'message': '¡Registro exitoso! Bienvenido al sistema deportivo.'
            })

        except IntegrityError:
            return JsonResponse({
                'status': 'error',
                'message': 'El documento o correo ya se encuentra registrado en el sistema.',
                'errors': {
                    'numero_documento': 'Documento o correo ya registrado.',
                    'email': 'Documento o correo ya registrado.'
                }
            }, status=400)
        except Exception as e:
            return JsonResponse({
                'status': 'error',
                'message': f'Ocurrió un error inesperado al procesar el registro: {str(e)}'
            }, status=500)

    return JsonResponse({'error': 'Método no permitido'}, status=405)


@login_required
@require_POST
def marcar_notificaciones_leidas(request):
    """
    Marca las notificaciones del usuario como leídas.
    Permite marcar una específica (notificacion_id) o todas las pendientes.
    """
    import json
    notif_id = None
    if request.content_type == 'application/json':
        try:
            body_data = json.loads(request.body.decode('utf-8'))
            notif_id = body_data.get('notificacion_id')
        except Exception:
            pass
    else:
        notif_id = request.POST.get('notificacion_id')

    if notif_id:
        actualizadas = request.user.notificaciones.filter(id=notif_id, leida=False).update(leida=True)
        pendientes = request.user.notificaciones.filter(leida=False).count()
        return JsonResponse({
            'status': 'success',
            'notificacion_id': notif_id,
            'actualizadas': actualizadas,
            'pendientes': pendientes,
            'message': 'Notificación marcada como leída.'
        })

    actualizadas = request.user.notificaciones.filter(leida=False).update(leida=True)
    request.session['notifs_prestamos_leidas_date'] = str(timezone.localdate())
    return JsonResponse({
        'status': 'success',
        'actualizadas': actualizadas,
        'pendientes': 0,
        'message': 'Todas las notificaciones han sido marcadas como leídas.'
    })



def logout_view(request):
    if request.user.is_authenticated:
        log_logout_event(request, request.user)
    logout(request)
    return redirect('home')


@login_required(login_url='home')
def perfil_view(request):
    usuario = request.user

    if request.method == 'POST':
        tipo_post = request.POST.get('tipo')

        # --- CASO 1: BORRAR REPORTE ---
        if tipo_post == 'borrar_reporte':
            reporte_id = request.POST.get('reporte_id')
            reporte = get_object_or_404(
                Sugerencia, id=reporte_id, usuario=usuario)
            if not reporte.respuesta:
                reporte.delete()
                messages.success(request, 'Reporte eliminado con éxito.')
            return redirect('perfil')

        # --- CASO 2: EDITAR REPORTE ---
        if tipo_post == 'editar_reporte':
            reporte_id = request.POST.get('reporte_id')
            nuevo_comentario = request.POST.get('comentario')
            reporte = get_object_or_404(
                Sugerencia, id=reporte_id, usuario=usuario)
            if not reporte.respuesta:
                reporte.comentario = nuevo_comentario
                reporte.save()
                messages.success(request, 'Reporte actualizado con éxito.')
            return redirect('perfil')

        # --- CASO 3: RESPONDER REPORTE (ADMIN) ---
        if tipo_post == 'responder_reporte' and usuario.is_staff:
            reporte_id = request.POST.get('reporte_id')
            respuesta_texto = request.POST.get('respuesta')
            reporte = get_object_or_404(Sugerencia, id=reporte_id)
            reporte.respuesta = respuesta_texto
            reporte.save()
            messages.success(
                request, 'Respuesta enviada al aprendiz correctamente.')
            return redirect('perfil')

        # Procesar Buzón de Sugerencias
        if 'comentario' in request.POST:
            tipo = request.POST.get('tipo', 'otro')
            comentario = request.POST.get('comentario')

            sugerencia = Sugerencia.objects.create(
                usuario=usuario,
                tipo=tipo,
                comentario=sanitize_html(sanitize_input(comentario, max_length=2000)),
                anonimo=False,
                imagen=validate_uploaded_file(request.FILES.get('imagen_error'), allowed_types='image') if request.FILES.get('imagen_error') else None
            )
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({
                    'status': 'success',
                    'reporte': {
                        'id': sugerencia.id,
                        'tipo': sugerencia.tipo,
                        'comentario': sugerencia.comentario,
                        'fecha': timezone.localtime(sugerencia.fecha).strftime("%d/%m/%Y %H:%M"),
                        'imagen_url': sugerencia.imagen.url if sugerencia.imagen else None,
                    }
                })
            messages.success(
                request, '¡Gracias! Tu reporte de error ha sido enviado exitosamente.')
            return redirect('perfil')

        email = request.POST.get('email', '').strip()
        celular = request.POST.get('celular', '').strip()
        eliminar_foto = request.POST.get('eliminar_foto') == 'true'
        foto_posicion = request.POST.get('foto_posicion')
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or 'application/json' in request.headers.get('Accept', '')

        # 1. Validación de Correo Electrónico
        if not email:
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': 'El correo electrónico es un campo obligatorio.', 'errors': {'email': 'Campo obligatorio.'}}, status=400)
            messages.error(request, 'El correo electrónico es un campo obligatorio.')
            return redirect('perfil')

        if len(email) < 6 or len(email) > 100:
            msg = 'El correo electrónico debe tener entre 6 y 100 caracteres.'
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg, 'errors': {'email': msg}}, status=400)
            messages.error(request, msg)
            return redirect('perfil')

        try:
            validate_email_strict(email)
        except ValidationError as e:
            msg = e.message if hasattr(e, 'message') else str(e)
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': f'Formato de correo inválido: {msg}', 'errors': {'email': msg}}, status=400)
            messages.error(request, f'Formato de correo inválido: {msg}')
            return redirect('perfil')

        # Verificar unicidad del correo electrónico
        if Usuario.objects.filter(email__iexact=email).exclude(pk=usuario.pk).exists():
            msg = 'El correo electrónico ingresado ya pertenece a otro usuario registrado.'
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg, 'errors': {'email': msg}}, status=400)
            messages.error(request, msg)
            return redirect('perfil')

        usuario.email = email

        # 2. Validación de celular colombiano: diez dígitos que empiezan por 3.
        if celular:
            import re
            if not re.fullmatch(r'3\d{9}', celular):
                msg = 'El teléfono debe tener 10 dígitos y comenzar por 3.'
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'celular': msg}}, status=400)
                messages.error(request, msg)
                return redirect('perfil')
            usuario.telefono = celular
        else:
            usuario.telefono = ''

        # 3. Validación y actualización de Contraseña si se solicita
        password_actual = request.POST.get('password_actual', '').strip()
        nuevo_password = request.POST.get('nuevo_password', '').strip()
        confirmar_password = request.POST.get('confirmar_password', '').strip()

        if nuevo_password or password_actual or confirmar_password:
            if not password_actual:
                messages.error(request, 'Debes ingresar tu contraseña actual para autorizar el cambio de contraseña.')
                return redirect('perfil')

            if not usuario.check_password(password_actual):
                messages.error(request, 'La contraseña actual ingresada es incorrecta.')
                return redirect('perfil')

            if not nuevo_password:
                messages.error(request, 'Debes ingresar la nueva contraseña.')
                return redirect('perfil')

            if len(nuevo_password) < 8:
                messages.error(request, 'La nueva contraseña debe tener mínimo 8 caracteres.')
                return redirect('perfil')

            if len(nuevo_password) > 128:
                messages.error(request, 'La nueva contraseña no puede superar los 128 caracteres.')
                return redirect('perfil')

            if nuevo_password != confirmar_password:
                messages.error(request, 'La confirmación de la nueva contraseña no coincide.')
                return redirect('perfil')

            # Validar requisitos de seguridad
            try:
                validate_password(nuevo_password, user=usuario)
                from core.validators import validador_password_segura
                validador_password_segura(nuevo_password)
            except ValidationError as e:
                err_msg = e.messages[0] if hasattr(e, 'messages') else str(e)
                messages.error(request, f'Requisitos de contraseña: {err_msg}')
                return redirect('perfil')

            from django.contrib.auth import update_session_auth_hash
            usuario.set_password(nuevo_password)
            update_session_auth_hash(request, usuario)
            messages.info(request, 'Tu contraseña ha sido actualizada con éxito.')

        # 4. Foto de perfil
        if eliminar_foto:
            usuario.foto_perfil = None
            usuario.foto_posicion = '50% 50%'
        elif 'imagen' in request.FILES:
            try:
                validated_img = validate_uploaded_file(request.FILES.get('imagen'), allowed_types='image')
                usuario.foto_perfil = validated_img
            except ValidationError as e:
                messages.error(request, str(e.message if hasattr(e, 'message') else e))
                return redirect('perfil')
            
        if foto_posicion:
            usuario.foto_posicion = foto_posicion

        usuario.save()
        messages.success(request, '¡Perfil actualizado exitosamente!')
        return redirect('perfil')

    # Reportes propios para cualquier usuario (Mis Reportes)
    mis_sugerencias = Sugerencia.objects.filter(
        usuario=usuario).order_by('-fecha')

    if usuario.is_staff:
        todos_usuarios = Usuario.objects.all().order_by('-fecha_registro')
        # Préstamos Admin
        todos_prestamos = Prestamo.objects.select_related('usuario').prefetch_related(
            'detalles__elemento').order_by('-fecha_prestamo')
        # Gimnasio Admin
        todas_reservas = Reserva.objects.all().order_by(
            '-fecha_entrada', '-hora_entrada')
        # Sugerencias Admin
        todas_sugerencias = Sugerencia.objects.all().order_by('-fecha')

        contexto = {
            'usuario': usuario,
            'prestamos': todos_prestamos,
            'reservas_gimnasio': todas_reservas,
            'sugerencias_usuario': mis_sugerencias,
            'reportes_todos': todas_sugerencias,
            'todos_usuarios': todos_usuarios,
            'total_usuarios': todos_usuarios.count(),
            'total_torneos_activos': TorneoInterfichas.objects.exclude(estado='cerrado').count(),
            'equipos_interfichas': EquipoInterfichas.objects.filter(usuario_registra=usuario),
        }

    else:
        # APRENDIZ: Filtrado por OBJETO de usuario (ForeignKey)
        prestamos = Prestamo.objects.filter(usuario=usuario).prefetch_related(
            'detalles__elemento').order_by('-fecha_prestamo')

        # CORRECCIÓN CLAVE: Se filtra por el objeto 'usuario', NO por el string del nombre
        reservas_gimnasio = Reserva.objects.filter(
            usuario_solicitante=usuario).order_by('-fecha_entrada', '-hora_entrada')

        contexto = {
            'usuario': usuario,
            'prestamos': prestamos,
            'reservas_gimnasio': reservas_gimnasio,
            'sugerencias_usuario': mis_sugerencias,
            'equipos_interfichas': EquipoInterfichas.objects.filter(usuario_registra=usuario),
        }

    return render(request, 'usuarios/perfil.html', contexto)

# --- Las demás funciones (toggle, cambiar_rol, editar) se mantienen igual ---


@login_required(login_url='home')
@require_POST
def toggle_usuario_estado(request, user_id):
    if not request.user.is_staff:
        return redirect('perfil')
    u = get_object_or_404(Usuario, pk=user_id)
    # Seguridad: prohibir bloquear cuentas de administrador
    if u.rol == 'admin' or u.is_superuser or u.is_staff:
        messages.error(
            request, "Acceso denegado: Las cuentas con rol de administrador no pueden ser bloqueadas.")
        return redirect('gestionar_usuarios')

    u.is_active = not u.is_active
    u.estado = 'activo' if u.is_active else 'inactivo'
    u.save()
    return redirect('gestionar_usuarios')


@login_required(login_url='home')
@require_POST
def cambiar_rol_usuario(request, user_id):
    if not request.user.is_staff:
        return redirect('perfil')
    u = get_object_or_404(Usuario, pk=user_id)
    nuevo_rol = request.POST.get('rol')

    # ── Protección contra escalación a superuser ──
    if nuevo_rol == 'admin' and not request.user.is_superuser:
        log_suspicious_request(request, 'Intento de escalación de rol a admin sin ser superuser')
        messages.error(request, 'Solo un superusuario puede asignar el rol de administrador.')
        return redirect('gestionar_usuarios')

    if nuevo_rol not in ['aprendiz', 'instructor', 'profesional', 'admin']:
        messages.error(request, 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.')
        return redirect('gestionar_usuarios')

    u.rol = nuevo_rol
    u.is_staff = (nuevo_rol == 'admin')
    u.save()
    log_admin_action(request, 'CAMBIAR_ROL', 'Usuario', str(user_id),
                     f'Nuevo rol: {nuevo_rol}')
    messages.success(request, f'Rol actualizado exitosamente a {nuevo_rol}.')
    return redirect('gestionar_usuarios')


@login_required(login_url='home')
@require_POST
@allowed_fields('first_name', 'last_name', 'email')
def admin_editar_usuario(request, user_id):
    if not request.user.is_staff:
        return redirect('perfil')
    u = get_object_or_404(Usuario, pk=user_id)
    try:
        first_name = validar_letras(normalizar_espacios(
            request.POST.get('first_name', u.first_name)))
        last_name = validar_letras(normalizar_espacios(
            request.POST.get('last_name', u.last_name)))
        if len(first_name) > 150 or len(last_name) > 150:
            raise ValidationError('Los nombres y apellidos no pueden superar 150 caracteres.')
        u.first_name = first_name.title()
        u.last_name = last_name.title()
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('gestionar_usuarios')
    new_email = request.POST.get('email', u.email).strip().lower()
    try:
        validate_email_strict(new_email)
        if Usuario.objects.filter(email__iexact=new_email).exclude(pk=u.pk).exists():
            raise ValidationError('Este correo electrónico ya está registrado.')
        u.email = new_email
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('gestionar_usuarios')
    u.save()
    log_admin_action(request, 'EDITAR_USUARIO', 'Usuario', str(user_id),
                     f'Campos: first_name, last_name, email')
    messages.success(request, f'Datos de {u.get_full_name()} actualizados correctamente.')
    return redirect('gestionar_usuarios')


@login_required(login_url='home')
def gestionar_usuarios_view(request):
    """
    Vista para la gestión y reporte de usuarios (exclusiva para admins):
    - Filtros de visualización: recientes (últimos 7 días), 30d (últimos 30 días), todos, o rango de fechas de inscripción.
    - Filtros estrictos: número de ficha (SENA), rol (aprendiz, instructor, admin) y estado (activo/inactivo).
    - Exportación a Excel (CSV UTF-8 con BOM) e impresión PDF.
    """
    if not request.user.is_staff:
        messages.error(
            request, 'No tienes permisos para acceder a esta página.')
        return redirect('perfil')

    import csv
    from datetime import timedelta
    from django.db.models import Q
    from django.http import HttpResponse

    hoy = timezone.localdate()
    qs = Usuario.objects.all().order_by('-fecha_registro')

    # 1. Filtro de Periodo / Rango de Fechas de Inscripción
    periodo = request.GET.get('periodo', 'todos').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '').strip()
    fecha_fin = request.GET.get('fecha_fin', '').strip()

    if periodo in ('recientes', '7d'):
        qs = qs.filter(fecha_registro__date__gte=hoy - timedelta(days=7))
    elif periodo == '30d':
        qs = qs.filter(fecha_registro__date__gte=hoy - timedelta(days=30))
    elif periodo == 'rango':
        if fecha_inicio:
            qs = qs.filter(fecha_registro__date__gte=fecha_inicio)
        if fecha_fin:
            qs = qs.filter(fecha_registro__date__lte=fecha_fin)

    # 2. Filtros estrictos (Ficha SENA, Rol, Estado, Búsqueda)
    ficha = request.GET.get('ficha', '').strip()
    rol = request.GET.get('rol', '').strip().lower()
    estado = request.GET.get('estado', '').strip().lower()
    q = request.GET.get('q', '').strip()

    if ficha:
        qs = qs.filter(ficha__icontains=ficha)

    if rol == 'aprendiz':
        qs = qs.filter(rol='aprendiz')
    elif rol == 'instructor':
        qs = qs.filter(rol='instructor')
    elif rol == 'admin':
        qs = qs.filter(Q(rol='admin') | Q(is_staff=True) | Q(is_superuser=True))

    if estado == 'activo':
        qs = qs.filter(is_active=True)
    elif estado in ('inactivo', 'bloqueado'):
        qs = qs.filter(is_active=False)

    if q:
        qs = qs.filter(
            Q(first_name__icontains=q) |
            Q(last_name__icontains=q) |
            Q(numero_documento__icontains=q) |
            Q(email__icontains=q) |
            Q(username__icontains=q)
        )

    # 3. Exportación a Excel (CSV UTF-8 con BOM)
    if request.GET.get('export') == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="reporte_usuarios_sportmax_{hoy.strftime("%Y%m%d")}.csv"'
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([
            'Nombre Completo', 'Tipo Doc.', 'Número Documento', 'Correo Electrónico',
            'Ficha SENA', 'Programa de Formación', 'Rol', 'Estado', 'Fecha de Registro'
        ])
        for u in qs:
            writer.writerow([
                u.get_full_name() or u.username,
                u.tipo_documento,
                u.numero_documento,
                u.email,
                u.ficha or 'N/A',
                u.get_programa_formacion_display() if hasattr(u, 'get_programa_formacion_display') else u.programa_formacion,
                u.rol.capitalize(),
                'Activo' if u.is_active else 'Inactivo / Bloqueado',
                timezone.localtime(u.fecha_registro).strftime('%d/%m/%Y %H:%M') if u.fecha_registro else '',
            ])
        return response

    total_usuarios = qs.count()
    total_activos = qs.filter(is_active=True).count()
    total_bloqueados = qs.filter(is_active=False).count()

    paginador = Paginator(qs, 10)
    pagina_usuarios = paginador.get_page(request.GET.get('page'))
    parametros_paginacion = request.GET.copy()
    parametros_paginacion.pop('page', None)
    parametros_paginacion.pop('export', None)

    contexto = {
        'usuario': request.user,
        'todos_usuarios': pagina_usuarios.object_list,
        'pagina_usuarios': pagina_usuarios,
        'parametros_paginacion': parametros_paginacion.urlencode(),
        'total_usuarios': total_usuarios,
        'total_activos': total_activos,
        'total_bloqueados': total_bloqueados,
        'filtros': {
            'periodo': periodo,
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'ficha': ficha,
            'rol': rol,
            'estado': estado,
            'q': q,
        }
    }
    return render(request, 'usuarios/gestionar_usuarios.html', contexto)


@login_required(login_url='home')
def gestionar_backups_view(request):
    """Módulo independiente para gestión y restauración de copias de seguridad (solo administradores)."""
    if not request.user.is_staff and not request.user.is_superuser:
        messages.error(request, 'No tienes permisos para acceder al módulo de copias de seguridad.')
        return redirect('perfil')

    from usuarios.models import HistorialAccion
    respaldos_qs = (
        HistorialAccion.objects
        .filter(accion__in=['EXPORT_DB_BACKUP', 'RESTORE_DB_BACKUP'])
        .select_related('usuario')
        .order_by('-fecha')
    )
    total_exportaciones = respaldos_qs.filter(accion='EXPORT_DB_BACKUP').count()
    total_restauraciones = respaldos_qs.filter(accion='RESTORE_DB_BACKUP').count()

    contexto = {
        'usuario': request.user,
        'historial_respaldos': respaldos_qs[:500],
        'total_exportaciones': total_exportaciones,
        'total_restauraciones': total_restauraciones,
        'backup_encryption_configured': backup_encryption_is_configured(),
    }
    return render(request, 'usuarios/gestionar_backups.html', contexto)


@login_required(login_url='home')
def gestionar_programas_formacion_view(request):
    if not request.user.is_staff and not request.user.is_superuser:
        messages.error(request, 'Solo el personal administrador puede gestionar los programas.')
        return redirect('perfil')

    if request.method == 'POST':
        action = request.POST.get('action', 'create')
        program_id = request.POST.get('programa_id')
        programa = get_object_or_404(ProgramaFormacion, pk=program_id) if program_id else None

        if action == 'toggle' and programa:
            programa.activo = not programa.activo
            programa.save(update_fields=['activo'])
            estado = 'activado' if programa.activo else 'inactivado'
            messages.success(request, f'Programa «{programa.nombre}» {estado}.')
        elif action == 'delete' and programa:
            if Usuario.objects.filter(programa_formacion=programa.codigo).exists():
                messages.error(request, 'No se puede eliminar: hay aprendices asignados. Inactiva el programa para ocultarlo de nuevos registros.')
            else:
                nombre = programa.nombre
                programa.delete()
                messages.success(request, f'Programa «{nombre}» eliminado.')
        elif action in ('create', 'update'):
            nombre = normalizar_espacios(request.POST.get('nombre', ''))
            if not nombre or len(nombre) > 180:
                messages.error(request, 'Escribe un nombre de programa de hasta 180 caracteres.')
            elif existe_nombre_duplicado(
                ProgramaFormacion.objects.all(), 'nombre', nombre,
                excluir_pk=programa.pk if programa else None,
            ):
                messages.error(request, 'Ese programa ya está registrado.')
            elif action == 'update' and not programa:
                messages.error(request, 'No se encontró el programa que intentas editar.')
            elif action == 'update':
                programa.nombre = nombre
                programa.save(update_fields=['nombre'])
                messages.success(request, f'Programa actualizado: «{nombre}».')
            else:
                base_codigo = slugify(nombre)[:25].strip('-') or 'programa'
                codigo = base_codigo
                consecutivo = 2
                while ProgramaFormacion.objects.filter(codigo=codigo).exists():
                    sufijo = f'-{consecutivo}'
                    codigo = f'{base_codigo[:25 - len(sufijo)]}{sufijo}'
                    consecutivo += 1
                ProgramaFormacion.objects.create(codigo=codigo, nombre=nombre)
                messages.success(request, f'Programa «{nombre}» guardado. Ya aparece en el registro de aprendices.')
        else:
            messages.error(request, 'La acción solicitada no es válida.')
        return redirect('gestionar_programas_formacion')

    filtro_estado = request.GET.get('estado', 'todos')
    programas = ProgramaFormacion.objects.all()
    if filtro_estado == 'activos':
        programas = programas.filter(activo=True)
    elif filtro_estado == 'inactivos':
        programas = programas.filter(activo=False)

    return render(request, 'usuarios/gestionar_programas_formacion.html', {
        'programas': programas,
        'total_programas': ProgramaFormacion.objects.count(),
        'filtro_estado': filtro_estado,
    })


@login_required
def export_database_backup(request):
    """Genera y descarga un respaldo completo de la base de datos bajo un esquema estricto con metadatos y claves naturales."""
    if not request.user.is_staff:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Acceso denegado: Se requieren privilegios de administrador.")

    import io
    import json
    from django.core import management
    from django.http import HttpResponse

    output = io.StringIO()
    try:
        # Exportamos con claves naturales para asegurar portabilidad e integridad relacional completa
        management.call_command(
            'dumpdata',
            stdout=output,
            indent=2,
            natural_foreign=True,
            natural_primary=True,
            exclude=['contenttypes', 'auth.Permission', 'sessions']
        )
        raw_json = output.getvalue()
        raw_data = json.loads(raw_json) if raw_json.strip() else []

        # Estructura estricta con metadatos explícitos
        backup_dict = {
            "version": "1.0",
            "timestamp": timezone.now().isoformat(),
            "entity": "SportMax_Backup_Total",
            "system": "SportMax - Sistema de Gestión Deportiva SENA",
            "exported_by": request.user.username,
            "total_records": len(raw_data),
            "data": raw_data
        }
        formatted_json = json.dumps(backup_dict, indent=2, ensure_ascii=False)
        encrypted_json = encrypt_backup_json(formatted_json)
        log_admin_action(request, 'EXPORT_DB_BACKUP', 'Database', '', f'Respaldo estructurado generado ({len(raw_data)} registros)')

        timestamp_str = timezone.localtime().strftime("%Y%m%d_%H%M%S")
        response = HttpResponse(encrypted_json, content_type='application/json; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="respaldo_sportmax_{timestamp_str}.json"'
        return response
    except BackupEncryptionError as e:
        messages.error(request, str(e))
        return redirect('gestionar_backups')
    except Exception as e:
        messages.error(request, f'Error al generar el respaldo de la base de datos: {e}')
        return redirect('gestionar_backups')


@login_required
def restore_database_backup(request):
    """Restaura la base de datos a partir de un archivo JSON subido bajo el esquema estructurado o fixture Django."""
    if not request.user.is_staff:
        from django.http import HttpResponseForbidden
        return HttpResponseForbidden("Acceso denegado: Se requieren privilegios de administrador.")

    if request.method == 'POST' and request.FILES.get('backup_file'):
        backup_file = request.FILES['backup_file']
        if not backup_file.name.endswith('.json'):
            messages.error(request, "Formato de archivo inválido. Debe ser un archivo .json")
            return redirect('gestionar_backups')

        import io
        import tempfile
        import os
        import json
        from django.core import management
        from django.db import connection

        temp_path = None
        try:
            content_bytes = backup_file.read()
            # Soportar UTF-8 estándar y UTF-8 con BOM (guardados en Windows)
            content_str = content_bytes.decode('utf-8-sig')
            parsed = json.loads(content_str)
            parsed = decrypt_backup_if_needed(parsed)

            # Verificar si viene bajo el esquema estructurado con metadatos o formato lista directa
            if isinstance(parsed, dict):
                if 'data' in parsed and isinstance(parsed['data'], list):
                    records = parsed['data']
                elif 'objects' in parsed and isinstance(parsed['objects'], list):
                    records = parsed['objects']
                elif 'records' in parsed and isinstance(parsed['records'], list):
                    records = parsed['records']
                else:
                    messages.error(request, "El archivo JSON no tiene un formato compatible. Debe contener una lista de registros en 'data' o ser un fixture estándar de Django.")
                    return redirect('gestionar_backups')
            elif isinstance(parsed, list):
                records = parsed
            else:
                messages.error(request, "El archivo JSON no tiene una estructura de respaldo compatible (debe ser un objeto con lista de datos o un array de registros).")
                return redirect('gestionar_backups')

            if not records:
                messages.warning(request, "El archivo de respaldo está vacío (0 registros a restaurar).")
                return redirect('gestionar_backups')

            with tempfile.NamedTemporaryFile(mode='w', delete=False, suffix='.json', encoding='utf-8') as temp_file:
                json.dump(records, temp_file, indent=2, ensure_ascii=False)
                temp_path = temp_file.name

            # Desactivar temporalmente restricciones de claves foráneas para permitir
            # restauración en cualquier orden sin violar dependencias entre modelos
            try:
                with connection.cursor() as cursor:
                    if connection.vendor == 'mysql':
                        cursor.execute('SET FOREIGN_KEY_CHECKS = 0;')
                    elif connection.vendor == 'sqlite':
                        cursor.execute('PRAGMA foreign_keys = OFF;')
            except Exception:
                pass  # Si el usuario de la BD no tiene permisos globales de FK, continuar con loaddata normal

            load_output = io.StringIO()
            try:
                with suspend_audit():
                    management.call_command('loaddata', temp_path, stdout=load_output)
            finally:
                # Siempre reactivar restricciones de integridad referencial
                try:
                    with connection.cursor() as cursor:
                        if connection.vendor == 'mysql':
                            cursor.execute('SET FOREIGN_KEY_CHECKS = 1;')
                        elif connection.vendor == 'sqlite':
                            cursor.execute('PRAGMA foreign_keys = ON;')
                except Exception:
                    pass

            resumen_carga = load_output.getvalue().strip() or f'{len(records)} registros procesados'
            log_admin_action(request, 'RESTORE_DB_BACKUP', 'Database', '', f'Respaldo restaurado ({len(records)} registros)')
            messages.success(request, f'¡Base de datos restaurada exitosamente! ({resumen_carga}).')
        except BackupEncryptionError as e:
            messages.error(request, str(e))
        except Exception as e:
            messages.error(request, f'Error al restaurar la base de datos: {e}')
        finally:
            if temp_path and os.path.exists(temp_path):
                try:
                    os.unlink(temp_path)
                except OSError:
                    pass
    else:
        messages.error(request, "No se ha proporcionado ningún archivo para restaurar.")

    return redirect('gestionar_backups')

@login_required(login_url='home')
def manual_usuario_view(request):
    """Vista para mostrar el manual de usuario en HTML."""
    return render(request, 'usuarios/manual.html', {'usuario': request.user})


def _clasificar_accion_auditoria(accion, modulo=''):
    """Clasifica una acción de HistorialAccion en categoría visual, etiqueta, icono y color."""
    act = (accion or '').upper()
    mod = (modulo or '').strip()

    if act == 'CREAR' or act.startswith('CREAR_') or 'CREATE' in act:
        return {
            'categoria': 'creacion',
            'etiqueta': 'Creación',
            'badge_class': 'bg-success',
            'icono': 'fa-plus-circle',
        }
    if act == 'ELIMINAR' or act.startswith('ELIMINAR_') or 'DELETE' in act or 'BORRAR' in act:
        return {
            'categoria': 'eliminacion',
            'etiqueta': 'Eliminación',
            'badge_class': 'bg-danger',
            'icono': 'fa-trash-alt',
        }
    if act in ('EXPORT_DB_BACKUP', 'RESTORE_DB_BACKUP') or mod == 'Database':
        etiqueta = 'Copia de seguridad' if act == 'EXPORT_DB_BACKUP' else (
            'Restauración BD' if act == 'RESTORE_DB_BACKUP' else accion
        )
        return {
            'categoria': 'respaldos',
            'etiqueta': etiqueta,
            'badge_class': 'bg-warning text-dark',
            'icono': 'fa-database',
        }
    if act == 'INICIO_SESION':
        return {
            'categoria': 'seguridad',
            'etiqueta': 'Inicio de sesión',
            'badge_class': 'bg-info text-dark',
            'icono': 'fa-sign-in-alt',
        }
    if act == 'CIERRE_SESION':
        return {
            'categoria': 'seguridad',
            'etiqueta': 'Cierre de sesión',
            'badge_class': 'bg-secondary',
            'icono': 'fa-sign-out-alt',
        }
    if act == 'LOGIN_FALLIDO':
        return {
            'categoria': 'seguridad',
            'etiqueta': 'Login fallido',
            'badge_class': 'bg-danger',
            'icono': 'fa-shield-exclamation',
        }
    if act == 'ACTUALIZAR' or act.startswith('ACTUALIZAR_') or act.startswith('EDITAR') or act.startswith('CAMBIAR'):
        etiqueta = 'Actualización' if act == 'ACTUALIZAR' else accion.replace('_', ' ').title()
        return {
            'categoria': 'actualizacion',
            'etiqueta': etiqueta,
            'badge_class': 'bg-primary',
            'icono': 'fa-pen-to-square',
        }
    return {
        'categoria': 'otros',
        'etiqueta': (accion or 'Evento').replace('_', ' ').title(),
        'badge_class': 'bg-secondary',
        'icono': 'fa-bolt',
    }


def _icono_modulo_auditoria(modulo):
    """Retorna el icono FontAwesome y clase de color por módulo."""
    mapa = {
        'Usuarios': ('fa-users', 'text-info'),
        'Usuario': ('fa-user', 'text-info'),
        'Gimnasio': ('fa-dumbbell', 'text-success'),
        'Inventario': ('fa-boxes', 'text-warning'),
        'Inter-Fichas': ('fa-trophy', 'text-warning'),
        'Hábitos Saludables': ('fa-heartbeat', 'text-danger'),
        'Autenticación': ('fa-key', 'text-info'),
        'Database': ('fa-database', 'text-warning'),
        'Inicio': ('fa-home', 'text-primary'),
    }
    return mapa.get((modulo or '').strip(), ('fa-layer-group', 'text-secondary'))


def _parsear_registro_auditoria(registro):
    """Convierte un objeto HistorialAccion en estructura lista para la tabla y modal de detalle."""
    import re
    raw_desc = (registro.descripcion or '').strip()
    lines = [ln.strip() for ln in raw_desc.splitlines() if ln.strip()]
    header_line = lines[0] if lines else 'Sin detalle registrado'
    ruta = ''
    resumen = header_line
    if ' | Ruta: ' in header_line:
        resumen, ruta = header_line.split(' | Ruta: ', 1)
        resumen = resumen.strip()
        ruta = ruta.strip()

    cambios_diff = []
    campos_detalle = []
    for ln in lines[1:]:
        if ln.startswith('- '):
            body = ln[2:]
            m_diff = re.match(r'^([^:]+):\s*"(.*)"\s*→\s*"(.*)"$', body)
            if m_diff:
                cambios_diff.append({
                    'campo': m_diff.group(1).strip(),
                    'antes': m_diff.group(2),
                    'despues': m_diff.group(3),
                })
                continue
            m_val = re.match(r'^([^:]+):\s*"(.*)"$', body)
            if m_val:
                campos_detalle.append({
                    'campo': m_val.group(1).strip(),
                    'valor': m_val.group(2),
                })
                continue
        campos_detalle.append({'campo': 'Detalle', 'valor': ln})

    meta = _clasificar_accion_auditoria(registro.accion, registro.modulo)
    mod_icon, mod_color = _icono_modulo_auditoria(registro.modulo)
    u = registro.usuario
    if u:
        rol_label = (
            'Superadmin' if u.is_superuser else
            'Administrador' if (u.is_staff or u.rol == 'admin') else
            (u.rol or 'aprendiz').capitalize()
        )
        autor = {
            'existe': True,
            'nombre': u.get_full_name().strip() or u.username,
            'username': u.username,
            'documento': u.numero_documento or '—',
            'email': u.email or '—',
            'ficha': u.ficha or '—',
            'rol': rol_label,
            'es_admin': bool(u.is_staff or u.is_superuser or u.rol == 'admin'),
            'iniciales': u.iniciales,
            'foto_url': u.foto_perfil.url if u.foto_perfil else '',
            'foto_posicion': u.foto_posicion or '50% 50%',
        }
    else:
        autor = {
            'existe': False,
            'nombre': 'Sistema / Anónimo',
            'username': 'sistema',
            'documento': '—',
            'email': '—',
            'ficha': '—',
            'rol': 'Sistema',
            'es_admin': False,
            'iniciales': 'SY',
            'foto_url': '',
            'foto_posicion': '50% 50%',
        }

    fecha_local = timezone.localtime(registro.fecha)
    return {
        'id': registro.id,
        'public_id': str(registro.public_id),
        'fecha_str': fecha_local.strftime('%d/%m/%Y %H:%M:%S'),
        'fecha_corta': fecha_local.strftime('%d/%m/%Y'),
        'hora_corta': fecha_local.strftime('%H:%M:%S'),
        'modulo': registro.modulo or 'General',
        'modulo_icono': mod_icon,
        'modulo_color': mod_color,
        'accion': registro.accion,
        'categoria': meta['categoria'],
        'etiqueta': meta['etiqueta'],
        'badge_class': meta['badge_class'],
        'icono': meta['icono'],
        'resumen': resumen,
        'ruta': ruta,
        'ip': registro.ip_origen or '—',
        'autor': autor,
        'cambios_diff': cambios_diff,
        'campos_detalle': campos_detalle,
        'total_campos': len(cambios_diff) or len(campos_detalle),
        'descripcion_completa': raw_desc,
    }


@login_required(login_url='home')
def auditoria_sistema_view(request):
    """
    Panel de Auditoría del Sistema (solo administradores):
    Muestra cada cambio registrado en todos los módulos (creaciones, modificaciones
    campo por campo, eliminaciones, inicios/cierres de sesión y respaldos), con
    información de perfil del usuario responsable, filtros avanzados y exportación CSV.
    """
    if not request.user.is_staff and not request.user.is_superuser:
        messages.error(request, 'No tienes permisos para acceder al módulo de auditoría del sistema.')
        return redirect('perfil')

    import csv
    from datetime import timedelta
    from django.db.models import Q
    from django.http import HttpResponse
    from .models import HistorialAccion

    hoy = timezone.localdate()
    qs = HistorialAccion.objects.select_related('usuario').order_by('-fecha', '-id')

    # 1. Filtros de fecha / periodo
    periodo = request.GET.get('periodo', 'todos').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '').strip()
    fecha_fin = request.GET.get('fecha_fin', '').strip()

    if periodo == 'hoy':
        qs = qs.filter(fecha__date=hoy)
    elif periodo in ('recientes', '7d'):
        qs = qs.filter(fecha__date__gte=hoy - timedelta(days=7))
    elif periodo == '30d':
        qs = qs.filter(fecha__date__gte=hoy - timedelta(days=30))
    elif periodo == 'rango':
        if fecha_inicio:
            qs = qs.filter(fecha__date__gte=fecha_inicio)
        if fecha_fin:
            qs = qs.filter(fecha__date__lte=fecha_fin)

    # 2. Filtros por módulo, tipo de cambio, usuario y búsqueda libre
    modulo = request.GET.get('modulo', '').strip()
    tipo = request.GET.get('tipo', '').strip().lower()
    usuario_filtro = request.GET.get('usuario', '').strip()
    q = request.GET.get('q', '').strip()

    if modulo:
        qs = qs.filter(modulo__iexact=modulo)

    if tipo == 'creacion':
        qs = qs.filter(Q(accion__iexact='CREAR') | Q(accion__istartswith='CREAR_'))
    elif tipo == 'actualizacion':
        qs = qs.filter(
            Q(accion__iexact='ACTUALIZAR') |
            Q(accion__istartswith='ACTUALIZAR_') |
            Q(accion__istartswith='EDITAR') |
            Q(accion__istartswith='CAMBIAR')
        )
    elif tipo == 'eliminacion':
        qs = qs.filter(
            Q(accion__iexact='ELIMINAR') |
            Q(accion__istartswith='ELIMINAR_') |
            Q(accion__icontains='BORRAR') |
            Q(accion__icontains='DELETE')
        )
    elif tipo == 'seguridad':
        qs = qs.filter(
            Q(accion__in=['INICIO_SESION', 'LOGIN_FALLIDO', 'CIERRE_SESION']) |
            Q(modulo__iexact='Autenticación')
        )
    elif tipo == 'respaldos':
        qs = qs.filter(
            Q(accion__in=['EXPORT_DB_BACKUP', 'RESTORE_DB_BACKUP']) |
            Q(modulo__iexact='Database')
        )

    if usuario_filtro:
        if usuario_filtro == '__sistema__':
            qs = qs.filter(usuario__isnull=True)
        elif usuario_filtro.isdigit():
            qs = qs.filter(usuario_id=int(usuario_filtro))

    if q:
        qs = qs.filter(
            Q(descripcion__icontains=q) |
            Q(accion__icontains=q) |
            Q(modulo__icontains=q) |
            Q(ip_origen__icontains=q) |
            Q(usuario__first_name__icontains=q) |
            Q(usuario__last_name__icontains=q) |
            Q(usuario__username__icontains=q) |
            Q(usuario__numero_documento__icontains=q)
        )

    # 3. Exportación CSV (Excel UTF-8 con BOM)
    if request.GET.get('export') == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="auditoria_sistema_sportmax_{hoy.strftime("%Y%m%d")}.csv"'
        )
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([
            'ID', 'Fecha y Hora', 'Usuario', 'Documento', 'Rol',
            'Módulo', 'Acción', 'Detalle del Cambio', 'IP de Origen'
        ])
        for reg in qs[:5000]:
            u = reg.usuario
            nombre_u = (u.get_full_name().strip() or u.username) if u else 'Sistema / Anónimo'
            doc_u = u.numero_documento if u else '—'
            rol_u = (
                'Superadmin' if (u and u.is_superuser) else
                'Administrador' if (u and (u.is_staff or u.rol == 'admin')) else
                (u.rol.capitalize() if u and u.rol else 'Sistema')
            )
            writer.writerow([
                reg.id,
                timezone.localtime(reg.fecha).strftime('%d/%m/%Y %H:%M:%S'),
                nombre_u,
                doc_u,
                rol_u,
                reg.modulo,
                reg.accion,
                (reg.descripcion or '').replace('\n', ' | '),
                reg.ip_origen or '—',
            ])
        return response

    # 4. KPIs sobre el conjunto filtrado
    total_eventos = qs.count()
    total_creaciones = qs.filter(Q(accion__iexact='CREAR') | Q(accion__istartswith='CREAR_')).count()
    total_actualizaciones = qs.filter(
        Q(accion__iexact='ACTUALIZAR') |
        Q(accion__istartswith='ACTUALIZAR_') |
        Q(accion__istartswith='EDITAR') |
        Q(accion__istartswith='CAMBIAR')
    ).count()
    total_eliminaciones = qs.filter(
        Q(accion__iexact='ELIMINAR') |
        Q(accion__istartswith='ELIMINAR_') |
        Q(accion__icontains='BORRAR') |
        Q(accion__icontains='DELETE')
    ).count()
    total_seguridad = qs.filter(
        Q(accion__in=['INICIO_SESION', 'LOGIN_FALLIDO', 'CIERRE_SESION']) |
        Q(modulo__iexact='Autenticación')
    ).count()

    # 5. Paginación
    paginador = Paginator(qs, 20)
    pagina_auditoria = paginador.get_page(request.GET.get('page'))
    registros_parseados = [_parsear_registro_auditoria(r) for r in pagina_auditoria.object_list]
    registros_mapa = {str(item['id']): item for item in registros_parseados}

    parametros_paginacion = request.GET.copy()
    parametros_paginacion.pop('page', None)
    parametros_paginacion.pop('export', None)

    # Listas dinámicas para los selectores de filtro
    modulos_base = [
        'Usuarios', 'Gimnasio', 'Inventario', 'Inter-Fichas',
        'Hábitos Saludables', 'Autenticación', 'Database',
    ]
    modulos_bd = list(
        HistorialAccion.objects.exclude(modulo='')
        .values_list('modulo', flat=True)
        .distinct()
        .order_by('modulo')
    )
    modulos_disponibles = sorted(set(modulos_base + modulos_bd))

    usuarios_con_actividad = (
        Usuario.objects.filter(historial_acciones__isnull=False)
        .distinct()
        .order_by('first_name', 'last_name', 'username')
    )

    contexto = {
        'usuario': request.user,
        'registros_auditoria': registros_parseados,
        'registros_mapa': registros_mapa,
        'pagina_auditoria': pagina_auditoria,
        'parametros_paginacion': parametros_paginacion.urlencode(),
        'total_eventos': total_eventos,
        'total_creaciones': total_creaciones,
        'total_actualizaciones': total_actualizaciones,
        'total_eliminaciones': total_eliminaciones,
        'total_seguridad': total_seguridad,
        'modulos_disponibles': modulos_disponibles,
        'usuarios_con_actividad': usuarios_con_actividad,
        'filtros': {
            'periodo': periodo,
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'modulo': modulo,
            'tipo': tipo,
            'usuario': usuario_filtro,
            'q': q,
        },
    }
    return render(request, 'usuarios/auditoria_sistema.html', contexto)


