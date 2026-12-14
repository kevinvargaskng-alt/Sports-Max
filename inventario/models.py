import uuid
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError
from core.validators import existe_nombre_duplicado, validador_nombre_con_numeros

# Punto 1: ElementoDeportivo


class ElementoDeportivo(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    # Estos son los campos que tu Admin está pidiendo:
    tipo_maquina = models.CharField(
        max_length=100, validators=[validador_nombre_con_numeros],
        verbose_name="Tipo de Máquina/Elemento")
    cantidad_total = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1, message="La cantidad total debe ser como mínimo 1."),
                    MaxValueValidator(9999, message="La cantidad total no puede superar 9999.")],
        verbose_name="Cantidad Total"
    )
    estado_general = models.CharField(max_length=50, default='Buen estado')
    fecha_adquisicion = models.DateField(null=True, blank=True)
    descripcion = models.TextField(blank=True, null=True)
    imagen = models.ImageField(
        upload_to='elementos_deportivos/', null=True, blank=True)
    habilitado = models.BooleanField(default=True, verbose_name="Habilitado")
    categoria = models.CharField(max_length=20, default='otro', blank=True)
    ubicacion = models.CharField(max_length=100, default='Bodega principal', blank=True)


    # El campo que ajustamos para el MER:
    usuario_responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        verbose_name="Usuario Responsable"
    )

    def clean(self):
        super().clean()
        if self.tipo_maquina and existe_nombre_duplicado(
            type(self).objects.all(), 'tipo_maquina', self.tipo_maquina,
            excluir_pk=self.pk,
        ):
            raise ValidationError({
                'tipo_maquina': 'Ya existe un elemento con este nombre. Elige uno diferente.'
            })

    def __str__(self):
        return f"{self.tipo_maquina} - {self.estado_general}"
# Punto 6: RESERVA (¡Faltaba este modelo en tu código!)


class Reserva(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_reserva = models.AutoField(primary_key=True)
    usuario_solicitante = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='reservas'
    )
    elemento = models.ForeignKey(ElementoDeportivo, on_delete=models.CASCADE)
    fecha_reserva = models.DateField()
    hora_reserva = models.TimeField()
    tiempo_permanencia = models.IntegerField(help_text="Duración en minutos")
    estado_reserva = models.CharField(max_length=30, default='Pendiente')

# 2. PRESTAMO (Cabecera) - ¡YA ESTÁ PERFECTO!


class Prestamo(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_prestamo = models.AutoField(primary_key=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='prestamos_realizados'
    )
    elemento = models.ForeignKey(
        ElementoDeportivo, on_delete=models.CASCADE, null=True, blank=True)
    cantidad_prestada = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1, message="La cantidad prestada debe ser como mínimo 1."),
                    MaxValueValidator(50, message="La cantidad prestada no puede superar 50.")],
        verbose_name="Cantidad Prestada"
    )
    fecha_devolucion = models.DateField(null=True, blank=True)
    fecha_prestamo = models.DateField(auto_now_add=True)
    hora_prestamo = models.TimeField(auto_now_add=True)
    dias_prestamo = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1, message="Los días de préstamo deben ser como mínimo 1."),
                    MaxValueValidator(15, message="El préstamo no puede superar 15 días.")],
        verbose_name="Días de Préstamo"
    )
    estado_prestamo = models.CharField(max_length=30, default='Activo')
    observacion_prestamo = models.TextField(blank=True)

    def __str__(self):
        return f"Préstamo #{self.codigo_prestamo} - {self.usuario.username}"

# 3. DETALLE PRESTAMO - ¡YA ESTÁ PERFECTO!


class DetallePrestamo(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    id_detalle = models.AutoField(primary_key=True)
    prestamo = models.ForeignKey(
        Prestamo, on_delete=models.CASCADE, related_name='detalles')
    elemento = models.ForeignKey(ElementoDeportivo, on_delete=models.CASCADE)
    fecha_devolucion_prevista = models.DateField()
    estado = models.CharField(max_length=30, default='Pendiente')

    def __str__(self):
        return f"Detalle #{self.id_detalle}"

# 4. DEVOLUCION - ¡YA ESTÁ PERFECTO!


class Devolucion(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_devolucion = models.AutoField(primary_key=True)
    prestamo = models.ForeignKey(
        Prestamo, on_delete=models.CASCADE, related_name='devoluciones')
    cantidad_devuelta = models.IntegerField(
        default=1,
        validators=[MinValueValidator(1, message="La cantidad devuelta debe ser como mínimo 1."),
                    MaxValueValidator(50, message="La cantidad devuelta no puede superar 50.")],
        verbose_name="Cantidad Devuelta"
    )
    fecha_devolucion = models.DateField(auto_now_add=True)
    hora_devolucion = models.TimeField(auto_now_add=True)
    tiene_novedad = models.BooleanField(default=False)
    estado_elemento_devolucion = models.CharField(
        max_length=50, blank=True, null=True)
    tipo_novedad_devolucion = models.CharField(
        max_length=100, blank=True, null=True)
    observaciones_devolucion = models.TextField(blank=True)

    def __str__(self):
        return f"Devolución #{self.codigo_devolucion}"

# 5. REVISION - ¡YA ESTÁ PERFECTO! (Alineado con nombres del MER)


class Revision(models.Model):
    codigo_revision = models.AutoField(primary_key=True)
    devolucion = models.ForeignKey(
        Devolucion, on_delete=models.CASCADE, related_name='revisiones', null=True)
    tipo_novedad = models.CharField(max_length=100)
    descripcion_detallada = models.TextField(blank=True)
    estado_resolucion = models.CharField(max_length=30, default='Pendiente')
    fecha_registro = models.DateField(auto_now_add=True)

# 6. SANCION - ¡YA ESTÁ PERFECTO!


class Sancion(models.Model):
    public_id = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)

    codigo_sancion = models.AutoField(primary_key=True)
    usuario = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='sanciones'
    )
    devolucion = models.ForeignKey(
        Devolucion, on_delete=models.SET_NULL, null=True, blank=True)
    tipo_sancion = models.CharField(max_length=100)
    fecha_inicio_sancion = models.DateField()
    fecha_fin_sancion = models.DateField()
    estado_sancion = models.CharField(max_length=30, default='Activa')
    descripcion_sancion = models.TextField(blank=True)

    def clean(self):
        from django.core.exceptions import ValidationError
        if (self.fecha_inicio_sancion and self.fecha_fin_sancion
                and self.fecha_fin_sancion < self.fecha_inicio_sancion):
            raise ValidationError({
                'fecha_fin_sancion': 'La fecha fin no puede ser anterior a la fecha inicio.'
            })
        super().clean()
