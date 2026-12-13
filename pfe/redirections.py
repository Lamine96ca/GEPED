"""
Retour après une action (« suivant », « retour ») : seulement vers une page de GePed.

Une adresse fournie par la requête qui mènerait ailleurs (https://autre-site, //autre-site, /\\autre-site que les
navigateurs lisent comme //autre-site…) est refusée : sinon un lien piégé pourrait renvoyer, depuis GePed, vers un
faux site (redirection ouverte).
"""
from django.utils.http import url_has_allowed_host_and_scheme


def adresse_interne(request, url):
    """`url` si c'est un chemin de GePed (« /… »), sinon ''."""
    url = str(url or '').strip()
    if not url.startswith('/') or url.startswith('//') or '\\' in url:
        return ''
    if not url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()}, require_https=request.is_secure()):
        return ''
    return url
