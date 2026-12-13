"""
Suppression du compte de présentation.

Un compte de présentation était rattaché au Service Scolarité : sans ses règles (consultation seule, une heure),
il aurait tous les droits de la scolarité. Il est donc DÉSACTIVÉ avant la suppression des champs ; le super
utilisateur peut le supprimer ensuite (Personnel), ou le réactiver s'il s'agit en fait d'un agent de la scolarité.
"""
from django.db import migrations


def desactiver_comptes_presentation(apps, schema_editor):
    Personnel = apps.get_model('pfe', 'Personnel')
    User = apps.get_model('auth', 'User')
    ids = list(Personnel.objects.filter(presentation=True).values_list('utilisateur_id', flat=True))
    if ids:
        User.objects.filter(pk__in=ids).update(is_active=False)


class Migration(migrations.Migration):

    dependencies = [
        ('pfe', '0062_matiere_unique_niveau_promotion'),
    ]

    operations = [
        migrations.RunPython(desactiver_comptes_presentation, migrations.RunPython.noop),
        migrations.RemoveField(model_name='personnel', name='presentation'),
        migrations.RemoveField(model_name='personnel', name='presentation_debut'),
    ]
