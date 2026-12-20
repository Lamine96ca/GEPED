"""
Textes réglementaires (lois, décrets, arrêtés, règlement intérieur…).

  - Espace de chaque utilisateur (étudiant, enseignant, personnel) : liste et recherche des textes publiés.
  - Gestion (Direction Générale et super administrateur) : ajouter, modifier, publier ou retirer, supprimer.
    Tous les autres comptes (scolarité, DGE, départements, enseignants, étudiants) consultent seulement.
  - Pages publiques /textes/ (sans compte), ouvertes aux moteurs de recherche : une page par texte (titre, numéro,
    date, résumé, données structurées « Legislation ») et le PDF. robots.txt et sitemap.xml les signalent.
"""
from django import forms
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Max, Q
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from .models import TexteReglementaire, stockage_prive
from .roles import get_profil

TAILLE_MAX_TEXTE = 40 * 1024 * 1024          # 40 Mo : un scan en noir et blanc, 150 à 200 ppp


def peut_gerer_textes(request):
    """Ajouter, modifier, retirer un texte : la Direction Générale et le super administrateur ; les autres
    consultent."""
    return request.user.is_authenticated and (request.user.is_superuser or get_profil(request).est_dg)


def _url_absolue(request, chemin):
    """Adresse complète (sitemap, adresse canonique) : GPED_URL_PUBLIQUE en production, sinon celle de la requête."""
    base = getattr(settings, 'GPED_URL_PUBLIQUE', '')
    return f'{base}{chemin}' if base else request.build_absolute_uri(chemin)


def _rechercher(qs, params):
    """Recherche (objet, numéro, résumé, autorité) et filtre par type, communs aux listes interne et publique."""
    for terme in (params.get('q') or '').split()[:6]:
        qs = qs.filter(Q(titre__icontains=terme) | Q(numero__icontains=terme) | Q(resume__icontains=terme)
                       | Q(autorite__icontains=terme))
    type_ = params.get('type')
    if type_ in dict(TexteReglementaire.TYPES):
        qs = qs.filter(type=type_)
    return qs


def _contexte_liste(qs, params):
    types_presents = set(qs.values_list('type', flat=True))
    return {'textes': _rechercher(qs, params), 'q': (params.get('q') or '').strip(),
            'type_choisi': params.get('type') or '',
            'types': [(c, l) for c, l in TexteReglementaire.TYPES if c in types_presents]}


# ----------------------------------------------------------------- espace des utilisateurs

@login_required
def textes_liste(request):
    """Textes publiés, dans l'espace de chaque utilisateur ; les gestionnaires voient aussi les textes non publiés."""
    gerer = peut_gerer_textes(request)
    qs = TexteReglementaire.objects.all() if gerer else TexteReglementaire.objects.filter(publie=True)
    return render(request, 'pfe/textes/liste.html', {**_contexte_liste(qs, request.GET), 'actif': 'textes',
                                                     'peut_gerer': gerer})


class TexteForm(forms.ModelForm):
    class Meta:
        model = TexteReglementaire
        fields = ['type', 'numero', 'titre', 'date_signature', 'autorite', 'resume', 'fichier', 'publie']
        widgets = {'date_signature': forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'),
                   'resume': forms.Textarea(attrs={'rows': 4}),
                   'fichier': forms.FileInput(attrs={'accept': 'application/pdf,.pdf'})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nom, champ in self.fields.items():
            if nom != 'publie':
                champ.widget.attrs.setdefault('class', 'form-select' if nom == 'type' else 'form-control')
        if self.instance.pk:
            self.fields['fichier'].required = False
            self.fields['fichier'].help_text = 'Laissez vide pour garder le PDF actuel.'

    def clean_fichier(self):
        fichier = self.cleaned_data.get('fichier')
        if not fichier or not hasattr(fichier, 'content_type'):          # modification sans nouveau PDF
            return self.instance.fichier if self.instance.pk else fichier
        if fichier.size > TAILLE_MAX_TEXTE:
            raise forms.ValidationError(
                f'Le PDF fait {fichier.size / 1048576:.0f} Mo : 40 Mo au plus. Scannez en noir et blanc à 150 ou '
                '200 ppp, ou compressez le PDF.')
        debut = fichier.read(5)
        fichier.seek(0)
        if not str(fichier.name).lower().endswith('.pdf') or debut != b'%PDF-':
            raise forms.ValidationError('Le texte doit être un fichier PDF.')
        return fichier


def _gestion_requise(request):
    if not peut_gerer_textes(request):
        raise PermissionDenied('Les textes réglementaires sont enregistrés par la Direction Générale.')


def _enregistrer(request, form):
    """Le PDF est écrit explicitement dans le stockage privé (comme les guides), puis l'ancien est effacé."""
    from django.utils import timezone
    from django.utils.text import slugify
    fichier = request.FILES.get('fichier')
    ancien = TexteReglementaire.objects.filter(pk=form.instance.pk).values_list('fichier', flat=True).first() \
        if form.instance.pk else None
    texte = form.save(commit=False)
    if fichier:
        nom = slugify(f'{texte.get_type_display()} {texte.numero}')[:80] or 'texte'
        texte.fichier = stockage_prive().save(f'textes/{timezone.now():%Y}/{nom}.pdf', fichier)
        texte.taille = fichier.size
        if ancien:
            stockage_prive().delete(ancien)
    if not texte.pk:
        texte.ajoute_par = request.user
    texte.save()
    return texte


@login_required
def texte_ajouter(request):
    _gestion_requise(request)
    form = TexteForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        texte = _enregistrer(request, form)
        messages.success(request, f'« {texte.intitule} » est ajouté'
                                  f'{" et publié" if texte.publie else " (non publié)"}.')
        return redirect('textes_liste')
    return render(request, 'pfe/textes/formulaire.html', {'form': form, 'actif': 'textes', 'texte': None})


@login_required
def texte_modifier(request, pk):
    _gestion_requise(request)
    texte = get_object_or_404(TexteReglementaire, pk=pk)
    form = TexteForm(request.POST or None, request.FILES or None, instance=texte)
    if request.method == 'POST' and form.is_valid():
        texte = _enregistrer(request, form)
        messages.success(request, f'« {texte.intitule} » est modifié.')
        return redirect('textes_liste')
    return render(request, 'pfe/textes/formulaire.html', {'form': form, 'actif': 'textes', 'texte': texte})


@login_required
@require_POST
def texte_supprimer(request, pk):
    _gestion_requise(request)
    texte = get_object_or_404(TexteReglementaire, pk=pk)
    nom, intitule = texte.fichier.name, texte.intitule
    texte.delete()
    if nom:
        stockage_prive().delete(nom)
    messages.success(request, f'« {intitule} » est supprimé.')
    return redirect('textes_liste')


# ----------------------------------------------------------------- pages publiques (moteurs de recherche)

NOM_SITE = 'GePed'
ETABLISSEMENT = 'Institut Supérieur de Technologie de Mamou'


def _json_ld(*objets):
    """Données structurées schema.org (balise <script type="application/ld+json">), « < » échappé."""
    import json
    from django.utils.safestring import mark_safe
    contenu = json.dumps(list(objets) if len(objets) > 1 else objets[0], ensure_ascii=False)
    return mark_safe(contenu.replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026'))


def _site(url_site):
    """WebSite : le nom « GePed » est celui que les moteurs affichent comme source."""
    return {'@context': 'https://schema.org', '@type': 'WebSite', 'name': NOM_SITE,
            'alternateName': f'{NOM_SITE} · {ETABLISSEMENT}', 'url': url_site, 'inLanguage': 'fr'}

# Pages publiques : icône de chaque type de texte
ICONES_TYPES = {'loi': 'bi-bank', 'ordonnance': 'bi-bank2', 'decret': 'bi-award', 'arrete': 'bi-file-earmark-ruled',
                'decision': 'bi-patch-check', 'circulaire': 'bi-envelope-paper', 'note_service': 'bi-sticky',
                'reglement_interieur': 'bi-building', 'reglement_etudes': 'bi-mortarboard', 'autre': 'bi-file-earmark-text'}


def _avec_icones(textes):
    textes = list(textes)
    for t in textes:
        t.icone = ICONES_TYPES.get(t.type, 'bi-file-earmark-text')
    return textes


def textes_public(request):
    qs = TexteReglementaire.objects.filter(publie=True)
    url_liste, url_site = _url_absolue(request, reverse('textes_public')), _url_absolue(request, '/')
    contexte = _contexte_liste(qs, request.GET)
    contexte['textes'] = _avec_icones(contexte['textes'])
    par_type = dict(qs.values_list('type').annotate(n=Count('id')))
    contexte.update({'total_publies': sum(par_type.values()),
                     'types_publics': [(c, l, par_type[c], ICONES_TYPES.get(c)) for c, l in contexte['types']],
                     'derniere_maj': qs.aggregate(m=Max('date_modification'))['m']})
    collection = {'@context': 'https://schema.org', '@type': 'CollectionPage', 'name': 'Textes réglementaires',
                  'url': url_liste, 'inLanguage': 'fr', 'isPartOf': {'@type': 'WebSite', 'name': NOM_SITE,
                                                                       'url': url_site},
                  'hasPart': [{'@type': 'Legislation', 'name': t.intitule_complet,
                               'url': _url_absolue(request, t.get_absolute_url())} for t in contexte['textes'][:100]]}
    return render(request, 'pfe/textes/public_liste.html', {
        **contexte, 'url_canonique': url_liste, 'url_site': url_site, 'nom_site': NOM_SITE,
        'json_ld': _json_ld(_site(url_site), collection)})


def _texte_visible(request, slug):
    texte = get_object_or_404(TexteReglementaire, slug=slug)
    if not texte.publie and not peut_gerer_textes(request):
        raise Http404
    return texte


def texte_public(request, slug):
    texte = _texte_visible(request, slug)
    url = _url_absolue(request, texte.get_absolute_url())
    url_pdf = _url_absolue(request, reverse('texte_pdf', args=[texte.slug]))
    url_liste, url_site = _url_absolue(request, reverse('textes_public')), _url_absolue(request, '/')
    loi = {'@context': 'https://schema.org', '@type': 'Legislation', 'name': texte.intitule_complet,
           'headline': texte.intitule_complet[:110], 'legislationType': texte.get_type_display(),
           'legislationJurisdiction': 'GN', 'inLanguage': 'fr', 'url': url,
           'isPartOf': {'@type': 'WebSite', 'name': NOM_SITE, 'url': url_site},
           'publisher': {'@type': 'Organization', 'name': f'{NOM_SITE} · {ETABLISSEMENT}', 'url': url_site},
           'encoding': {'@type': 'MediaObject', 'encodingFormat': 'application/pdf', 'contentUrl': url_pdf,
                        'contentSize': f'{texte.taille} B'},
           'dateModified': texte.date_modification.date().isoformat()}
    if texte.numero:
        loi['legislationIdentifier'] = texte.numero
    if texte.date_signature:
        loi['legislationDate'] = texte.date_signature.isoformat()
    if texte.resume:
        loi['abstract'] = texte.resume
    if texte.autorite:
        loi['legislationPassedBy'] = {'@type': 'Organization', 'name': texte.autorite}
    fil = {'@context': 'https://schema.org', '@type': 'BreadcrumbList', 'itemListElement': [
        {'@type': 'ListItem', 'position': 1, 'name': NOM_SITE, 'item': url_site},
        {'@type': 'ListItem', 'position': 2, 'name': 'Textes réglementaires', 'item': url_liste},
        {'@type': 'ListItem', 'position': 3, 'name': texte.intitule, 'item': url}]}
    texte.icone = ICONES_TYPES.get(texte.type, 'bi-file-earmark-text')
    autres = _avec_icones(TexteReglementaire.objects.filter(publie=True).exclude(pk=texte.pk)[:3])
    return render(request, 'pfe/textes/public_detail.html', {
        'texte': texte, 'autres': autres, 'url_canonique': url, 'url_pdf': url_pdf, 'url_liste': url_liste, 'url_site': url_site,
        'nom_site': NOM_SITE, 'json_ld': _json_ld(_site(url_site), loi, fil)})


def texte_pdf(request, slug):
    texte = _texte_visible(request, slug)
    try:
        fichier = stockage_prive().open(texte.fichier.name, 'rb')
    except (FileNotFoundError, ValueError):
        raise Http404
    nom = f'{texte.slug[:120]}.pdf'
    reponse = FileResponse(fichier, content_type='application/pdf')
    reponse['Content-Disposition'] = f'inline; filename="{nom}"'
    reponse['X-Content-Type-Options'] = 'nosniff'
    reponse['Cache-Control'] = 'public, max-age=86400' if texte.publie else 'private, no-store'
    if not texte.publie:
        reponse['X-Robots-Tag'] = 'noindex, nofollow'
    return reponse


def robots_txt(request):
    """Seules les pages publiques des textes sont proposées aux moteurs ; le reste de GePed demande un compte."""
    lignes = ['User-agent: *', 'Allow: /textes/', 'Allow: /static/', 'Disallow: /', '',
              f"Sitemap: {_url_absolue(request, reverse('sitemap'))}", '']
    return HttpResponse('\n'.join(lignes), content_type='text/plain; charset=utf-8')


def sitemap(request):
    from xml.sax.saxutils import escape
    urls = [(_url_absolue(request, reverse('textes_public')), None)]
    for slug, modif in TexteReglementaire.objects.filter(publie=True).values_list('slug', 'date_modification'):
        urls.append((_url_absolue(request, reverse('texte_public', args=[slug])), modif))
        urls.append((_url_absolue(request, reverse('texte_pdf', args=[slug])), modif))
    corps = ''.join(f'<url><loc>{escape(u)}</loc>{f"<lastmod>{m:%Y-%m-%d}</lastmod>" if m else ""}</url>'
                    for u, m in urls)
    xml = ('<?xml version="1.0" encoding="UTF-8"?>'
           f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{corps}</urlset>')
    return HttpResponse(xml, content_type='application/xml; charset=utf-8')
