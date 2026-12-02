"""
Correction ponctuelle : le 26/10/2026, l'import de notes « GENIE INFO.xlsx » a enregistré les notes du semestre 6
de la promotion P10 (LICENCE 3, 2016 - 2017) dans la session 2022 - 2023. GePed a alors inscrit d'office ces
étudiants en LICENCE 3 2022 - 2023 (Génie informatique) et leur a créé des notes, ce qui fausse leur moyenne de
cycle (la dernière LICENCE 3 retenue devient 2022 - 2023).

La commande supprime ces notes et ces inscriptions, puis recalcule les résultats des étudiants. Elle ne touche
QUE ce qui remplit tous les critères ci-dessous et s'arrête sans rien faire si un contrôle échoue :
  - inscription en LICENCE 3, 2022 - 2023, programme Génie informatique (code 04), créée le 26/10/2026, d'un
    étudiant qui a aussi une inscription dans la promotion P10 ;
  - notes de ces étudiants dans les matières de 2022 - 2023, toutes enregistrées le 26/10/2026 et jamais
    modifiées depuis ;
  - rien d'autre ne dépend de ces inscriptions (exclusion, demande, attestation de 2022 - 2023…).

    python manage.py gped_annuler_import_p10_2022 --simuler     # affiche sans rien changer
    python manage.py gped_annuler_import_p10_2022
Les notes du semestre 6 se réimportent ensuite dans la bonne session (2016 - 2017).
"""
import datetime

from django.apps import apps
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from pfe.models import Attestation, Inscription, Note
from pfe.notes import recalculer

SESSION, LICENCE, CODE_PROGRAMME, PROMOTION = '2022 - 2023', 'LICENCE 3', '04', 'P10'
JOUR_IMPORT = datetime.date(2026, 10, 26)


class Command(BaseCommand):
    help = "Supprime les inscriptions L3 2022-2023 et les notes créées par erreur pour la P10 (import du 26/10/2026)."

    def add_arguments(self, parser):
        parser.add_argument('--simuler', action='store_true', help="Affiche ce qui serait supprimé, sans rien changer.")

    def handle(self, *args, simuler=False, **options):
        p10 = set(Inscription.objects.filter(promotion__nom=PROMOTION).values_list('etudiant_id', flat=True))
        inscriptions = list(Inscription.objects.filter(
            session__annee=SESSION, licence__nom=LICENCE, filiere__code=CODE_PROGRAMME,
            date_inscription=JOUR_IMPORT, etudiant_id__in=p10).select_related('etudiant'))
        if not inscriptions:
            self.stdout.write(self.style.SUCCESS("Rien à corriger : aucune inscription concernée (déjà corrigé ?)."))
            return
        ids = [i.pk for i in inscriptions]
        etudiants = [i.etudiant_id for i in inscriptions]
        notes = Note.objects.filter(etudiant_id__in=etudiants, matiere__session__annee=SESSION)

        # Contrôles : tout est arrivé le jour de l'import, et rien d'autre n'en dépend
        problemes = []
        hors_jour = [n for n in notes.select_related('etudiant', 'matiere')
                     if n.date_maj.date() != JOUR_IMPORT]
        if hors_jour:
            problemes.append(f"{len(hors_jour)} note(s) de 2022 - 2023 enregistrée(s) ou modifiée(s) un autre jour, "
                             f"ex. {hors_jour[0].etudiant.matricule} · {hors_jour[0].matiere.nom}")
        autres_matieres = notes.exclude(matiere__licence__nom=LICENCE, matiere__filiere__code=CODE_PROGRAMME).count()
        if autres_matieres:
            problemes.append(f"{autres_matieres} note(s) de 2022 - 2023 dans une autre classe")
        if Attestation.objects.filter(etudiant_id__in=etudiants, session__annee=SESSION).exists():
            problemes.append("attestation(s) délivrée(s) pour 2022 - 2023")
        for modele in apps.get_app_config('pfe').get_models():
            for champ in modele._meta.get_fields():
                if (getattr(champ, 'related_model', None) is Inscription and champ.many_to_one
                        and champ.model is modele):
                    n = modele.objects.filter(**{f'{champ.name}__in': ids}).count()
                    if n:
                        problemes.append(f"{n} {modele._meta.verbose_name} lié(e)s à ces inscriptions")
        if problemes:
            raise CommandError("Correction arrêtée, rien n'est changé : " + ' ; '.join(problemes) + '.')

        nb_notes = notes.count()
        self.stdout.write(f"{len(inscriptions)} inscription(s) LICENCE 3 {SESSION} et {nb_notes} note(s) à supprimer :")
        for i in sorted(inscriptions, key=lambda i: i.etudiant.matricule or ''):
            self.stdout.write(f"  {i.etudiant.matricule} {i.etudiant.nom} {i.etudiant.prenom} "
                              f"({notes.filter(etudiant_id=i.etudiant_id).count()} note(s))")
        if simuler:
            self.stdout.write(self.style.WARNING("Simulation : rien n'est supprimé."))
            return
        with transaction.atomic():
            notes.delete()
            Inscription.objects.filter(pk__in=ids).delete()
            recalculer(etudiants)
        self.stdout.write(self.style.SUCCESS(
            f"Supprimé : {nb_notes} note(s) et {len(inscriptions)} inscription(s). Résultats recalculés. "
            f"Réimportez les notes du semestre 6 dans la session 2016 - 2017."))
