"""
views.py - Vistas del módulo Hábitos Saludables SENA
"""

import json
from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import FileResponse, Http404, JsonResponse
from django.db.models import Q, Avg
from django.utils import timezone

from .models import (
    HabitoSaludable, PiramideNutricional, MaterialApoyo,
    SeguimientoSalud, HabeasDataConsent, RutinaFisica,
    # CP-09: Nuevos modelos
    RecetaSaludable, RegistroHabitoUsuario, RegistroSueno,
    SuscripcionPush, RegistroSesionRutina,
)
from .forms import (
    SeguimientoSaludForm, MaterialApoyoForm,
    BuscarMaterialForm, HabeasDataForm, RecetaSaludableForm,
    HabitoSaludableForm, RutinaFisicaForm, PiramideNutricionalForm,
)


# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────
def tiene_habeas_data(user):
    """Verifica si el usuario ha aceptado explícitamente el Habeas Data."""
    if not user.is_authenticated:
        return False
    try:
        return user.habeas_data.acepta
    except (HabeasDataConsent.DoesNotExist, AttributeError):
        return False


def requiere_habeas_data(view_func):
    """
    Decorador: redirige al formulario de Habeas Data si no ha sido aceptado.
    """
    def wrapper(request, *args, **kwargs):
        if not tiene_habeas_data(request.user):
            messages.warning(
                request,
                'Debes aceptar el tratamiento de datos (Habeas Data) '
                'antes de acceder a esta sección.'
            )
            return redirect('habitos:habeas_data')
        return view_func(request, *args, **kwargs)
    wrapper.__name__ = view_func.__name__
    return wrapper


def get_client_ip(request):
    """Obtiene la IP real del cliente."""
    x_forwarded = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded:
        return x_forwarded.split(',')[0].strip()
    return request.META.get('REMOTE_ADDR')


# ─────────────────────────────────────────────
# INICIO / DASHBOARD
# ─────────────────────────────────────────────
@login_required
def inicio(request):
    """
    Página principal del módulo con resumen de secciones.
    """
    habitos_destacados = HabitoSaludable.objects.filter(activo=True)[:6]
    rutinas_recientes = RutinaFisica.objects.filter(activo=True)[:3]
    materiales_recientes = MaterialApoyo.objects.filter(activo=True)[:4]

    # Último seguimiento del usuario
    ultimo_seguimiento = SeguimientoSalud.objects.filter(
        usuario=request.user
    ).first()

    tiene_consent = tiene_habeas_data(request.user)

    ctx = {
        'habitos': habitos_destacados,
        'rutinas': rutinas_recientes,
        'materiales': materiales_recientes,
        'ultimo_seguimiento': ultimo_seguimiento,
        'tiene_consent': tiene_consent,
        'titulo_pagina': 'Inicio — Hábitos Saludables',
        'vista': 'inicio',  # Aunque no se usa en inicio.html, es buena práctica
    }
    return render(request, 'habitos/inicio.html', ctx)


@login_required
def dashboard(request):
    """
    Dashboard personal con estadísticas de salud del usuario.
    """
    seguimientos = SeguimientoSalud.objects.filter(
        usuario=request.user
    ).order_by('fecha_evaluacion')

    # Datos para gráficas (JSON)
    fechas = [str(s.fecha_evaluacion) for s in seguimientos]
    pesos = [float(s.peso_kg) for s in seguimientos]
    imcs = [float(s.imc) if s.imc else None for s in seguimientos]
    frecuencias = [
        s.frecuencia_cardiaca for s in seguimientos
        if s.frecuencia_cardiaca
    ]

    # Promedios
    promedios = seguimientos.aggregate(
        avg_peso=Avg('peso_kg'),
        avg_imc=Avg('imc'),
        avg_fc=Avg('frecuencia_cardiaca'),
    )

    ultimo = seguimientos.last()
    categoria_imc = ultimo.get_categoria_imc() if ultimo else ('Sin datos', 'secondary')

    ctx = {
        'seguimientos': seguimientos,
        'ultimo': ultimo,
        'categoria_imc': categoria_imc,
        'fechas': fechas,
        'pesos': pesos,
        'imcs': imcs,
        'fechas_json': json.dumps(fechas),
        'pesos_json': json.dumps(pesos),
        'imcs_json': json.dumps(imcs),
        'tiene_consent': tiene_habeas_data(request.user),
        'titulo_pagina': 'Mi Dashboard de Salud',
        'vista': 'dashboard',
    }
    return render(request, 'habitos/inicio_dashboard.html', ctx)


# ─────────────────────────────────────────────
# HABEAS DATA
# ─────────────────────────────────────────────
@login_required
def habeas_data(request):
    """
    Formulario de aceptación del tratamiento de datos personales.
    """
    # Si ya aceptó, mostrar confirmación
    try:
        consent = request.user.habeas_data
        if consent.acepta:
            context = {
                'consent': consent,
                'titulo_pagina': 'Habeas Data — Aceptado'
            }
            return render(request, 'habitos/habeas_data_ok.html', context)
    except HabeasDataConsent.DoesNotExist:
        consent = None

    if request.method == 'POST':
        form = HabeasDataForm(request.POST)
        if form.is_valid():
            obj, _ = HabeasDataConsent.objects.get_or_create(
                usuario=request.user)
            obj.acepta = True
            obj.direccion_ip = get_client_ip(request)
            obj.save()
            messages.success(
                request,
                '✓ Has aceptado el tratamiento de datos. '
                'Ahora puedes registrar tu información de salud.'
            )
            return redirect('habitos:dashboard')
    else:
        form = HabeasDataForm()

    context = {
        'form': form,
        'titulo_pagina': 'Autorización Habeas Data',
        'vista': 'habeas_data',
    }
    return render(request, 'habitos/salud.html', context)


# ─────────────────────────────────────────────
# HÁBITOS SALUDABLES (contenido educativo)
# ─────────────────────────────────────────────
@login_required
def lista_habitos(request):
    """Vista principal del contenido educativo sobre hábitos."""
    categoria = request.GET.get('categoria', '')
    habitos = HabitoSaludable.objects.filter(activo=True)

    if categoria:
        habitos = habitos.filter(categoria=categoria)

    categorias = HabitoSaludable.CATEGORIA_CHOICES

    ctx = {
        'habitos': habitos,
        'categorias': categorias,
        'categoria_activa': categoria,
        'titulo_pagina': 'Hábitos Saludables',
        'vista': 'habitos',
    }
    return render(request, 'habitos/contenido_educativo.html', ctx)


@login_required
def detalle_habito(request, pk):
    """Detalle de un hábito saludable específico."""
    habito = get_object_or_404(HabitoSaludable, pk=pk, activo=True)
    relacionados = HabitoSaludable.objects.filter(
        categoria=habito.categoria, activo=True
    ).exclude(pk=pk)[:3]

    context = {
        'habito': habito,
        'relacionados': relacionados,
        'titulo_pagina': habito.titulo,
        'vista': 'detalle_habito',
    }
    return render(request, 'habitos/contenido_educativo.html', context)


# ─────────────────────────────────────────────
# RUTINAS FÍSICAS
# ─────────────────────────────────────────────
@login_required
def lista_rutinas(request):
    """Catálogo de rutinas físicas filtradas por nivel."""
    nivel = request.GET.get('nivel', '')
    objetivo = request.GET.get('objetivo', '')

    rutinas = RutinaFisica.objects.filter(activo=True)
    if nivel:
        rutinas = rutinas.filter(nivel=nivel)
    if objetivo:
        rutinas = rutinas.filter(objetivo=objetivo)

    ctx = {
        'rutinas': rutinas,
        'niveles': RutinaFisica.NIVEL_CHOICES,
        'objetivos': RutinaFisica.OBJETIVO_CHOICES,
        'nivel_activo': nivel,
        'objetivo_activo': objetivo,
        'titulo_pagina': 'Rutinas Físicas',
        'vista': 'rutinas',
    }
    return render(request, 'habitos/contenido_educativo.html', ctx)


@login_required
def detalle_rutina(request, pk):
    """Detalle de una rutina física."""
    rutina = get_object_or_404(RutinaFisica, pk=pk, activo=True)
    context = {
        'rutina': rutina,
        'titulo_pagina': rutina.nombre,
        'vista': 'detalle_rutina',
    }
    return render(request, 'habitos/contenido_educativo.html', context)


# ─────────────────────────────────────────────
# PIRÁMIDE NUTRICIONAL
# ─────────────────────────────────────────────
@login_required
def piramide_nutricional(request):
    """Vista de la pirámide nutricional con tarjetas por nivel."""
    categoria = request.GET.get('categoria', '')
    alimentos = PiramideNutricional.objects.filter(activo=True)

    if categoria:
        alimentos = alimentos.filter(categoria=categoria)

    # Agrupar por nivel para mostrar la pirámide
    por_nivel = {}
    for alimento in PiramideNutricional.objects.filter(activo=True).order_by('nivel_piramide'):
        nivel = alimento.nivel_piramide
        if nivel not in por_nivel:
            por_nivel[nivel] = []
        por_nivel[nivel].append(alimento)

    ctx = {
        'alimentos': alimentos,
        'por_nivel': por_nivel,
        'categorias': PiramideNutricional.CATEGORIA_CHOICES,
        'categoria_activa': categoria,
        'titulo_pagina': 'Pirámide Nutricional',
        'vista': 'nutricion',
    }
    return render(request, 'habitos/contenido_educativo.html', ctx)


# ─────────────────────────────────────────────
# MATERIAL DE APOYO
# ─────────────────────────────────────────────
@login_required
def biblioteca(request):
    """Biblioteca de materiales de apoyo con búsqueda y filtros."""
    form = BuscarMaterialForm(request.GET)
    materiales = MaterialApoyo.objects.filter(activo=True)

    if form.is_valid():
        q = form.cleaned_data.get('q')
        tipo = form.cleaned_data.get('tipo')

        if q:
            materiales = materiales.filter(
                Q(titulo__icontains=q) | Q(descripcion__icontains=q)
            )
        if tipo:
            materiales = materiales.filter(tipo_contenido=tipo)

    ctx = {
        'materiales': materiales,
        'form': form,
        'total': materiales.count(),
        'titulo_pagina': 'Biblioteca de Materiales',
        'vista': 'biblioteca',
    }
    return render(request, 'habitos/contenido_educativo.html', ctx)


@login_required
def descargar_material(request, pk):
    """Descarga/acceso a material y registra el contador."""
    material = get_object_or_404(MaterialApoyo, pk=pk, activo=True)

    if material.tipo_contenido == 'video':
        # Redirigir a URL externa — validar dominio permitido
        material.incrementar_descargas()
        from urllib.parse import urlparse
        ALLOWED_VIDEO_DOMAINS = {
            'youtube.com', 'youtu.be', 'vimeo.com',
            'dailymotion.com', 'facebook.com', 'fb.watch',
        }
        parsed = urlparse(material.url_video)
        domain = parsed.netloc.lower()
        if domain.startswith('www.'):
            domain = domain[4:]
        if domain not in ALLOWED_VIDEO_DOMAINS:
            messages.warning(
                request,
                'El enlace de este video no está disponible.')
            return redirect('habitos:biblioteca')
        return redirect(material.url_video)

    if material.archivo:
        material.incrementar_descargas()
        modo_ver = request.GET.get('ver') == '1' or request.GET.get('view') == '1'
        nombre_archivo = os.path.basename(material.archivo.name)
        content_type = 'application/pdf' if nombre_archivo.lower().endswith('.pdf') else None
        
        # 1. Intentar abrir desde storage de Django
        try:
            response = FileResponse(
                material.archivo.open('rb'),
                as_attachment=not modo_ver,
                filename=nombre_archivo,
                content_type=content_type
            )
            return response
        except (FileNotFoundError, ValueError):
            pass

        # 2. Respaldo en MEDIA_ROOT
        ruta_media = os.path.join(settings.MEDIA_ROOT, material.archivo.name)
        if os.path.isfile(ruta_media):
            return FileResponse(
                open(ruta_media, 'rb'),
                as_attachment=not modo_ver,
                filename=nombre_archivo,
                content_type=content_type
            )

        # 3. Respaldo en STATIC / static/docs
        ruta_static = os.path.join(settings.BASE_DIR, 'static', 'docs', nombre_archivo)
        if os.path.isfile(ruta_static):
            return FileResponse(
                open(ruta_static, 'rb'),
                as_attachment=not modo_ver,
                filename=nombre_archivo,
                content_type=content_type
            )

    messages.error(request, 'Este material no tiene archivo disponible.')
    return redirect('habitos:biblioteca')


# ─────────────────────────────────────────────
# SEGUIMIENTO DE SALUD
# ─────────────────────────────────────────────
@login_required
@requiere_habeas_data
def registrar_seguimiento(request):
    """
    Registro de un nuevo seguimiento de salud.
    Requiere Habeas Data aceptado.
    """
    if request.method == 'POST':
        form = SeguimientoSaludForm(request.POST)
        if form.is_valid():
            seguimiento = form.save(commit=False)
            seguimiento.usuario = request.user
            seguimiento.save()  # IMC se calcula en el save() del modelo

            categoria, color = seguimiento.get_categoria_imc()
            messages.success(
                request,
                f'✓ Seguimiento registrado. '
                f'Tu IMC es {seguimiento.imc} — {categoria}'
            )
            return redirect('habitos:historial_salud')
    else:
        form = SeguimientoSaludForm(
            initial={'fecha_evaluacion': timezone.now().date()})

    context = {
        'form': form,
        'titulo_pagina': 'Registrar Seguimiento de Salud',
        'vista': 'registrar',
    }
    return render(request, 'habitos/salud.html', context)


@login_required
@requiere_habeas_data
def historial_salud(request):
    """Historial completo de seguimientos del usuario con gráficas."""
    seguimientos = SeguimientoSalud.objects.filter(
        usuario=request.user
    ).order_by('fecha_evaluacion')

    # Preparar datos JSON para Chart.js
    data_grafica = {
        'fechas': [str(s.fecha_evaluacion) for s in seguimientos],
        'pesos': [float(s.peso_kg) for s in seguimientos],
        'imcs': [float(s.imc) if s.imc else 0 for s in seguimientos],
        'fc': [s.frecuencia_cardiaca or 0 for s in seguimientos],
    }

    ultimo = seguimientos.last()
    primero = seguimientos.first()

    # Cambio de peso entre primer y último registro
    cambio_peso = None
    if ultimo and primero and ultimo != primero:
        cambio_peso = round(float(ultimo.peso_kg) - float(primero.peso_kg), 2)

    ctx = {
        'seguimientos': seguimientos,
        'ultimo': ultimo,
        'cambio_peso': cambio_peso,
        'data_json': json.dumps(data_grafica),
        'titulo_pagina': 'Mi Historial de Salud',
        'vista': 'historial',
    }
    return render(request, 'habitos/salud.html', ctx)


@login_required
def detalle_seguimiento(request, pk):
    """Detalle de un registro de seguimiento específico."""
    seguimiento = get_object_or_404(
        SeguimientoSalud,
        pk=pk,
        usuario=request.user  # Solo puede ver los propios
    )
    categoria, color = seguimiento.get_categoria_imc()

    context = {
        'seg': seguimiento,
        'categoria_imc': categoria,
        'color_imc': color,
        'titulo_pagina': f'Seguimiento — {seguimiento.fecha_evaluacion}',
        'vista': 'detalle',
    }
    return render(request, 'habitos/salud.html', context)


@login_required
@require_POST
def eliminar_seguimiento(request, pk):
    """Elimina un registro de seguimiento (solo el propio usuario)."""
    seguimiento = get_object_or_404(
        SeguimientoSalud, pk=pk, usuario=request.user
    )
    if request.method == 'POST':
        seguimiento.delete()
        messages.success(request, 'Registro eliminado correctamente.')
    return redirect('habitos:historial_salud')


# =============================================================
# CP-10: API CÁLCULO DE IMC Y REQUERIMIENTOS CALÓRICOS
# =============================================================
@login_required
@require_POST
def calcular_imc_api(request):
    """
    POST /habitos/api/calcular-imc/
    Payload JSON: { peso_kg, estatura_cm, edad, genero, nivel_actividad }
    Formula: Mifflin-St Jeor
    """
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        data = request.POST.dict()

    try:
        peso_raw = data.get('peso_kg')
        estatura_raw = data.get('estatura_cm')
        edad_raw = data.get('edad')

        if peso_raw is None or peso_raw == '' or estatura_raw is None or estatura_raw == '' or edad_raw is None or edad_raw == '':
            return JsonResponse({'error': 'Todos los campos son obligatorios.'}, status=400)

        peso = float(peso_raw)
        estatura = float(estatura_raw)
        edad = int(edad_raw)
        genero = data.get('genero', 'M')
        nivel_actividad = data.get('nivel_actividad', 'sedentario')
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Los datos ingresados deben ser números válidos.'}, status=400)

    # Validaciones específicas de cero, negativos y rangos
    errores = []
    if peso <= 0:
        errores.append('El peso debe ser mayor a 0 kg (no se permiten valores de 0 o negativos).')
    elif not (20 <= peso <= 200):
        errores.append('El peso debe estar entre 20 y 200 kg.')

    if estatura <= 0:
        errores.append('La estatura debe ser mayor a 0 cm (no se permiten valores de 0 o negativos).')
    elif not (100 <= estatura <= 230):
        errores.append('La estatura debe estar entre 100 y 230 cm.')

    if edad <= 0:
        errores.append('La edad debe ser mayor a 0 años (no se permiten valores de 0 o negativos).')
    elif not (10 <= edad <= 120):
        errores.append('La edad debe estar entre 10 y 120 años.')

    if errores:
        return JsonResponse({'error': errores}, status=400)

    # Calcular IMC
    estatura_m = estatura / 100
    imc = round(peso / (estatura_m ** 2), 2)

    if imc < 18.5:
        categoria_imc = 'Bajo peso'
    elif imc < 25:
        categoria_imc = 'Peso normal'
    elif imc < 30:
        categoria_imc = 'Sobrepeso'
    else:
        categoria_imc = 'Obesidad'

    # Tasa Metabólica Basal (Mifflin-St Jeor)
    if genero == 'M':
        tmb = (10 * peso) + (6.25 * estatura) - (5 * edad) + 5
    else:
        tmb = (10 * peso) + (6.25 * estatura) - (5 * edad) - 161

    factores = {
        'sedentario':  1.2,
        'ligero':      1.375,
        'moderado':    1.55,
        'activo':      1.725,
        'muy_activo':  1.9,
    }
    factor = factores.get(nivel_actividad, 1.2)
    calorias_objetivo = int(tmb * factor)

    # Macros (30% proteínas, 40% carbos, 30% grasas)
    macros = {
        'proteinas_g':      int(calorias_objetivo * 0.30 / 4),
        'carbohidratos_g':  int(calorias_objetivo * 0.40 / 4),
        'grasas_g':         int(calorias_objetivo * 0.30 / 9),
    }

    # Guardar en SeguimientoSalud si los datos biométricos cambiaron
    try:
        from decimal import Decimal
        ultimo = SeguimientoSalud.objects.filter(usuario=request.user).order_by('-fecha_evaluacion').first()
        if not ultimo or float(ultimo.peso_kg) != peso or float(ultimo.estatura_cm) != estatura:
            SeguimientoSalud.objects.create(
                usuario=request.user,
                peso_kg=Decimal(str(peso)),
                estatura_cm=Decimal(str(estatura)),
                nivel_actividad=nivel_actividad,
            )
    except Exception:
        pass  # No interrumpir la respuesta por error de guardado

    return JsonResponse({
        'imc':               imc,
        'categoria_imc':     categoria_imc,
        'calorias_base':     int(tmb),
        'calorias_objetivo': calorias_objetivo,
        'factor_actividad':  factor,
        'macros':            macros,
    })


@login_required
def vista_calcular_imc(request):
    """GET /habitos/calcular-imc/ — Renderiza el formulario de IMC."""
    ultimo_seguimiento = SeguimientoSalud.objects.filter(
        usuario=request.user
    ).order_by('-fecha_evaluacion').first()
    return render(request, 'habitos/calcular_imc.html', {
        'ultimo_seguimiento': ultimo_seguimiento,
    })


# =============================================================
# CP-13: RECETAS SALUDABLES
# =============================================================
def lista_recetas(request):
    """GET /habitos/recetas/ — Listado público de recetas."""
    qs = RecetaSaludable.objects.filter(activa=True)

    categoria = request.GET.get('categoria', '')
    objetivo  = request.GET.get('objetivo', '')
    q         = request.GET.get('q', '').strip()

    if categoria:
        qs = qs.filter(categoria=categoria)
    if objetivo:
        qs = qs.filter(objetivo=objetivo)
    if q:
        qs = qs.filter(Q(titulo__icontains=q) | Q(descripcion__icontains=q))

    return render(request, 'habitos/recetas_lista.html', {
        'recetas': qs,
        'categoria_actual': categoria,
        'objetivo_actual':  objetivo,
        'q': q,
        'categorias': RecetaSaludable.CATEGORIA_CHOICES,
        'objetivos':  RecetaSaludable.OBJETIVO_CHOICES,
    })


def detalle_receta(request, pk):
    """GET /habitos/recetas/<pk>/ — Detalle de una receta."""
    receta = get_object_or_404(RecetaSaludable, pk=pk, activa=True)
    return render(request, 'habitos/receta_detalle.html', {'receta': receta})


@login_required
def crear_receta(request):
    """GET/POST /habitos/recetas/nueva/ — Solo nutricionistas/admin."""
    from core.permisos import es_profesional_salud
    from django.core.exceptions import PermissionDenied
    if not (es_profesional_salud(request.user) or request.user.is_superuser):
        raise PermissionDenied

    if request.method == 'POST':
        form = RecetaSaludableForm(request.POST, request.FILES)
        if form.is_valid():
            receta = form.save(commit=False)
            receta.autor = request.user
            receta.activa = True
            receta.save()
            messages.success(request, f'Receta "{receta.titulo}" creada exitosamente.')
            return redirect('habitos:detalle_receta', pk=receta.pk)
    else:
        form = RecetaSaludableForm()

    return render(request, 'habitos/receta_form.html', {
        'form': form,
        'accion': 'Crear',
        'categorias': RecetaSaludable.CATEGORIA_CHOICES,
        'objetivos':  RecetaSaludable.OBJETIVO_CHOICES,
    })


@login_required
def editar_receta(request, pk):
    """GET/POST /habitos/recetas/<pk>/editar/ — Solo nutricionistas/admin."""
    from core.permisos import es_profesional_salud
    from django.core.exceptions import PermissionDenied
    if not (es_profesional_salud(request.user) or request.user.is_superuser):
        raise PermissionDenied

    receta = get_object_or_404(RecetaSaludable, pk=pk)
    if request.method == 'POST':
        form = RecetaSaludableForm(request.POST, request.FILES, instance=receta)
        if form.is_valid():
            receta = form.save()
            messages.success(request, f'Receta "{receta.titulo}" actualizada.')
            return redirect('habitos:detalle_receta', pk=receta.pk)
    else:
        form = RecetaSaludableForm(instance=receta)

    return render(request, 'habitos/receta_form.html', {
        'form': form,
        'receta': receta,
        'accion': 'Editar',
        'categorias': RecetaSaludable.CATEGORIA_CHOICES,
        'objetivos':  RecetaSaludable.OBJETIVO_CHOICES,
    })


# =============================================================
# CP-11: SEGUIMIENTO DE RUTINAS DE EJERCICIO
# =============================================================
@login_required
def mis_rutinas(request):
    """GET /habitos/mis-rutinas/ — Panel de rutinas del usuario."""
    from datetime import date, timedelta
    hoy = date.today()

    rutinas = RutinaFisica.objects.filter(activo=True)

    # Sesiones de los últimos 7 días
    hace_7 = hoy - timedelta(days=6)
    sesiones_semana = RegistroSesionRutina.objects.filter(
        usuario=request.user,
        fecha__gte=hace_7,
    ).order_by('-fecha')

    # Calcular racha (días consecutivos completados)
    racha = 0
    dia_check = hoy
    while True:
        completado_hoy = RegistroSesionRutina.objects.filter(
            usuario=request.user, fecha=dia_check, completado=True
        ).exists()
        if completado_hoy:
            racha += 1
            dia_check -= timedelta(days=1)
        else:
            break

    # Días de la última semana para el historial visual
    dias_semana = []
    for i in range(6, -1, -1):
        d = hoy - timedelta(days=i)
        sesion = RegistroSesionRutina.objects.filter(
            usuario=request.user, fecha=d
        ).first()
        dias_semana.append({
            'fecha': d,
            'dia': d.strftime('%a'),
            'sesion': sesion,
            'completado': sesion.completado if sesion else None,
        })

    return render(request, 'habitos/mis_rutinas.html', {
        'rutinas': rutinas,
        'sesiones_semana': sesiones_semana,
        'dias_semana': dias_semana,
        'racha': racha,
        'hoy': hoy,
    })


@login_required
@require_POST
def registrar_sesion(request):
    """POST /habitos/api/registrar-sesion/ — Guarda sesión de rutina."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        data = request.POST.dict()

    rutina_id      = data.get('rutina_id')
    fecha_str      = data.get('fecha', str(timezone.now().date()))
    duracion       = int(data.get('duracion_real_min', 0))
    completado     = data.get('completado', True)
    nivel_esfuerzo = int(data.get('nivel_esfuerzo', 3))
    notas          = data.get('notas', '')

    rutina = get_object_or_404(RutinaFisica, pk=rutina_id)

    from datetime import date as date_type
    try:
        from datetime import datetime
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        fecha = timezone.now().date()

    sesion, creada = RegistroSesionRutina.objects.update_or_create(
        usuario=request.user, rutina=rutina, fecha=fecha,
        defaults={
            'duracion_real_min': duracion,
            'completado': completado,
            'nivel_esfuerzo': nivel_esfuerzo,
            'notas': notas,
        }
    )

    return JsonResponse({
        'ok': True,
        'sesion_id': sesion.pk,
        'creada': creada,
        'completado': sesion.completado,
    })


# =============================================================
# CP-15: GRÁFICA DE SUEÑO SEMANAL
# =============================================================
@login_required
def grafica_sueno(request):
    """GET /habitos/sueno/ — Vista con la gráfica de sueño."""
    return render(request, 'habitos/grafica_sueno.html')


@login_required
def api_sueno_semanal(request):
    """GET /habitos/api/sueno-semanal/ — Datos JSON para la gráfica."""
    from datetime import date, timedelta
    hoy = date.today()

    DIAS_ES = ['Lun', 'Mar', 'Mié', 'Jue', 'Vie', 'Sáb', 'Dom']
    labels = []
    horas_lista = []

    for i in range(6, -1, -1):
        d = hoy - timedelta(days=i)
        labels.append(DIAS_ES[d.weekday()])
        registro = RegistroSueno.objects.filter(usuario=request.user, fecha=d).first()
        horas_lista.append(float(registro.horas) if registro else None)

    horas_validas = [h for h in horas_lista if h is not None]
    promedio = round(sum(horas_validas) / len(horas_validas), 1) if horas_validas else 0
    dias_optimos = sum(1 for h in horas_validas if 7 <= h <= 9)

    return JsonResponse({
        'labels': labels,
        'horas': horas_lista,
        'promedio': promedio,
        'recomendacion': 'Se recomienda dormir entre 7 y 9 horas para adultos jóvenes (OMS).',
        'dias_optimos': dias_optimos,
    })


@login_required
@require_POST
def registrar_sueno(request):
    """POST /habitos/api/registrar-sueno/ — Crea o actualiza RegistroSueno."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        data = request.POST.dict()

    fecha_str = data.get('fecha', str(timezone.now().date()))
    horas_raw = data.get('horas', '0')
    calidad   = int(data.get('calidad', 3))
    nota      = data.get('nota', '')

    try:
        from datetime import datetime
        fecha = datetime.strptime(fecha_str, '%Y-%m-%d').date()
        horas = float(horas_raw)
    except (ValueError, TypeError):
        return JsonResponse({'error': 'Datos inválidos.'}, status=400)

    if not (0 <= horas <= 24):
        return JsonResponse({'error': 'Las horas deben estar entre 0 y 24.'}, status=400)

    from decimal import Decimal
    registro, creado = RegistroSueno.objects.update_or_create(
        usuario=request.user,
        fecha=fecha,
        defaults={'horas': Decimal(str(horas)), 'calidad': calidad, 'nota': nota},
    )

    return JsonResponse({
        'ok': True,
        'horas': float(registro.horas),
        'es_optimo': registro.es_optimo,
        'categoria': registro.categoria_texto,
        'creado': creado,
    })


# =============================================================
# CP-12: NOTIFICACIONES PUSH
# =============================================================
@login_required
def configurar_notificaciones(request):
    """GET /habitos/notificaciones/ — Página de configuración de push."""
    suscripcion_activa = SuscripcionPush.objects.filter(
        usuario=request.user, activa=True
    ).exists()
    return render(request, 'habitos/configurar_notificaciones.html', {
        'suscripcion_activa': suscripcion_activa,
    })


@login_required
@require_POST
def guardar_suscripcion_push(request):
    """POST /habitos/api/guardar-suscripcion/ — Guarda endpoint de push."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'JSON inválido.'}, status=400)

    endpoint = data.get('endpoint', '')
    p256dh   = data.get('keys', {}).get('p256dh', '')
    auth_key = data.get('keys', {}).get('auth', '')

    if not all([endpoint, p256dh, auth_key]):
        return JsonResponse({'error': 'Faltan campos de suscripción.'}, status=400)

    # Desactivar suscripciones previas
    SuscripcionPush.objects.filter(usuario=request.user).update(activa=False)

    SuscripcionPush.objects.create(
        usuario=request.user,
        endpoint=endpoint,
        p256dh=p256dh,
        auth=auth_key,
        activa=True,
    )
    return JsonResponse({'ok': True, 'mensaje': 'Suscripción registrada correctamente.'})


# =============================================================
# CP-14: DASHBOARD DE PROGRESO
# =============================================================
@login_required
def dashboard_progreso(request):
    """GET /habitos/mi-progreso/ — Dashboard con métricas del usuario."""
    from datetime import date, timedelta
    from django.db.models import Avg, Count, Sum

    hoy = date.today()
    hace_30 = hoy - timedelta(days=29)
    hace_7  = hoy - timedelta(days=6)

    # ── IMC y seguimiento ────────────────────────────────────
    ultimo_seguimiento = SeguimientoSalud.objects.filter(
        usuario=request.user
    ).order_by('-fecha_evaluacion').first()

    seguimientos_30d = SeguimientoSalud.objects.filter(
        usuario=request.user,
        fecha_evaluacion__gte=hace_30
    ).order_by('fecha_evaluacion')

    # ── Sueño ────────────────────────────────────────────────
    registros_sueno = RegistroSueno.objects.filter(
        usuario=request.user,
        fecha__gte=hace_7
    ).order_by('fecha')
    promedio_sueno = registros_sueno.aggregate(p=Avg('horas'))['p'] or 0

    # ── Racha de hábitos ────────────────────────────────────
    racha = 0
    dia_check = hoy
    while True:
        if RegistroSesionRutina.objects.filter(
            usuario=request.user, fecha=dia_check, completado=True
        ).exists():
            racha += 1
            dia_check -= timedelta(days=1)
        else:
            break

    # ── Sesiones de ejercicio (últimas 4 semanas, por semana) ─
    sesiones_4s = []
    for i in range(3, -1, -1):
        ini = hoy - timedelta(weeks=i+1)
        fin = hoy - timedelta(weeks=i)
        cnt = RegistroSesionRutina.objects.filter(
            usuario=request.user, fecha__gte=ini, fecha__lt=fin, completado=True
        ).count()
        sesiones_4s.append({'label': f'Sem -{i+1}', 'count': cnt})

    # ── Actividad reciente ───────────────────────────────────
    actividad_reciente = list(
        RegistroSesionRutina.objects.filter(
            usuario=request.user
        ).order_by('-fecha_registro')[:5]
    )

    # Datos de evolución de peso para el gráfico
    pesos_labels = [str(s.fecha_evaluacion) for s in seguimientos_30d]
    pesos_data   = [float(s.peso_kg) for s in seguimientos_30d]

    return render(request, 'habitos/dashboard_progreso.html', {
        'ultimo_seguimiento':  ultimo_seguimiento,
        'promedio_sueno':      round(float(promedio_sueno), 1),
        'racha':               racha,
        'sesiones_4s':         sesiones_4s,
        'actividad_reciente':  actividad_reciente,
        'pesos_labels':        json.dumps(pesos_labels),
        'pesos_data':          json.dumps(pesos_data),
        'sesiones_labels':     json.dumps([s['label'] for s in sesiones_4s]),
        'sesiones_data':       json.dumps([s['count'] for s in sesiones_4s]),
    })


# ══════════════════════════════════════════════════════════════════════
# REPORTE MULTIMÓDULO DE HÁBITOS SALUDABLES Y SEGUIMIENTO DE SALUD
# ══════════════════════════════════════════════════════════════════════
@login_required
def reporte_habitos_view(request):
    """
    Reporte del Módulo de Hábitos Saludables:
    - Filtros de visualización: 7d (Últimos 7 días), 30d (Últimos 30 días), todos, rango personalizado.
    - Filtros adicionales: Número de ficha SENA, tipo/categoría de hábito registrado y aprendiz.
    - Exportación a Excel (CSV UTF-8 con BOM) e impresión PDF.
    """
    import csv
    from datetime import timedelta
    from django.core.paginator import Paginator
    from django.http import HttpResponse

    if not _verificar_admin_habitos(request):
        messages.error(request, 'No tienes permisos para acceder a la sección de reportes.')
        return redirect('habitos:inicio')

    hoy = timezone.localdate()
    qs = RegistroHabitoUsuario.objects.select_related('usuario', 'habito').order_by('-fecha')

    # 1. Filtro de Periodo / Rango de Fechas
    periodo = request.GET.get('periodo', 'todos').strip()
    fecha_inicio = request.GET.get('fecha_inicio', '').strip()
    fecha_fin = request.GET.get('fecha_fin', '').strip()

    if periodo == '7d':
        qs = qs.filter(fecha__gte=hoy - timedelta(days=7))
    elif periodo == '30d':
        qs = qs.filter(fecha__gte=hoy - timedelta(days=30))
    elif periodo == 'rango':
        if fecha_inicio:
            qs = qs.filter(fecha__gte=fecha_inicio)
        if fecha_fin:
            qs = qs.filter(fecha__lte=fecha_fin)

    # 2. Filtros adicionales (Ficha, Tipo de hábito, Aprendiz)
    ficha = request.GET.get('ficha', '').strip()
    tipo_habito = request.GET.get('tipo_habito', '').strip()
    aprendiz = request.GET.get('aprendiz', '').strip()

    if ficha:
        qs = qs.filter(usuario__ficha__icontains=ficha)

    if tipo_habito:
        qs = qs.filter(habito__categoria=tipo_habito)

    if aprendiz:
        qs = qs.filter(
            Q(usuario__first_name__icontains=aprendiz) |
            Q(usuario__last_name__icontains=aprendiz) |
            Q(usuario__numero_documento__icontains=aprendiz) |
            Q(usuario__username__icontains=aprendiz)
        )

    total_registros = qs.count()
    total_completados = qs.filter(completado=True).count()
    total_pendientes = total_registros - total_completados
    aprendices_activos = qs.values('usuario').distinct().count()

    # 3. Exportación CSV / Excel
    if request.GET.get('export') == 'csv':
        response = HttpResponse(content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = f'attachment; filename="reporte_habitos_sportmax_{hoy.strftime("%Y%m%d")}.csv"'
        response.write('\ufeff')
        writer = csv.writer(response, delimiter=';')
        writer.writerow([
            'Aprendiz / Usuario', 'Documento', 'Ficha SENA', 'Programa',
            'Hábito Registrado', 'Categoría', 'Fecha Registro', 'Estado', 'Nota Personal'
        ])
        for reg in qs:
            u = reg.usuario
            writer.writerow([
                u.get_full_name() or u.username,
                u.numero_documento,
                u.ficha or 'N/A',
                u.get_programa_formacion_display() if hasattr(u, 'get_programa_formacion_display') else u.programa_formacion,
                reg.habito.titulo,
                reg.habito.get_categoria_display(),
                reg.fecha.strftime('%d/%m/%Y') if reg.fecha else '',
                'Completado' if reg.completado else 'En progreso',
                reg.nota or '',
            ])
        return response

    # 4. Paginación
    paginator = Paginator(qs, 15)
    page_obj = paginator.get_page(request.GET.get('page'))

    context = {
        'page_obj': page_obj,
        'categorias_habito': HabitoSaludable.CATEGORIA_CHOICES,
        'filtros': {
            'periodo': periodo,
            'fecha_inicio': fecha_inicio,
            'fecha_fin': fecha_fin,
            'ficha': ficha,
            'tipo_habito': tipo_habito,
            'aprendiz': aprendiz,
        },
        'metricas': {
            'total_registros': total_registros,
            'total_completados': total_completados,
            'total_pendientes': total_pendientes,
            'aprendices_activos': aprendices_activos,
        }
    }
    return render(request, 'habitos/reporte_habitos.html', context)


# ══════════════════════════════════════════════════════════════════════
# PANEL DE GESTIÓN ADMINISTRATIVA DEL MÓDULO (SIN SALIR A DJANGO ADMIN)
# ══════════════════════════════════════════════════════════════════════
_SECCIONES_ADMIN = {
    'habitos': {
        'titulo': 'Gestión de Hábitos Saludables',
        'subtitulo': 'Crea, edita o activa las guías de hábitos visibles para los aprendices.',
        'singular': 'Hábito Saludable',
        'icono': 'fa-apple-alt',
        'model': HabitoSaludable,
        'form': HabitoSaludableForm,
        'permite_crear': True,
    },
    'rutinas': {
        'titulo': 'Gestión de Rutinas Físicas',
        'subtitulo': 'Administra los planes de entrenamiento por nivel y objetivo.',
        'singular': 'Rutina Física',
        'icono': 'fa-dumbbell',
        'model': RutinaFisica,
        'form': RutinaFisicaForm,
        'permite_crear': True,
    },
    'nutricion': {
        'titulo': 'Gestión de Pirámide Nutricional',
        'subtitulo': 'Administra los niveles, porciones e imágenes de los grupos alimenticios.',
        'singular': 'Grupo Nutricional',
        'icono': 'fa-utensils',
        'model': PiramideNutricional,
        'form': PiramideNutricionalForm,
        'permite_crear': True,
    },
    'materiales': {
        'titulo': 'Gestión de Materiales de Apoyo',
        'subtitulo': 'Administra documentos PDF, infografías y videos educativos de la biblioteca.',
        'singular': 'Material de Apoyo',
        'icono': 'fa-file-pdf',
        'model': MaterialApoyo,
        'form': MaterialApoyoForm,
        'permite_crear': True,
    },
    'seguimientos': {
        'titulo': 'Seguimientos de Salud de Aprendices',
        'subtitulo': 'Consulta las mediciones físicas, IMC, sueño e hidratación registradas por los aprendices.',
        'singular': 'Seguimiento de Salud',
        'icono': 'fa-notes-medical',
        'model': SeguimientoSalud,
        'form': SeguimientoSaludForm,
        'permite_crear': False,
    },
}


def _verificar_admin_habitos(request):
    return request.user.is_authenticated and (
        request.user.is_staff or request.user.is_superuser or getattr(request.user, 'rol', '') in ('admin', 'instructor')
    )


@login_required
def admin_gestion_modulo(request, seccion):
    """Vista unificada de gestión administrativa dentro del diseño de SportMax."""
    if not _verificar_admin_habitos(request):
        messages.error(request, 'No tienes permisos para acceder al panel de gestión.')
        return redirect('habitos:inicio')

    cfg = _SECCIONES_ADMIN.get(seccion)
    if not cfg:
        raise Http404('Sección de gestión no encontrada.')

    model = cfg['model']
    q = request.GET.get('q', '').strip()

    if seccion == 'seguimientos':
        items = model.objects.select_related('usuario').order_by('-fecha_evaluacion')
        if q:
            items = items.filter(
                Q(usuario__first_name__icontains=q) |
                Q(usuario__last_name__icontains=q) |
                Q(usuario__username__icontains=q) |
                Q(usuario__numero_documento__icontains=q) |
                Q(usuario__ficha__icontains=q)
            )
    elif seccion == 'nutricion':
        items = model.objects.all().order_by('nivel_piramide', 'nombre')
        if q:
            items = items.filter(Q(nombre__icontains=q) | Q(beneficios__icontains=q))
    elif seccion == 'rutinas':
        items = model.objects.all().order_by('nivel', 'nombre')
        if q:
            items = items.filter(Q(nombre__icontains=q) | Q(descripcion__icontains=q))
    else:
        items = model.objects.all().order_by('-id')
        if q:
            items = items.filter(Q(titulo__icontains=q) | Q(descripcion__icontains=q))

    ctx = {
        'seccion': seccion,
        'cfg': cfg,
        'secciones_menu': _SECCIONES_ADMIN,
        'items': items,
        'total_items': items.count(),
        'q': q,
        'modo': 'lista',
        'titulo_pagina': cfg['titulo'],
    }
    return render(request, 'habitos/admin_gestion.html', ctx)


@login_required
def admin_crear_item(request, seccion):
    """Formulario propio de SportMax para crear un registro del módulo."""
    if not _verificar_admin_habitos(request):
        messages.error(request, 'No tienes permisos para realizar esta acción.')
        return redirect('habitos:inicio')

    cfg = _SECCIONES_ADMIN.get(seccion)
    if not cfg or not cfg['permite_crear']:
        return redirect('habitos:admin_gestion', seccion=seccion if cfg else 'habitos')

    FormClass = cfg['form']
    if request.method == 'POST':
        form = FormClass(request.POST, request.FILES)
        if form.is_valid():
            obj = form.save()
            messages.success(request, f'✓ {cfg["singular"]} "{obj}" creado correctamente.')
            return redirect('habitos:admin_gestion', seccion=seccion)
    else:
        form = FormClass()

    ctx = {
        'seccion': seccion,
        'cfg': cfg,
        'secciones_menu': _SECCIONES_ADMIN,
        'form': form,
        'modo': 'form',
        'accion': 'Nuevo',
        'titulo_pagina': f'Nuevo {cfg["singular"]}',
    }
    return render(request, 'habitos/admin_gestion.html', ctx)


@login_required
def admin_editar_item(request, seccion, pk):
    """Formulario propio de SportMax para editar un registro del módulo."""
    if not _verificar_admin_habitos(request):
        messages.error(request, 'No tienes permisos para realizar esta acción.')
        return redirect('habitos:inicio')

    cfg = _SECCIONES_ADMIN.get(seccion)
    if not cfg:
        raise Http404('Sección no encontrada.')

    item = get_object_or_404(cfg['model'], pk=pk)
    FormClass = cfg['form']

    if request.method == 'POST':
        form = FormClass(request.POST, request.FILES, instance=item)
        if form.is_valid():
            obj = form.save()
            messages.success(request, f'✓ {cfg["singular"]} "{obj}" actualizado correctamente.')
            return redirect('habitos:admin_gestion', seccion=seccion)
    else:
        form = FormClass(instance=item)

    ctx = {
        'seccion': seccion,
        'cfg': cfg,
        'secciones_menu': _SECCIONES_ADMIN,
        'form': form,
        'item': item,
        'modo': 'form',
        'accion': 'Editar',
        'titulo_pagina': f'Editar {cfg["singular"]}',
    }
    return render(request, 'habitos/admin_gestion.html', ctx)


@login_required
@require_POST
def admin_eliminar_item(request, seccion, pk):
    """Elimina un registro desde el panel propio de SportMax."""
    if not _verificar_admin_habitos(request):
        messages.error(request, 'No tienes permisos para realizar esta acción.')
        return redirect('habitos:inicio')

    cfg = _SECCIONES_ADMIN.get(seccion)
    if not cfg:
        raise Http404('Sección no encontrada.')

    item = get_object_or_404(cfg['model'], pk=pk)
    nombre_item = str(item)
    item.delete()
    messages.success(request, f'✓ {cfg["singular"]} "{nombre_item}" eliminado correctamente.')
    return redirect('habitos:admin_gestion', seccion=seccion)

