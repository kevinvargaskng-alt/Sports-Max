import uuid
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator, RegexValidator
from django.core.exceptions import ValidationError
from core.validators import validador_solo_letras, validador_nombre_con_numeros
from core.validators import existe_nombre_duplicado


# ================================================================
# 1. DISCIPLINAS
# ================================================================
class Disciplina(models.Model):
    TIPO_MARCADOR_CHOICES = [
        ('goles',     'Goles (Fútbol, Fútsal, etc.)'),
        ('puntos',    'Puntos (Baloncesto, Voleibol americano)'),
        ('sets',      'Sets (Voleibol, Tenis de Mesa / Pimpón)'),
        ('no_aplica', 'No aplica / Tableros (Ajedrez)'),
    ]
    nombre_disciplina = models.CharField(max_length=50, unique=True)
    icono = models.CharField(max_length=60, default='fa-medal')
    reglas = models.TextField(blank=True, default='')
    tipo_marcador = models.CharField(
        max_length=10,
        choices=TIPO_MARCADOR_CHOICES,
        default='goles',
        help_text='Define cómo se registra el resultado de cada partido'
    )

    def __str__(self):
        return self.nombre_disciplina

    def clean(self):
        super().clean()
        if self.nombre_disciplina and existe_nombre_duplicado(
            type(self).objects.all(), 'nombre_disciplina', self.nombre_disciplina,
            excluir_pk=self.pk,
        ):
            raise ValidationError({
                'nombre_disciplina': 'Ya existe una disciplina con este nombre.'
            })


# ================================================================
# 2. TORNEOS
# ================================================================
class TorneoInterfichas(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_torneo_fichas = models.AutoField(primary_key=True)
    nombre_torneo = models.CharField(max_length=100)
    fecha_torneo_fichas = models.DateField()
    horario_torneo_fichas = models.TimeField(default='08:00')
    lugar = models.CharField(max_length=100)
    disciplina = models.ForeignKey(
        Disciplina, on_delete=models.SET_NULL, null=True, related_name='torneos'
    )
    estado = models.CharField(max_length=20, default='activo')
    fecha_registro = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.nombre_torneo} ({self.disciplina})"

    def ha_iniciado(self):
        """
        Retorna True si el torneo ya ha iniciado o su fecha/hora ya transcurrió:
        1. Estado en curso, iniciado, cerrado o finalizado.
        2. Ya existen partidos jugados en el torneo.
        3. La fecha y hora de inicio del torneo ya transcurrió.
        """
        estado_normalizado = (self.estado or '').strip().lower()
        if estado_normalizado in ['en curso', 'en_curso', 'iniciado', 'iniciada', 'cerrado', 'finalizado']:
            return True

        if hasattr(self, 'partidos') and self.partidos.filter(jugado=True).exists():
            return True

        from django.utils import timezone
        from datetime import datetime, time
        hoy = timezone.localdate()
        if self.fecha_torneo_fichas < hoy:
            return True
        elif self.fecha_torneo_fichas == hoy:
            hora = self.horario_torneo_fichas
            if not isinstance(hora, time):
                try:
                    hora = datetime.strptime(str(hora)[:5], '%H:%M').time()
                except Exception:
                    hora = time(8, 0)
            ahora = timezone.localtime(timezone.now()).time()
            if ahora >= hora:
                return True

        return False

    @property
    def id(self):
        return self.pk

    @id.setter
    def id(self, value):
        self.pk = value


# ================================================================
# 3. EQUIPOS
# ================================================================
class EquipoInterfichas(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_equipo_interfichas = models.AutoField(primary_key=True)
    ficha = models.IntegerField(validators=[
        MinValueValidator(1000000, message='La ficha debe tener 7 dígitos.'),
        MaxValueValidator(9999999, message='La ficha debe tener 7 dígitos.'),
    ])
    programa = models.CharField(max_length=150)
    # REVISAR: se permiten números en nombres de equipos (p. ej., Equipo 2).
    nombre_equipo = models.CharField(max_length=100, validators=[validador_nombre_con_numeros])
    capitan = models.CharField(max_length=100, validators=[validador_solo_letras])
    torneo = models.ForeignKey(
        TorneoInterfichas, on_delete=models.CASCADE, related_name='equipos'
    )
    disciplina = models.ForeignKey(
        Disciplina, on_delete=models.SET_NULL, null=True
    )
    usuario_registra = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    fecha_inscripcion = models.DateField(auto_now_add=True)
    estado = models.CharField(max_length=20, default='Inscrito')
    escudo = models.ImageField(upload_to='escudos/', null=True, blank=True)

    def __str__(self):
        return f"{self.nombre_equipo} - Ficha: {self.ficha}"

    def clean(self):
        super().clean()
        if (
            self.torneo_id
            and self.nombre_equipo
            and existe_nombre_duplicado(
                type(self).objects.filter(torneo_id=self.torneo_id),
                'nombre_equipo', self.nombre_equipo,
                excluir_pk=self.pk,
            )
        ):
            raise ValidationError({
                'nombre_equipo': 'Este torneo ya tiene un equipo con ese nombre.'
            })

    @property
    def escudo_url(self):
        """Retorna la URL del escudo solo si el archivo existe en almacenamiento."""
        if self.escudo and getattr(self.escudo, 'name', ''):
            try:
                if self.escudo.storage.exists(self.escudo.name):
                    return self.escudo.url
            except Exception:
                pass
        return ''

    @property
    def edicion_bloqueada(self):
        """Retorna True si el torneo al que pertenece el equipo ya ha iniciado."""
        if self.torneo:
            return self.torneo.ha_iniciado()
        return False

    @property
    def id(self):
        return self.pk

    @id.setter
    def id(self, value):
        self.pk = value



# ================================================================
# 4. JUGADORES
# ================================================================
class JugadorEquipo(models.Model):
    nombre_completo = models.CharField(max_length=150, validators=[validador_solo_letras])
    numero_documento = models.CharField(
        max_length=30, blank=True, default='',
        validators=[RegexValidator(r'^\d{6,10}$', message='El documento debe contener entre 6 y 10 dígitos.')],
        verbose_name="Número de Documento")
    ficha = models.CharField(max_length=20, blank=True, default='', verbose_name="Ficha")
    programa = models.CharField(max_length=150, blank=True, default='', verbose_name="Programa")
    consentimiento_informado = models.FileField(
        upload_to='consentimientos_jugadores/', null=True, blank=True, verbose_name="Consentimiento Informado"
    )
    equipo = models.ForeignKey(
        EquipoInterfichas, on_delete=models.CASCADE, related_name='jugadores'
    )

    def __str__(self):
        return f"{self.nombre_completo} ({self.numero_documento})" if self.numero_documento else self.nombre_completo


# ================================================================
# 5. GRUPOS
# ================================================================
class GrupoInterfichas(models.Model):
    torneo = models.ForeignKey(
        TorneoInterfichas, on_delete=models.CASCADE, related_name='grupos'
    )
    nombre_grupo = models.CharField(max_length=10)   # "A", "B", "C", "D"
    equipos = models.ManyToManyField(EquipoInterfichas, related_name='grupos')

    def __str__(self):
        return f"Grupo {self.nombre_grupo} - {self.torneo.nombre_torneo}"


# ================================================================
# 6. PARTIDOS
# ================================================================
FASE_CHOICES = [
    ('grupo',     'Fase de Grupos'),
    ('cuartos',   'Cuartos de Final'),
    ('semifinal', 'Semifinal'),
    ('final',     'Final'),
    ('tercer_puesto', 'Tercer y cuarto puesto'),
]


class PartidoInterfichas(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    torneo = models.ForeignKey(
        TorneoInterfichas, on_delete=models.CASCADE, related_name='partidos'
    )
    grupo = models.ForeignKey(
        GrupoInterfichas, on_delete=models.SET_NULL, null=True, blank=True, related_name='partidos'
    )
    fase = models.CharField(
        max_length=20, choices=FASE_CHOICES, default='grupo')

    equipo_local = models.ForeignKey(
        EquipoInterfichas, on_delete=models.CASCADE, related_name='partidos_local'
    )
    equipo_visitante = models.ForeignKey(
        EquipoInterfichas, on_delete=models.CASCADE, related_name='partidos_visitante'
    )

    fecha_partido = models.DateField(null=True, blank=True)
    hora_partido = models.TimeField(null=True, blank=True)

    # Campo genérico: goles, puntos o sets ganados según disciplina
    goles_local = models.IntegerField(null=True, blank=True)
    goles_visitante = models.IntegerField(null=True, blank=True)

    # Desempate por penales en fases eliminatorias de fútbol/fútsal.
    penales_local = models.IntegerField(null=True, blank=True)
    penales_visitante = models.IntegerField(null=True, blank=True)

    # Detalle de sets para voleibol / pimpón  [25, 23, 15]
    sets_local = models.JSONField(null=True, blank=True)
    sets_visitante = models.JSONField(null=True, blank=True)

    # Modalidad exclusiva Ajedrez
    no_aplica = models.BooleanField(default=False, verbose_name="Marcador No Aplica (Ajedrez)")

    # Tarjetas y Sanciones Disciplinarias
    tarjetas_amarillas_local = models.IntegerField(
        default=0, verbose_name="Amarillas Local")
    tarjetas_amarillas_visitante = models.IntegerField(
        default=0, verbose_name="Amarillas Visitante")
    tarjetas_rojas_local = models.IntegerField(
        default=0, verbose_name="Rojas Local")
    tarjetas_rojas_visitante = models.IntegerField(
        default=0, verbose_name="Rojas Visitante")
    tarjetas_azules_local = models.IntegerField(
        default=0, verbose_name="Azules Local (Fútsal)")
    tarjetas_azules_visitante = models.IntegerField(
        default=0, verbose_name="Azules Visitante (Fútsal)")
    detalles_sanciones = models.TextField(
        blank=True, default='', verbose_name="Detalles de Sanciones")

    jugado = models.BooleanField(default=False)

    def __str__(self):
        return f"{self.equipo_local} vs {self.equipo_visitante} ({self.fase})"

    # Helpers de puntos para tabla de posiciones (solo aplica a goles/puntos)
    def puntos_local(self):
        if not self.jugado:
            return 0
        gl = self.goles_local or 0
        gv = self.goles_visitante or 0
        if gl > gv:
            return 3
        elif gl == gv:
            return 1
        return 0

    def puntos_visitante(self):
        if not self.jugado:
            return 0
        gl = self.goles_local or 0
        gv = self.goles_visitante or 0
        if gv > gl:
            return 3
        elif gl == gv:
            return 1
        return 0

    @property
    def tipo_marcador(self):
        """Acceso rápido al tipo de marcador de la disciplina."""
        try:
            return self.torneo.disciplina.tipo_marcador
        except Exception:
            return 'goles'

    @property
    def sets_str(self):
        """Devuelve string bonito de parciales: '25-20, 23-25, 15-10'"""
        if not self.sets_local or not self.sets_visitante:
            return ''
        pares = zip(self.sets_local, self.sets_visitante)
        return ', '.join(f"{a}-{b}" for a, b in pares)


# ================================================================
# 7. RESULTADOS DE TORNEOS
# ================================================================
class ResultadoTorneo(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    torneo = models.OneToOneField(
        TorneoInterfichas, on_delete=models.CASCADE, related_name='resultado'
    )
    ganador = models.ForeignKey(
        EquipoInterfichas, on_delete=models.SET_NULL, null=True, related_name='torneos_ganados'
    )
    subcampeon = models.ForeignKey(
        EquipoInterfichas, on_delete=models.SET_NULL, null=True, blank=True, related_name='torneos_subcampeon'
    )
    valla_menos_vencida = models.ForeignKey(
        EquipoInterfichas, on_delete=models.SET_NULL, null=True, blank=True, related_name='torneos_valla'
    )
    balance_juego_limpio = models.ForeignKey(
        EquipoInterfichas, on_delete=models.SET_NULL, null=True, blank=True, related_name='torneos_juego_limpio'
    )
    fecha_cierre = models.DateTimeField(auto_now_add=True)
    archivado = models.BooleanField(default=False)

    def __str__(self):
        return f"Resultado de {self.torneo.nombre_torneo}"
