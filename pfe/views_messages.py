"""
Messagerie entre collègues (personnel seulement) : conversations à deux ou en groupe, messages et fichiers partagés
(Excel de notes, PDF, Word, images…). Les fichiers sont dans le stockage privé : seuls les membres de la conversation
les téléchargent. Les nouveaux messages arrivent sans recharger la page (interrogation toutes les 15 s : l'hébergement
mutualisé ne garde pas de connexion ouverte). Chacun peut supprimer ses propres messages ; le créateur d'un groupe
en gère les membres. Rien n'est supprimé automatiquement.
"""
import os

from django.contrib import messages as alertes
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.http import FileResponse, Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import Conversation, MessageCollegue, Participation, Personnel
from .roles import get_profil, messagerie_requise

EXTENSIONS = {'xlsx', 'xls', 'xlsm', 'csv', 'ods', 'pdf', 'doc', 'docx', 'odt', 'ppt', 'pptx', 'txt',
              'png', 'jpg', 'jpeg', 'gif', 'webp', 'zip'}
TAILLE_MAX = 15 * 1024 * 1024
NB_FICHIERS_MAX = 10                        # fichiers joints en un seul envoi (un message par fichier)
NB_MESSAGES = 200                          # derniers messages affichés
NB_RESULTATS = 50                          # messages trouvés par une recherche
NB_MESSAGES_VERS = 1000                    # « Voir dans la conversation » : du message trouvé jusqu'au dernier


# ------------------------------------------------------------------ outils

def nom_de(user):
    """Prénom NOM du personnel, sinon l'identifiant."""
    p = getattr(user, 'profil_personnel', None) if user else None
    if p:
        return f"{p.prenom} {p.nom}".strip()
    return user.get_full_name() or user.username if user else 'Ancien compte'


def collegues(utilisateur):
    """Fiches du personnel joignables (comptes actifs, hors comptes de présentation), sauf soi-même."""
    return (Personnel.objects.filter(utilisateur__is_active=True)
            .exclude(utilisateur=utilisateur).select_related('utilisateur').prefetch_related('service')
            .order_by('nom', 'prenom'))


def _participation(request, pk):
    """Participation de l'utilisateur à la conversation, sinon 404 (on ne révèle pas qu'elle existe)."""
    return get_object_or_404(Participation.objects.select_related('conversation'), conversation_id=pk,
                             utilisateur=request.user)


def marquer_recus(user):
    """L'utilisateur a ouvert GePed : tous les messages déjà arrivés dans ses conversations sont « reçus » (deux
    coches grises chez l'auteur). Une seule requête ; rien ne change s'il n'y a rien de nouveau."""
    from django.db.models import OuterRef, Subquery
    dernier = (MessageCollegue.objects.filter(conversation=OuterRef('conversation')).order_by('-pk')
               .values('pk')[:1])
    (Participation.objects.filter(utilisateur=user, dernier_recu__lt=Subquery(dernier))
     .update(dernier_recu=Subquery(dernier)))


def etat_lecture(conversation, user):
    """(reçu jusqu'au, lu jusqu'au) : plus petits « dernier reçu » et « dernier lu » des AUTRES membres. Un message
    de l'utilisateur est reçu (lu) quand TOUS les autres l'ont reçu (lu)."""
    autres = [p for p in conversation.participations.all() if p.utilisateur_id != user.pk]
    if not autres:
        return 0, 0
    return (min(max(p.dernier_recu, p.dernier_lu) for p in autres), min(p.dernier_lu for p in autres))


def non_lus(user):
    """Nombre de messages reçus et pas encore lus, toutes conversations."""
    return (MessageCollegue.objects.filter(conversation__participations__utilisateur=user,
                                           id__gt=F('conversation__participations__dernier_lu'))
            .exclude(auteur=user).count())


def _titre(conversation, user):
    if conversation.est_groupe:
        return conversation.titre or 'Groupe'
    autres = [p.utilisateur for p in conversation.participations.all() if p.utilisateur_id != user.pk]
    return ', '.join(nom_de(u) for u in autres) or 'Conversation'


def _taille(n):
    return f"{n / 1024 / 1024:.1f} Mo".replace('.', ',') if n >= 1024 * 1024 else f"{max(1, round(n / 1024))} Ko"


def _jour(d):
    """« Aujourd'hui », « Hier » ou « lundi 1 décembre 2026 » (date locale)."""
    from django.utils.formats import date_format
    jour, aujourdhui = timezone.localtime(d).date(), timezone.localdate()
    if jour == aujourdhui:
        return "Aujourd'hui"
    if (aujourdhui - jour).days == 1:
        return 'Hier'
    return date_format(jour, 'l j F Y')


def _initiales(nom):
    mots = [m for m in nom.replace('-', ' ').split() if m]
    return ''.join(m[0] for m in mots[:2]).upper() or '?'


def _preparer(messages_, user, jour_avant=None, recu=0, lu=0):
    """Pour l'affichage : de_moi, nom et initiales de l'auteur, taille du fichier, séparateur de jour (le premier
    message d'un jour, sauf s'il suit `jour_avant`, jour du dernier message déjà affiché) et, pour ses propres
    messages, l'état comme WhatsApp : envoyé (✓), reçu (✓✓ gris), lu (✓✓ bleu)."""
    for m in messages_:
        m.de_moi = m.auteur_id == user.pk
        m.etat = ('lu' if m.pk <= lu else 'recu' if m.pk <= recu else 'envoye') if m.de_moi else ''
        m.nom_auteur = nom_de(m.auteur)
        m.initiales = _initiales(m.nom_auteur)
        m.taille_txt = _taille(m.taille) if m.fichier else ''
        jour = timezone.localtime(m.date).date()
        m.libelle_jour = _jour(m.date) if jour != jour_avant else ''
        jour_avant = jour
    return messages_


# ------------------------------------------------------------------ pages

@login_required
@messagerie_requise
def messages_liste(request):
    user = request.user
    conversations = list(Conversation.objects.filter(participations__utilisateur=user)
                         .prefetch_related('participations__utilisateur__profil_personnel').distinct()[:300])
    nb = dict(MessageCollegue.objects.filter(conversation__participations__utilisateur=user,
                                             id__gt=F('conversation__participations__dernier_lu'))
              .exclude(auteur=user).values_list('conversation').annotate(n=Count('id')))
    derniers = {m.conversation_id: m for m in MessageCollegue.objects.filter(
        pk__in=MessageCollegue.objects.filter(conversation__in=conversations).values('conversation')
        .annotate(d=Max('id')).values('d')).select_related('auteur__profil_personnel')}
    q = (request.GET.get('q') or '').strip().lower()
    # Recherche (comme WhatsApp) : nom de la conversation, texte des messages, noms des fichiers joints ; on peut la
    # limiter à une conversation (?c=). Les conversations dont un message correspond restent dans la liste.
    dans = None
    if (request.GET.get('c') or '').isdigit():
        dans = next((c for c in conversations if c.pk == int(request.GET['c'])), None)
    trouves = []
    if q:
        qs = MessageCollegue.objects.filter(conversation__in=[dans] if dans else conversations)
        for mot in q.split()[:5]:
            qs = qs.filter(Q(texte__icontains=mot) | Q(nom_fichier__icontains=mot))
        trouves = list(qs.select_related('auteur__profil_personnel', 'conversation').order_by('-pk')[:NB_RESULTATS])
        titres = {c.pk: _titre(c, user) for c in conversations}
        for m in trouves:
            m.titre_conversation = titres.get(m.conversation_id, '')
            m.nom_auteur = 'Vous' if m.auteur_id == user.pk else nom_de(m.auteur)
    avec_message = {m.conversation_id for m in trouves}
    lignes = []
    for c in conversations:
        titre = _titre(c, user)
        if dans and c.pk != dans.pk:
            continue
        if q and q not in titre.lower() and c.pk not in avec_message:
            continue
        d = derniers.get(c.pk)
        lignes.append({'c': c, 'titre': titre, 'non_lus': nb.get(c.pk, 0), 'dernier': d,
                       'auteur_dernier': ('Vous' if d and d.auteur_id == user.pk else nom_de(d.auteur) if d else ''),
                       'membres': len(c.participations.all())})
    return render(request, 'pfe/messages/liste.html', {
        'lignes': lignes, 'q': request.GET.get('q', ''), 'trouves': trouves, 'nb_resultats_max': NB_RESULTATS,
        'dans': dans, 'titre_dans': _titre(dans, user) if dans else '', 'actif': 'messages'})


@login_required
@messagerie_requise
def messages_nouvelle(request):
    """Nouvelle conversation : un collègue (reprend la conversation à deux si elle existe) ou un groupe."""
    user = request.user
    choix = collegues(user)
    erreur = ''
    if request.method == 'POST':
        ids = {int(x) for x in request.POST.getlist('membres') if x.isdigit()}
        membres = [p.utilisateur for p in choix if p.utilisateur_id in ids]
        titre = ' '.join((request.POST.get('titre') or '').split())[:120]
        if not membres:
            erreur = "Choisissez au moins un collègue."
        elif len(membres) == 1 and not titre:
            autre = membres[0]
            existante = (Conversation.objects.filter(est_groupe=False, participations__utilisateur=user)
                         .filter(participations__utilisateur=autre).first())
            if existante:
                return redirect('conversation', pk=existante.pk)
            c = _creer(user, [autre], groupe=False)
            return redirect('conversation', pk=c.pk)
        else:
            if not titre:
                erreur = "Donnez un nom au groupe (ex. « Notes S5 Génie informatique »)."
            else:
                c = _creer(user, membres, groupe=True, titre=titre)
                alertes.success(request, f"Groupe « {titre} » créé avec {len(membres)} collègue(s).")
                return redirect('conversation', pk=c.pk)
    return render(request, 'pfe/messages/nouvelle.html', {
        'collegues': choix, 'erreur': erreur, 'post': request.POST,
        'choisis': {int(x) for x in request.POST.getlist('membres') if x.isdigit()}, 'actif': 'messages'})


def _creer(createur, membres, groupe, titre=''):
    with transaction.atomic():
        c = Conversation.objects.create(est_groupe=groupe, titre=titre if groupe else '', cree_par=createur)
        Participation.objects.bulk_create([Participation(conversation=c, utilisateur=u)
                                           for u in [createur] + list(membres)])
    return c


@login_required
@messagerie_requise
def conversation(request, pk):
    """
    Fil de la conversation ; envoi d'un message : texte et / ou fichiers. Comme sur WhatsApp, plusieurs fichiers
    peuvent partir en un seul envoi (10 au plus) : un message par fichier, le texte accompagne le premier. Un seul
    fichier refusé (type, taille) : rien n'est envoyé.
    """
    p = _participation(request, pk)
    c = p.conversation
    if request.method == 'POST':
        texte = (request.POST.get('texte') or '').strip()[:5000]
        fichiers = request.FILES.getlist('fichier')
        erreurs = []
        if len(fichiers) > NB_FICHIERS_MAX:
            erreurs.append(f"{len(fichiers)} fichiers choisis : {NB_FICHIERS_MAX} au plus par envoi.")
        for f in fichiers:
            ext = os.path.splitext(f.name)[1].lower().lstrip('.')
            if ext not in EXTENSIONS:
                erreurs.append(f"« {f.name} » : type de fichier non accepté (.{ext}). Acceptés : Excel, CSV, PDF, "
                               f"Word, PowerPoint, images, texte, ZIP.")
            elif f.size > TAILLE_MAX:
                erreurs.append(f"« {f.name} » : fichier trop lourd ({_taille(f.size)}), 15 Mo au plus.")
        if not texte and not fichiers:
            erreurs.append("Écrivez un message ou joignez un fichier.")
        if erreurs:
            alertes.error(request, ' '.join(erreurs) + (" Rien n'a été envoyé." if fichiers else ''))
        else:
            with transaction.atomic():
                for i, f in enumerate(fichiers or [None]):
                    m = MessageCollegue(conversation=c, auteur=request.user, texte=texte if i == 0 else '')
                    if f:
                        m.nom_fichier, m.taille = os.path.basename(f.name)[:200], f.size
                        m.fichier.save(f.name, f, save=False)
                    m.save()
                Conversation.objects.filter(pk=c.pk).update(derniere_activite=timezone.now())
                Participation.objects.filter(pk=p.pk).update(dernier_lu=m.pk)
        return redirect(f"{reverse('conversation', args=[c.pk])}#bas")
    fil = list(c.messages.select_related('auteur__profil_personnel').order_by('-pk')[:NB_MESSAGES])[::-1]
    # Message trouvé par la recherche, plus ancien que les 200 derniers : le fil part de lui jusqu'au dernier
    vers = int(request.GET['vers']) if (request.GET.get('vers') or '').isdigit() else None
    if vers and fil and vers < fil[0].pk and c.messages.filter(pk=vers).exists():
        fil = list(c.messages.select_related('auteur__profil_personnel').filter(pk__gte=vers)
                   .order_by('-pk')[:NB_MESSAGES_VERS])[::-1]
    if fil and fil[-1].pk > p.dernier_lu:
        Participation.objects.filter(pk=p.pk).update(dernier_lu=fil[-1].pk, dernier_recu=fil[-1].pk)
    membres = list(c.participations.select_related('utilisateur__profil_personnel').order_by('ajoute_le'))
    recu, lu = etat_lecture(c, request.user)
    return render(request, 'pfe/messages/conversation.html', {
        'c': c, 'titre': _titre(c, request.user), 'fil': _preparer(fil, request.user, recu=recu, lu=lu),
        'tronque': c.messages.count() > len(fil), 'nb_affiches': len(fil), 'dernier': fil[-1].pk if fil else 0,
        'vers': vers,
        'membres': [{'u': x.utilisateur, 'nom': nom_de(x.utilisateur)} for x in membres],
        'gere_membres': c.est_groupe and (c.cree_par_id == request.user.pk or request.user.is_superuser),
        'a_ajouter': collegues(request.user).exclude(utilisateur__in=[x.utilisateur_id for x in membres]),
        'nb_fichiers': c.messages.exclude(fichier='').count(), 'onglet': 'messages',
        'extensions': ','.join(f'.{e}' for e in sorted(EXTENSIONS)), 'nb_fichiers_max': NB_FICHIERS_MAX,
        'actif': 'messages'})


@login_required
@messagerie_requise
def conversation_nouveaux(request, pk):
    """Messages arrivés après ?apres=<id> (HTML prêt à ajouter au fil) et nombre total de non-lus."""
    p = _participation(request, pk)
    try:
        apres = int(request.GET.get('apres') or 0)
    except ValueError:
        apres = 0
    nouveaux = list(p.conversation.messages.filter(pk__gt=apres).select_related('auteur__profil_personnel'))
    precedent = p.conversation.messages.filter(pk__lte=apres).order_by('-pk').values_list('date', flat=True).first()
    jour_avant = timezone.localtime(precedent).date() if precedent else None
    if nouveaux:
        Participation.objects.filter(pk=p.pk, dernier_lu__lt=nouveaux[-1].pk).update(
            dernier_lu=nouveaux[-1].pk, dernier_recu=nouveaux[-1].pk)
    marquer_recus(request.user)
    recu, lu = etat_lecture(p.conversation, request.user)
    html = render_to_string('pfe/messages/_bulles.html', {
        'fil': _preparer(nouveaux, request.user, jour_avant, recu=recu, lu=lu), 'c': p.conversation}, request=request)
    return JsonResponse({'html': html, 'dernier': nouveaux[-1].pk if nouveaux else apres,
                         'non_lus': non_lus(request.user), 'recu': recu, 'lu': lu})


@login_required
@messagerie_requise
def messages_compteur(request):
    marquer_recus(request.user)
    return JsonResponse({'non_lus': non_lus(request.user)})


@login_required
@messagerie_requise
def conversation_fichiers(request, pk):
    """Onglet « Fichiers partagés » de la conversation."""
    p = _participation(request, pk)
    c = p.conversation
    fichiers = _preparer(list(c.messages.exclude(fichier='').select_related('auteur__profil_personnel')
                              .order_by('-pk')), request.user)
    return render(request, 'pfe/messages/fichiers.html', {
        'c': c, 'titre': _titre(c, request.user), 'fichiers': fichiers, 'onglet': 'fichiers',
        'nb_fichiers': len(fichiers), 'actif': 'messages'})


@login_required
@messagerie_requise
def message_fichier(request, pk):
    """Téléchargement d'une pièce jointe : seulement pour les membres de la conversation."""
    m = get_object_or_404(MessageCollegue, pk=pk)
    if not m.fichier or not Participation.objects.filter(conversation_id=m.conversation_id,
                                                         utilisateur=request.user).exists():
        raise Http404
    try:
        flux = m.fichier.open('rb')
    except FileNotFoundError:
        raise Http404("Fichier introuvable sur le serveur.")
    return FileResponse(flux, as_attachment=True, filename=m.nom_fichier or os.path.basename(m.fichier.name))


@login_required
@messagerie_requise
@require_POST
def message_supprimer(request, pk):
    """Seul l'auteur supprime son message (et son fichier)."""
    m = get_object_or_404(MessageCollegue, pk=pk)
    if m.auteur_id != request.user.pk:
        raise PermissionDenied("Vous ne pouvez supprimer que vos propres messages.")
    conversation_id = m.conversation_id
    if m.fichier:
        m.fichier.delete(save=False)
    m.delete()
    alertes.success(request, "Message supprimé.")
    retour = request.POST.get('retour')
    return redirect('conversation_fichiers' if retour == 'fichiers' else 'conversation', pk=conversation_id)


@login_required
@messagerie_requise
@require_POST
def conversation_membres(request, pk):
    """Groupe : son créateur (ou le super utilisateur) ajoute ou retire des membres."""
    p = _participation(request, pk)
    c = p.conversation
    if not c.est_groupe or not (c.cree_par_id == request.user.pk or request.user.is_superuser):
        raise PermissionDenied("Seul le créateur du groupe gère ses membres.")
    if request.POST.get('action') == 'ajouter':
        ids = {int(x) for x in request.POST.getlist('membres') if x.isdigit()}
        nouveaux = [x.utilisateur for x in collegues(request.user) if x.utilisateur_id in ids]
        for u in nouveaux:
            Participation.objects.get_or_create(conversation=c, utilisateur=u)
        if nouveaux:
            alertes.success(request, f"{len(nouveaux)} membre(s) ajouté(s).")
    elif request.POST.get('action') == 'retirer':
        uid = request.POST.get('utilisateur')
        if uid and uid.isdigit() and int(uid) != request.user.pk:
            Participation.objects.filter(conversation=c, utilisateur_id=int(uid)).delete()
            alertes.success(request, "Membre retiré du groupe.")
    return redirect('conversation', pk=c.pk)


@login_required
@messagerie_requise
@require_POST
def conversation_quitter(request, pk):
    """Quitter un groupe ; s'il en était le créateur, le plus ancien membre restant le devient."""
    p = _participation(request, pk)
    c = p.conversation
    if not c.est_groupe:
        raise PermissionDenied("On ne quitte pas une conversation à deux.")
    with transaction.atomic():
        p.delete()
        if c.cree_par_id == request.user.pk:
            suivant = c.participations.order_by('ajoute_le', 'pk').first()
            Conversation.objects.filter(pk=c.pk).update(cree_par=suivant.utilisateur if suivant else None)
    alertes.success(request, f"Vous avez quitté le groupe « {c.titre} ».")
    return redirect('messages_liste')


@login_required
@messagerie_requise
@require_POST
def conversation_supprimer(request, pk):
    """
    Supprimer un groupe pour tous ses membres : son créateur (ou le super utilisateur) seulement. Tous les messages
    et tous les fichiers partagés du groupe sont effacés définitivement (stockage privé compris).
    """
    p = _participation(request, pk)
    c = p.conversation
    if not c.est_groupe or not (c.cree_par_id == request.user.pk or request.user.is_superuser):
        raise PermissionDenied("Seul le créateur du groupe peut le supprimer.")
    titre = c.titre
    with transaction.atomic():
        fichiers = [m.fichier for m in c.messages.exclude(fichier='')]
        c.delete()                              # messages et participations suivent (CASCADE)
    for f in fichiers:                          # après la suppression en base : jamais de message sans son fichier
        f.delete(save=False)
    alertes.success(request, f"Groupe « {titre} » supprimé, avec ses messages et ses fichiers.")
    return redirect('messages_liste')
