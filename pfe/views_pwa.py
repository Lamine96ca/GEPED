"""
GePed installable sur téléphone (application web, « PWA ») :
- manifeste : nom, couleurs et icônes de l'application ;
- service worker servi à la racine (/sw.js) pour couvrir tout le site ;
- page « hors connexion » affichée quand Internet coupe.

Sécurité : le service worker ne garde en mémoire que les fichiers du design (/static/) et la page hors connexion.
Aucune page de GePed (notes, fiches, relevés, photos) n'est jamais conservée sur le téléphone.
"""
import json

from django.http import HttpResponse
from django.shortcuts import render
from django.templatetags.static import static
from django.views.decorators.cache import cache_control
from django.views.decorators.http import require_GET

from .context_processors import empreinte_statique

COULEUR_THEME = '#41627c'
COULEUR_FOND = '#f3f6f9'

# Fichiers du design gardés dès l'installation, pour la page hors connexion
ESSENTIELS = ('pfe/img/logo_ist.png', 'pfe/img/icone-192.png')


@require_GET
@cache_control(max_age=86400)
def manifeste(request):
    v = empreinte_statique()
    icone = lambda chemin, taille, but='any': {'src': f"{static(chemin)}?v={v}", 'sizes': f'{taille}x{taille}',
                                                'type': 'image/png', 'purpose': but}
    donnees = {
        'id': '/',
        'name': 'GePed · IST de Mamou',
        'short_name': 'GePed',
        'description': "La gestion pédagogique de l'Institut Supérieur de Technologie de Mamou",
        'lang': 'fr',
        'dir': 'ltr',
        'start_url': '/',
        'scope': '/',
        'display': 'standalone',
        'orientation': 'any',
        'theme_color': COULEUR_THEME,
        'background_color': COULEUR_FOND,
        'icons': [icone('pfe/img/icone-192.png', 192), icone('pfe/img/icone-512.png', 512),
                  icone('pfe/img/icone-masquable-512.png', 512, 'maskable')],
    }
    return HttpResponse(json.dumps(donnees, ensure_ascii=False, indent=2),
                        content_type='application/manifest+json; charset=utf-8')


@require_GET
@cache_control(no_cache=True, max_age=0)
def service_worker(request):
    """Le numéro de version suit les fichiers statiques : une mise à jour de GePed remplace l'ancien cache."""
    v = empreinte_statique()
    reponse = render(request, 'pfe/pwa/sw.js', {
        'version': v,
        'essentiels': json.dumps([f"{static(c)}?v={v}" for c in ESSENTIELS] + ['/hors-ligne/']),
        'prefixe_statique': static(''),
    }, content_type='application/javascript; charset=utf-8')
    reponse['Service-Worker-Allowed'] = '/'
    return reponse


@require_GET
@cache_control(max_age=3600)
def hors_ligne(request):
    return render(request, 'pfe/pwa/hors_ligne.html', {'couleur_theme': COULEUR_THEME, 'couleur_fond': COULEUR_FOND})
