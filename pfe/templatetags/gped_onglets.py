"""
Onglets des pages du menu Notes, regroupées par usage (une seule entrée de menu par groupe) :
  - listes : par matière, par semestre, par licence, par cycle, par moyenne générale ;
  - saisie : saisie des notes, import, autorisations ;
  - resultats : résultats, validation des semestres, espace de délibération ;
  - suivi : historique des notes, fichiers importés.
Chaque onglet n'apparaît que pour qui peut ouvrir la page ; on garde d'un onglet à l'autre la session, le programme,
la licence, le semestre et la promotion choisis.
"""
from urllib.parse import urlencode

from django import template
from django.urls import reverse

register = template.Library()

# groupe : [(nom d'URL, arguments, titre, icône, droit du profil, valeur de « actif » de la page)]
GROUPES = {
    'listes': [
        ('notes_liste', (), 'Par matière', 'bi-journal-bookmark', 'lit_notes', 'notes_liste'),
        ('notes_listes', ('semestre',), 'Par semestre', 'bi-calendar3', 'lit_notes', 'notes_liste_semestre'),
        ('notes_listes', ('licence',), 'Par licence', 'bi-layers', 'lit_notes', 'notes_liste_licence'),
        ('notes_listes', ('cycle',), 'Par cycle', 'bi-diagram-3', 'lit_notes', 'notes_liste_cycle'),
        ('notes_listes', ('generale',), 'Par moyenne générale', 'bi-trophy', 'lit_notes', 'notes_liste_generale'),
    ],
    'saisie': [
        ('notes_matieres', (), 'Saisie des notes', 'bi-pencil-square', 'gere_matieres', 'notes_saisie'),
        ('notes_importer', (), 'Importer des notes', 'bi-upload', 'gere_matieres', 'notes_importer'),
        ('notes_autorisations', (), 'Autorisations', 'bi-unlock', 'voit_autorisations', 'notes_autorisations'),
    ],
    'resultats': [
        ('notes_resultats', (), 'Résultats', 'bi-clipboard-data', 'lit_notes', 'notes_resultats'),
        ('notes_validations', (), 'Validation des semestres', 'bi-patch-check', 'voit_validations',
         'notes_validations'),
        ('notes_deliberation', (), 'Espace de délibération', 'bi-easel', 'lit_notes', 'notes_deliberation'),
    ],
    'suivi': [
        ('notes_historique', (), 'Historique des notes', 'bi-clock-history', 'voit_suivi_notes', 'notes_historique'),
        ('notes_imports', (), 'Fichiers importés', 'bi-file-earmark-arrow-up', 'voit_suivi_notes', 'notes_imports'),
    ],
}
GARDES = ('session', 'programme', 'licence', 'semestre', 'promotion')


def groupe_de(actif):
    return next((g for g, onglets in GROUPES.items() if any(o[5] == actif for o in onglets)), None)


@register.simple_tag(takes_context=True)
def onglets_notes(context, groupe):
    """[{'titre', 'icone', 'url', 'actif'}] des onglets du groupe que l'utilisateur peut ouvrir."""
    profil, actif = context.get('profil'), context.get('actif')
    request = context.get('request')
    # Choix à garder : ceux de la page (filtres déjà résolus, ex. session en cours) sinon ceux de l'adresse
    filtres = context.get('filtres') or {}
    choix = {}
    for cle in GARDES:
        v = filtres.get(cle) if isinstance(filtres, dict) and filtres.get(cle) else (request.GET.get(cle) if request else '')
        if v:
            choix[cle] = v
    suffixe = ('?' + urlencode(choix)) if choix else ''
    return [{'titre': titre, 'icone': icone, 'actif': actif == code,
             'url': reverse(nom, args=args) + suffixe}
            for nom, args, titre, icone, droit, code in GROUPES.get(groupe, ())
            if profil is not None and getattr(profil, droit, False)]
