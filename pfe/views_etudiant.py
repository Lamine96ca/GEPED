"""
Espace étudiant (avec compte).

Compte : tout étudiant de GePed dont la fiche a un e-mail peut le créer lui-même (« Créer mon compte » :
matricule + e-mail de sa fiche) ; un lien d'activation part à cet e-mail ; il choisit son mot de passe, puis se
connecte avec son matricule et ce mot de passe, SANS code par e-mail (économie des envois). La scolarité peut
bloquer un compte (motif) et le débloquer.

Menu : tableau de bord ; mes inscriptions (et congé académique, demande d'inscription en ligne quand les
réinscriptions sont ouvertes) ; mes notes (provisoires dès la saisie, définitives après la délibération ; relevé
BROUILLON à imprimer, au format de l'espace étudiant, sans valeur officielle) ; emploi du temps de sa classe ;
cours à valider (délégués) ; mon compte.
"""
import logging
import time
from collections import defaultdict

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from .redirections import adresse_interne
from . import emplois
from .models import (CongeAcademique, DelegueClasse, Etudiant, Inscription, Matiere, Note, Resultat, Seance,
                     SeanceCours)
from .roles import etudiants_geres, etudiants_requise, get_profil

logger = logging.getLogger(__name__)
SEL_BROUILLON = 'gped-releve-brouillon'
VALIDITE_BROUILLON = 30 * 24 * 3600       # QR code d'un relevé brouillon : 30 jours, puis plus aucun nom affiché
ESSAIS_HEURE = 10                         # demandes de création de compte par appareil et par heure


def _norm(v):
    return ''.join(str(v or '').split()).upper()


def _ip(request):
    """Adresse vue par le serveur : X-Forwarded-For est choisi par le client (il contournerait la limite)."""
    return request.META.get('REMOTE_ADDR', '') or 'inconnu'


def _adresse_site_req(request, nom):
    from .comptes import _adresse_site
    return _adresse_site(request) + reverse(nom)


def espace_etudiant_requis(vue):
    def wrapper(request, *args, **kwargs):
        profil = get_profil(request)
        if not profil.est_etudiant:
            if profil.a_acces:
                return redirect('tableau_de_bord')
            raise PermissionDenied("Espace réservé aux étudiants.")
        return vue(request, *args, **kwargs)
    wrapper.__name__, wrapper.__doc__ = vue.__name__, vue.__doc__
    return login_required(wrapper)


# ------------------------------------------------------------------ création du compte (page publique)

def _envoyer_activation(request, etudiant, user):
    from django.conf import settings
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from django.utils.encoding import force_bytes
    from django.utils.http import urlsafe_base64_encode
    from .comptes import VALIDITE_INVITATION_JOURS, _adresse_site, jeton_invitation
    site = _adresse_site(request)
    lien = site + reverse('compte_activer', args=[urlsafe_base64_encode(force_bytes(user.pk)),
                                                  jeton_invitation.make_token(user)])
    contexte = {'etudiant': etudiant, 'user': user, 'lien': lien, 'validite': f"{VALIDITE_INVITATION_JOURS} jours",
                'logo': f"{site}{settings.STATIC_URL}pfe/img/logo_ist.png", 'site': site}
    m = EmailMultiAlternatives("GePed : activez votre compte étudiant",
                               render_to_string('pfe/emails/etudiant_activation.txt', contexte),
                               settings.DEFAULT_FROM_EMAIL, [etudiant.email])
    m.attach_alternative(render_to_string('pfe/emails/etudiant_activation.html', contexte), 'text/html')
    m.send()


def _envoyer_info(request, etudiant, message, lien='', bouton=''):
    """E-mail à l'adresse de la fiche quand le compte ne peut pas être créé (il existe, il est bloqué…) : la page,
    elle, répond toujours la même chose (rien n'y dit si le matricule et l'adresse correspondent à un étudiant)."""
    from django.conf import settings
    from django.core.mail import EmailMultiAlternatives
    from django.template.loader import render_to_string
    from .comptes import _adresse_site
    site = _adresse_site(request)
    contexte = {'etudiant': etudiant, 'message': message, 'lien': lien, 'bouton': bouton,
                'logo': f"{site}{settings.STATIC_URL}pfe/img/logo_ist.png", 'site': site}
    m = EmailMultiAlternatives("GePed : votre compte étudiant",
                               render_to_string('pfe/emails/etudiant_compte_info.txt', contexte),
                               settings.DEFAULT_FROM_EMAIL, [etudiant.email])
    m.attach_alternative(render_to_string('pfe/emails/etudiant_compte_info.html', contexte), 'text/html')
    m.send()


@never_cache
def etu_creer_compte(request):
    """
    Créer mon compte étudiant : matricule + e-mail de la fiche, puis lien d'activation par e-mail. La page répond
    toujours de la même façon (« si ces informations correspondent… ») : ce qui empêche la création (compte existant,
    bloqué, adresse déjà prise) n'est dit que dans l'e-mail envoyé à l'adresse de la fiche.
    """
    contexte = {'erreur': '', 'envoye': '', 'valeurs': {}}
    if request.method == 'POST':
        matricule, email = _norm(request.POST.get('matricule')), (request.POST.get('email') or '').strip().lower()
        contexte['valeurs'] = {'matricule': request.POST.get('matricule', ''), 'email': email}
        cle = f'gped:creer_compte:{_ip(request)}'
        essais = cache.get(cle) or {'n': 0, 'depuis': time.time()}
        if essais['n'] >= ESSAIS_HEURE:
            contexte['erreur'] = "Trop de demandes depuis cet appareil : réessayez dans une heure."
            return render(request, 'pfe/etudiant/creer_compte.html', contexte)
        essais['n'] += 1
        cache.set(cle, essais, 3600)
        if not matricule or '@' not in email:
            contexte['erreur'] = "Saisissez votre matricule et votre adresse e-mail."
            return render(request, 'pfe/etudiant/creer_compte.html', contexte)
        etudiants = [e for e in Etudiant.objects.filter(email__iexact=email, preinscrit=False)
                     if _norm(e.matricule) == matricule]
        contexte['envoye'] = True                    # même réponse, que l'étudiant existe ou non
        if len(etudiants) == 1:
            e = etudiants[0]
            u = e.utilisateur
            info = None
            if e.compte_bloque:
                info = ("Votre compte étudiant est bloqué par le Service de la Scolarité : présentez-vous à la "
                        "scolarité.", '', '')
            elif u is not None and u.has_usable_password():
                info = ("Votre compte existe déjà : connectez-vous avec votre matricule et votre mot de passe. Mot de "
                        "passe oublié ? Utilisez ce lien :", _adresse_site_req(request, 'password_reset'),
                        "Mot de passe oublié")
            elif u is None and User.objects.filter(email__iexact=e.email).exists():
                info = ("Votre adresse e-mail est déjà celle d'un autre compte GePed : adressez-vous au Service de la "
                        "Scolarité.", '', '')
            if info is not None:
                try:
                    _envoyer_info(request, e, *info)
                except Exception:
                    logger.exception("Compte étudiant : e-mail d'information non envoyé (étudiant %s)", e.pk)
            else:
                with transaction.atomic():
                    if u is None:
                        identifiant = e.matricule.strip()
                        if User.objects.filter(username__iexact=identifiant).exists():
                            identifiant = f"etu.{identifiant}"
                        u = User(username=identifiant, email=e.email.strip().lower(), first_name=e.prenom[:150],
                                 last_name=e.nom[:150])
                        u.set_unusable_password()
                        u.save()
                        e.utilisateur = u
                        e.save(update_fields=['utilisateur'])
                try:
                    _envoyer_activation(request, e, u)
                except Exception:
                    logger.exception("Compte étudiant : lien d'activation non envoyé (étudiant %s)", e.pk)
    return render(request, 'pfe/etudiant/creer_compte.html', contexte)


# ------------------------------------------------------------------ blocage (scolarité)

@login_required
@etudiants_requise
@require_POST
def etudiant_compte_action(request, pk):
    """Scolarité (tous les étudiants) ou directeur de Master (ceux de ses Masters) : bloquer (motif) ou débloquer le
    compte de l'espace étudiant."""
    e = get_object_or_404(etudiants_geres(get_profil(request)), pk=pk)
    action = request.POST.get('action')
    if action == 'bloquer':
        motif = (request.POST.get('motif') or '').strip()
        if not motif:
            messages.error(request, "Indiquez le motif du blocage.")
        else:
            e.compte_bloque, e.compte_bloque_motif, e.compte_bloque_le = True, motif[:255], timezone.now()
            e.save(update_fields=['compte_bloque', 'compte_bloque_motif', 'compte_bloque_le'])
            messages.success(request, f"Compte étudiant de {e.prenom} {e.nom} bloqué.")
    elif action == 'debloquer':
        e.compte_bloque, e.compte_bloque_motif, e.compte_bloque_le = False, '', None
        e.save(update_fields=['compte_bloque', 'compte_bloque_motif', 'compte_bloque_le'])
        messages.success(request, f"Compte étudiant de {e.prenom} {e.nom} débloqué.")
    suivant = request.POST.get('suivant', '')
    return redirect(adresse_interne(request, suivant) or 'etudiants_liste')


# ------------------------------------------------------------------ données communes

def _inscriptions(etudiant):
    return list(Inscription.objects.filter(etudiant=etudiant).select_related(
        'session', 'licence', 'filiere', 'promotion', 'semestre').order_by('-session__annee', '-licence__nom'))


def _conges(etudiant):
    return {c.inscription_id: c for c in CongeAcademique.objects.filter(inscription__etudiant=etudiant)}


def _page(request, gabarit, actif, **contexte):
    profil = get_profil(request)
    return render(request, gabarit, {'etudiant': profil.etudiant, 'actif': actif, **contexte})


def _etat_notes(inscription):
    """Matières de l'inscription par semestre, avec la note et son état (provisoire / définitive)."""
    from .notes import _agreger, code_inscription, est_validee, mention
    from .releves import _semestres_definitifs
    matieres = list(Matiere.objects.filter(filiere_id=inscription.filiere_id, session_id=inscription.session_id,
                                           licence_id=inscription.licence_id).select_related('semestre')
                    .order_by('semestre__nom', 'nom'))
    notes = {n.matiere_id: n for n in Note.objects.filter(etudiant_id=inscription.etudiant_id,
                                                           matiere__in=[m.pk for m in matieres])}
    definitifs = _semestres_definitifs(inscription.filiere_id, inscription.session, {m.semestre_id for m in matieres})
    code = code_inscription(inscription)
    par_semestre = defaultdict(list)
    for m in matieres:
        par_semestre[m.semestre].append(m)
    blocs = []
    for semestre, ms in par_semestre.items():
        definitif = semestre.pk in definitifs
        lignes = []
        for m in ms:
            n = notes.get(m.pk)
            finale = n.moyenne_finale if n else None
            lignes.append({'matiere': m, 'note': n, 'finale': finale, 'validee': est_validee(finale)})
        valeurs = {(inscription.etudiant_id, m.pk): notes[m.pk].moyenne_finale for m in ms
                   if m.pk in notes and notes[m.pk].moyenne_finale is not None}
        r = _agreger(ms, valeurs, inscription.etudiant_id, code)
        blocs.append({'semestre': semestre, 'lignes': lignes, 'definitif': definitif, 'resultat': r,
                      'saisies': sum(1 for l in lignes if l['finale'] is not None)})
    return blocs


# ------------------------------------------------------------------ pages

@espace_etudiant_requis
def etu_accueil(request):
    e = get_profil(request).etudiant
    inscriptions = _inscriptions(e)
    derniere = inscriptions[0] if inscriptions else None
    from .conges import conge_en_cours
    blocs = _etat_notes(derniere) if derniere and derniere.filiere_id else []
    delegue = DelegueClasse.objects.filter(etudiant=e).exists()
    a_valider = len(_cours_a_valider(e)) if delegue else 0
    from .fonctionnalites import menu_etudiant
    return _page(request, 'pfe/etudiant/accueil.html', 'etu_accueil', derniere=derniere,
                 tuiles=menu_etudiant(get_profil(request)),
                 conge=conge_en_cours(e.pk), blocs=blocs, delegue=delegue, a_valider=a_valider,
                 provisoires=sum(b['saisies'] for b in blocs if not b['definitif']))


@espace_etudiant_requis
def etu_inscriptions(request):
    from . import espace_etudiant as espace
    from .views_espace import _ouvertures
    e = get_profil(request).etudiant
    inscriptions = _inscriptions(e)
    conges = _conges(e)
    resultats = {(r.session_id, r.licence_id, r.filiere_id): r for r in
                 Resultat.objects.filter(etudiant=e, niveau=Resultat.ANNEE)}
    from .releves import _definitif
    for i in inscriptions:
        i.conge_ = conges.get(i.pk)
        i.resultat = resultats.get((i.session_id, i.licence_id, i.filiere_id))
        mats = Matiere.objects.filter(filiere_id=i.filiere_id, session_id=i.session_id, licence_id=i.licence_id)
        i.nb_matieres = mats.count()
        i.nb_notees = Note.objects.filter(etudiant=e, matiere__in=mats, moyenne_finale__isnull=False).count()
        i.definitif = bool(i.filiere_id) and i.nb_matieres and _definitif(
            i.filiere_id, i.session, list(mats.values_list('semestre_id', flat=True).distinct()))
    session = espace.session_cible()
    ouvertes = _ouvertures(session) if session else {}
    demande = {'session': session, 'possible': False, 'raison': ''}
    from .models import DemandeEtudiant
    en_attente = DemandeEtudiant.objects.filter(etudiant=e, session=session).order_by('-pk').first() if session else None
    demande['existante'] = en_attente
    try:
        derniere = espace._verifier_ancien(e, session)
        master = espace.reinscription_master(derniere, session)
        mode = 'master' if master else DemandeEtudiant.REINSCRIPTION
        if not ouvertes.get(mode):
            demande['raison'] = f"Les réinscriptions pour {session} ne sont pas encore ouvertes."
        elif en_attente is not None:
            demande['raison'] = ''
        else:
            demande['possible'], demande['mode'], demande['derniere'] = True, mode, derniere
    except espace.Refus as refus:
        demande['raison'] = str(refus)
    if request.method == 'POST' and request.POST.get('action') == 'demander':
        if not demande['possible']:
            messages.error(request, demande['raison'] or "Demande d'inscription impossible pour l'instant.")
            return redirect('etu_inscriptions')
        espace.ouvrir_acces(request, e, DemandeEtudiant.REINSCRIPTION, demande['derniere'],
                            master=demande['mode'] == 'master')
        return redirect('espace_dossier')
    return _page(request, 'pfe/etudiant/inscriptions.html', 'etu_inscriptions', inscriptions=inscriptions,
                 demande=demande, attestation=_attestation_inscription(e, inscriptions))


def _attestation_inscription(e, inscriptions):
    """
    Attestation d'inscription téléchargeable par l'étudiant : UNE fois, pour son inscription de l'année en cours
    (après son inscription ou sa réinscription). Un autre exemplaire : à la scolarité.
    {'inscription', 'attestation' (existante ou None), 'possible', 'raison'}.
    """
    from . import espace_etudiant as espace, exclusions, liste
    from .models import Attestation
    etat = {'inscription': None, 'attestation': None, 'possible': False, 'raison': '', 'obtenue': False}
    session = liste.session_par_defaut()
    i = next((x for x in inscriptions if session and x.session_id == session.pk), None)
    if i is None:
        return etat
    etat['inscription'] = i
    etat['attestation'] = Attestation.objects.filter(type=Attestation.INSCRIPTION, etudiant=e, licence_id=i.licence_id,
                                                     session_id=i.session_id).order_by('pk').first()
    a = etat['attestation']
    etat['obtenue'] = a is not None            # déjà téléchargée ou délivrée : la carte disparaît
    if a and a.telechargee_par_etudiant_le:
        etat['raison'] = (f"Déjà téléchargée le {timezone.localtime(a.telechargee_par_etudiant_le):%d/%m/%Y} "
                          f"(n° {a.num_ref}). Pour un autre exemplaire, adressez-vous au Service de la Scolarité.")
    elif a:
        # Déjà délivrée par la scolarité : pas de téléchargement en plus
        etat['raison'] = (f"Déjà délivrée par la scolarité le {a.date_delivrance:%d/%m/%Y} (n° {a.num_ref}). "
                          f"Pour un autre exemplaire, adressez-vous au Service de la Scolarité.")
    elif e.preinscrit:
        etat['raison'] = "Vous êtes préinscrit(e) : l'attestation sera disponible une fois votre inscription validée."
    elif not i.filiere_id:
        etat['raison'] = "Votre inscription n'a pas encore de programme : adressez-vous à la scolarité."
    elif CongeAcademique.objects.filter(inscription=i).exists():
        etat['raison'] = "Votre année est en congé académique : adressez-vous à la scolarité."
    elif exclusions.exclusions_en_vigueur([e.pk]).filter(filiere_id=i.filiere_id).exists():
        etat['raison'] = "Adressez-vous au Service de la Scolarité."
    elif espace.raison_sans_demande_validee(i):
        etat['raison'] = ("L'attestation sera disponible une fois votre demande d'inscription en ligne validée "
                          "par la scolarité.")
    else:
        etat['possible'] = True
    return etat


@espace_etudiant_requis
@require_POST
def etu_attestation_inscription(request):
    """Télécharge l'attestation d'inscription de l'année en cours, UNE seule fois, si la scolarité ne l'a pas déjà
    délivrée (elle est alors créée avec le n° suivant). Le téléchargement est enregistré : il ne peut pas être refait."""
    from .attestations import pdf_attestation
    from .liste import session_par_defaut
    from .models import Attestation
    from .views import url_verification
    with transaction.atomic():
        e = Etudiant.objects.select_for_update().get(pk=get_profil(request).etudiant.pk)    # un clic à la fois
        etat = _attestation_inscription(e, _inscriptions(e))
        if not etat['possible']:
            messages.error(request, etat['raison'] or "Aucune inscription pour l'année en cours.")
            return redirect('etu_inscriptions')
        i = etat['inscription']                       # possible : aucune attestation n'existe pour cette année
        a = Attestation(type=Attestation.INSCRIPTION, etudiant=e, licence_id=i.licence_id, session_id=i.session_id,
                        filiere_id=i.filiere_id, session_actuelle=session_par_defaut())
        a.save()
        a.telechargee_par_etudiant_le = timezone.now()
        a.save(update_fields=['telechargee_par_etudiant_le'])
    a = Attestation.objects.select_related('etudiant', 'licence', 'session', 'filiere').get(pk=a.pk)
    reponse = HttpResponse(pdf_attestation(a, url_verification(request, a)), content_type='application/pdf')
    reponse['Content-Disposition'] = (f'attachment; filename="attestation_inscription_'
                                      f'{e.matricule or e.pk}_{a.session.annee.replace(" ", "")}.pdf"')
    reponse['Cache-Control'] = 'no-store, private'
    return reponse


@espace_etudiant_requis
def etu_notes(request):
    e = get_profil(request).etudiant
    inscriptions = [i for i in _inscriptions(e) if i.filiere_id]
    choisie = next((i for i in inscriptions if str(i.pk) == request.GET.get('inscription')), None) \
        or (inscriptions[0] if inscriptions else None)
    blocs = _etat_notes(choisie) if choisie else []
    annee = None
    if choisie:
        annee = Resultat.objects.filter(etudiant=e, niveau=Resultat.ANNEE, session_id=choisie.session_id,
                                        licence_id=choisie.licence_id, filiere_id=choisie.filiere_id).first()
    return _page(request, 'pfe/etudiant/notes.html', 'etu_notes', inscriptions=inscriptions, choisie=choisie,
                 blocs=blocs, annee=annee, definitif=all(b['definitif'] for b in blocs) if blocs else False)


@espace_etudiant_requis
def etu_releve_brouillon(request, pk):
    """Relevé BROUILLON (PDF) d'une inscription : filigrane, QR code « brouillon », sans signature."""
    from .pdf_brouillon import pdf_releve_brouillon
    e = get_profil(request).etudiant
    insc = get_object_or_404(Inscription.objects.select_related('session', 'licence', 'filiere'), pk=pk, etudiant=e)
    jeton = signing.dumps({'e': e.pk, 'i': insc.pk, 't': int(time.time())}, salt=SEL_BROUILLON, compress=True)
    from .comptes import _adresse_site
    url = _adresse_site(request) + reverse('releve_brouillon', args=[jeton])
    contenu = pdf_releve_brouillon(e, insc, _etat_notes(insc), url)
    r = HttpResponse(contenu, content_type='application/pdf')
    r['Content-Disposition'] = f'inline; filename="releve_brouillon_{e.matricule or e.pk}.pdf"'
    return r


@never_cache
def releve_brouillon(request, jeton):
    """Page PUBLIQUE du QR code d'un relevé brouillon : il n'a aucune valeur officielle. Après VALIDITE_BROUILLON, le
    nom de l'étudiant n'est plus affiché (la page dit seulement que le brouillon a expiré)."""
    expire = False
    try:
        d = signing.loads(jeton, salt=SEL_BROUILLON, max_age=VALIDITE_BROUILLON)
    except signing.SignatureExpired:
        d, expire = None, True
    except signing.BadSignature:
        d = None
    e = Etudiant.objects.filter(pk=d['e']).first() if d else None
    return render(request, 'pfe/etudiant/releve_brouillon.html', {
        'etudiant': e, 'expire': expire, 'jours': VALIDITE_BROUILLON // 86400,
        'date': timezone.datetime.fromtimestamp(d['t'], tz=timezone.get_current_timezone()) if d else None})


@espace_etudiant_requis
def etu_emploi(request):
    """Emploi du temps de sa classe (dernière inscription) : une grille par semestre."""
    e = get_profil(request).etudiant
    insc = next((i for i in _inscriptions(e) if i.filiere_id), None)
    grilles = []
    if insc:
        seances = list(Seance.objects.filter(matiere__filiere_id=insc.filiere_id, matiere__licence_id=insc.licence_id,
                                             matiere__session_id=insc.session_id)
                       .select_related('matiere__semestre', 'salle__batiment').prefetch_related('enseignants'))
        par_semestre = defaultdict(list)
        for s in seances:
            par_semestre[s.matiere.semestre].append((s, []))
        for semestre, a in sorted(par_semestre.items(), key=lambda kv: kv[0].nom):
            heures = sum((s.fin - s.debut) / 60 for s, _ in a)
            grilles.append({'titre': semestre.nom, 'dispo': emplois.disposition(a), 'nb': len(a),
                            'heures': f"{int(heures)} h" + (f" {round((heures % 1) * 60):02d}" if heures % 1 else '')})
    return _page(request, 'pfe/etudiant/emploi.html', 'etu_emploi', insc=insc, grilles=grilles,
                 jours=Seance.JOURS, creneaux=emplois.creneaux())


# ------------------------------------------------------------------ délégués : cours à valider

def _classes_deleguees(etudiant):
    return list(DelegueClasse.objects.filter(etudiant=etudiant).values_list('filiere_id', 'licence_id', 'session_id'))


def _cours_de_mes_classes(etudiant):
    from django.db.models import Q
    classes = _classes_deleguees(etudiant)
    if not classes:
        return SeanceCours.objects.none()
    q = Q()
    for f, l, s in classes:
        q |= Q(matiere__filiere_id=f, matiere__licence_id=l, matiere__session_id=s)
    return (SeanceCours.objects.filter(q).select_related('matiere__filiere', 'matiere__licence', 'enseignant',
                                                         'validee_par').prefetch_related('elements__partie'))


def _cours_a_valider(etudiant):
    return [s for s in _cours_de_mes_classes(etudiant).filter(statut__in=(SeanceCours.ATTENTE,
                                                                          SeanceCours.ATTENTE_DELEGUE_REAJ))
            if not s.expiree]


@espace_etudiant_requis
def etu_cours(request):
    e = get_profil(request).etudiant
    if not DelegueClasse.objects.filter(etudiant=e).exists():
        raise PermissionDenied("Réservé aux délégués de classe.")
    a_valider = sorted(_cours_a_valider(e), key=lambda s: (s.expire_le is None, s.expire_le or timezone.now()))
    maintenant = timezone.now()
    for s in a_valider:                         # temps restant pour valider (délai de 72 h)
        s.reste_h = int((s.expire_le - maintenant).total_seconds() // 3600) if s.expire_le else None
        s.urgent = s.reste_h is not None and s.reste_h < 12
        s.nb_contenus = len(s.elements.all())
    # Derniers cours : validés, réajustés, ou dont le délai est dépassé (plus à valider ici)
    attente = {s.pk for s in a_valider}
    recents = [s for s in _cours_de_mes_classes(e).order_by('-date', '-pk')[:40] if s.pk not in attente][:20]
    return _page(request, 'pfe/etudiant/cours.html', 'etu_cours', a_valider=a_valider, recents=recents)


@espace_etudiant_requis
def etu_cours_valider(request, pk):
    """Le délégué valide un cours de sa classe : contenus, heures d'arrivée et de départ, signature."""
    from .views_espace_enseignant import valider_cours
    e = get_profil(request).etudiant
    seance = get_object_or_404(_cours_de_mes_classes(e).select_related('matiere__session', 'plan'), pk=pk)
    contexte = valider_cours(request, seance, e)
    if contexte.get('valide_maintenant'):
        messages.success(request, f"Cours du {seance.date:%d/%m/%Y} validé. Merci.")
        return redirect('etu_cours')
    return _page(request, 'pfe/etudiant/cours_valider.html', 'etu_cours', **contexte)
