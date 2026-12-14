from django.db import migrations, models


PROGRAMS = [
    ("ADSO", "Análisis y Desarrollo de Software (ADSO)"),
    ("MINERIA", "Supervisión de Procesos Mineros"),
    ("SST", "Gestión de la Seguridad y Salud en el Trabajo"),
    ("QUIMICA", "Química Aplicada a la Industria"),
    ("TOPOGRAFIA", "Levantamientos Topográficos y Georreferenciación"),
    ("VIAL", "Construcción de Infraestructura Vial"),
    ("SANEAMIENTO", "Sistemas de Agua y Saneamiento"),
    ("MAQUINARIA_PESADA", "Operación de Maquinaria Pesada para Excavación"),
    ("MANTENIMIENTO_EQUIPO", "Mantenimiento de Equipo Pesado"),
]


def seed_programs(apps, schema_editor):
    Programa = apps.get_model("usuarios", "ProgramaFormacion")
    for codigo, nombre in PROGRAMS:
        Programa.objects.get_or_create(codigo=codigo, defaults={"nombre": nombre})


class Migration(migrations.Migration):
    dependencies = [("usuarios", "0001_initial")]

    operations = [
        migrations.CreateModel(
            name="ProgramaFormacion",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("codigo", models.SlugField(max_length=25, unique=True)),
                ("nombre", models.CharField(max_length=180, unique=True)),
                ("activo", models.BooleanField(default=True)),
                ("creado", models.DateTimeField(auto_now_add=True)),
            ],
            options={
                "verbose_name": "Programa de formación",
                "verbose_name_plural": "Programas de formación",
                "ordering": ["nombre"],
            },
        ),
        migrations.RunPython(seed_programs, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="usuario",
            name="programa_formacion",
            field=models.CharField(blank=True, max_length=25, null=True),
        ),
    ]
