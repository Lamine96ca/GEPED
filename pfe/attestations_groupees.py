"""
Impression groupée des attestations d'inscription, par programme, pour les étudiants de PREMIÈRE inscription :
première année du programme (Licence 1, 1ère Année, M1 : attestations.est_premiere_annee).

Sont écartés, avec leur motif (affichés à part dans l'aperçu ; l'attestation à l'unité reste possible) :
  - les préinscrits (inscription pas encore faite) ;
  - une inscription en congé académique ;
  - une exclusion en vigueur dans ce programme ;
  - les étudiants inscrits AUSSI dans un autre programme (quelle que soit la session) : ce n'est pas leur première
    inscription ; pour un Master, seule une autre inscription en Master compte (la Licence faite dans un autre
    programme de l'IST est le parcours normal) ;
  - les redoublants (inscription marquée « Redoublant », ou déjà inscrit à ce niveau dans ce programme une année
    précédente), sauf si on demande de les inclure.

Délivrer : chaque étudiant retenu qui n'a pas encore son attestation d'inscription pour cette session et ce niveau en
reçoit une (numéro suivant, QR code), dans l'ordre alphabétique ; celui qui l'a déjà garde son numéro (pas de doublon
dans le registre). Le PDF reprend toutes les attestations du groupe, une page par étudiant.
"""
from collections import defaultdict
from dataclasses import dataclass, field

from django.db import transaction

from .attestations import est_premiere_annee
from .models import Attestation, Inscription, Licence


def niveaux_premiere_annee():
    return [lic for lic in Licence.objects.order_by('id') if est_premiere_annee(lic)]


@dataclass
class Groupe:
    """Les étudiants d'un programme pour une session : retenus (avec leur attestation s'ils l'ont déjà) et écartés."""
    filiere: object
    retenus: list = field(default_factory=list)          # Inscription, avec .attestation (ou None)
    ecartes: list = field(default_factory=list)          # (Inscription, motif)

    @property
    def nouvelles(self):
        return sum(1 for i in self.retenus if i.attestation is None)

    @property
    def deja(self):
        return len(self.retenus) - self.nouvelles


def groupes(session, filiere_ids, inclure_redoublants=False):
    """[Groupe] par programme (ordre alphabétique des programmes, puis des étudiants)."""
    from .espace_etudiant import demandes_en_ligne_requises, inscrits_par_demande
    from .exclusions import exclusions_en_vigueur
    niveaux = niveaux_premiere_annee()
    inscriptions = list(Inscription.objects.filter(session=session, filiere_id__in=list(filiere_ids),
                                                   licence__in=niveaux)
                        .select_related('etudiant', 'licence', 'filiere', 'session', 'conge')
                        .order_by('filiere__nom', 'etudiant__nom', 'etudiant__prenom', 'etudiant__matricule'))
    etudiants = {i.etudiant_id for i in inscriptions}
    # Toutes les inscriptions de ces étudiants : autre programme, ou même niveau une année précédente
    autres = defaultdict(list)
    for x in (Inscription.objects.filter(etudiant_id__in=etudiants)
              .select_related('filiere', 'session').order_by('session__annee')):
        autres[x.etudiant_id].append(x)
    exclus = {(e.etudiant_id, e.filiere_id) for e in exclusions_en_vigueur(etudiants)}
    # Session des demandes en ligne : seuls les étudiants dont la scolarité a validé la demande
    par_demande = inscrits_par_demande(session, etudiants) if demandes_en_ligne_requises(session) else None
    existantes = {(a.etudiant_id, a.licence_id, a.session_id): a for a in Attestation.objects.filter(
        type=Attestation.INSCRIPTION, session=session, etudiant_id__in=etudiants)}

    par_programme = {}
    for i in inscriptions:
        g = par_programme.setdefault(i.filiere_id, Groupe(i.filiere))
        motif = _motif_ecart(i, autres[i.etudiant_id], exclus, inclure_redoublants, par_demande)
        if motif:
            g.ecartes.append((i, motif))
        else:
            i.attestation = existantes.get((i.etudiant_id, i.licence_id, i.session_id))
            g.retenus.append(i)
    return list(par_programme.values())


def _motif_ecart(inscription, toutes, exclus, inclure_redoublants, par_demande=None):
    if inscription.etudiant.preinscrit:
        return 'Préinscrit (inscription pas encore faite)'
    if par_demande is not None and inscription.etudiant_id not in par_demande:
        return 'Demande en ligne non validée par la scolarité'
    if getattr(inscription, 'conge', None) is not None:
        return 'En congé académique'
    if (inscription.etudiant_id, inscription.filiere_id) in exclus:
        return 'Exclu du programme'
    # Master : la Licence faite dans un autre programme de l'IST est le parcours normal ; seule une autre inscription
    # en Master compte
    master = _est_master(inscription)
    ailleurs = sorted({x.filiere.nom for x in toutes if x.filiere_id != inscription.filiere_id and x.filiere
                       and (not master or _est_master(x))})
    if ailleurs:
        return 'Inscrit aussi en ' + ', '.join(ailleurs)
    if not inclure_redoublants:
        if inscription.redouble:
            return 'Redoublant'
        avant = [x for x in toutes if x.pk != inscription.pk and x.licence_id == inscription.licence_id
                 and x.filiere_id == inscription.filiere_id and x.session.annee < inscription.session.annee]
        if avant:
            return f'Redoublant (déjà inscrit en {inscription.licence.nom} en {avant[0].session.annee})'
    return ''


def _est_master(inscription):
    return 'Master' in (inscription.cycle or '', getattr(inscription.filiere, 'cycle', '') or '')


def delivrer(groupe, session_actuelle):
    """Crée les attestations manquantes du groupe (ordre alphabétique) ; renvoie toutes ses attestations, dans
    l'ordre des étudiants."""
    with transaction.atomic():
        for i in groupe.retenus:
            if i.attestation is None:
                # Une autre impression a pu la créer entre l'aperçu et le clic : jamais de doublon
                deja = Attestation.objects.filter(type=Attestation.INSCRIPTION, etudiant_id=i.etudiant_id,
                                                  licence_id=i.licence_id, session_id=i.session_id).first()
                i.attestation = deja or Attestation.objects.create(
                    type=Attestation.INSCRIPTION, etudiant=i.etudiant, licence=i.licence, session=i.session,
                    filiere=i.filiere, session_actuelle=session_actuelle)
    return [i.attestation for i in groupe.retenus]
