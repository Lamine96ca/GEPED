"""
Signaux de l'application.

Moyennes : toute modification d'une matière, inscription, note, soutenance ou congé marque les résultats
enregistrés comme périmés ; les listes de moyennes les recalculent alors au prochain affichage (notes.a_recalculer).
Les écritures en masse (bulk_create, update) n'émettent pas de signal : les imports appellent marquer_modification
ou recalculer eux-mêmes.

Inscription supprimée (liste des étudiants, espace admin…) : la réinscription en ligne validée de cette
session repasse « En attente », pour que l'étudiant puisse refaire sa demande (voir espace_etudiant.py).
"""
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import CongeAcademique, Inscription, Matiere, Note, Soutenance


@receiver(post_delete, sender=Inscription, dispatch_uid='pfe.rouvrir_demandes')
def rouvrir_demande_en_ligne(sender, instance, **kwargs):
    from .espace_etudiant import rouvrir_demandes
    if instance.etudiant_id and instance.session_id:
        rouvrir_demandes(instance.etudiant_id, instance.session_id)



def _donnees_modifiees(sender, **kwargs):
    if kwargs.get('raw'):                                    # chargement de fixtures
        return
    from .notes import marquer_modification
    marquer_modification()


for _modele in (Matiere, Inscription, Note, Soutenance, CongeAcademique):
    post_save.connect(_donnees_modifiees, sender=_modele, dispatch_uid=f'pfe.moyennes_save_{_modele.__name__}')
    post_delete.connect(_donnees_modifiees, sender=_modele, dispatch_uid=f'pfe.moyennes_delete_{_modele.__name__}')
