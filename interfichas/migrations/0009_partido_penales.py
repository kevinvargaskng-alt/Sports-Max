from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('interfichas', '0008_jugadorequipo_ficha_jugadorequipo_programa_and_more'),
    ]

    operations = [
        migrations.AddField(
            model_name='partidointerfichas',
            name='penales_local',
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='partidointerfichas',
            name='penales_visitante',
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
