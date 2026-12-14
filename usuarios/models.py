import uuid
from django.db import models
from django.contrib.auth.models import AbstractUser
from django.conf import settings


from django.core.validators import RegexValidator
from core.validators import normalizar_espacios, validador_solo_letras

validador_documento_7_10 = RegexValidator(
    regex=r'^\d{7,10}$',
    message='El número de documento es obligatorio y debe tener entre 7 y 10 dígitos numéricos.'
)

validador_telefono_10 = RegexValidator(
    regex=r'^\d{10}$',
    message='El teléfono debe contener exactamente 10 dígitos numéricos.'
)

validador_ficha_7 = RegexValidator(
    regex=r'^\d{7}$',
    message='La ficha debe contener exactamente 7 dígitos numéricos.'
)


class Usuario(AbstractUser):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    first_name = models.CharField(max_length=150, blank=True, validators=[validador_solo_letras])
    last_name = models.CharField(max_length=150, blank=True, validators=[validador_solo_letras])

    TIPO_DOC = [
        ('CC', 'Cédula de Ciudadanía'),
        ('TI', 'Tarjeta de Identidad'),
        ('CE', 'Cédula de Extranjería'),
        ('PA', 'Pasaporte'),
    ]
    GENERO_CHOICES = [
        ('M', 'Masculino'), ('F', 'Femenino'), ('O',
                                                'Otro'), ('NR', 'Prefiero no decirlo'),
    ]
    ESTADO_CHOICES = [
        ('activo', 'Activo'), ('inactivo', 'Inactivo'),
        ('retiro_voluntario', 'Retiro Voluntario'), ('cancelado', 'Cancelado'),
    ]
    PROGRAMA_CHOICES = [
        ('ADSO', 'Análisis y Desarrollo de Software (ADSO)'),
        ('MINERIA', 'Supervisión de Procesos Mineros'),
        ('SST', 'Gestión de la Seguridad y Salud en el Trabajo'),
        ('QUIMICA', 'Química Aplicada a la Industria'),
        ('TOPOGRAFIA', 'Levantamientos Topográficos y Georreferenciación'),
        ('VIAL', 'Construcción de Infraestructura Vial'),
        ('SANEAMIENTO', 'Sistemas de Agua y Saneamiento'),
        ('MAQUINARIA_PESADA', 'Operación de Maquinaria Pesada para Excavación'),
        ('MANTENIMIENTO_EQUIPO', 'Mantenimiento de Equipo Pesado'),
    ]

    numero_documento = models.CharField(
        max_length=10, unique=True,
        validators=[validador_documento_7_10]
    )
    email = models.EmailField(unique=True, verbose_name="Correo Electrónico")
    tipo_documento = models.CharField(
        max_length=2, choices=TIPO_DOC, default='CC')
    telefono = models.CharField(
        max_length=15, blank=True,
        validators=[RegexValidator(
            regex=r'^3\d{9}$',
            message='El teléfono debe tener 10 dígitos y comenzar por 3.'
        )]
    )
    genero = models.CharField(
        max_length=2, choices=GENERO_CHOICES, blank=True, null=True)
    ficha = models.CharField(
        max_length=20, blank=True, null=True,
        validators=[validador_ficha_7]
    )
    programa_formacion = models.CharField(
        max_length=25, blank=True, null=True)
    rol = models.CharField(max_length=20, default='aprendiz')
    estado = models.CharField(
        max_length=20, choices=ESTADO_CHOICES, default='activo')
    fecha_registro = models.DateTimeField(auto_now_add=True, verbose_name="Fecha de Registro")
    fecha_actualizacion = models.DateTimeField(auto_now=True, verbose_name="Última Actualización")
    foto_perfil = models.ImageField(
        upload_to='perfiles/', blank=True, null=True)
    foto_posicion = models.CharField(max_length=50, default='50% 50%')
    # ── Seguridad: bloqueo por intentos fallidos ──────────────
    intentos_fallidos = models.IntegerField(default=0)
    bloqueado_hasta = models.DateTimeField(null=True, blank=True)

    def get_programa_formacion_display(self):
        codigo = self.programa_formacion
        if not codigo:
            return ""
        programa = ProgramaFormacion.objects.filter(codigo=codigo).first()
        if programa:
            return programa.nombre
        return dict(self.PROGRAMA_CHOICES).get(codigo, codigo)

    def clean(self):
        self.first_name = normalizar_espacios(self.first_name)
        self.last_name = normalizar_espacios(self.last_name)
        self.email = (self.email or '').strip().lower()
        self.numero_documento = (self.numero_documento or '').strip()
        self.telefono = (self.telefono or '').strip()
        self.ficha = (self.ficha or '').strip() or None
        super().clean()

    def __str__(self):
        return f"{self.get_full_name()} ({self.numero_documento})"

    @property
    def iniciales(self):
        first = self.first_name.strip() if self.first_name else ""
        last = self.last_name.strip() if self.last_name else ""
        ini = ""
        if first:
            ini += first[0].upper()
        if last:
            ini += last[0].upper()
        if not ini:
            if self.username:
                ini = self.username[:2].upper()
            else:
                ini = "US"
        return ini


class ProgramaFormacion(models.Model):
    codigo = models.SlugField(max_length=25, unique=True)
    nombre = models.CharField(max_length=180, unique=True)
    activo = models.BooleanField(default=True)
    creado = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nombre"]
        verbose_name = "Programa de formación"
        verbose_name_plural = "Programas de formación"

    def __str__(self):
        return self.nombre


class Sugerencia(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    tipo = models.CharField(max_length=50, default='otro')
    comentario = models.TextField()
    anonimo = models.BooleanField(default=False)
    respuesta = models.TextField(null=True, blank=True)
    imagen = models.ImageField(
        upload_to='reportes_errores/', null=True, blank=True)
    fecha = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Sugerencia #{self.pk} - {self.tipo}"


# ═══════════════════════════════════════════════════════════
#  CP-02: HISTORIAL DE ACCIONES (AUDITORÍA EN BASE DE DATOS)
# ═══════════════════════════════════════════════════════════
class HistorialAccion(models.Model):
    """
    Tabla de historial_acciones para registrar qué usuario modificó qué dato,
    en qué módulo y en qué fecha/hora.
    """
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='historial_acciones',
        verbose_name="Usuario que realizó la acción"
    )
    modulo = models.CharField(max_length=50, verbose_name="Módulo")
    accion = models.CharField(max_length=100, verbose_name="Acción Realizada")
    descripcion = models.TextField(verbose_name="Detalles de la Modificación")
    ip_origen = models.GenericIPAddressField(null=True, blank=True, verbose_name="IP de Origen")
    fecha = models.DateTimeField(auto_now_add=True, verbose_name="Fecha y Hora")

    class Meta:
        db_table = 'historial_acciones'
        verbose_name = 'Historial de Acción'
        verbose_name_plural = 'Historial de Acciones'
        ordering = ['-fecha']

    def __str__(self):
        usr = self.usuario.username if self.usuario else "Anónimo/Sistema"
        return f"[{self.fecha.strftime('%d/%m/%Y %H:%M')}] {usr} -> {self.accion} ({self.modulo})"


# ═══════════════════════════════════════════════════════════
#  NOTIFICACIONES DEL SISTEMA
# ═══════════════════════════════════════════════════════════
class Notificacion(models.Model):
    TIPO_CHOICES = [
        ('info', 'Informativa'),
        ('success', 'Éxito'),
        ('warning', 'Advertencia / Alerta'),
        ('danger', 'Urgente / Peligro'),
    ]

    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='notificaciones',
        verbose_name="Destinatario"
    )
    titulo = models.CharField(max_length=150, verbose_name="Título")
    mensaje = models.TextField(verbose_name="Contenido de la notificación")
    tipo = models.CharField(max_length=20, choices=TIPO_CHOICES, default='info')
    icono = models.CharField(max_length=60, default='fa-bell')
    leida = models.BooleanField(default=False, db_index=True)
    enlace = models.CharField(max_length=200, blank=True, null=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        db_table = 'notificaciones'
        verbose_name = 'Notificación'
        verbose_name_plural = 'Notificaciones'
        ordering = ['-fecha_creacion']

    def __str__(self):
        return f"[{self.get_tipo_display()}] {self.titulo} -> {self.usuario.username}"

