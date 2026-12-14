from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.contrib import messages
from django.views.decorators.http import require_POST
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import JsonResponse
from django.db.models import Q
from django.core.exceptions import ValidationError
import re
from core.validators import (
    existe_nombre_duplicado, normalizar_espacios, validar_letras,
)
import random
from itertools import combinations
from .models import (
    TorneoInterfichas, EquipoInterfichas, Disciplina,
    JugadorEquipo, GrupoInterfichas, PartidoInterfichas, ResultadoTorneo
)


PAISES_TORNEO = [
    "Argentina", "Brasil", "Francia", "España", "Inglaterra",
    "Alemania", "Portugal", "Países Bajos", "Colombia", "Uruguay",
    "Canadá", "Bélgica", "Noruega", "Japón", "Estados Unidos",
    "México",
]

PROGRAMAS_GLOBALES = [
    "Tecnología en Sistemas",
    "Administración de Empresas",
    "Contabilidad y Finanzas",
    "Diseño Gráfico",
    "Mecatrónica",
    "Salud Ocupacional",
    "Otro",
]

PUNTOS_TARJETA_AMARILLA = 1
PUNTOS_TARJETA_ROJA = 3


from core.security.file_upload import validate_uploaded_file
from core.security.sanitizers import strip_dangerous_patterns
from functools import wraps
from django.core.exceptions import PermissionDenied
import threading


def es_admin(user):
    return user.is_authenticated and (user.is_staff or user.is_superuser or getattr(user, 'rol', '') in ['admin', 'instructor'])


def solo_admin(view_func):
    @wraps(view_func)
    def _wrapped_view(request, *args, **kwargs):
        if not (request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser or getattr(request.user, 'rol', '') in ['admin', 'instructor'])):
            raise PermissionDenied("Acceso denegado. Se requieren permisos de administración o instructor.")
        return view_func(request, *args, **kwargs)
    return _wrapped_view


def _calcular_tabla(grupo):
    # Juego limpio: una amarilla suma 1 punto disciplinario y una roja 3.
    # En un empate de puntos, el equipo con menos puntos disciplinarios queda arriba.
    equipos = grupo.equipos.all()
    # 1 sola consulta SQL precargando equipos locales y visitantes para eliminar el problema N+1
    partidos_jugados = grupo.partidos.filter(jugado=True).select_related('equipo_local', 'equipo_visitante')

    stats_map = {
        eq.pk: {
            'equipo': eq,
            'pj': 0, 'pg': 0, 'pe': 0, 'pp': 0, 'fp': 0,
            'gf': 0, 'gc': 0, 'dg': 0, 'pts': 0
        }
        for eq in equipos
    }

    for p in partidos_jugados:
        local_id = p.equipo_local_id
        visit_id = p.equipo_visitante_id

        if local_id in stats_map:
            st = stats_map[local_id]
            st['pj'] += 1
            st['gf'] += p.goles_local or 0
            st['gc'] += p.goles_visitante or 0
            st['fp'] += (p.tarjetas_amarillas_local or 0) * PUNTOS_TARJETA_AMARILLA
            st['fp'] += (p.tarjetas_rojas_local or 0) * PUNTOS_TARJETA_ROJA
            if (p.goles_local or 0) > (p.goles_visitante or 0):
                st['pg'] += 1
                st['pts'] += 3
            elif (p.goles_local or 0) == (p.goles_visitante or 0):
                st['pe'] += 1
                st['pts'] += 1
            else:
                st['pp'] += 1

        if visit_id in stats_map:
            st = stats_map[visit_id]
            st['pj'] += 1
            st['gf'] += p.goles_visitante or 0
            st['gc'] += p.goles_local or 0
            st['fp'] += (p.tarjetas_amarillas_visitante or 0) * PUNTOS_TARJETA_AMARILLA
            st['fp'] += (p.tarjetas_rojas_visitante or 0) * PUNTOS_TARJETA_ROJA
            if (p.goles_visitante or 0) > (p.goles_local or 0):
                st['pg'] += 1
                st['pts'] += 3
            elif (p.goles_local or 0) == (p.goles_visitante or 0):
                st['pe'] += 1
                st['pts'] += 1
            else:
                st['pp'] += 1

    for st in stats_map.values():
        st['dg'] = st['gf'] - st['gc']

    tabla = list(stats_map.values())
    tabla.sort(key=lambda x: (-x['pts'], x['fp'], -x['dg'], -x['gf']))
    return tabla


def _orden_reclasificacion(fila):
    """Desempata por puntos, juego limpio y diferencia de gol."""
    return (-fila['pts'], fila['fp'], -fila['dg'], -fila['gf'],
            fila['equipo'].nombre_equipo.casefold())


def _obtener_clasificados_reclasificacion(grupos):
    """Proyecta los dos primeros de cada grupo y completa hasta ocho con los
    mejores terceros. Para tres grupos, clasifica exactamente seis + dos.
    """
    tablas = []
    for grupo in grupos:
        tabla = _calcular_tabla(grupo)
        tablas.append((grupo, tabla))
    primeros = []
    segundos = []
    terceros = []
    for grupo, tabla in tablas:
        for posicion, fila in enumerate(tabla[:2], start=1):
            clasificado = {
                **fila, 'grupo': grupo.nombre_grupo,
                'posicion_grupo': posicion,
                'etiqueta_clasificacion': (
                    f'Ganador del grupo {grupo.nombre_grupo}' if posicion == 1
                    else f'Segundo del grupo {grupo.nombre_grupo}'
                ),
            }
            (primeros if posicion == 1 else segundos).append(clasificado)
        if len(tabla) >= 3:
            terceros.append({
                **tabla[2], 'grupo': grupo.nombre_grupo,
                'posicion_grupo': 3,
                'etiqueta_clasificacion': f'Tercer lugar del grupo {grupo.nombre_grupo}',
            })

    primeros.sort(key=_orden_reclasificacion)
    segundos.sort(key=_orden_reclasificacion)
    terceros.sort(key=_orden_reclasificacion)
    seleccionados = primeros[:3] + segundos[:3]
    cupos_terceros = max(0, min(2, 8 - len(seleccionados)))
    seleccionados.extend(terceros[:cupos_terceros])

    for numero, fila in enumerate(seleccionados, start=1):
        fila['numero_reclasificacion'] = numero
        if numero == 7 and fila['posicion_grupo'] == 3:
            fila['etiqueta_clasificacion'] = 'Primer mejor tercero'
        elif numero == 8 and fila['posicion_grupo'] == 3:
            fila['etiqueta_clasificacion'] = 'Segundo mejor tercero'
        elif not fila['etiqueta_clasificacion']:
            fila['etiqueta_clasificacion'] = f'Clasificado {numero}'
    return seleccionados


def _ficha_duplicada(torneo, ficha, excluir_equipo_id=None):
    qs = EquipoInterfichas.objects.filter(torneo=torneo, ficha=ficha.strip())
    if excluir_equipo_id:
        qs = qs.exclude(pk=excluir_equipo_id)
    return qs.exists()


def _reordenar_partidos_con_descanso(partidos_lista):
    """
    Algoritmo para ordenar partidos evitando que un equipo juegue de forma consecutiva.
    """
    if not partidos_lista:
        return []

    resultado = []
    # Mezclamos inicialmente para que no tengan siempre un patrón fijo de combinaciones
    random.shuffle(partidos_lista)

    partidos_restantes = partidos_lista.copy()

    # Insertar el primer partido de manera segura
    resultado.append(partidos_restantes.pop(0))

    intentos_fallidos = 0
    max_intentos = len(partidos_lista) * 2

    while partidos_restantes and intentos_fallidos < max_intentos:
        ultimo_partido = resultado[-1]
        equipos_ultimo_partido = {
            ultimo_partido['local'].pk, ultimo_partido['visitante'].pk}

        encontrado = False
        for i, partido in enumerate(partidos_restantes):
            # Comprobamos si el partido no comparte equipos con el último que se jugó
            if partido['local'].pk not in equipos_ultimo_partido and partido['visitante'].pk not in equipos_ultimo_partido:
                resultado.append(partidos_restantes.pop(i))
                encontrado = True
                break


        if not encontrado:
            # Si no hay ningún partido ideal disponible, sacamos uno de los restantes al azar
            # para evitar bucles infinitos en grupos muy pequeños
            resultado.append(partidos_restantes.pop(0))
            intentos_fallidos += 1

    return resultado


from django.core.mail import send_mail
from django.conf import settings


def enviar_notificacion_partido(partido, tipo_evento='programacion'):
    """
    Envía notificaciones por correo electrónico en un hilo en segundo plano (daemon thread)
    para evitar cualquier bloqueo en la respuesta de la solicitud HTTP.
    """
    def _envio_background():
        try:
            destinatarios = set()

            if partido.equipo_local and partido.equipo_local.usuario_registra and partido.equipo_local.usuario_registra.email:
                destinatarios.add(partido.equipo_local.usuario_registra.email)

            if partido.equipo_visitante and partido.equipo_visitante.usuario_registra and partido.equipo_visitante.usuario_registra.email:
                destinatarios.add(partido.equipo_visitante.usuario_registra.email)

            if not destinatarios:
                return

            disciplina_nombre = partido.torneo.disciplina.nombre_disciplina if (partido.torneo and partido.torneo.disciplina) else "Deporte"
            fase_label = partido.get_fase_display() if hasattr(partido, 'get_fase_display') else partido.fase
            fecha_str = partido.fecha_partido.strftime('%d/%m/%Y') if partido.fecha_partido else "Por confirmar"
            hora_str = partido.hora_partido.strftime('%H:%M') if partido.hora_partido else "Por confirmar"
            lugar_str = partido.torneo.lugar if partido.torneo else "Sede SENA"

            if tipo_evento == 'resultado':
                asunto = f"⚽ Resultado del Partido: {partido.equipo_local.nombre_equipo} ({partido.goles_local}) vs ({partido.goles_visitante}) {partido.equipo_visitante.nombre_equipo}"
                mensaje = (
                    f"¡Hola! Se ha registrado el resultado de tu partido en el SENA:\n\n"
                    f"🏆 Torneo: {partido.torneo.nombre_torneo} ({disciplina_nombre})\n"
                    f"⚔️ Encuentro: {partido.equipo_local.nombre_equipo} {partido.goles_local} - {partido.goles_visitante} {partido.equipo_visitante.nombre_equipo}\n"
                    f"📌 Fase: {fase_label}\n\n"
                    f"Ingresa a la plataforma para consultar la tabla de posiciones actualizada."
                )
            else:
                asunto = f"🏆 Próximo Partido: {partido.equipo_local.nombre_equipo} vs {partido.equipo_visitante.nombre_equipo}"
                mensaje = (
                    f"¡Hola! Te informamos que tu equipo tiene un partido programado en el SENA:\n\n"
                    f"🏆 Torneo: {partido.torneo.nombre_torneo} ({disciplina_nombre})\n"
                    f"⚔️ Encuentro: {partido.equipo_local.nombre_equipo} VS {partido.equipo_visitante.nombre_equipo}\n"
                    f"📌 Fase: {fase_label}\n"
                    f"📅 Fecha: {fecha_str}\n"
                    f"⏰ Hora: {hora_str}\n"
                    f"📍 Lugar: {lugar_str}\n\n"
                    f"Por favor preséntate con tu plantilla de jugadores. ¡Muchos éxitos!"
                )

            from_email = getattr(settings, 'DEFAULT_FROM_EMAIL', 'kevinvargaskng@gmail.com')
            send_mail(
                subject=asunto,
                message=mensaje,
                from_email=from_email,
                recipient_list=list(destinatarios),
                fail_silently=True
            )
        except Exception:
            pass

    threading.Thread(target=_envio_background, daemon=True).start()


@login_required
def interfichas_list(request):
    admin = es_admin(request.user)

    todos_equipos_qs = EquipoInterfichas.objects.select_related(
        'torneo', 'disciplina'
    ).prefetch_related('jugadores').all()

    grupos_rel = GrupoInterfichas.objects.prefetch_related('equipos').all()
    equipo_grupo_map = {}
    for g in grupos_rel:
        for eq in g.equipos.all():
            equipo_grupo_map[eq.pk] = g.nombre_grupo

    todos_equipos_list = list(todos_equipos_qs)
    for eq in todos_equipos_list:
        eq.nombre_grupo = equipo_grupo_map.get(eq.pk, '')

    # Agrupar los equipos por Grupo para la visualización en bloques
    grupos_dict = {}
    for eq in todos_equipos_list:
        g_nombre = f"Grupo {eq.nombre_grupo}" if eq.nombre_grupo else "Sin Grupo Asignado"
        if g_nombre not in grupos_dict:
            grupos_dict[g_nombre] = []
        grupos_dict[g_nombre].append(eq)

    grupos_ordenados = []
    for g_nombre in sorted(grupos_dict.keys(), key=lambda x: (x == "Sin Grupo Asignado", x)):
        grupos_ordenados.append({
            'nombre_grupo': g_nombre,
            'equipos': grupos_dict[g_nombre],
            'total': len(grupos_dict[g_nombre])
        })

    if admin:
        torneos = TorneoInterfichas.objects.all().order_by('-fecha_torneo_fichas')
        equipos = todos_equipos_list
        disciplinas = Disciplina.objects.all().order_by('nombre_disciplina')
    else:
        torneos = TorneoInterfichas.objects.exclude(
            estado='cerrado').order_by('-fecha_torneo_fichas')
        equipos = todos_equipos_list
        disciplinas = Disciplina.objects.none()

    if request.method == 'POST':
        accion = request.POST.get('accion_tipo', '').strip()

        if not admin and accion in ('crear_disciplina_unica', 'crear_torneo'):
            messages.error(
                request, 'No tienes permisos para realizar esta acción.')
            return redirect('interfichas')

        if accion == 'crear_disciplina_unica':
            nombre_disc = normalizar_espacios(request.POST.get('nombre_disciplina', ''))
            tipo_marcador = request.POST.get('tipo_marcador', 'goles').strip()
            if nombre_disc:
                if existe_nombre_duplicado(Disciplina.objects.all(), 'nombre_disciplina', nombre_disc):
                    messages.info(request, f"La disciplina '{nombre_disc}' ya existe.")
                else:
                    Disciplina.objects.create(
                        nombre_disciplina=nombre_disc,
                        tipo_marcador=tipo_marcador,
                    )
                    messages.success(
                        request, f"Disciplina '{nombre_disc}' creada.")
            return redirect('interfichas')

        elif accion == 'crear_torneo':
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json'
            id_disc = request.POST.get('disciplina_id', '').strip()
            if not id_disc:
                msg = "Debes seleccionar una disciplina."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'disciplina_id': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')
            try:
                disc_obj = Disciplina.objects.get(pk=int(id_disc))
            except (ValueError, TypeError, Disciplina.DoesNotExist):
                msg = "La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'disciplina_id': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            nombre_torneo = request.POST.get('nombre', '').strip()
            if not nombre_torneo or len(nombre_torneo) < 2 or len(nombre_torneo) > 100:
                msg = "El nombre del torneo es obligatorio y debe tener entre 2 y 100 caracteres."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'nombre': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            lugar_torneo = request.POST.get('lugar', '').strip()
            if not lugar_torneo or len(lugar_torneo) < 2 or len(lugar_torneo) > 100:
                msg = "El lugar del torneo es obligatorio y debe tener entre 2 y 100 caracteres."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'lugar': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            fecha_str = request.POST.get('fecha')
            if fecha_str:
                from datetime import datetime as dt_class
                from django.utils import timezone as django_timezone
                try:
                    fecha_val = dt_class.strptime(fecha_str, '%Y-%m-%d').date()
                    if fecha_val < django_timezone.localdate():
                        msg = "La fecha del torneo no puede ser de días anteriores."
                        if is_ajax:
                            return JsonResponse({'status': 'error', 'message': msg, 'errors': {'fecha': msg}}, status=400)
                        messages.error(request, msg)
                        return redirect('interfichas')
                except Exception:
                    msg = "Fecha de torneo inválida."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg, 'errors': {'fecha': msg}}, status=400)
                    messages.error(request, msg)
                    return redirect('interfichas')
            else:
                msg = "La fecha del torneo es obligatoria."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'fecha': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            estado_torneo = request.POST.get('estado', 'activo').strip() or 'activo'
            horario_torneo = request.POST.get('horario', '08:00').strip() or '08:00'
            torneo_nuevo = TorneoInterfichas.objects.create(
                nombre_torneo=nombre_torneo,
                fecha_torneo_fichas=fecha_val,
                horario_torneo_fichas=horario_torneo,
                lugar=lugar_torneo,
                disciplina=disc_obj,
                estado=estado_torneo
            )
            if is_ajax:
                return JsonResponse({
                    'status': 'success',
                    'message': 'Torneo programado correctamente.',
                    'torneo_id': torneo_nuevo.pk,
                    'nombre': torneo_nuevo.nombre_torneo,
                    'fecha': str(torneo_nuevo.fecha_torneo_fichas),
                    'horario': str(torneo_nuevo.horario_torneo_fichas),
                    'estado': torneo_nuevo.estado
                }, status=201)
            messages.success(request, "Torneo programado correctamente.")
            return redirect('interfichas')

        elif accion == 'inscribir_equipo':
            import re
            is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json'
            torneo_id = (
                request.POST.get('torneo_id', '').strip()
                or request.POST.get('torneo_id_sel', '').strip()
            )
            if not torneo_id:
                msg = "Debes seleccionar un torneo."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'torneo_id': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')
            try:
                torneo_obj = TorneoInterfichas.objects.get(pk=int(torneo_id))
            except (ValueError, TypeError, TorneoInterfichas.DoesNotExist):
                msg = "La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'torneo_id': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            if torneo_obj.estado == 'cerrado' and not admin:
                msg = "Este torneo ya está cerrado."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'torneo': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            ficha = request.POST.get('ficha', '').strip()
            if not ficha:
                msg = "La ficha del capitán es obligatoria."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'ficha': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            # Validar que la ficha sea numérica y tenga exactamente 7 dígitos
            if not re.match(r'^\d{7}$', ficha):
                msg = "La ficha debe contener exactamente 7 dígitos numéricos."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'ficha': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            ficha_int = int(ficha)

            if _ficha_duplicada(torneo_obj, ficha):
                msg = f"La ficha '{ficha}' ya está inscrita en el torneo '{torneo_obj.nombre_torneo}'. Cada capitán solo puede inscribir un equipo por torneo."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'ficha': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            raw_capitan = request.POST.get('capitan', '').strip()
            if not raw_capitan or len(raw_capitan) < 2 or len(raw_capitan) > 100:
                msg = "El nombre del capitán es obligatorio y debe tener entre 2 y 100 caracteres."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'capitan': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            try:
                capitan = validar_letras(normalizar_espacios(raw_capitan))
            except ValidationError:
                msg = "El nombre del capitán solo puede contener letras y espacios."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'capitan': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            # Determinar si la disciplina es Fútbol o Fútsal (formato mundial)
            disc_nombre = torneo_obj.disciplina.nombre_disciplina.lower() if torneo_obj.disciplina else ""
            es_mundial = "fútbol" in disc_nombre or "futbol" in disc_nombre or "futsal" in disc_nombre

            if es_mundial:
                nombre_equipo = ""
                for pais in PAISES_TORNEO:
                    if not existe_nombre_duplicado(
                        torneo_obj.equipos.all(), 'nombre_equipo', pais,
                    ):
                        nombre_equipo = pais
                        break
                if not nombre_equipo:
                    consecutivo = torneo_obj.equipos.count() + 1
                    nombre_equipo = f"Equipo {consecutivo}"
                    while existe_nombre_duplicado(
                        torneo_obj.equipos.all(), 'nombre_equipo', nombre_equipo,
                    ):
                        consecutivo += 1
                        nombre_equipo = f"Equipo {consecutivo}"
            else:
                nombre_equipo = request.POST.get('nombre_equipo', '').strip()
                if not nombre_equipo:
                    consecutivo = torneo_obj.equipos.count() + 1
                    nombre_equipo = f"Equipo {consecutivo}"
                    while existe_nombre_duplicado(
                        torneo_obj.equipos.all(), 'nombre_equipo', nombre_equipo,
                    ):
                        consecutivo += 1
                        nombre_equipo = f"Equipo {consecutivo}"

            if len(nombre_equipo) > 100:
                msg = "El nombre del equipo no puede superar 100 caracteres."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'nombre_equipo': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')
            if not re.fullmatch(r'[A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ]+(?:[ -][A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ]+)*', nombre_equipo):
                msg = "El nombre del equipo solo puede contener letras, números, espacios y guiones."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'nombre_equipo': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            nombre_equipo = normalizar_espacios(nombre_equipo)
            if existe_nombre_duplicado(
                torneo_obj.equipos.all(), 'nombre_equipo', nombre_equipo,
            ):
                msg = 'Ya hay un equipo con ese nombre en este torneo. Elige otro nombre.'
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'nombre_equipo': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

            nombres_jugadores = request.POST.getlist('jugadores[]')
            documentos_jugadores = request.POST.getlist('documentos[]')
            fichas_jugadores = request.POST.getlist('fichas_jugadores[]')
            programas_jugadores = request.POST.getlist('programas_jugadores[]')
            for idx, nombre in enumerate(nombres_jugadores):
                if not nombre.strip():
                    continue
                try:
                    nombres_jugadores[idx] = validar_letras(normalizar_espacios(nombre))
                except ValidationError:
                    msg = f"El nombre del jugador {idx + 1} solo puede contener letras y espacios."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg, 'errors': {'jugadores': msg}}, status=400)
                    messages.error(request, msg)
                    return redirect('interfichas')
                documento = documentos_jugadores[idx].strip() if idx < len(documentos_jugadores) else ''
                if documento and not re.fullmatch(r'\d{6,10}', documento):
                    msg = f"El documento del jugador {idx + 1} debe tener entre 6 y 10 dígitos."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg, 'errors': {'documentos': msg}}, status=400)
                    messages.error(request, msg)
                    return redirect('interfichas')

            nuevo_equipo = EquipoInterfichas.objects.create(
                torneo=torneo_obj,
                nombre_equipo=nombre_equipo,
                capitan=capitan,
                ficha=ficha_int,
                programa=request.POST.get('programa', '').strip()[:150],
                disciplina=torneo_obj.disciplina,
                usuario_registra=request.user,
                escudo=request.FILES.get('escudo')
            )

            # Guardar jugadores con documento, ficha, programa y consentimiento
            for idx, nombre in enumerate(nombres_jugadores):
                if nombre.strip():
                    doc = documentos_jugadores[idx].strip() if idx < len(documentos_jugadores) else ''
                    f_jug = fichas_jugadores[idx].strip() if idx < len(fichas_jugadores) else ''
                    if not f_jug:
                        f_jug = str(ficha_int)
                    p_jug = programas_jugadores[idx].strip() if idx < len(programas_jugadores) else ''
                    if not p_jug:
                        p_jug = nuevo_equipo.programa

                    jugador = JugadorEquipo.objects.create(
                        nombre_completo=nombre.strip(),
                        numero_documento=doc,
                        ficha=f_jug,
                        programa=p_jug,
                        equipo=nuevo_equipo
                    )

                    # Consentimiento informado individual
                    consent_key = f'consentimiento_{idx}'
                    consent_file = request.FILES.get(consent_key)
                    if consent_file:
                        jugador.consentimiento_informado = consent_file
                        jugador.save()

            messages.success(
                request,
                f"✅ Equipo '{nuevo_equipo.nombre_equipo}' inscrito exitosamente "
                f"en '{torneo_obj.nombre_torneo}'."
            )
            return redirect('interfichas')

    mis_equipos = []
    mis_partidos = PartidoInterfichas.objects.none()
    torneos_disponibles = torneos
    total_equipos_inscritos = sum(t.equipos.count() for t in torneos)

    if not admin:
        mis_equipos_qs = (
            EquipoInterfichas.objects
            .filter(usuario_registra=request.user)
            .select_related('torneo', 'torneo__disciplina')
            .prefetch_related('jugadores')
        )
        mis_equipos = list(mis_equipos_qs)
        for eq in mis_equipos:
            eq.mi_grupo = equipo_grupo_map.get(eq.pk, '')

        mis_partidos = (
            PartidoInterfichas.objects
            .filter(
                Q(equipo_local__in=mis_equipos_qs) | Q(
                    equipo_visitante__in=mis_equipos_qs)
            )
            .select_related('equipo_local', 'equipo_visitante', 'torneo')
            .order_by('fecha_partido', 'hora_partido', 'id')
        )

        torneos_con_equipo = mis_equipos_qs.values_list('torneo_id', flat=True)
        torneos_disponibles = torneos.exclude(pk__in=torneos_con_equipo)

    context = {
        'torneos':             torneos,
        'equipos':             equipos,
        'todos_equipos':       todos_equipos_list,
        'grupos_ordenados':    grupos_ordenados,
        'disciplinas':         disciplinas,
        'es_admin':            admin,
        'mis_equipos':         mis_equipos,
        'mis_partidos':        mis_partidos,
        'torneos_disponibles': torneos_disponibles,
        'total_equipos_inscritos': total_equipos_inscritos,
    }
    return render(request, 'interfichas/interfichas.html', context)


@solo_admin
@require_POST
def eliminar_torneo(request, id):
    torneo = get_object_or_404(TorneoInterfichas, codigo_torneo_fichas=id)
    nombre = torneo.nombre_torneo
    torneo.delete()
    messages.warning(request, f"Torneo '{nombre}' eliminado.")
    return redirect('interfichas')


@solo_admin
def editar_torneo(request, id):
    torneo = get_object_or_404(TorneoInterfichas, codigo_torneo_fichas=id)

    if request.method == 'POST':
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest' or request.GET.get('format') == 'json'
        nombre = request.POST.get('nombre', torneo.nombre_torneo).strip()
        lugar = request.POST.get('lugar', torneo.lugar).strip()

        if not nombre or len(nombre) < 2 or len(nombre) > 100:
            msg = "El nombre del torneo debe tener entre 2 y 100 caracteres."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg, 'errors': {'nombre': msg}}, status=400)
            messages.error(request, msg)
            return redirect('interfichas')

        if not lugar or len(lugar) < 2 or len(lugar) > 100:
            msg = "El lugar del torneo debe tener entre 2 y 100 caracteres."
            if is_ajax:
                return JsonResponse({'status': 'error', 'message': msg, 'errors': {'lugar': msg}}, status=400)
            messages.error(request, msg)
            return redirect('interfichas')

        torneo.nombre_torneo = nombre
        torneo.lugar = lugar
        
        fecha_str = request.POST.get('fecha')
        if fecha_str:
            from datetime import datetime as dt_class
            from django.utils import timezone as django_timezone
            try:
                fecha_val = dt_class.strptime(fecha_str, '%Y-%m-%d').date()
                if fecha_val < django_timezone.localdate():
                    msg = "La fecha del torneo no puede ser de días anteriores."
                    if is_ajax:
                        return JsonResponse({'status': 'error', 'message': msg, 'errors': {'fecha': msg}}, status=400)
                    messages.error(request, msg)
                    return redirect('interfichas')
                torneo.fecha_torneo_fichas = fecha_val
            except Exception:
                msg = "Fecha de torneo inválida."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'fecha': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')

        id_disc = request.POST.get('disciplina_id', '').strip()
        if id_disc:
            try:
                torneo.disciplina = Disciplina.objects.get(pk=int(id_disc))
            except (ValueError, TypeError, Disciplina.DoesNotExist):
                msg = "La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista."
                if is_ajax:
                    return JsonResponse({'status': 'error', 'message': msg, 'errors': {'disciplina_id': msg}}, status=400)
                messages.error(request, msg)
                return redirect('interfichas')
        torneo.save()
        if is_ajax:
            return JsonResponse({'status': 'success', 'message': "Torneo actualizado correctamente."})
        messages.success(request, "Torneo actualizado correctamente.")
        return redirect('interfichas')

    return JsonResponse({
        'nombre':        torneo.nombre_torneo,
        'lugar':         torneo.lugar,
        'fecha':         torneo.fecha_torneo_fichas.strftime('%Y-%m-%d'),
        'disciplina_id': torneo.disciplina_id or '',
    })


@solo_admin
def gestionar_torneo(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    grupos = torneo.grupos.prefetch_related('equipos', 'partidos').all()
    equipos_total = torneo.equipos.all()

    grupos_con_tabla = []
    for g in grupos:
        tabla = _calcular_tabla(g)
        partidos = g.partidos.filter(fase='grupo').select_related(
            'equipo_local', 'equipo_visitante'
        ).order_by('fecha_partido', 'id')
        grupos_con_tabla.append(
            {'grupo': g, 'tabla': tabla, 'partidos': partidos})

    partidos_cuartos = torneo.partidos.filter(
        fase='cuartos').select_related('equipo_local', 'equipo_visitante')
    partidos_semifinal = torneo.partidos.filter(
        fase='semifinal').select_related('equipo_local', 'equipo_visitante')
    partidos_final = torneo.partidos.filter(
        fase='final').select_related('equipo_local', 'equipo_visitante')
    partidos_tercer_puesto = torneo.partidos.filter(
        fase='tercer_puesto').select_related('equipo_local', 'equipo_visitante')
    clasificados_reclasificacion = _obtener_clasificados_reclasificacion(grupos)

    fase_actual = 'inscripcion'
    if grupos.exists():
        fase_actual = 'grupos'
        pg_total = PartidoInterfichas.objects.filter(
            torneo=torneo, fase='grupo')
        if pg_total.exists() and not pg_total.filter(jugado=False).exists():
            fase_actual = 'cuartos' if not partidos_cuartos.exists() else 'cuartos_activos'

    if partidos_cuartos.exists() and not partidos_cuartos.filter(jugado=False).exists():
        fase_actual = 'semifinal' if not partidos_semifinal.exists() else 'semifinal_activos'

    if partidos_semifinal.exists() and not partidos_semifinal.filter(jugado=False).exists():
        fase_actual = 'final' if not partidos_final.exists() else 'final_activa'

    if (partidos_final.exists() and not partidos_final.filter(jugado=False).exists()
            and (not partidos_tercer_puesto.exists()
                 or not partidos_tercer_puesto.filter(jugado=False).exists())):
        fase_actual = 'terminado'

    tipo_marcador = torneo.disciplina.tipo_marcador if torneo.disciplina else 'goles'

    num_eq = equipos_total.count()

    # Opciones de número de grupos: de 1 hasta min(8, num_eq // 2)
    max_grupos_posibles = min(8, num_eq // 2) if num_eq >= 2 else 1
    num_grupos_opciones = list(range(1, max_grupos_posibles + 1))

    # Para re-sorteo manual: usar grupos actuales o máximo posible
    letras = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
    num_grupos_actuales = grupos.count() if grupos.exists() else min(4, num_eq // 4)
    grupos_manual_range = [{'letra': letras[i]}
                           for i in range(min(8, max_grupos_posibles))]

    context = {
        'torneo':              torneo,
        'equipos_total':       equipos_total,
        'grupos_con_tabla':    grupos_con_tabla,
        'partidos_cuartos':    partidos_cuartos,
        'partidos_semifinal':  partidos_semifinal,
        'partidos_final':      partidos_final,
        'partidos_tercer_puesto': partidos_tercer_puesto,
        'clasificados_reclasificacion': clasificados_reclasificacion,
        'fase_actual':         fase_actual,
        'num_equipos':         num_eq,
        'tipo_marcador':       tipo_marcador,
        'PAISES_TORNEO':       PAISES_TORNEO,
        'PROGRAMAS_GLOBALES':  PROGRAMAS_GLOBALES,
        # Configurador de grupos
        'num_grupos_opciones': num_grupos_opciones,
        'grupos_manual_range': grupos_manual_range,
    }
    return render(request, 'interfichas/gestion/gestionar_torneo.html', context)


@solo_admin
@require_POST
def generar_grupos(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    torneo.grupos.all().delete()
    PartidoInterfichas.objects.filter(torneo=torneo).delete()

    equipos = list(torneo.equipos.all())
    random.shuffle(equipos)

    # Leer configuración del POST
    try:
        num_grupos = int(request.POST.get('num_grupos', 0))
        eq_por_grupo = int(request.POST.get('equipos_por_grupo', 0))
    except ValueError:
        num_grupos = eq_por_grupo = 0

    # Fallback automático si los parámetros no son válidos
    if num_grupos < 1 or eq_por_grupo < 2:
        eq_por_grupo = 4
        num_grupos = min(4, len(equipos) // 4)

    necesarios = num_grupos * eq_por_grupo
    if len(equipos) < necesarios:
        messages.error(
            request,
            f"Se necesitan al menos {necesarios} equipos para {num_grupos} grupo(s) "
            f"de {eq_por_grupo} equipos. Actualmente hay {len(equipos)}."
        )
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    letras = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
    grupos_list = []

    for i in range(num_grupos):
        g = GrupoInterfichas.objects.create(
            torneo=torneo, nombre_grupo=letras[i])
        eq_grupo = equipos[i * eq_por_grupo:(i + 1) * eq_por_grupo]
        g.equipos.set(eq_grupo)
        grupos_list.append((g, eq_grupo))

    # Recopilar todos los partidos generados en los grupos
    partidos_temporales = []
    for g, eq_grupo in grupos_list:
        for local, visitante in combinations(eq_grupo, 2):
            partidos_temporales.append({
                'grupo': g,
                'local': local,
                'visitante': visitante
            })

    # Aplicamos el filtro de descanso inteligente
    partidos_ordenados = _reordenar_partidos_con_descanso(partidos_temporales)

    # Guardamos en la base de datos con el nuevo orden distribuido
    for p in partidos_ordenados:
        PartidoInterfichas.objects.create(
            torneo=torneo, grupo=p['grupo'], fase='grupo',
            equipo_local=p['local'], equipo_visitante=p['visitante']
        )

    messages.success(
        request,
        f"¡{num_grupos} grupo(s) de {eq_por_grupo} equipos generados con partidos alternados correctamente!"
    )
    return redirect('gestionar_torneo', torneo_id=torneo_id)


@solo_admin
@require_POST
def generar_grupos_manual(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    torneo.grupos.all().delete()
    PartidoInterfichas.objects.filter(torneo=torneo).delete()

    try:
        eq_por_grupo = int(request.POST.get('equipos_por_grupo', 4))
    except ValueError:
        eq_por_grupo = 4

    letras = ['A', 'B', 'C', 'D', 'E', 'F', 'G', 'H']
    grupos_creados = []
    equipos_usados = set()

    for letra in letras:
        ids = [v for v in request.POST.getlist(
            f'grupo_{letra}[]') if v.strip()]
        if not ids:
            continue

        if len(ids) != eq_por_grupo:
            messages.error(
                request,
                f"El Grupo {letra} necesita exactamente {eq_por_grupo} equipo(s). "
                f"Tiene {len(ids)}."
            )
            return redirect('gestionar_torneo', torneo_id=torneo_id)

        for eid in ids:
            if eid in equipos_usados:
                messages.error(
                    request, "Un equipo aparece en más de un grupo. Corrige la asignación.")
                return redirect('gestionar_torneo', torneo_id=torneo_id)
            equipos_usados.add(eid)

        try:
            equipos_grupo = [
                get_object_or_404(EquipoInterfichas,
                                  pk=int(eid), torneo=torneo)
                for eid in ids
            ]
        except (ValueError, EquipoInterfichas.DoesNotExist):
            messages.error(request, f"Equipo inválido en Grupo {letra}.")
            return redirect('gestionar_torneo', torneo_id=torneo_id)

        g = GrupoInterfichas.objects.create(torneo=torneo, nombre_grupo=letra)
        g.equipos.set(equipos_grupo)
        grupos_creados.append((g, equipos_grupo))

    if not grupos_creados:
        messages.error(
            request, "No se asignó ningún equipo. Completa la asignación manual.")
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    # Recopilar partidos de la asignación manual
    partidos_temporales = []
    for g, eq_grupo in grupos_creados:
        for local, visitante in combinations(eq_grupo, 2):
            partidos_temporales.append({
                'grupo': g,
                'local': local,
                'visitante': visitante
            })

    # Aplicamos el filtro de descanso inteligente
    partidos_ordenados = _reordenar_partidos_con_descanso(partidos_temporales)

    # Guardamos en la base de datos
    for p in partidos_ordenados:
        PartidoInterfichas.objects.create(
            torneo=torneo, grupo=p['grupo'], fase='grupo',
            equipo_local=p['local'], equipo_visitante=p['visitante']
        )

    messages.success(
        request,
        f"¡{len(grupos_creados)} grupo(s) de {eq_por_grupo} equipos creados manualmente con partidos alternados!"
    )
    return redirect('gestionar_torneo', torneo_id=torneo_id)


@solo_admin
@require_POST
def registrar_resultado(request, partido_id):
    partido = get_object_or_404(PartidoInterfichas, pk=partido_id)
    torneo_id = partido.torneo.codigo_torneo_fichas
    tipo = partido.tipo_marcador

    fecha = request.POST.get('fecha_partido')
    hora = request.POST.get('hora_partido')
    if fecha:
        partido.fecha_partido = fecha
    if hora:
        partido.hora_partido = hora

    # ── Regla de integridad: "No aplica" es EXCLUSIVO para Ajedrez ──
    es_ajedrez = (tipo == 'no_aplica')
    intento_no_aplica = request.POST.get('no_aplica') == 'on'

    if intento_no_aplica and not es_ajedrez:
        messages.error(
            request,
            "⛔ La opción 'No aplica' es exclusiva para Ajedrez. "
            "Debes registrar el puntaje numérico correspondiente para esta disciplina."
        )
        return _redirigir_a_partidos(torneo_id)

    if es_ajedrez:
        # Ajedrez: el resultado se marca indicando quién ganó (local/visitante/empate)
        ganador = request.POST.get('ganador_ajedrez', '').strip()
        partido.no_aplica = True
        if ganador == 'local':
            partido.goles_local = 1
            partido.goles_visitante = 0
            partido.jugado = True
        elif ganador == 'visitante':
            partido.goles_local = 0
            partido.goles_visitante = 1
            partido.jugado = True
        elif ganador == 'empate':
            partido.goles_local = 0
            partido.goles_visitante = 0
            partido.jugado = True
        # Si no eligió ganador, solo guarda fecha/hora

    elif tipo == 'sets':
        sl_raw = request.POST.getlist('sets_local[]')
        sv_raw = request.POST.getlist('sets_visitante[]')
        try:
            sl = [int(x) for x in sl_raw if x.strip()]
            sv = [int(x) for x in sv_raw if x.strip()]
        except ValueError:
            messages.error(request, "Valores de sets inválidos.")
            return _redirigir_a_partidos(torneo_id)

        if sl and sv and len(sl) == len(sv):
            partido.sets_local = sl
            partido.sets_visitante = sv
            partido.goles_local = sum(1 for a, b in zip(sl, sv) if a > b)
            partido.goles_visitante = sum(1 for a, b in zip(sl, sv) if b > a)
            partido.jugado = True
    else:
        # Goles / Puntos — requiere puntaje numérico obligatorio
        gl = request.POST.get('goles_local', '').strip()
        gv = request.POST.get('goles_visitante', '').strip()
        if gl != '' and gv != '':
            try:
                partido.goles_local = int(gl)
                partido.goles_visitante = int(gv)
                partido.jugado = True
            except ValueError:
                messages.error(request, "Resultado inválido. Ingresa valores numéricos.")
                return _redirigir_a_partidos(torneo_id)

    fases_eliminatorias = {'cuartos', 'semifinal', 'final', 'tercer_puesto'}
    if tipo == 'goles' and partido.fase in fases_eliminatorias:
        if partido.goles_local is not None and partido.goles_visitante is not None \
                and partido.goles_local == partido.goles_visitante:
            penales_local = request.POST.get('penales_local', '').strip()
            penales_visitante = request.POST.get('penales_visitante', '').strip()
            try:
                if not penales_local or not penales_visitante:
                    raise ValueError
                penales_local = int(penales_local)
                penales_visitante = int(penales_visitante)
            except ValueError:
                messages.error(request, 'El empate en fase eliminatoria requiere registrar los penales.')
                return _redirigir_a_partidos(torneo_id)
            if (penales_local < 0 or penales_visitante < 0
                    or penales_local > 99 or penales_visitante > 99
                    or penales_local == penales_visitante):
                messages.error(request, 'Los penales deben ser válidos y dejar un ganador.')
                return _redirigir_a_partidos(torneo_id)
            partido.penales_local = penales_local
            partido.penales_visitante = penales_visitante
        else:
            partido.penales_local = None
            partido.penales_visitante = None
    else:
        partido.penales_local = None
        partido.penales_visitante = None

    # Tarjetas y sanciones solo para disciplinas con goles (fútbol, fútsal)
    if tipo == 'goles':
        try:
            tarjetas = {
                'tarjetas_amarillas_local': int(request.POST.get('amarillas_local', 0) or 0),
                'tarjetas_amarillas_visitante': int(request.POST.get('amarillas_visitante', 0) or 0),
                'tarjetas_rojas_local': int(request.POST.get('rojas_local', 0) or 0),
                'tarjetas_rojas_visitante': int(request.POST.get('rojas_visitante', 0) or 0),
                'tarjetas_azules_local': int(request.POST.get('azules_local', 0) or 0),
                'tarjetas_azules_visitante': int(request.POST.get('azules_visitante', 0) or 0),
            }
        except ValueError:
            messages.error(request, "Las tarjetas deben ser cantidades enteras válidas.")
            return _redirigir_a_partidos(torneo_id)

        if any(valor < 0 or valor > 99 for valor in tarjetas.values()):
            messages.error(request, "Cada cantidad de tarjetas debe estar entre 0 y 99.")
            return _redirigir_a_partidos(torneo_id)

        for campo, valor in tarjetas.items():
            setattr(partido, campo, valor)
        partido.detalles_sanciones = request.POST.get(
            'detalles_sanciones', '').strip()

    partido.save()
    messages.success(request, "Resultado guardado correctamente.")
    return _redirigir_a_partidos(torneo_id)


def _redirigir_a_partidos(torneo_id):
    """Vuelve a la pestaña de partidos tras guardar o validar un marcador."""
    url = reverse('gestionar_torneo', kwargs={'torneo_id': torneo_id})
    return redirect(f'{url}#pane-partidos')


@solo_admin
@require_POST
def generar_cuartos(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    grupos = list(torneo.grupos.prefetch_related('equipos').all())
    clasificados = _obtener_clasificados_reclasificacion(grupos)
    if len(clasificados) != 8:
        messages.error(request, 'Se necesitan ocho equipos clasificados para generar la reclasificación.')
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    PartidoInterfichas.objects.filter(torneo=torneo, fase='cuartos').delete()
    semillas = {fila['numero_reclasificacion']: fila['equipo'] for fila in clasificados}
    cruces = [(semillas[i], semillas[9 - i]) for i in range(1, 5)]

    for local, visitante in cruces:
        PartidoInterfichas.objects.create(
            torneo=torneo, fase='cuartos',
            equipo_local=local, equipo_visitante=visitante,
        )

    PartidoInterfichas.objects.filter(
        torneo=torneo, fase__in=['semifinal', 'final', 'tercer_puesto']
    ).delete()
    messages.success(request, 'Reclasificación generada: 1 vs 8, 2 vs 7, 3 vs 6 y 4 vs 5.')
    url = reverse('gestionar_torneo', kwargs={'torneo_id': torneo_id})
    return redirect(f'{url}#pane-partidos')


@solo_admin
@require_POST
def generar_siguiente_fase(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    fase_origen = request.POST.get('fase_origen')
    if fase_origen not in ('cuartos', 'semifinal'):
        messages.error(request, 'La fase de origen no es válida.')
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    partidos_origen = PartidoInterfichas.objects.filter(
        torneo=torneo, fase=fase_origen,
    ).select_related('equipo_local', 'equipo_visitante').order_by('pk')
    if not partidos_origen.exists() or partidos_origen.filter(jugado=False).exists():
        messages.error(request, 'Completa todos los resultados de esta fase antes de continuar.')
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    clasificados = []
    for partido in partidos_origen:
        if partido.goles_local is None or partido.goles_visitante is None:
            messages.error(request, 'Falta registrar un resultado completo para continuar.')
            return redirect('gestionar_torneo', torneo_id=torneo_id)
        if partido.goles_local > partido.goles_visitante:
            clasificados.append((partido.equipo_local, partido.equipo_visitante))
        elif partido.goles_visitante > partido.goles_local:
            clasificados.append((partido.equipo_visitante, partido.equipo_local))
        elif (partido.tipo_marcador == 'goles'
              and partido.penales_local is not None
              and partido.penales_visitante is not None
              and partido.penales_local != partido.penales_visitante):
            if partido.penales_local > partido.penales_visitante:
                clasificados.append((partido.equipo_local, partido.equipo_visitante))
            else:
                clasificados.append((partido.equipo_visitante, partido.equipo_local))
        elif partido.tipo_marcador == 'goles':
            messages.error(request, 'Registra una tanda de penales válida para cada partido empatado.')
            return redirect('gestionar_torneo', torneo_id=torneo_id)
        else:
            ganador = random.choice([partido.equipo_local, partido.equipo_visitante])
            perdedor = partido.equipo_visitante if ganador == partido.equipo_local else partido.equipo_local
            clasificados.append((ganador, perdedor))

    if fase_origen == 'cuartos':
        if len(clasificados) != 4:
            messages.error(request, 'La reclasificación debe tener cuatro cruces completos.')
            return redirect('gestionar_torneo', torneo_id=torneo_id)
        PartidoInterfichas.objects.filter(
            torneo=torneo, fase__in=['semifinal', 'final', 'tercer_puesto']
        ).delete()
        fase_destino = 'semifinal'
        cruces_siguientes = [
            (clasificados[0][0], clasificados[3][0]),  # I vs IV
            (clasificados[1][0], clasificados[2][0]),  # II vs III
        ]
    else:
        if len(clasificados) != 2:
            messages.error(request, 'La tercera fase debe tener dos semifinales completas.')
            return redirect('gestionar_torneo', torneo_id=torneo_id)
        PartidoInterfichas.objects.filter(
            torneo=torneo, fase__in=['final', 'tercer_puesto']
        ).delete()
        fase_destino = 'final'
        cruces_siguientes = [(clasificados[0][0], clasificados[1][0])]
        PartidoInterfichas.objects.create(
            torneo=torneo,
            fase='tercer_puesto',
            equipo_local=clasificados[0][1],
            equipo_visitante=clasificados[1][1],
            detalles_sanciones='Partido por el tercer y cuarto puesto',
        )

    for local, visitante in cruces_siguientes:
        PartidoInterfichas.objects.create(
            torneo=torneo, fase=fase_destino,
            equipo_local=local, equipo_visitante=visitante,
        )

    mensaje = ('Semifinales creadas: I vs IV y II vs III.'
               if fase_origen == 'cuartos'
               else 'Final por el campeonato y partido por el tercer puesto creados.')
    messages.success(request, mensaje)
    return redirect('gestionar_torneo', torneo_id=torneo_id)


@solo_admin
@require_POST
def asignar_fecha_partido(request, partido_id):
    partido = get_object_or_404(PartidoInterfichas, pk=partido_id)
    fecha_str = request.POST.get('fecha_partido')
    if fecha_str:
        from datetime import datetime as dt_class
        from django.utils import timezone as django_timezone
        try:
            fecha_val = dt_class.strptime(fecha_str, '%Y-%m-%d').date()
            if fecha_val < django_timezone.localdate():
                messages.error(request, "La fecha del partido no puede ser de días anteriores.")
                return _redirigir_a_partidos(partido.torneo.pk)
            partido.fecha_partido = fecha_val
        except Exception:
            messages.error(request, "Fecha de partido inválida.")
            return _redirigir_a_partidos(partido.torneo.pk)
    partido.hora_partido = request.POST.get('hora_partido')
    partido.save()

    # Notificar a los equipos por correo electrónico
    enviar_notificacion_partido(partido, 'programacion')

    messages.success(request, "Fecha y hora actualizadas y notificación enviada por correo.")
    return _redirigir_a_partidos(partido.torneo.pk)


@solo_admin
def cerrar_torneo(request, codigo_torneo):
    torneo = get_object_or_404(
        TorneoInterfichas, codigo_torneo_fichas=codigo_torneo)

    if torneo.estado == 'cerrado':
        messages.error(request, 'Este torneo ya está cerrado.')
        return redirect('interfichas')

    if request.method == 'POST':
        ganador_id = request.POST.get('ganador_id')
        subcampeon_id = request.POST.get('subcampeon_id')
        valla_id = request.POST.get('valla_menos_vencida_id')
        juego_limpio_id = request.POST.get('balance_juego_limpio_id')
        accion = request.POST.get('accion')

        if not ganador_id:
            messages.error(request, 'Debes seleccionar un equipo ganador.')
            return redirect('interfichas')

        try:
            ganador = get_object_or_404(
                EquipoInterfichas, pk=int(ganador_id), torneo=torneo)
        except (ValueError, TypeError, EquipoInterfichas.DoesNotExist):
            messages.error(request, "Equipo ganador inválido.")
            return redirect('interfichas')

        subcampeon = None
        if subcampeon_id:
            try:
                subcampeon = EquipoInterfichas.objects.filter(
                    pk=int(subcampeon_id), torneo=torneo).first()
            except (ValueError, TypeError):
                pass

        valla = None
        if valla_id:
            try:
                valla = EquipoInterfichas.objects.filter(
                    pk=int(valla_id), torneo=torneo).first()
            except (ValueError, TypeError):
                pass

        juego_limpio = None
        if juego_limpio_id:
            try:
                juego_limpio = EquipoInterfichas.objects.filter(
                    pk=int(juego_limpio_id), torneo=torneo).first()
            except (ValueError, TypeError):
                pass

        resultado, _ = ResultadoTorneo.objects.update_or_create(
            torneo=torneo,
            defaults={
                'ganador': ganador,
                'subcampeon': subcampeon,
                'valla_menos_vencida': valla,
                'balance_juego_limpio': juego_limpio,
            }
        )

        if accion == 'archivar':
            resultado.archivado = True
            resultado.save()
            torneo.estado = 'cerrado'
            torneo.save()
            messages.success(
                request, f'Torneo "{torneo.nombre_torneo}" cerrado y archivado exitosamente.')
        else:
            messages.success(
                request, f'¡{ganador.nombre_equipo} declarado ganador!')

    return redirect('interfichas')


@solo_admin
def reporte_torneo(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    grupos = torneo.grupos.prefetch_related('equipos').all()

    grupos_con_tabla = [
        {
            'grupo': g,
            'tabla': _calcular_tabla(g),
            'partidos': g.partidos.select_related('equipo_local', 'equipo_visitante').order_by('fecha_partido', 'hora_partido', 'id')
        }
        for g in grupos
    ]

    equipos = torneo.equipos.prefetch_related('jugadores').all().order_by('nombre_equipo')
    partidos_todos = torneo.partidos.select_related('equipo_local', 'equipo_visitante').all()
    partidos_jugados_count = sum(1 for p in partidos_todos if p.jugado)

    # Cronograma fase de grupos: jugados primero, pendientes luego ordenados por fecha
    partidos_grupo_qs = list(
        PartidoInterfichas.objects
        .filter(torneo=torneo, fase='grupo')
        .select_related('equipo_local', 'equipo_visitante', 'grupo')
        .order_by('fecha_partido', 'hora_partido', 'id')
    )
    cronograma_grupo = [p for p in partidos_grupo_qs if p.jugado] + \
                       [p for p in partidos_grupo_qs if not p.jugado]

    # Equipos con nombre de grupo anotado
    equipo_grupo_map = {}
    for g in grupos:
        for eq in g.equipos.all():
            equipo_grupo_map[eq.pk] = g.nombre_grupo
    equipos_con_grupo = []
    for eq in equipos:
        eq.nombre_grupo = equipo_grupo_map.get(eq.pk, '')
        equipos_con_grupo.append(eq)

    campeon = None
    try:
        if hasattr(torneo, 'resultado') and torneo.resultado.ganador:
            campeon = torneo.resultado.ganador
    except Exception:
        pass

    if not campeon:
        final_p = torneo.partidos.filter(fase='final', jugado=True).select_related('equipo_local', 'equipo_visitante').first()
        if final_p and final_p.goles_local is not None and final_p.goles_visitante is not None:
            if final_p.goles_local > final_p.goles_visitante:
                campeon = final_p.equipo_local
            elif final_p.goles_visitante > final_p.goles_local:
                campeon = final_p.equipo_visitante
            elif (final_p.penales_local is not None
                  and final_p.penales_visitante is not None
                  and final_p.penales_local != final_p.penales_visitante):
                campeon = (final_p.equipo_local if final_p.penales_local > final_p.penales_visitante
                           else final_p.equipo_visitante)

    partido_tercer_puesto = torneo.partidos.filter(
        fase='tercer_puesto', jugado=True
    ).select_related('equipo_local', 'equipo_visitante').first()
    tercer_puesto = cuarto_puesto = None
    if partido_tercer_puesto and partido_tercer_puesto.goles_local is not None and partido_tercer_puesto.goles_visitante is not None:
        if partido_tercer_puesto.goles_local > partido_tercer_puesto.goles_visitante:
            tercer_puesto, cuarto_puesto = partido_tercer_puesto.equipo_local, partido_tercer_puesto.equipo_visitante
        elif partido_tercer_puesto.goles_visitante > partido_tercer_puesto.goles_local:
            tercer_puesto, cuarto_puesto = partido_tercer_puesto.equipo_visitante, partido_tercer_puesto.equipo_local
        elif (partido_tercer_puesto.penales_local is not None
              and partido_tercer_puesto.penales_visitante is not None
              and partido_tercer_puesto.penales_local != partido_tercer_puesto.penales_visitante):
            tercer_puesto, cuarto_puesto = (
                (partido_tercer_puesto.equipo_local, partido_tercer_puesto.equipo_visitante)
                if partido_tercer_puesto.penales_local > partido_tercer_puesto.penales_visitante
                else (partido_tercer_puesto.equipo_visitante, partido_tercer_puesto.equipo_local)
            )

    from django.utils import timezone
    context = {
        'torneo':             torneo,
        'grupos_con_tabla':   grupos_con_tabla,
        'equipos':            equipos,
        'equipos_con_grupo':  equipos_con_grupo,
        'cronograma_grupo':   cronograma_grupo,
        'total_equipos':      equipos.count(),
        'total_partidos':     partidos_todos.count(),
        'partidos_jugados':   partidos_jugados_count,
        'partidos_cuartos':   torneo.partidos.filter(fase='cuartos').select_related('equipo_local', 'equipo_visitante'),
        'partidos_semifinal': torneo.partidos.filter(fase='semifinal').select_related('equipo_local', 'equipo_visitante'),
        'partidos_final':     torneo.partidos.filter(fase='final').select_related('equipo_local', 'equipo_visitante'),
        'partidos_tercer_puesto': torneo.partidos.filter(fase='tercer_puesto').select_related('equipo_local', 'equipo_visitante'),
        'clasificados_reclasificacion': _obtener_clasificados_reclasificacion(list(grupos)),
        'campeon':            campeon,
        'tercer_puesto':      tercer_puesto,
        'cuarto_puesto':      cuarto_puesto,
        'tipo_marcador':      torneo.disciplina.tipo_marcador if torneo.disciplina else 'goles',
        'ahora':              timezone.now(),
    }
    return render(request, 'interfichas/reporte_torneo.html', context)


@solo_admin
def editar_equipo(request, equipo_id):
    try:
        equipo = EquipoInterfichas.objects.get(pk=int(equipo_id))
    except (EquipoInterfichas.DoesNotExist, ValueError, TypeError):
        return JsonResponse({
            'status': 'error',
            'error': 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.',
            'errors': {'equipo_id': 'La opción seleccionada no es válida. Por favor, elija una opción correcta de la lista.'}
        }, status=400)

    # ── Bloqueo de edición post-inicio ──
    if equipo.torneo.ha_iniciado():
        return JsonResponse({
            'status': 'error',
            'error': 'Edición bloqueada: No se puede modificar el equipo porque el torneo ya ha iniciado o su fecha/hora ya transcurrió.',
            'bloqueado': True
        }, status=403)

    if request.method == 'POST':
        import re
        nombre_eq = request.POST.get('nombre_equipo', equipo.nombre_equipo).strip()
        capitan_eq = request.POST.get('capitan', equipo.capitan).strip()
        programa_eq = request.POST.get('programa', equipo.programa).strip()
        ficha_raw = str(request.POST.get('ficha', equipo.ficha)).strip()

        if not nombre_eq or len(nombre_eq) < 2 or len(nombre_eq) > 100 or not re.fullmatch(r'[A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ]+(?:[ -][A-Za-z0-9ÁÉÍÓÚÜÑáéíóúüñ]+)*', nombre_eq):
            return JsonResponse({'status': 'error', 'error': 'El nombre del equipo solo puede contener letras, números, espacios y guiones (2 a 100 caracteres).', 'errors': {'nombre_equipo': 'Formato o longitud inválida.'}}, status=400)

        nombre_eq = normalizar_espacios(nombre_eq)
        if existe_nombre_duplicado(
            equipo.torneo.equipos.all(), 'nombre_equipo', nombre_eq,
            excluir_pk=equipo.pk,
        ):
            msg = 'Ya hay otro equipo con ese nombre en este torneo.'
            return JsonResponse({'status': 'error', 'error': msg, 'errors': {'nombre_equipo': msg}}, status=400)

        try:
            capitan_eq = validar_letras(normalizar_espacios(capitan_eq))
        except ValidationError:
            return JsonResponse({'status': 'error', 'error': 'El nombre del capitán solo puede contener letras y espacios.', 'errors': {'capitan': 'Formato inválido.'}}, status=400)
        if len(capitan_eq) < 2 or len(capitan_eq) > 100:
            return JsonResponse({'status': 'error', 'error': 'El nombre del capitán debe tener entre 2 y 100 caracteres.', 'errors': {'capitan': 'Longitud inválida.'}}, status=400)

        if not re.match(r'^\d{7}$', ficha_raw):
            return JsonResponse({
                'status': 'error',
                'error': 'La ficha debe contener exactamente 7 dígitos numéricos.',
                'errors': {'ficha': 'La ficha debe contener exactamente 7 dígitos numéricos.'}
            }, status=400)

        equipo.nombre_equipo = nombre_eq
        equipo.capitan = capitan_eq
        equipo.ficha = int(ficha_raw)
        equipo.programa = programa_eq[:150]

        escudo_file = request.FILES.get('escudo')
        if escudo_file:
            equipo.escudo = escudo_file

        equipo.save()

    return JsonResponse({
        'id':            equipo.pk,
        'nombre_equipo': equipo.nombre_equipo,
        'capitan':       equipo.capitan,
        'ficha':         equipo.ficha,
        'programa':      equipo.programa,
    })


@solo_admin
@require_POST
def eliminar_equipo(request, equipo_id):
    equipo = get_object_or_404(EquipoInterfichas, pk=equipo_id)
    torneo_id = equipo.torneo.pk
    nombre = equipo.nombre_equipo

    # ── Bloqueo de eliminación post-inicio ──
    if equipo.torneo.ha_iniciado():
        messages.error(request, f"Acción denegada: El torneo '{equipo.torneo.nombre_torneo}' ya ha iniciado. No se puede eliminar el equipo '{nombre}'.")
        return redirect('gestionar_torneo', torneo_id=torneo_id)

    equipo.delete()
    messages.warning(request, f"Equipo '{nombre}' eliminado del torneo.")
    return redirect('gestionar_torneo', torneo_id=torneo_id)


@solo_admin
@require_POST
def asignar_paises_torneo(request, torneo_id):
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)
    equipos = list(torneo.equipos.all().order_by(
        'fecha_inscripcion', 'codigo_equipo_interfichas'))
    for i, eq in enumerate(equipos):
        eq.nombre_equipo = PAISES_TORNEO[i] if i < len(
            PAISES_TORNEO) else f"Equipo {i + 1}"
        eq.save()
    messages.success(
        request, "Nombres de países asignados a los equipos en orden.")
    return redirect('gestionar_torneo', torneo_id=torneo_id)


# ============================================================
#  GENERAR CRONOGRAMA AUTOMATICO - intercalado entre grupos,
#  sin repeticion de equipos en dias consecutivos, lun-vie
# ============================================================
from datetime import date as _date_cls, timedelta as _timedelta_cls


def _reordenar_intercalado(partidos_lista):
    """
    Ordena los partidos con dos criterios:
      1. Alterna entre grupos (el de mayor cola primero)
      2. Ningun equipo juega dos dias seguidos
    """
    colas = {}
    for p in partidos_lista:
        letra = p.grupo.nombre_grupo
        if letra not in colas:
            colas[letra] = []
        colas[letra].append(p)

    resultado = []
    equipos_ultimo = set()

    while any(len(q) > 0 for q in colas.values()):
        colocado = False
        grupos_disp = [(k, v) for k, v in colas.items() if len(v) > 0]
        grupos_disp.sort(key=lambda x: -len(x[1]))

        for grupo_letra, cola in grupos_disp:
            for i, partido in enumerate(cola):
                eq_l = partido.equipo_local_id
                eq_v = partido.equipo_visitante_id
                if eq_l not in equipos_ultimo and eq_v not in equipos_ultimo:
                    resultado.append(partido)
                    equipos_ultimo = {eq_l, eq_v}
                    colas[grupo_letra].pop(i)
                    colocado = True
                    break
            if colocado:
                break

        if not colocado:
            grupos_disp = [(k, v) for k, v in colas.items() if len(v) > 0]
            grupos_disp.sort(key=lambda x: -len(x[1]))
            grupo_letra, cola = grupos_disp[0]
            partido = cola.pop(0)
            resultado.append(partido)
            equipos_ultimo = {partido.equipo_local_id, partido.equipo_visitante_id}

    return resultado


@solo_admin
@require_POST
def generar_cronograma(request, torneo_id):
    """
    Asigna fechas a los partidos de grupo con interleaving inteligente:
    - Intercala partidos entre grupos A, B, C
    - Ningun equipo juega en dias consecutivos
    - 1 partido por dia habil (lunes a viernes)
    - Los partidos ya jugados conservan su fecha
    """
    torneo = get_object_or_404(TorneoInterfichas, pk=torneo_id)

    fecha_str = request.POST.get('fecha_inicio', '').strip()
    try:
        from datetime import datetime as _dt
        fecha_inicio = _dt.strptime(fecha_str, '%Y-%m-%d').date()
    except (ValueError, TypeError):
        fecha_inicio = _date_cls.today()

    partidos_pendientes = list(
        PartidoInterfichas.objects
        .filter(torneo=torneo, fase='grupo', jugado=False)
        .select_related('equipo_local', 'equipo_visitante', 'grupo')
        .order_by('grupo__nombre_grupo', 'id')
    )

    partidos_ordenados = _reordenar_intercalado(partidos_pendientes)

    def _dias_habiles(desde):
        fecha = desde
        while True:
            if fecha.weekday() < 5:
                yield fecha
            fecha += _timedelta_cls(days=1)

    generador = _dias_habiles(fecha_inicio)
    count = 0
    for partido in partidos_ordenados:
        partido.fecha_partido = next(generador)
        partido.save(update_fields=['fecha_partido'])
        count += 1

    messages.success(
        request,
        f"Cronograma intercalado generado: {count} partido(s) programado(s) "
        f"a partir del {fecha_inicio.strftime('%d/%m/%Y')}, "
        f"de lunes a viernes (1 por dia, grupos alternados)."
    )
    return redirect('gestionar_torneo', torneo_id=torneo_id)
