"""
Complète les attestations de niveau et de fin d'études délivrées AVANT l'ajout de la moyenne et de la mention
(migration 0058) : chacune reçoit le résultat qu'elle aurait eu à sa délivrance s'il est disponible (année
délibérée), sinon reste sans. Les attestations qui ont déjà une moyenne ne sont pas touchées.

    python manage.py gped_resultats_attestations --simuler     # affiche sans rien enregistrer
    python manage.py gped_resultats_attestations
"""
from django.core.management.base import BaseCommand
from django.db import transaction

from pfe.attestations import figer_resultat
from pfe.models import Attestation


class Command(BaseCommand):
    help = "Ajoute moyenne et mention aux attestations de niveau et de fin d'études déjà délivrées."

    def add_arguments(self, parser):
        parser.add_argument('--simuler', action='store_true', help="Affiche ce qui serait fait, sans enregistrer.")

    def handle(self, *args, simuler=False, **options):
        qs = (Attestation.objects.filter(type__in=[Attestation.NIVEAU, Attestation.FIN_ETUDES], moyenne__isnull=True)
              .select_related('etudiant', 'session', 'licence').order_by('pk'))
        completees, sans = 0, []
        with transaction.atomic():
            for a in qs:
                raison = figer_resultat(a)
                if a.moyenne is None:
                    sans.append(f"  {a.num_ref} ({a.get_type_display()}) : {raison or 'aucun résultat'}")
                    continue
                completees += 1
                self.stdout.write(f"  {a.num_ref} ({a.get_type_display()}) : {a.moyenne:.2f}/10, "
                                  f"{a.mention or 'sans mention'}")
                if not simuler:
                    a.save(update_fields=['moyenne', 'mention'])
            if simuler:
                transaction.set_rollback(True)        # même les résultats recalculés ne sont pas gardés
        if sans:
            self.stdout.write("Restent sans moyenne :")
            self.stdout.write('\n'.join(sans))
        verbe = 'seraient complétées' if simuler else 'complétées'
        self.stdout.write(self.style.SUCCESS(f"{completees} attestation(s) {verbe}, {len(sans)} sans résultat."))
