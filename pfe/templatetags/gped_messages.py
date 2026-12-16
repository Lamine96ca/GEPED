"""
Mise en forme des messages entre collègues, comme WhatsApp :
  *gras*   _italique_   ~barré~   `code`
  une ligne qui commence par « - » ou « • » : une puce ; « 1. », « 2. »… : une liste numérotée (gardée telle quelle).

Le texte est d'abord ÉCHAPPÉ (aucun HTML saisi ne passe), les liens sont rendus cliquables, puis les marques sont
remplacées hors des liens (une adresse comme https://exemple.org/a_b_c n'est jamais mise en italique).
"""
import re

from django import template
from django.utils.html import escape
from django.utils.safestring import mark_safe
from django.utils.text import Truncator
from django.utils.html import urlize as _urlize

register = template.Library()

# Une marque s'ouvre en début de texte ou après un blanc / une ponctuation, et se ferme avant un blanc / une ponctuation ;
# le contenu ne commence ni ne finit par un blanc et tient sur une ligne.
_BORD_AV = r'(?<![\w*_~`])'
_BORD_AP = r'(?![\w*_~`])'
MARQUES = [
    ('`', 'code'),
    ('*', 'strong'),
    ('_', 'em'),
    ('~', 's'),
]


def _motif(marque):
    m = re.escape(marque)
    return re.compile(rf'{_BORD_AV}{m}(?=\S)([^\n]*?\S){m}{_BORD_AP}' if marque != '`'
                      else rf'{m}([^\n`]+?){m}')


MOTIFS = [(_motif(m), balise) for m, balise in MARQUES]
LIEN = re.compile(r'(<a\b[^>]*>.*?</a>)', re.S)
PUCE = re.compile(r'^(\s*)[-•]\s+', re.M)


def _formater(segment):
    for motif, balise in MOTIFS:
        segment = motif.sub(rf'<{balise}>\1</{balise}>', segment)
    return segment


@register.filter
def mise_en_forme(texte):
    """Texte d'un message → HTML sûr : échappé, liens cliquables, gras / italique / barré / code, puces, retours."""
    if not texte:
        return ''
    html = _urlize(str(texte), nofollow=True, autoescape=True)   # échappe tout, sauf les liens qu'il crée
    morceaux = LIEN.split(html)
    html = ''.join(m if LIEN.fullmatch(m) else _formater(m) for m in morceaux)
    html = PUCE.sub(r'\1• ', html)
    html = html.replace('\r\n', '\n').replace('\n', '<br>')
    return mark_safe(html)


@register.filter
def sans_mise_en_forme(texte, longueur=90):
    """Aperçu en texte simple (liste des conversations, fichiers) : marques retirées, puis tronqué."""
    t = str(texte or '')
    for motif, _ in MOTIFS:
        t = motif.sub(r'\1', t)
    return Truncator(PUCE.sub(r'\1• ', t)).chars(int(longueur))


@register.filter
def extrait_trouve(texte, recherche):
    """Résultat de recherche : extrait du message (texte simple) autour du premier mot cherché, mots surlignés.
    Le texte est échappé avant d'ajouter les <mark>."""
    t = ' '.join(sans_mise_en_forme(texte, 5000).split())
    mots = [m for m in str(recherche or '').split()[:5] if m]
    if not t:
        return ''
    debut = 0
    for mot in mots:
        i = t.lower().find(mot.lower())
        if i >= 0:
            debut = max(0, i - 50)
            break
    morceau = t[debut:debut + 170]
    morceau = ('…' if debut else '') + morceau + ('…' if debut + 170 < len(t) else '')
    html = escape(morceau)
    for mot in sorted({escape(m) for m in mots}, key=len, reverse=True):
        html = re.sub(f'({re.escape(mot)})', r'<mark>\1</mark>', html, flags=re.I)
    return mark_safe(html)
