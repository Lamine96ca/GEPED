"""
Problèmes de bourses (règles : pfe/bourses.py) : page publique de signalement (INE + matricule, sans compte) et
suivi par la scolarité (liste, filtres, suivi, export Excel au format du Service de la Scolarité).
"""
import datetime

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from . import bourses
from .models import ReglageBourses, SignalementBourse
from .roles import bourses_requises

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def bourse_signaler(request):
    """Page PUBLIQUE : l'étudiant qui n'a pas reçu sa bourse signale son problème."""
    contexte = {'valeurs': {}, 'erreurs': [], 'problemes': SignalementBourse.PROBLEMES,
                'problemes_telephone': SignalementBourse.PROBLEMES_TELEPHONE, 'contact': settings.GPED_ATTESTATION,
                'longueur': bourses.LONGUEUR_TEXTE}
    if not ReglageBourses.actuel().lien_ouvert:   # lien fermé par la scolarité : aucune demande acceptée
        contexte['ferme'] = True
    elif request.method == 'POST':
        valeurs, erreurs = bourses.lire(request.POST)
        contexte['valeurs'] = valeurs
        attente = bourses.bloque(request)
        if attente:
            erreurs = [f"Trop d'essais : réessayez dans {attente // 60 + 1} minute(s)."]
        else:
            etudiant = bourses.identifier(valeurs['ine'], valeurs['matricule'])
            repete = bourses.niveau_repete(etudiant) if etudiant else None
            deja = bourses.en_cours(etudiant) if etudiant and not repete else None
            if repete:                    # inscrit deux fois au même niveau : pas de bourse, rien n'est enregistré
                bourses.compter(request)
                erreurs = []
                contexte.update({'repete': {'etudiant': etudiant, 'niveau': repete[0], 'annees': repete[1]},
                                 'valeurs': {}})
            elif deja:                      # une seule demande à la fois : celle-ci est déjà en traitement
                bourses.compter(request)
                erreurs = []
                contexte.update({'deja': deja, 'valeurs': {}})
            elif erreurs:
                pass
            elif etudiant is None:
                bourses.echec(request)
                erreurs = ["Cet INE et ce matricule ne correspondent à aucun étudiant de l'IST de Mamou. Vérifiez-les "
                           "sur votre carte d'étudiant ou votre fiche d'inscription."]
            else:
                bourses.compter(request)
                contexte.update({'envoye': bourses.enregistrer(etudiant, valeurs), 'valeurs': {}})
        contexte['erreurs'] = erreurs
    reponse = render(request, 'pfe/bourse_signaler.html', contexte)
    reponse['X-Robots-Tag'] = 'noindex, nofollow'
    return reponse


def _jour(valeur):
    try:
        return datetime.date.fromisoformat((valeur or '').strip())
    except ValueError:
        return None


def _filtres(request):
    g = request.GET
    return {'q': (g.get('q') or '').strip(), 'jour': _jour(g.get('jour')),
            'probleme': g.get('probleme') if g.get('probleme') in dict(SignalementBourse.PROBLEMES) else '',
            'statut': g.get('statut') if g.get('statut') in dict(SignalementBourse.STATUTS) else '',
            'message': g.get('message') if g.get('message') in ('oui', 'non') else ''}


@login_required
@bourses_requises
def bourses_liste(request):
    reglage = ReglageBourses.actuel()
    if request.method == 'POST' and request.POST.get('lien') in ('ouvrir', 'fermer'):
        reglage.lien_ouvert = request.POST['lien'] == 'ouvrir'
        reglage.modifie_par = request.user
        reglage.save()
        if reglage.lien_ouvert:
            messages.success(request, "Le lien public est ouvert : les étudiants peuvent de nouveau signaler leur problème.")
        else:
            messages.success(request, "Le lien public est fermé : les étudiants ne peuvent plus envoyer de demande.")
        return redirect(request.get_full_path())
    if request.method == 'POST':
        s = get_object_or_404(SignalementBourse, pk=request.POST.get('signalement'))
        if request.POST.get('statut') in dict(SignalementBourse.STATUTS):
            s.statut = request.POST['statut']
        s.note_scolarite = (request.POST.get('note') or '').strip()[:255]
        s.traite_par = request.user
        s.save()
        messages.success(request, f"Suivi de {s.etudiant.prenom} {s.etudiant.nom} enregistré.")
        return redirect(request.get_full_path())

    f = _filtres(request)
    qs = SignalementBourse.objects.select_related('etudiant')
    if f['q']:
        for mot in f['q'].split():
            qs = qs.filter(Q(etudiant__nom__icontains=mot) | Q(etudiant__prenom__icontains=mot)
                           | Q(etudiant__matricule__icontains=mot) | Q(etudiant__ine__icontains=mot)
                           | Q(telephone__icontains=mot) | Q(nouveau_telephone__icontains=mot))
    if f['probleme']:
        qs = qs.filter(probleme=f['probleme'])
    if f['statut']:
        qs = qs.filter(statut=f['statut'])
    if f['message']:
        qs = qs.filter(message_recu=f['message'] == 'oui')
    if f['jour']:
        qs = qs.filter(date_demande=f['jour'])

    if request.GET.get('export') == 'xlsx':
        if not f['jour']:                    # les demandes sont traitées par jour : la date est obligatoire
            messages.error(request, "Choisissez la date des demandes à exporter.")
            return redirect(f"{request.path}?{_sans_page_texte(request)}")
        r = HttpResponse(bourses.classeur(qs.order_by('etudiant__nom', 'etudiant__prenom'), f['jour']),
                         content_type=XLSX)
        r['Content-Disposition'] = f'attachment; filename="IST_Probleme_Bourses_{f["jour"]:%d%m%Y}.xlsx"'

        return r

    page = Paginator(qs, 50).get_page(request.GET.get('page'))
    derniere = bourses.inscriptions([s.etudiant_id for s in page])
    for s in page:
        s.inscription = derniere.get(s.etudiant_id)
    comptes = dict(SignalementBourse.objects.values_list('statut').annotate(n=Count('id')))
    jours = list(SignalementBourse.objects.values_list('date_demande').annotate(n=Count('id'))
                 .order_by('-date_demande'))
    return render(request, 'pfe/bourses_liste.html', {'reglage': reglage,
        'actif': 'bourses', 'page': page, 'f': f, 'problemes': SignalementBourse.PROBLEMES,
        'statuts': SignalementBourse.STATUTS, 'jours': jours, 'autres_filtres': _sans(request, 'jour'),
        'statuts_comptes': [(c, lib, comptes.get(c, 0)) for c, lib in SignalementBourse.STATUTS],
        'total': sum(comptes.values()), 'base_query': _sans_page_texte(request)})


def _sans_page_texte(request):
    q = request.GET.copy()
    for cle in ('page', 'export'):
        q.pop(cle, None)
    return q.urlencode()


def _sans_page(request):
    return _sans(request)


def _sans(request, *cles):
    """Filtres actuels sans la page (ni les clés données), pour les liens et le formulaire d'export."""
    q = request.GET.copy()
    for cle in ('page', 'export') + cles:
        q.pop(cle, None)
    return list(q.items())


@login_required
@bourses_requises
def bourses_importer(request):
    """Ajouter les demandes déjà reçues par la scolarité, à partir de la liste Excel (même format que l'export)."""
    if request.GET.get('modele'):
        r = HttpResponse(bourses.classeur([]), content_type=XLSX)
        r['Content-Disposition'] = 'attachment; filename="modele_import_problemes_bourses.xlsx"'
        return r
    from django.utils import timezone
    rapport, erreur = None, ''
    jour = timezone.localdate()
    if request.method == 'POST':
        fichier = request.FILES.get('fichier')
        try:
            jour = _jour(request.POST.get('jour'))
            if not jour:
                jour = timezone.localdate()
                raise ValueError("Indiquez la date des demandes (le jour où la scolarité les a reçues).")
            if jour > timezone.localdate():
                raise ValueError("La date des demandes ne peut pas être dans le futur.")
            if not fichier:
                raise ValueError("Choisissez le fichier Excel des demandes.")
            rapport = bourses.importer(fichier, request.user, simulation=request.POST.get('simulation') == 'on',
                                       jour=jour)
        except ValueError as e:
            erreur = str(e)
        else:
            if not rapport.simulation and rapport.crees:
                n = len(rapport.crees)
                messages.success(request, f"{n} demande{'s' if n > 1 else ''} ajoutée{'s' if n > 1 else ''}.")
    return render(request, 'pfe/bourses_importer.html', {'rapport': rapport, 'erreur': erreur, 'jour': jour,
                                                         'actif': 'bourses'})
