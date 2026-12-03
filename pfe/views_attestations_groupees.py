"""
Impression groupée des attestations d'inscription (première inscription : L1, 1ère Année, M1), par programme.
Voir pfe/attestations_groupees.py pour les règles. Scolarité : tous les programmes ; directeur de Master : les siens.
"""
import io
import zipfile

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils.http import urlencode
from django.utils.text import slugify

from . import liste
from .attestations import pdf_attestations_groupees
from .attestations_groupees import delivrer, groupes
from .models import Service, Session
from .roles import attestations_requise, get_profil


def _programmes(profil):
    qs = Service.objects.filter(programme=True).order_by('nom')
    if not profil.est_scolarite:
        qs = qs.filter(pk__in=profil.masters_diriges)
    return list(qs)


def _choix(request, profil):
    """Session, programmes choisis (un ou « tous ») et option redoublants, lus dans GET ou POST."""
    donnees = request.POST if request.method == 'POST' else request.GET
    sessions = list(Session.objects.order_by('-annee'))
    sid = donnees.get('session', '')
    session = next((s for s in sessions if str(s.pk) == sid), None) or liste.session_par_defaut()
    programmes = _programmes(profil)
    choix = donnees.get('programme', '')
    if choix == 'tous':
        choisis = programmes
    else:
        choisis = [p for p in programmes if str(p.pk) == choix]
    return {'sessions': sessions, 'session': session, 'programmes': programmes, 'programme': choix,
            'choisis': choisis, 'redoublants': donnees.get('redoublants') == '1'}


@login_required
@attestations_requise
def attestations_groupees(request):
    profil = get_profil(request)
    c = _choix(request, profil)
    liste_groupes = groupes(c['session'], [p.pk for p in c['choisis']], c['redoublants']) if c['choisis'] else []
    params = {'session': c['session'].pk, 'programme': c['programme']}
    if c['redoublants']:
        params['redoublants'] = '1'
    retour = f"{reverse('attestations_groupees')}?{urlencode(params)}"

    if request.method == 'POST' and request.POST.get('action') == 'delivrer':
        nouvelles = sum(g.nouvelles for g in liste_groupes)
        session_actuelle = liste.session_par_defaut()
        for g in liste_groupes:
            delivrer(g, session_actuelle)
        total = sum(len(g.retenus) for g in liste_groupes)
        messages.success(request, f"{total} attestation{'s' if total > 1 else ''} prête{'s' if total > 1 else ''} à "
                                  f"imprimer, dont {nouvelles} nouvelle{'s' if nouvelles > 1 else ''} "
                                  f"(numéro et QR code attribués).")
        return redirect(f"{retour}&pret=1")

    if request.GET.get('pdf') == '1' and liste_groupes:
        return _pdf(request, c, liste_groupes)

    return render(request, 'pfe/attestations_groupees.html', {
        **c, 'groupes': liste_groupes, 'retour': retour, 'pret': request.GET.get('pret') == '1',
        'total_retenus': sum(len(g.retenus) for g in liste_groupes),
        'total_nouvelles': sum(g.nouvelles for g in liste_groupes),
        'total_deja': sum(g.deja for g in liste_groupes),
        'total_ecartes': sum(len(g.ecartes) for g in liste_groupes),
        'actif': 'attestations',
    })


def _pdf(request, c, liste_groupes):
    """Le PDF d'un programme ; pour « tous », un ZIP avec un PDF par programme. Seules les attestations déjà
    délivrées sont imprimées (rien n'est créé ici)."""
    from .views import url_verification
    url = lambda a: url_verification(request, a)            # noqa: E731
    annee = slugify(c['session'].annee)
    fichiers = []
    for g in liste_groupes:
        attestations = [i.attestation for i in g.retenus if i.attestation is not None]
        if attestations:
            titre = f"Attestations d'inscription – {g.filiere.nom} – {c['session'].annee}"
            fichiers.append((f"attestations_inscription_{slugify(g.filiere.nom)}_{annee}.pdf",
                             pdf_attestations_groupees(attestations, url, titre)))
    if not fichiers:
        messages.warning(request, "Aucune attestation délivrée pour ce choix : cliquez d'abord sur « Délivrer ».")
        return redirect(f"{reverse('attestations_groupees')}?{urlencode({'session': c['session'].pk, 'programme': c['programme']})}")
    if c['programme'] != 'tous':
        nom, contenu = fichiers[0]
        reponse = HttpResponse(contenu, content_type='application/pdf')
        reponse['Content-Disposition'] = f'inline; filename="{nom}"'
    else:
        flux = io.BytesIO()
        with zipfile.ZipFile(flux, 'w', zipfile.ZIP_DEFLATED) as z:
            for nom, contenu in fichiers:
                z.writestr(nom, contenu)
        reponse = HttpResponse(flux.getvalue(), content_type='application/zip')
        reponse['Content-Disposition'] = f'attachment; filename="attestations_inscription_{annee}.zip"'
    reponse['Cache-Control'] = 'no-store, private'
    return reponse
