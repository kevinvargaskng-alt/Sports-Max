from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils import timezone
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from core.security.file_upload import validate_uploaded_file
from core.validators import (
    existe_nombre_duplicado, limpiar_texto_largo,
    normalizar_espacios, validador_nombre_con_numeros,
)
from .models import Reserva, GimnasioConfig, FechaIngreso, Maquina, FranjaHoraria, Machine
import json


def es_admin(user):
    return user.is_staff or user.is_superuser


def puede_controlar_sala(user):
    return es_admin(user) or getattr(user, 'rol', '') == 'instructor'


def _nombre_maquina_duplicado(nombre, machine=None, maquina=None):
    return (
        existe_nombre_duplicado(
            Machine.objects.all(), 'nombre', nombre,
            excluir_pk=machine.pk if machine else None,
        )
        or existe_nombre_duplicado(
            Maquina.objects.all(), 'nombre', nombre,
            excluir_pk=maquina.pk if maquina else None,
        )
    )


@login_required
def gimnasio_list(request):
    mis_reservas = Reserva.objects.filter(
        usuario_solicitante=request.user
    ).order_by('-fecha_entrada', '-hora_entrada')

    ahora = timezone.localtime(timezone.now())
    dia_semana = ahora.weekday()

    festivos_2026 = [
        "01-01", "01-06", "03-23", "04-02", "04-03", "05-01",
        "05-18", "06-08", "06-15", "06-29", "07-20", "08-07",
        "08-17", "10-12", "11-02", "11-16", "12-08", "12-25"
    ]
    es_festivo = ahora.strftime("%m-%d") in festivos_2026

    config = GimnasioConfig.get_config()
    estado_manual = config.estado == 'abierta'

    # Usar horario configurado en GimnasioConfig en lugar de hardcodeado
    apertura = config.horario_apertura
    cierre = config.horario_cierre
    ahora_min = ahora.hour * 60 + ahora.minute
    apertura_min = apertura.hour * 60 + apertura.minute
    cierre_min = cierre.hour * 60 + cierre.minute
    horario_ok = apertura_min <= ahora_min < cierre_min

    # Verificar día de la semana contra dias_habilitados
    dia_map = ['lun', 'mar', 'mie', 'jue', 'vie', 'sab', 'dom']
    dia_codigo = dia_map[dia_semana] if dia_semana < len(dia_map) else ''
    dias_hab = config.dias_habilitados or []
    if dias_hab:
        es_fin_de_semana = dia_codigo not in dias_hab
    else:
        es_fin_de_semana = dia_semana in [5, 6]

    esta_abierto = estado_manual and (
        config.apertura_manual
        or (horario_ok and not es_fin_de_semana and not es_festivo)
    )

    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion == 'crear_reserva':
            if not esta_abierto:
                messages.error(
                    request, "Acceso denegado: El sistema está bloqueado.")
                return redirect('gimnasio')

            try:
                from django.db import transaction
                from datetime import timedelta as _td

                with transaction.atomic():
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
                messages.success(request, f"¡Entrada registrada! Bienvenido(a), {request.user.first_name}.")
            except Exception as e:
                messages.error(request, f"Error técnico al registrar asistencia: {e}")

            return redirect('gimnasio')

    # Pre-poblar máquinas por defecto si no existen
    # Pre-poblar máquinas por defecto si no existen
    if Maquina.objects.count() == 0:
        Maquina.objects.bulk_create([
            Maquina(nombre='Caminadora Pro X', categoria='cardio', descripcion='Ideal para calentar, caminar o correr controlando velocidad e inclinación.', musculos=['Piernas', 'Cardiovascular']),
            Maquina(nombre='Bicicleta Estática', categoria='cardio', descripcion='Bajo impacto para las articulaciones, mejora resistencia y capacidad aeróbica.', musculos=['Cuádriceps', 'Pantorrillas']),
            Maquina(nombre='Elíptica Cross Trainer', categoria='cardio', descripcion='Combina tren superior e inferior en un movimiento fluido y de bajo impacto.', musculos=['Piernas', 'Brazos']),
            Maquina(nombre='Press de Banca Olímpico', categoria='fuerza', descripcion='Ejercicio base para desarrollar fuerza y volumen en el pecho y tríceps.', musculos=['Pecho', 'Tríceps']),
            Maquina(nombre='Multiestación Multifuerza', categoria='fuerza', descripcion='Varios ejercicios guiados en un solo equipo: jalones, extensiones y poleas.', musculos=['Espalda', 'Brazos']),
            Maquina(nombre='Rack de Sentadillas', categoria='fuerza', descripcion='Estructura fija para realizar sentadillas y press militar con seguridad.', musculos=['Piernas', 'Glúteos']),
            Maquina(nombre='Remo de Resistencia', categoria='funcional', descripcion='Trabajo completo de tren superior e inferior con enfoque cardiovascular.', musculos=['Espalda', 'Piernas']),
            Maquina(nombre='Zona TRX / Colchonetas', categoria='funcional', descripcion='Espacio libre para entrenamiento en suspensión, core y estiramientos.', musculos=['Core', 'Cuerpo completo']),
        ])

    from .models import Machine
    if Machine.objects.count() == 0:
        Machine.objects.bulk_create([
            Machine(nombre='Caminadora Pro X', tipo='Cardio', estado='Disponible', descripcion='Ideal para calentar, caminar o correr controlando velocidad e inclinación.'),
            Machine(nombre='Bicicleta Ergométrica', tipo='Cardio', estado='Disponible', descripcion='Bajo impacto para las articulaciones, mejora resistencia y capacidad aeróbica.'),
            Machine(nombre='Elíptica Cross Trainer', tipo='Cardio', estado='En Mantenimiento', descripcion='Combina tren superior e inferior en un movimiento fluido y de bajo impacto.'),
            Machine(nombre='Press de Banca Olímpico', tipo='Fuerza', estado='Disponible', descripcion='Ejercicio base para desarrollar fuerza y volumen en el pecho y tríceps.'),
            Machine(nombre='Multiestación Multifuerza', tipo='Fuerza', estado='Disponible', descripcion='Varios ejercicios guiados en un solo equipo: jalones, extensiones y poleas.'),
            Machine(nombre='Rack de Sentadillas', tipo='Fuerza', estado='Disponible', descripcion='Estructura fija para realizar sentadillas y press militar con seguridad.'),
            Machine(nombre='Remo de Resistencia', tipo='Funcional', estado='Disponible', descripcion='Trabajo completo de tren superior e inferior con enfoque cardiovascular.'),
            Machine(nombre='Estación TRX / Suspension', tipo='Flexibilidad', estado='Disponible', descripcion='Espacio libre para entrenamiento en suspensión, core y estiramientos.'),
        ])

    maquinas = Maquina.objects.all().order_by('categoria', 'nombre')
    if maquinas.count() == 0:
        maquinas = Machine.objects.all().order_by('tipo', 'nombre')

    # El aprendiz solo debe ver equipos que no estén fuera de servicio
    maquinas_aprendiz = maquinas.exclude(estado='inactivo') if hasattr(maquinas, 'exclude') else maquinas

    todas_reservas_qs = Reserva.objects.select_related('usuario_solicitante').order_by('-fecha_entrada', '-hora_entrada')
    todas_reservas_10 = list(todas_reservas_qs[:10])
    mis_reservas_10 = list(mis_reservas[:10])

    fechas = FechaIngreso.objects.filter(config=config).order_by('fecha')
    dias_semana = [
        {'codigo': 'lun', 'label': 'LUN'},
        {'codigo': 'mar', 'label': 'MAR'},
        {'codigo': 'mie', 'label': 'MIÉ'},
        {'codigo': 'jue', 'label': 'JUE'},
        {'codigo': 'vie', 'label': 'VIE'},
        {'codigo': 'sab', 'label': 'SÁB'},
        {'codigo': 'dom', 'label': 'DOM'},
    ]
    from usuarios.models import Usuario
    total_aprendices = Usuario.objects.filter(rol='aprendiz').count()

    try:
        from habitos_saludables.models import SeguimientoSalud
        seguimientos_salud = SeguimientoSalud.objects.all().order_by('-fecha_evaluacion')
    except Exception:
        seguimientos_salud = []

    # Recupera la pestaña admin activa (seteada por las vistas de acción) y la limpia
    seccion_activa = request.session.pop('seccion_admin', '')
    request.session.pop('abrir_admin', None)

    context = {
        'reservas': mis_reservas_10,
        'esta_abierto': esta_abierto,
        'ahora': ahora,
        'es_fin_de_semana': es_fin_de_semana,
        'es_festivo': es_festivo,
        'config': config,
        'maquinas': maquinas if (request.user.is_staff or request.user.is_superuser) else maquinas_aprendiz,
        'fechas': fechas,
        'todas_reservas': todas_reservas_10,
        'dias_semana': dias_semana,
        'dias_activos': config.dias_habilitados,
        'total_reservas': todas_reservas_qs.count(),
        'reservas_hoy': todas_reservas_qs.filter(fecha_entrada=ahora.date()).count(),
        'total_aprendices': total_aprendices,
        'total_maquinas': len(maquinas),
        'seguimientos_salud': seguimientos_salud,
        'seccion_activa': seccion_activa,
    }
    return render(request, 'gimnasio/gimnasio.html', context)


# --- ELIMINAR REGISTRO ---
@login_required
@require_POST
def eliminar_reserva(request, id):
    if request.user.is_staff or request.user.is_superuser:
        reserva = get_object_or_404(Reserva, codigo_registro=id)
    else:
        try:
            reserva = Reserva.objects.get(
                codigo_registro=id,
                usuario_solicitante=request.user)
        except Reserva.DoesNotExist:
            messages.error(
                request,
                "No tienes permisos para eliminar esta reserva.")
            return redirect('gimnasio')
    reserva.delete()
    messages.warning(request, "El registro de asistencia ha sido eliminado.")
    return redirect('gimnasio')


# --- EDITAR REGISTRO ---
@login_required
def editar_reserva(request, id):
    if request.user.is_staff or request.user.is_superuser:
        reserva = get_object_or_404(Reserva, codigo_registro=id)
    else:
        try:
            reserva = Reserva.objects.get(
                codigo_registro=id,
                usuario_solicitante=request.user)
        except Reserva.DoesNotExist:
            raise Http404("No tienes permisos para editar esta reserva.")
    if request.method == 'POST':
        reserva.save()
        messages.info(request, "Información actualizada.")
        return redirect('gimnasio')
    context = {'reserva': reserva}
    return render(request, 'gimnasio/editar.html', context)


# ── DISPONIBILIDAD ──────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_disponibilidad(request):
    config = GimnasioConfig.get_config()

    if request.method == 'POST':
        estado = request.POST.get('estado', config.estado)
        dias_json = request.POST.get('dias_json', '[]')
        try:
            dias = json.loads(dias_json)
        except (ValueError, TypeError):
            dias = []

        horario_apertura = request.POST.get('horario_apertura', '07:00')
        horario_cierre = request.POST.get('horario_cierre',   '17:00')
        capacidad = request.POST.get('capacidad_maxima', 40)

        if horario_apertura >= horario_cierre:
            messages.error(request, 'El horario de apertura debe ser anterior al horario de cierre.')
            return redirect('gimnasio')

        config.estado = estado
        config.apertura_manual = False
        config.dias_habilitados = dias
        config.horario_apertura = horario_apertura
        config.horario_cierre = horario_cierre
        config.capacidad_maxima = int(capacidad)
        config.actualizado_por = request.user
        config.save()

        messages.success(request, 'Configuración actualizada correctamente.')
        request.session['seccion_admin'] = 'disponibilidad'

    return redirect('gimnasio')


# ── HORARIOS ────────────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_horarios(request):
    request.session['seccion_admin'] = 'horarios'
    return redirect('gimnasio')


# ── FECHAS DE INGRESO ───────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_fechas_ingreso(request):
    config = GimnasioConfig.get_config()

    if request.method == 'POST':
        fecha_str = request.POST.get('fecha', '').strip()
        descripcion = request.POST.get('descripcion', '').strip()
        habilitada = request.POST.get('habilitada') == 'on'

        if fecha_str:
            from datetime import datetime as _dt
            try:
                parsed_date = _dt.strptime(fecha_str, '%Y-%m-%d').date()
                if parsed_date < timezone.localtime(timezone.now()).date():
                    messages.error(request, 'No puedes agregar una fecha en el pasado.')
                    request.session['seccion_admin'] = 'fechas'
                    return redirect('gimnasio')
            except ValueError:
                pass

            FechaIngreso.objects.create(
                config=config,
                fecha=fecha_str,
                descripcion=descripcion,
                habilitada=habilitada,
            )
            messages.success(request, 'Fecha de ingreso agregada.')
        else:
            messages.error(request, 'Debes ingresar una fecha válida.')

        request.session['seccion_admin'] = 'fechas'

    return redirect('gimnasio')


# ── ELIMINAR FECHA ──────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_eliminar_fecha(request, pk):
    get_object_or_404(FechaIngreso, pk=pk).delete()
    messages.success(request, 'Fecha eliminada.')
    request.session['seccion_admin'] = 'fechas'
    return redirect('gimnasio')


# ── CONFIGURACIÓN ───────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_configuracion(request):
    request.session['seccion_admin'] = 'configuracion'
    return redirect('gimnasio')


# ── NUEVO REGISTRO ──────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_nuevo_registro(request):
    request.session['seccion_admin'] = 'registros'
    return redirect('gimnasio')


# ── VER TODAS LAS RESERVAS ──────────────────────────────────
@login_required
@user_passes_test(es_admin)
def admin_reservas(request):
    request.session['seccion_admin'] = 'registros'
    return redirect('gimnasio')


# ── CANCELAR RESERVA ────────────────────────────────────────
@login_required
@user_passes_test(es_admin)
def cancelar_reserva_admin(request, id):
    reserva = get_object_or_404(Reserva, codigo_registro=id)
    reserva.estado = 'Cancelada'
    reserva.save()
    messages.warning(request, 'La reservación fue cancelada correctamente.')
    request.session['seccion_admin'] = 'registros'
    return redirect('gimnasio')


# ── CERRAR / ABRIR GIMNASIO ─────────────────────────────────
@login_required
@user_passes_test(puede_controlar_sala)
def cerrar_gimnasio(request):
    config = GimnasioConfig.get_config()

    if request.method == 'POST':
        accion = request.POST.get('accion')

        if accion == 'cerrar':
            config.estado = 'cerrada'
            config.apertura_manual = False
            messages.error(request, 'El gimnasio fue cerrado.')
        elif accion == 'abrir':
            config.estado = 'abierta'
            config.apertura_manual = True
            messages.success(request, 'El gimnasio fue abierto.')

        config.actualizado_por = request.user
        config.save()

    request.session['seccion_admin'] = 'disponibilidad'
    return redirect('gimnasio')


# ── LISTA ANAMNESIS (FICHAS DE SALUD) ───────────────────────
@login_required
@user_passes_test(es_admin)
def admin_lista_anamnesis(request):
    """Muestra la lista de fichas de salud / anamnesis de todos los aprendices para administradores."""
    try:
        from habitos_saludables.models import SeguimientoSalud
        seguimientos = SeguimientoSalud.objects.all().order_by('-fecha_evaluacion')
    except Exception:
        seguimientos = []

    context = {
        'seccion_activa': 'anamnesis',
        'seguimientos': seguimientos,
        'total_fichas': len(seguimientos),
    }
    return render(request, 'gimnasio/admin_lista_anamnesis.html', context)


# ═══════════════════════════════════════════════════════════
#  MÁQUINAS Y EQUIPOS — CRUD COMPLETO
# ═══════════════════════════════════════════════════════════

@login_required
@user_passes_test(es_admin)
@require_POST
def crear_maquina(request):
    nombre = normalizar_espacios(request.POST.get('nombre', ''))
    categoria = request.POST.get('categoria', 'Cardio')
    estado = request.POST.get('estado', 'Disponible')
    descripcion = request.POST.get('descripcion', '').strip()
    next_param = request.POST.get('next', '')
    imagen = request.FILES.get('imagen')
    if imagen:
        try:
            imagen = validate_uploaded_file(imagen, allowed_types='image')
        except ValidationError as e:
            messages.error(request, f"Error en la imagen: {e.message}")
            if next_param == 'machine_list':
                return redirect('machine_list')
            request.session['seccion_admin'] = 'maquinas'
            return redirect('gimnasio')

    valid_categorias = ['Cardio', 'Fuerza', 'Funcional', 'Flexibilidad', 'cardio', 'fuerza', 'funcional', 'flexibilidad']
    valid_estados = ['Disponible', 'En Mantenimiento', 'Inactivo', 'disponible', 'mantenimiento', 'inactivo']

    if categoria not in valid_categorias:
        messages.error(request, 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.')
        return redirect('machine_list' if next_param == 'machine_list' else 'gimnasio')

    if estado not in valid_estados:
        messages.error(request, 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.')
        return redirect('machine_list' if next_param == 'machine_list' else 'gimnasio')

    if not nombre:
        messages.error(request, 'El nombre de la máquina es obligatorio.')
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    try:
        nombre = validador_nombre_con_numeros(nombre) or nombre
        descripcion = limpiar_texto_largo(descripcion, 2000, 'La descripción')
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    if _nombre_maquina_duplicado(nombre):
        messages.error(request, 'Ya existe una máquina con ese nombre. Revisa el inventario antes de agregar otra.')
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    # Crear en el modelo Machine
    Machine.objects.create(
        nombre=nombre,
        tipo=categoria,
        estado=estado,
        descripcion=descripcion,
        imagen=imagen,
    )
    # Mantener sincronizado en Maquina
    try:
        musculos_raw = request.POST.get('musculos', '')
        musculos = [m.strip() for m in musculos_raw.split(',') if m.strip()]
        Maquina.objects.create(
            nombre=nombre,
            categoria=categoria.lower(),
            descripcion=descripcion,
            musculos=musculos,
            imagen=imagen,
        )
    except Exception:
        pass

    messages.success(request, f'Máquina "{nombre}" agregada correctamente.')
    if next_param == 'machine_list':
        return redirect('machine_list')
    request.session['seccion_admin'] = 'maquinas'
    return redirect('gimnasio')


@login_required
@user_passes_test(es_admin)
@require_POST
def editar_maquina(request, pk):
    next_param = request.POST.get('next')
    machine = Machine.objects.filter(pk=pk).first()
    maquina = Maquina.objects.filter(pk=pk).first()

    nombre = normalizar_espacios(request.POST.get('nombre', ''))
    if not nombre:
        messages.error(request, 'El nombre de la máquina es obligatorio.')
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    try:
        nombre = validador_nombre_con_numeros(nombre) or nombre
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    if _nombre_maquina_duplicado(nombre, machine=machine, maquina=maquina):
        messages.error(request, 'Ya existe otra máquina con ese nombre. Elige uno diferente.')
        if next_param == 'machine_list':
            return redirect('machine_list')
        request.session['seccion_admin'] = 'maquinas'
        return redirect('gimnasio')

    try:
        descripcion_limpia = limpiar_texto_largo(
            request.POST.get('descripcion', ''), 2000, 'La descripción'
        )
    except ValidationError as exc:
        messages.error(request, exc.messages[0])
        return redirect('machine_list' if next_param == 'machine_list' else 'gimnasio')

    imagen_val = None
    if request.FILES.get('imagen'):
        try:
            imagen_val = validate_uploaded_file(request.FILES.get('imagen'), allowed_types='image')
        except ValidationError as e:
            messages.error(request, f"Error en la imagen: {e.message}")
            if next_param == 'machine_list':
                return redirect('machine_list')
            request.session['seccion_admin'] = 'maquinas'
            return redirect('gimnasio')

    valid_categorias = ['Cardio', 'Fuerza', 'Funcional', 'Flexibilidad', 'cardio', 'fuerza', 'funcional', 'flexibilidad']
    valid_estados = ['Disponible', 'En Mantenimiento', 'Inactivo', 'disponible', 'mantenimiento', 'inactivo']

    cat_input = request.POST.get('categoria')
    if cat_input and cat_input not in valid_categorias:
        messages.error(request, 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.')
        return redirect('machine_list' if next_param == 'machine_list' else 'gimnasio')

    est_input = request.POST.get('estado')
    if est_input and est_input not in valid_estados:
        messages.error(request, 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.')
        return redirect('machine_list' if next_param == 'machine_list' else 'gimnasio')

    if machine:
        machine.nombre = nombre
        machine.tipo = request.POST.get('categoria', machine.tipo)
        machine.estado = request.POST.get('estado', machine.estado)
        machine.descripcion = descripcion_limpia
        if imagen_val:
            machine.imagen = imagen_val
        machine.save()

    if maquina:
        maquina.nombre = nombre
        maquina.categoria = request.POST.get('categoria', maquina.categoria).lower()
        maquina.estado = request.POST.get('estado', maquina.estado)
        maquina.descripcion = descripcion_limpia
        if imagen_val:
            maquina.imagen = imagen_val
        maquina.save()

    messages.success(request, 'Máquina actualizada correctamente.')
    if next_param == 'machine_list':
        return redirect('machine_list')
    request.session['seccion_admin'] = 'maquinas'
    return redirect('gimnasio')


@login_required
@user_passes_test(es_admin)
@require_POST
def eliminar_maquina(request, pk):
    next_param = request.POST.get('next')
    machine = Machine.objects.filter(pk=pk).first()
    maquina = Maquina.objects.filter(pk=pk).first()

    nombre = machine.nombre if machine else (maquina.nombre if maquina else 'Máquina')

    if machine:
        machine.delete()
    if maquina:
        maquina.delete()

    messages.warning(request, f'Máquina "{nombre}" eliminada.')
    if next_param == 'machine_list':
        return redirect('machine_list')
    request.session['seccion_admin'] = 'maquinas'
    return redirect('gimnasio')


@login_required
@user_passes_test(es_admin)
@require_POST
def toggle_estado_maquina(request, pk):
    maquina = get_object_or_404(Maquina, pk=pk)
    orden = ['disponible', 'mantenimiento', 'inactivo']
    try:
        idx = orden.index(maquina.estado)
    except ValueError:
        idx = 0
    maquina.estado = orden[(idx + 1) % len(orden)]
    maquina.save()
    messages.info(request, f'"{maquina.nombre}" ahora está en estado: {maquina.get_estado_display()}.')
    request.session['seccion_admin'] = 'maquinas'
    return redirect('gimnasio')


from django.views.generic import ListView
from django.utils.decorators import method_decorator
from .models import Machine


@method_decorator(login_required, name='dispatch')
class MachineListView(ListView):
    """
    Vista basada en clases (ListView) para listar el inventario de máquinas del gimnasio.
    """
    model = Machine
    template_name = 'gimnasio/machine_list.html'
    context_object_name = 'machines'
    paginate_by = 12

    def get_queryset(self):
        queryset = super().get_queryset()
        tipo_filter = self.request.GET.get('tipo', '').strip()
        search_query = self.request.GET.get('q', '').strip()

        if tipo_filter:
            queryset = queryset.filter(tipo__iexact=tipo_filter)
        if search_query:
            queryset = queryset.filter(nombre__icontains=search_query)

        return queryset

    def get_context_data(self, **kwargs):
        context = super().get_context_data(**kwargs)
        # Pre-poblar máquinas por defecto si la base de datos está vacía
        if Machine.objects.count() == 0:
            Machine.objects.bulk_create([
                Machine(nombre='Caminadora Pro X', tipo='Cardio', estado='Disponible', descripcion='Ideal para entrenamiento aeróbico de alta resistencia.'),
                Machine(nombre='Bicicleta Ergométrica', tipo='Cardio', estado='Disponible', descripcion='Monitoreo de frecuencia cardíaca y resistencia ajustable.'),
                Machine(nombre='Elíptica Cross Trainer', tipo='Cardio', estado='En Mantenimiento', descripcion='Bajo impacto articulatorio con movimiento fluido.'),
                Machine(nombre='Press de Banca Olímpico', tipo='Fuerza', estado='Disponible', descripcion='Desarrollo de fuerza pectoral con barra olímpica.'),
                Machine(nombre='Multiestación Multifuerza', tipo='Fuerza', estado='Disponible', descripcion='Estación completa con poleas altas y bajas.'),
                Machine(nombre='Rack de Sentadillas', tipo='Fuerza', estado='Disponible', descripcion='Estructura reforzada con soportes de seguridad.'),
                Machine(nombre='Remo de Resistencia', tipo='Funcional', estado='Disponible', descripcion='Entrenamiento cardiovascular y muscular de cuerpo completo.'),
                Machine(nombre='Estación TRX / Suspension', tipo='Flexibilidad', estado='Disponible', descripcion='Entrenamiento en suspensión con peso corporal.'),
            ])
            context['object_list'] = Machine.objects.all()
            context['machines'] = context['object_list']

        context['total_count'] = Machine.objects.count()
        context['disponibles_count'] = Machine.objects.filter(estado='Disponible').count()
        context['mantenimiento_count'] = Machine.objects.filter(estado='En Mantenimiento').count()
        context['selected_tipo'] = self.request.GET.get('tipo', '')
        context['search_q'] = self.request.GET.get('q', '')
        return context


# ══════════════════════════════════════════════════════════════════════
# CP-17: ENDPOINT DE AFORO Y TURNOS EN TIEMPO REAL
# ══════════════════════════════════════════════════════════════════════
@login_required
def api_aforo_turnos(request):
    """
    CP-17: Permite a los aprendices y usuarios consultar en tiempo real el aforo,
    capacidad máxima, cupos disponibles y turnos organizados por franjas.
    """
    config = GimnasioConfig.get_config()
    ahora = timezone.localtime(timezone.now())
    hoy = ahora.date()

    apertura_min = config.horario_apertura.hour * 60 + config.horario_apertura.minute
    cierre_min = config.horario_cierre.hour * 60 + config.horario_cierre.minute
    ahora_min = ahora.hour * 60 + ahora.minute
    horario_ok = apertura_min <= ahora_min < cierre_min
    dia_map = ['lun', 'mar', 'mie', 'jue', 'vie', 'sab', 'dom']
    dia_codigo = dia_map[ahora.weekday()]
    dias_habilitados = config.dias_habilitados or []
    dia_habilitado = dia_codigo in dias_habilitados if dias_habilitados else ahora.weekday() not in (5, 6)
    festivos_2026 = {
        '01-01', '01-06', '03-23', '04-02', '04-03', '05-01',
        '05-18', '06-08', '06-15', '06-29', '07-20', '08-07',
        '08-17', '10-12', '11-02', '11-16', '12-08', '12-25'
    }
    esta_abierto = config.estado == 'abierta' and (
        config.apertura_manual
        or (
            horario_ok
            and dia_habilitado
            and ahora.strftime('%m-%d') not in festivos_2026
        )
    )

    reservas_activas_hoy = Reserva.objects.filter(
        fecha_entrada=hoy,
        estado__in=['Activa', 'Confirmada', 'Pendiente']
    )
    ocupacion_actual = reservas_activas_hoy.count()
    capacidad = config.capacidad_maxima or 40
    cupos_disponibles = max(0, capacidad - ocupacion_actual)
    porcentaje = round((ocupacion_actual / capacidad) * 100, 1) if capacidad > 0 else 0.0

    franjas = FranjaHoraria.objects.filter(habilitada=True)
    turnos_data = []
    for f in franjas:
        ocupados_franja = reservas_activas_hoy.filter(franja_horaria=f).count()
        cupos_f = max(0, f.aforo_maximo - ocupados_franja)
        turnos_data.append({
            'id': f.id,
            'dia_semana': f.dia_semana,
            'hora_inicio': f.hora_inicio.strftime('%H:%M'),
            'hora_fin': f.hora_fin.strftime('%H:%M'),
            'aforo_maximo': f.aforo_maximo,
            'ocupados': ocupados_franja,
            'cupos_disponibles': cupos_f,
            'disponible': cupos_f > 0
        })

    data = {
        'status': 'success',
        'fecha': hoy.isoformat(),
        'hora_actual': ahora.strftime('%H:%M'),
        'estado_gimnasio': config.estado,
        'esta_abierto': esta_abierto,
        'capacidad_maxima': capacidad,
        'ocupacion_actual': ocupacion_actual,
        'cupos_disponibles': cupos_disponibles,
        'porcentaje_ocupacion': porcentaje,
        'turnos': turnos_data
    }
    return JsonResponse(data)


# ══════════════════════════════════════════════════════════════════════
# CP-18: CRUD DE FRANJAS HORARIAS (SOLO ADMINISTRADOR)
# ══════════════════════════════════════════════
@login_required
@user_passes_test(es_admin)
def admin_franjas_list_create(request):
    """
    CP-18: Gestionar (CRUD) franjas horarias y su límite de aforo.
    """
    if request.method == 'POST':
        dia = request.POST.get('dia_semana', 'Lunes').strip()
        h_inicio = request.POST.get('hora_inicio')
        h_fin = request.POST.get('hora_fin')
        try:
            aforo = int(request.POST.get('aforo_maximo', 30))
            if aforo < 1 or aforo > 500:
                return JsonResponse({'status': 'error', 'message': 'El aforo máximo debe estar entre 1 y 500.', 'errors': {'aforo_maximo': 'Rango inválido.'}}, status=400)
        except (ValueError, TypeError):
            return JsonResponse({'status': 'error', 'message': 'El aforo debe ser un número entero.', 'errors': {'aforo_maximo': 'Valor no numérico.'}}, status=400)

        habilitada = request.POST.get('habilitada', 'true').lower() in ['true', '1', 'on']

        if not h_inicio or not h_fin:
            return JsonResponse({'status': 'error', 'message': 'Las horas de inicio y fin son obligatorias.'}, status=400)
        if h_inicio >= h_fin:
            return JsonResponse({'status': 'error', 'message': 'La hora de inicio debe ser anterior a la hora de fin.'}, status=400)

        franja = FranjaHoraria.objects.create(
            dia_semana=dia,
            hora_inicio=h_inicio,
            hora_fin=h_fin,
            aforo_maximo=aforo,
            habilitada=habilitada
        )
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json':
            return JsonResponse({
                'status': 'success',
                'message': 'Franja horaria creada correctamente.',
                'franja': {
                    'id': franja.id,
                    'dia_semana': franja.dia_semana,
                    'hora_inicio': str(franja.hora_inicio),
                    'hora_fin': str(franja.hora_fin),
                    'aforo_maximo': franja.aforo_maximo
                }
            }, status=201)
        messages.success(request, 'Franja horaria creada correctamente.')
        return redirect('gimnasio')

    # GET: Listado
    franjas = list(FranjaHoraria.objects.values('id', 'dia_semana', 'hora_inicio', 'hora_fin', 'aforo_maximo', 'habilitada'))
    return JsonResponse({'status': 'success', 'franjas': franjas})


@login_required
@user_passes_test(es_admin)
@require_POST
def admin_franja_editar(request, pk):
    """
    CP-18: Actualizar franja horaria y límite de aforo.
    """
    franja = get_object_or_404(FranjaHoraria, pk=pk)
    if 'dia_semana' in request.POST:
        franja.dia_semana = request.POST.get('dia_semana').strip()
    if 'hora_inicio' in request.POST:
        franja.hora_inicio = request.POST.get('hora_inicio')
    if 'hora_fin' in request.POST:
        franja.hora_fin = request.POST.get('hora_fin')
    if franja.hora_inicio and franja.hora_fin and franja.hora_inicio >= franja.hora_fin:
        return JsonResponse({'status': 'error', 'message': 'La hora de inicio debe ser anterior a la hora de fin.'}, status=400)
    if 'aforo_maximo' in request.POST:
        try:
            aforo = int(request.POST.get('aforo_maximo'))
            if aforo < 1 or aforo > 500:
                return JsonResponse({'status': 'error', 'message': 'El aforo máximo debe estar entre 1 y 500.', 'errors': {'aforo_maximo': 'Rango inválido.'}}, status=400)
            franja.aforo_maximo = aforo
        except (ValueError, TypeError):
            return JsonResponse({'status': 'error', 'message': 'El aforo debe ser un número entero.', 'errors': {'aforo_maximo': 'Valor no numérico.'}}, status=400)
    if 'habilitada' in request.POST:
        franja.habilitada = request.POST.get('habilitada', 'true').lower() in ['true', '1', 'on']

    franja.save()
    return JsonResponse({'status': 'success', 'message': 'Franja horaria actualizada.', 'aforo_maximo': franja.aforo_maximo})


@login_required
@user_passes_test(es_admin)
@require_POST
def admin_franja_eliminar(request, pk):
    """
    CP-18: Eliminar franja horaria.
    """
    franja = get_object_or_404(FranjaHoraria, pk=pk)
    franja.delete()
    return JsonResponse({'status': 'success', 'message': 'Franja horaria eliminada correctamente.'})


# ══════════════════════════════════════════════════════════════════════
# CP-19: RESERVA CON INTEGRIDAD Y CONTROL DE SOBRECUPO
# ══════════════════════════════════════════════════════════════════════
@login_required
@require_POST
def crear_reserva_turno(request):
    """
    CP-19: Solicitud POST de reserva de turno por parte del Aprendiz,
    garantizando integridad referencial y validando sobrecupo a nivel de backend.
    """
    from django.db import transaction
    from datetime import datetime as dt_cls, timedelta as td_cls

    fecha_str = request.POST.get('fecha_reserva')
    franja_id = request.POST.get('franja_id')
    hora_str = request.POST.get('hora_entrada', '08:00')

    ahora = timezone.localtime(timezone.now())
    try:
        fecha_reserva = dt_cls.strptime(fecha_str, '%Y-%m-%d').date() if fecha_str else ahora.date()
    except ValueError:
        return JsonResponse({'status': 'error', 'message': 'Formato de fecha inválido.'}, status=400)

    if fecha_reserva < ahora.date():
        return JsonResponse({'status': 'error', 'message': 'No puedes reservar turnos en fechas pasadas.'}, status=400)

    config = GimnasioConfig.get_config()
    if config.estado != 'abierta':
        return JsonResponse({'status': 'error', 'message': 'El gimnasio no se encuentra disponible para reservas.'}, status=400)

    with transaction.atomic():
        franja = None
        limite_aforo = config.capacidad_maxima

        if franja_id:
            try:
                franja = FranjaHoraria.objects.select_for_update().get(pk=int(franja_id), habilitada=True)
                limite_aforo = franja.aforo_maximo
                hora_reserva = franja.hora_inicio
                hora_salida = franja.hora_fin
            except (FranjaHoraria.DoesNotExist, ValueError):
                return JsonResponse({'status': 'error', 'message': 'Franja horaria no válida o inhabilitada.'}, status=400)
        else:
            try:
                hora_reserva = dt_cls.strptime(hora_str, '%H:%M').time()
            except ValueError:
                hora_reserva = ahora.time()
            hora_salida = (dt_cls.combine(fecha_reserva, hora_reserva) + td_cls(hours=1)).time()

        # Validación estricta de sobrecupo con select_for_update
        filtro_ocupacion = {'fecha_entrada': fecha_reserva, 'estado__in': ['Activa', 'Confirmada', 'Pendiente']}
        if franja:
            filtro_ocupacion['franja_horaria'] = franja
        else:
            filtro_ocupacion['hora_entrada'] = hora_reserva

        ocupacion_actual = Reserva.objects.select_for_update().filter(**filtro_ocupacion).count()

        if ocupacion_actual >= limite_aforo:
            return JsonResponse({
                'status': 'error',
                'codigo': 'SOBRECUPO',
                'message': f'Sobrecupo: La capacidad máxima permitida ({limite_aforo}) para este turno ha sido alcanzada.'
            }, status=400)

        # Evitar reservas duplicadas del mismo usuario en el mismo turno
        ya_reservo = Reserva.objects.filter(
            usuario_solicitante=request.user,
            fecha_entrada=fecha_reserva,
            hora_entrada=hora_reserva,
            estado__in=['Activa', 'Confirmada', 'Pendiente']
        ).exists()
        if ya_reservo:
            return JsonResponse({'status': 'error', 'message': 'Ya cuentas con una reserva activa para este turno.'}, status=400)

        # Garantizar integridad referencial vinculando al usuario autenticado
        reserva = Reserva.objects.create(
            usuario_solicitante=request.user,
            fecha_entrada=fecha_reserva,
            hora_entrada=hora_reserva,
            tiempo_permanencia=60,
            hora_salida=hora_salida,
            fecha_salida=fecha_reserva,
            franja_horaria=franja,
            estado='Activa'
        )

    return JsonResponse({
        'status': 'success',
        'message': 'Reserva de turno registrada exitosamente.',
        'reserva_id': reserva.codigo_registro,
        'fecha': str(reserva.fecha_entrada),
        'hora': str(reserva.hora_entrada),
        'cupos_restantes': max(0, limite_aforo - (ocupacion_actual + 1))
    }, status=201)


# ══════════════════════════════════════════════════════════════════════
# REPORTE AVANZADO DE GIMNASIO (INGRESOS, RESERVAS Y PICOS HORARIOS)
# ══════════════════════════════════════════════════════════════════════
@login_required
def reporte_gimnasio_view(request):
    """
    Reporte del Módulo de Gimnasio:
    - Filtros de visualización: 7d (Últimos 7 días), 30d (Últimos 30 días), todos, rango personalizado.
    - Filtros adicionales: Número de ficha, programa de formación o documento del aprendiz.
    - Métricas clave: Total de ingresos en el periodo y picos de asistencia por horario.
    - Exportación a Excel (CSV UTF-8 con BOM) e impresión PDF.
    """
    import csv
    from datetime import timedelta
    from collections import Counter
    from django.db.models import Q
    from django.core.paginator import Paginator
    from django.http import HttpResponse
    from usuarios.models import Usuario

    hoy = timezone.localdate()
    qs = Reserva.objects.select_related('usuario_solicitante', 'franja_horaria').order_by('-fecha_entrada', '-hora_entrada')

    if not (request.user.is_staff or request.user.is_superuser):
        qs = qs.filter(usuario_solicitante=request.user)

    # 1. Filtro de Periodo / Rango de Fechas
    periodo = request.GET.get('periodo', 'todos').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '').strip()
    fecha_fin = request.GET.get('fecha_fin', '').strip()

    if periodo == '7d':
        qs = qs.filter(fecha_entrada__gte=hoy - timedelta(days=7))
    elif periodo == '30d':
        qs = qs.filter(fecha_entrada__gte=hoy - timedelta(days=30))
    elif periodo == 'rango':
        if fecha_inicio:
            qs = qs.filter(fecha_entrada__gte=fecha_inicio)
        if fecha_fin:
            qs = qs.filter(fecha_entrada__lte=fecha_fin)

    # 2. Filtros adicionales (Ficha, Programa, Documento / Aprendiz)
    ficha = request.GET.get('ficha', '').strip()
    programa = request.GET.get('programa', '').strip()
    documento = request.GET.get('documento', '').strip()

    if ficha:
        qs = qs.filter(usuario_solicitante__ficha__icontains=ficha)

    if programa:
        qs = qs.filter(usuario_solicitante__programa_formacion__iexact=programa)

    if documento:
        qs = qs.filter(
            Q(usuario_solicitante__numero_documento__icontains=documento) |
            Q(usuario_solicitante__first_name__icontains=documento) |
            Q(usuario_solicitante__last_name__icontains=documento) |
            Q(usuario_solicitante__username__icontains=documento)
        )

    # 3. Cálculo de Métricas Clave y Picos de Asistencia por Horario
    total_ingresos = qs.count()
    aprendices_unicos = qs.values('usuario_solicitante').distinct().count()

    conteo_horas = Counter()
    for hora in qs.values_list('hora_entrada', flat=True):
        if hora:
            franja_lbl = f"{hora.hour:02d}:00 - {(hora.hour + 1) % 24:02d}:00"
            conteo_horas[franja_lbl] += 1

    hora_pico_principal = "Sin registros"
    max_ingresos_hora = 0
    picos_horarios = []

    if conteo_horas:
        hora_pico_principal, max_ingresos_hora = conteo_horas.most_common(1)[0]
        for franja_lbl, cant in sorted(conteo_horas.items()):
            porcentaje = round((cant / max_ingresos_hora) * 100) if max_ingresos_hora > 0 else 0
            picos_horarios.append({
                'franja': franja_lbl,
                'cantidad': cant,
                'porcentaje': porcentaje,
                'es_pico': (cant == max_ingresos_hora and max_ingresos_hora > 0),
            })

    # 4. Exportación CSV / Excel
    if request.GET.get('export') == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="reporte_gimnasio_sportmax_{hoy.strftime("%Y%m%d")}.csv"'
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([
            'Código', 'Aprendiz / Usuario', 'Documento', 'Ficha SENA', 'Programa de Formación',
            'Fecha Entrada', 'Hora Entrada', 'Hora Salida', 'Permanencia (min)', 'Estado'
        ])
        for r in qs:
            u = r.usuario_solicitante
            writer.writerow([
                f"#{r.codigo_registro}",
                u.get_full_name() or u.username,
                u.numero_documento,
                u.ficha or 'N/A',
                u.get_programa_formacion_display() if hasattr(u, 'get_programa_formacion_display') else u.programa_formacion,
                r.fecha_entrada.strftime('%d/%m/%Y') if r.fecha_entrada else '',
                r.hora_entrada.strftime('%H:%M') if r.hora_entrada else '',
                r.hora_salida.strftime('%H:%M') if r.hora_salida else '',
                r.tiempo_permanencia,
                r.estado,
            ])
        return response

    # 5. Paginación
    paginator = Paginator(qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))

    context = {
        'page_obj': page_obj,
        'programas_choices': Usuario.PROGRAMA_CHOICES,
        'filtros': {
            'periodo': periodo,
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'ficha': ficha,
            'programa': programa,
            'documento': documento,
        },
        'metricas': {
            'total_ingresos': total_ingresos,
            'aprendices_unicos': aprendices_unicos,
            'hora_pico_principal': hora_pico_principal,
            'max_ingresos_hora': max_ingresos_hora,
            'picos_horarios': picos_horarios,
        }
    }
    return render(request, 'gimnasio/reporte_gimnasio.html', context)
