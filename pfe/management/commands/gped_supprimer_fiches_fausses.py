"""
Supprime les fiches étudiants créées par erreur lors d'une reprise de données :
  - matricule négatif (nombre mal converti par Excel, ex. « -12345678 ») ;
  - ligne d'en-tête d'un fichier Excel importée comme un étudiant (matricule « MATRICULE », nom « NOM »,
    prénom « PRENOMS »…).
Seules les fiches sans aucune note, soutenance, attestation, compte ni autre élément lié sont supprimées (avec leurs
inscriptions et leurs résultats calculés) ; s'il en reste une qui a quelque chose, la commande s'arrête sans rien
changer. Aucun nom n'est écrit ici : la simulation affiche les fiches trouvées, à vérifier avant de supprimer.

    python manage.py gped_supprimer_fiches_fausses --simuler     # affiche sans rien changer
    python manage.py gped_supprimer_fiches_fausses
"""
from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from pfe.models import Etudiant, Inscription, Resultat

MOTS_EN_TETE = {'MATRICULE', 'MATRICULES', 'NOM', 'NOMS', 'PRENOM', 'PRENOMS', 'PRÉNOM', 'PRÉNOMS'}


def fiches_fausses():
    """Fiches au matricule négatif, ou dont le matricule ET le nom sont des intitulés de colonnes."""
    candidates = Etudiant.objects.filter(Q(matricule__startswith='-') | Q(matricule__iexact='MATRICULE')
                                         | Q(matricule__iexact='MATRICULES'))
    return [e for e in candidates
            if (e.matricule or '').startswith('-') and (e.matricule or '')[1:].isdigit()
            or ((e.matricule or '').strip().upper() in MOTS_EN_TETE
                and (e.nom or '').strip().upper() in MOTS_EN_TETE)]


def _liens(objets, modele_cible, ignorer=()):
    """[(libellé, nombre)] des objets de GePed qui pointent vers `objets` (clés étrangères), hors `ignorer`."""
    ids = [o.pk for o in objets]
    liens = []
    for modele in apps.get_app_config('pfe').get_models():
        if modele in ignorer:
            continue
        for champ in modele._meta.get_fields():
            if (getattr(champ, 'related_model', None) is modele_cible and champ.model is modele
                    and (champ.many_to_one or champ.one_to_one)):
                n = modele.objects.filter(**{f'{champ.name}__in': ids}).count()
                if n:
                    liens.append((f"{modele._meta.verbose_name} ({champ.name})", n))
    return liens


class Command(BaseCommand):
    help = "Supprime les fiches étudiants créées par erreur (matricule négatif, ligne d'en-tête Excel)."

    def add_arguments(self, parser):
        parser.add_argument('--simuler', action='store_true', help="Affiche ce qui serait supprimé, sans rien changer.")

    def handle(self, *args, simuler=False, **options):
        fiches = fiches_fausses()
        if not fiches:
            self.stdout.write(self.style.SUCCESS("Rien à supprimer : aucune fiche de ce genre."))
            return
        problemes = [f"la fiche {e.matricule} a un compte" for e in fiches if getattr(e, 'utilisateur_id', None)]
        inscriptions = list(Inscription.objects.filter(etudiant__in=fiches).select_related('session', 'licence'))
        # Résultats : calculés par GePed (jamais saisis), ils partent avec la fiche
        problemes += [f"{n} {lib} lié(s) aux fiches" for lib, n in _liens(fiches, Etudiant, ignorer=(Inscription, Resultat))]
        problemes += [f"{n} {lib} lié(s) à leurs inscriptions" for lib, n in _liens(inscriptions, Inscription)]
        if problemes:
            raise CommandError("Suppression arrêtée, rien n'est changé : " + ' ; '.join(problemes) + '.')

        self.stdout.write(f"{len(fiches)} fiche(s) et {len(inscriptions)} inscription(s) à supprimer :")
        for e in fiches:
            detail = ', '.join(f"{i.licence} {i.session}" for i in inscriptions if i.etudiant_id == e.pk) or 'aucune'
            self.stdout.write(f"  {e.matricule} {e.nom} {e.prenom} (inscriptions : {detail})")
        if simuler:
            self.stdout.write(self.style.WARNING("Simulation : rien n'est supprimé."))
            return
        with transaction.atomic():
            Inscription.objects.filter(pk__in=[i.pk for i in inscriptions]).delete()
            Etudiant.objects.filter(pk__in=[e.pk for e in fiches]).delete()
        self.stdout.write(self.style.SUCCESS(f"Supprimé : {len(fiches)} fiche(s) et {len(inscriptions)} inscription(s)."))
