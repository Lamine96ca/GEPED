"""
Marque « Redoublant » toute inscription d'un étudiant inscrit (pas préinscrit) qui reprend un niveau déjà suivi dans
le même programme : il a une inscription au même niveau (licence) et dans le même programme lors d'une année
universitaire ANTÉRIEURE. Une année en congé académique ne compte pas (reprendre le même niveau après un congé n'est
pas un redoublement). Les autres inscriptions ne sont pas touchées ; une première inscription marquée « Redoublant »
est seulement signalée.

    python manage.py gped_marquer_redoublants --simuler     # affiche sans rien changer
    python manage.py gped_marquer_redoublants
"""
from collections import defaultdict

from django.core.management.base import BaseCommand
from django.db import transaction

from pfe.models import CongeAcademique, Inscription


def _debut(annee):
    """« 2025 - 2026 » → 2025."""
    chiffres = ''.join(c if c.isdigit() else ' ' for c in str(annee or '')).split()
    return int(chiffres[0]) if chiffres else 0


def analyser():
    """(à marquer, premières déjà marquées) : listes d'inscriptions."""
    conges = set(CongeAcademique.objects.values_list('inscription_id', flat=True))
    groupes = defaultdict(list)
    for i in (Inscription.objects.filter(filiere__isnull=False, etudiant__preinscrit=False)
              .select_related('etudiant', 'session', 'licence', 'filiere')):
        groupes[(i.etudiant_id, i.filiere_id, i.licence_id)].append(i)
    a_marquer, premieres_marquees = [], []
    for inscriptions in groupes.values():
        for i in inscriptions:
            deja = any(_debut(j.session.annee) < _debut(i.session.annee) and j.pk not in conges for j in inscriptions)
            if deja and not i.redouble:
                a_marquer.append(i)
            elif not deja and i.redouble:
                premieres_marquees.append(i)
    cle = lambda i: (i.etudiant.nom, i.etudiant.prenom, _debut(i.session.annee))   # noqa: E731
    return sorted(a_marquer, key=cle), sorted(premieres_marquees, key=cle)


class Command(BaseCommand):
    help = "Marque « Redoublant » les inscriptions qui reprennent un niveau déjà suivi dans le même programme."

    def add_arguments(self, parser):
        parser.add_argument('--simuler', action='store_true', help="Affiche ce qui serait fait, sans rien changer.")
        parser.add_argument('--detail', action='store_true', help="Liste chaque inscription concernée.")

    def handle(self, *args, simuler=False, detail=False, **options):
        a_marquer, premieres = analyser()
        self.stdout.write(f"{len(a_marquer)} inscription(s) à marquer « Redoublant ».")
        if detail:
            for i in a_marquer:
                self.stdout.write(f"  {i.etudiant.matricule} {i.etudiant.nom} {i.etudiant.prenom} · {i.filiere.nom} · "
                                  f"{i.licence.nom} · {i.session.annee}")
        if premieres:
            self.stdout.write(f"À vérifier (non modifié) : {len(premieres)} première(s) inscription(s) à un niveau "
                              f"déjà marquée(s) « Redoublant »" + (' :' if detail else '.'))
            if detail:
                for i in premieres:
                    self.stdout.write(f"  {i.etudiant.matricule} {i.etudiant.nom} {i.etudiant.prenom} · "
                                      f"{i.filiere.nom} · {i.licence.nom} · {i.session.annee}")
        if simuler:
            self.stdout.write(self.style.WARNING("Simulation : rien n'est changé."))
            return
        with transaction.atomic():
            n = Inscription.objects.filter(pk__in=[i.pk for i in a_marquer]).update(redouble=True)
        self.stdout.write(self.style.SUCCESS(f"Fait : {n} inscription(s) marquée(s) « Redoublant »."))
