"""
Registre des références de la scolarité : tous les numéros sortis de la scolarité, au même endroit.

- Attestations, relevés de notes et documents administratifs saisis à la main prennent leur numéro dans le MÊME
  compteur annuel (models.attribuer_numero_scolarite) : 0994/IST/SS/26, 0995/IST/SS/26… Aucun numéro ne sert deux
  fois. Les anciens numéros (ISTM, SC, et ceux qu'attestations et relevés partageaient avant le compteur unique) restent
  tels qu'ils ont été imprimés.
- Document manuel : on RÉSERVE le numéro suivant (à recopier sur le document), ou on ENREGISTRE un document déjà
  numéroté à la main. Le scan signé (PDF) peut être joint ensuite ; il reste dans le stockage privé.
- Un numéro n'est jamais supprimé : le chef de la scolarité l'annule, avec un motif.
- Recherche par numéro : « 994 », « 0994/26 » ou le numéro complet ; anciens numéros compris.
"""
import datetime
import re

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from .models import (MOTIF_REFERENCE, SIGLE_REF, Attestation, DocumentScolarite, ReleveNote, attribuer_numero_scolarite)

TYPES = [('attestation', 'Attestations'), ('releve', 'Relevés de notes'), ('document', 'Documents administratifs')]

TITRES_ATTESTATIONS = {Attestation.ORIENTATION: "Attestation d'orientation",
                       Attestation.INSCRIPTION: "Attestation d'inscription", Attestation.NIVEAU: 'Attestation de niveau',
                       Attestation.FIN_ETUDES: "Attestation de fin d'études",
                       Attestation.SOUTENANCE: 'Attestation de soutenance'}

# Noms proposés dans le formulaire (le champ reste libre)
SUGGESTIONS = ["Lettre d'authentification de diplômes", 'Note de service', 'Certificat de scolarité',
               "Bordereau d'envoi", 'Convocation', 'Lettre de transmission', 'Attestation de présence',
               'Correspondance administrative', 'Procès-verbal', 'Décision']


def normaliser_reference(texte):
    """« n° 12 / ist / ss / 26 » → « 0012/IST/SS/26 » ; ValidationError si ce n'est pas un numéro de la forme
    NNNN/IST/XX/AA. Un document déjà numéroté en « ISTM » (ancien sigle) garde son sigle, comme sur le papier."""
    brut = re.sub(r'\s+', '', str(texte or '')).upper()
    brut = re.sub(r'^(N°|NO|N)[:.]?', '', brut)
    m = MOTIF_REFERENCE.match(brut)
    if not m:
        raise ValidationError(f"Numéro non reconnu : écrivez-le comme sur le document, par exemple 0045/{SIGLE_REF}/SS/26.")
    sigle = brut.split('/')[1]
    return f"{int(m.group(1)):04d}/{sigle}/{m.group(2)}/{m.group(3)}", int(m.group(1)), 2000 + int(m.group(3))


def reference_prise(num_ref):
    """Le numéro exact est-il déjà porté par une attestation, un relevé ou un document du registre ?"""
    return any(modele.objects.filter(num_ref=num_ref).exists() for modele in (Attestation, ReleveNote, DocumentScolarite))


def numero_deja_utilise(numero, annee):
    """Références de la même année qui portent ce numéro avec un autre suffixe (simple avertissement)."""
    motif = rf'^0*{numero}/(ISTM|IST)/[A-Z]+/{str(annee)[-2:]}$'
    return [ref for modele in (Attestation, ReleveNote, DocumentScolarite)
            for ref in modele.objects.filter(num_ref__regex=motif).values_list('num_ref', flat=True)]


def _verifier_champs(intitule, date_document):
    if not (intitule or '').strip():
        raise ValidationError("Indiquez le nom du document.")
    if date_document is None:
        raise ValidationError("Indiquez la date du document.")


def reserver(intitule, date_document, user, objet='', destinataire='', suffixe='SS', etudiants=()):
    """Prend le numéro suivant du compteur unique de la scolarité (année en cours)."""
    _verifier_champs(intitule, date_document)
    if suffixe not in dict(DocumentScolarite.SUFFIXES):
        raise ValidationError("Suffixe inconnu.")
    annee = timezone.localdate().year
    with transaction.atomic():
        numero = attribuer_numero_scolarite(annee)
        doc = DocumentScolarite.objects.create(
            num_ref=f"{numero:04d}/{SIGLE_REF}/{suffixe}/{str(annee)[-2:]}", annee=annee, numero=numero,
            intitule=intitule.strip(), objet=(objet or '').strip(), destinataire=(destinataire or '').strip(),
            date_document=date_document, mode=DocumentScolarite.RESERVE, cree_par=user)
        doc.etudiants.set(etudiants)
    return doc


def enregistrer_existant(reference, intitule, date_document, user, objet='', destinataire='', etudiants=()):
    """Inscrit un document déjà numéroté (à la main). Le numéro exact ne doit être porté par aucun autre document.
    S'il dépasse le compteur de son année, le compteur repart après lui (models.dernier_numero_scolarite)."""
    _verifier_champs(intitule, date_document)
    num_ref, numero, annee = normaliser_reference(reference)
    with transaction.atomic():
        from .models import CompteurAttestation
        CompteurAttestation.objects.select_for_update().get_or_create(annee=annee)   # pas d'attribution en même temps
        if reference_prise(num_ref):
            raise ValidationError(f"Le numéro {num_ref} est déjà enregistré dans GePed.")
        doc = DocumentScolarite.objects.create(
            num_ref=num_ref, annee=annee, numero=numero, intitule=intitule.strip(), objet=(objet or '').strip(),
            destinataire=(destinataire or '').strip(), date_document=date_document, mode=DocumentScolarite.EXISTANT,
            cree_par=user)
        doc.etudiants.set(etudiants)
    return doc


def annuler(doc, motif, user):
    if doc.annule:
        raise ValidationError("Ce numéro est déjà annulé.")
    if not (motif or '').strip():
        raise ValidationError("Indiquez le motif de l'annulation.")
    doc.annule, doc.motif_annulation, doc.annule_le, doc.annule_par = True, motif.strip()[:255], timezone.now(), user
    doc.save(update_fields=['annule', 'motif_annulation', 'annule_le', 'annule_par'])


# ------------------------------------------------------------------ recherche

def filtre_numero(texte):
    """Q sur num_ref : « 994 » (toutes années), « 994/26 » (année 2026) ou un morceau du numéro complet."""
    q = re.sub(r'\s+', '', str(texte or '')).upper()
    q = re.sub(r'^(N°|NO)[:.]?', '', q)
    if not q:
        return Q()
    if m := re.fullmatch(r'0*(\d{1,5})', q):
        return Q(num_ref__regex=rf'^0*{int(m.group(1))}/')
    if m := re.fullmatch(r'0*(\d{1,5})/(\d{2})', q):
        return Q(num_ref__regex=rf'^0*{int(m.group(1))}/.*/{m.group(2)}$')
    return Q(num_ref__icontains=q)


def _cle(num_ref):
    m = MOTIF_REFERENCE.match(num_ref or '')
    return (int(m.group(3)), int(m.group(1))) if m else (0, 0)


def _ligne_etudiant(e):
    return f"{e.prenom} {e.nom} · {e.matricule}" if e else '—'


def rechercher(numero='', qui='', annee='', type_doc=''):
    """Lignes du registre (dict), les plus récentes en premier."""
    fin = f"/{str(annee)[-2:]}" if str(annee).isdigit() else ''
    filtre = filtre_numero(numero) & (Q(num_ref__endswith=fin) if fin else Q())
    lignes = []
    termes = str(qui or '').split()[:4]

    def sur_etudiant(qs):
        for t in termes:
            qs = qs.filter(Q(etudiant__matricule__icontains=t) | Q(etudiant__nom__icontains=t)
                           | Q(etudiant__prenom__icontains=t))
        return qs

    if type_doc in ('', 'attestation'):
        for a in sur_etudiant(Attestation.objects.filter(filtre)).select_related('etudiant', 'licence'):
            lignes.append({'num_ref': a.num_ref, 'type': 'attestation', 'genre': 'Attestation',
                           'titre': TITRES_ATTESTATIONS.get(a.type, 'Attestation'),
                           'concerne': _ligne_etudiant(a.etudiant), 'date': a.date_delivrance, 'annule': False,
                           'objet': a.licence.nom if a.licence_id else '', 'pk': a.pk})
    if type_doc in ('', 'releve'):
        for r in sur_etudiant(ReleveNote.objects.filter(filtre)).select_related('etudiant', 'semestre', 'licence', 'filiere'):
            detail = r.semestre.nom if r.semestre_id else (r.licence.nom if r.licence_id else r.filiere.nom)
            lignes.append({'num_ref': r.num_ref, 'type': 'releve', 'genre': 'Relevé', 'titre': r.get_type_display(),
                           'concerne': _ligne_etudiant(r.etudiant), 'date': r.date_delivrance, 'annule': False,
                           'objet': detail, 'pk': r.pk})
    if type_doc in ('', 'document'):
        qs = DocumentScolarite.objects.filter(filtre)
        for t in termes:
            qs = qs.filter(Q(intitule__icontains=t) | Q(objet__icontains=t) | Q(destinataire__icontains=t)
                           | Q(etudiants__matricule__icontains=t) | Q(etudiants__nom__icontains=t)
                           | Q(etudiants__prenom__icontains=t)).distinct()
        for d in qs.prefetch_related('etudiants'):
            noms = ', '.join(f"{e.prenom} {e.nom}" for e in d.etudiants.all())
            lignes.append({'num_ref': d.num_ref, 'type': 'document', 'genre': 'Document', 'titre': d.intitule,
                           'concerne': d.destinataire or noms or '—', 'date': d.date_document, 'annule': d.annule,
                           'objet': d.objet, 'pk': d.pk, 'scan': bool(d.scan)})
    lignes.sort(key=lambda x: (_cle(x['num_ref']), x['date'] or datetime.date.min), reverse=True)
    return lignes


def annees_du_registre():
    annees = {timezone.localdate().year}
    for modele in (Attestation, ReleveNote, DocumentScolarite):
        for ref in modele.objects.values_list('num_ref', flat=True):
            if m := MOTIF_REFERENCE.match(ref or ''):
                annees.add(2000 + int(m.group(3)))
    return sorted(annees, reverse=True)
