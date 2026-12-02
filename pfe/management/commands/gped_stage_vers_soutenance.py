"""
Note de stage saisie comme une MATIÈRE (« STAGE », au semestre 8) : ce n'est pas sa place, c'est la note de
soutenance. Pour les matières « STAGE » d'un programme, la commande :
  1. crée la soutenance de chaque étudiant noté (même valeur, session de la matière, promotion et cycle de son
     inscription de cette année-là), verrouillée comme une soutenance importée ;
  2. supprime les notes et la matière « STAGE » ;
  3. recalcule les résultats des étudiants (le semestre 8 ne compte plus le stage ; la soutenance entre dans la
     moyenne générale).
Elle s'arrête sans rien changer si un étudiant a déjà une soutenance dans ce cycle, n'a pas d'inscription cette
année-là, ou si une note de stage a un historique de modifications.

    python manage.py gped_stage_vers_soutenance --programme 04 --simuler     # affiche sans rien changer
    python manage.py gped_stage_vers_soutenance --programme 04
"""
import unicodedata

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pfe.models import Inscription, Matiere, Note, Service, Soutenance
from pfe.notes import recalculer


def _cle(texte):
    return ''.join(c for c in unicodedata.normalize('NFD', texte or '') if not unicodedata.combining(c)).strip().upper()


class Command(BaseCommand):
    help = "Transforme les notes de la matière « STAGE » d'un programme en notes de soutenance, puis retire la matière."

    def add_arguments(self, parser):
        parser.add_argument('--programme', required=True, help="Code du programme (ex. 04 pour Génie informatique).")
        parser.add_argument('--simuler', action='store_true', help="Affiche ce qui serait fait, sans rien changer.")

    def handle(self, *args, programme, simuler=False, **options):
        service = Service.objects.filter(code=programme, programme=True).first()
        if service is None:
            raise CommandError(f"Programme inconnu : code « {programme} ».")
        matieres = [m for m in Matiere.objects.filter(filiere=service).select_related('session', 'licence', 'semestre')
                    if _cle(m.nom) == 'STAGE']
        if not matieres:
            self.stdout.write(self.style.SUCCESS(f"Rien à faire : aucune matière « STAGE » en {service.nom}."))
            return
        problemes, a_creer, notes_ids = [], [], []
        for m in matieres:
            notes = list(Note.objects.filter(matiere=m).select_related('etudiant'))
            inscriptions = {i.etudiant_id: i for i in Inscription.objects.filter(
                etudiant_id__in=[n.etudiant_id for n in notes], session=m.session, licence=m.licence, filiere=service)
                .select_related('promotion')}
            for n in notes:
                e, i = n.etudiant, inscriptions.get(n.etudiant_id)
                if hasattr(n, 'historique') and n.historique.exists():
                    problemes.append(f"{e.matricule} : la note de stage a un historique de modifications")
                if i is None or i.promotion is None:
                    problemes.append(f"{e.matricule} : pas d'inscription (avec promotion) en {m.licence} {m.session}")
                    continue
                cycle = i.cycle or service.cycle
                if Soutenance.objects.filter(etudiant=e, cycle=cycle).exists():
                    problemes.append(f"{e.matricule} : a déjà une soutenance en {cycle}")
                    continue
                a_creer.append(Soutenance(etudiant=e, cycle=cycle, filiere=service, session=m.session,
                                          promotion=i.promotion, note=n.moyenne_finale))
                notes_ids.append(n.pk)
            self.stdout.write(f"{m.nom} · {m.licence} {m.semestre} · {m.session} : {len(notes)} note(s)")
        if problemes:
            raise CommandError("Arrêt, rien n'est changé : " + ' ; '.join(problemes[:10])
                               + (f" … et {len(problemes) - 10} autre(s)" if len(problemes) > 10 else '') + '.')
        sans_note = sum(1 for s in a_creer if s.note is None)
        self.stdout.write(f"{len(a_creer)} soutenance(s) à créer ({sans_note} sans note), {len(notes_ids)} note(s) et "
                          f"{len(matieres)} matière(s) « STAGE » à retirer.")
        if simuler:
            self.stdout.write(self.style.WARNING("Simulation : rien n'est changé."))
            return
        maintenant = timezone.now()
        with transaction.atomic():
            for s in a_creer:
                s.verrouillee, s.verrouillee_le = True, maintenant         # comme une soutenance importée
                s.save()
            Note.objects.filter(pk__in=notes_ids).delete()
            Matiere.objects.filter(pk__in=[m.pk for m in matieres]).delete()
            recalculer([s.etudiant_id for s in a_creer])
        self.stdout.write(self.style.SUCCESS(
            f"Fait : {len(a_creer)} soutenance(s) créée(s), {len(notes_ids)} note(s) et {len(matieres)} matière(s) "
            f"« STAGE » retirée(s). Résultats recalculés."))
