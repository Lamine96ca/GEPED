"""
Onglets des pages regroupées du menu (une seule entrée de menu par groupe, les pages voisines en onglets) :
  Étudiants   : consulter (liste, statistiques) · inscrire (préinscription, inscription, import, demandes)
                · suivre (congés, exclusions, délégués) ;
  Notes       : listes (matière, semestre, licence, cycle, moyenne générale) · saisie (saisie, import,
                autorisations) · résultats (résultats, validation, délibération) · suivi (historique, fichiers) ;
  Soutenances : consulter (liste, projets, calendrier) · saisir (notes, import) ;
  Suivi des cours : suivre (avancement, situation, cours dispensés) · paramétrer (dates, paramètres des heures).
Le groupe d'une page vient de sa valeur « actif ». Chaque onglet n'apparaît que pour qui peut ouvrir la page ; on
garde d'un onglet à l'autre la session, le programme, la licence, le semestre et la promotion choisis.
"""
from urllib.parse import urlencode

from django import template
from django.urls import reverse

register = template.Library()


def _cours(p):
    return p.voit_heures or p.reajuste_cours


# groupe : [(nom d'URL, arguments, titre, icône, droit du profil (nom ou fonction), « actif » de la page, compteur)]
GROUPES = {
    # ---- Étudiants
    'etu_consulter': [
        ('etudiants_liste', (), 'Liste des étudiants', 'bi-people', 'voit_etudiants', 'etudiants', None),
        ('statistiques', (), 'Statistiques', 'bi-bar-chart', 'voit_etudiants', 'statistiques', None),
    ],
    'etu_inscrire': [
        ('preinscriptions_liste', (), 'Préinscription', 'bi-person-plus', 'voit_etudiants', 'preinscriptions',
         'nb_preinscrits'),
        ('inscription_creer', (), 'Inscription', 'bi-pencil-square', 'gere_etudiants', 'inscrire', None),
        ('importer', (), 'Importer une liste', 'bi-upload', 'est_scolarite', 'importer', None),
        ('demandes_liste', (), 'Demandes en ligne', 'bi-inbox', 'consulte_demandes', 'demandes', 'nb_demandes'),
    ],
    'etu_suivre': [
        ('conges_liste', (), 'Congés académiques', 'bi-pause-circle', 'voit_conges', 'conges', None),
        ('exclusions_liste', (), 'Exclusions', 'bi-slash-circle', 'voit_exclusions', 'exclusions', None),
        ('delegues', (), 'Délégués de classe', 'bi-person-badge', 'designe_delegues', 'delegues', None),
    ],
    # ---- Notes
    'listes': [
        ('notes_liste', (), 'Par matière', 'bi-journal-bookmark', 'lit_notes', 'notes_liste', None),
        ('notes_listes', ('semestre',), 'Par semestre', 'bi-calendar3', 'lit_notes', 'notes_liste_semestre', None),
        ('notes_listes', ('licence',), 'Par licence', 'bi-layers', 'lit_notes', 'notes_liste_licence', None),
        ('notes_listes', ('cycle',), 'Par cycle', 'bi-diagram-3', 'lit_notes', 'notes_liste_cycle', None),
        ('notes_listes', ('generale',), 'Par moyenne générale', 'bi-trophy', 'lit_notes', 'notes_liste_generale',
         None),
    ],
    'saisie': [
        ('notes_matieres', (), 'Saisie des notes', 'bi-pencil-square', 'gere_matieres', 'notes_saisie', None),
        ('notes_importer', (), 'Importer des notes', 'bi-upload', 'gere_matieres', 'notes_importer', None),
        ('notes_autorisations', (), 'Autorisations', 'bi-unlock', 'voit_autorisations', 'notes_autorisations', None),
    ],
    'resultats': [
        ('notes_resultats', (), 'Résultats', 'bi-clipboard-data', 'lit_notes', 'notes_resultats', None),
        ('notes_validations', (), 'Validation des semestres', 'bi-patch-check', 'voit_validations',
         'notes_validations', None),
        ('notes_deliberation', (), 'Espace de délibération', 'bi-easel', 'lit_notes', 'notes_deliberation', None),
    ],
    'suivi': [
        ('notes_historique', (), 'Historique des notes', 'bi-clock-history', 'voit_suivi_notes', 'notes_historique',
         None),
        ('notes_imports', (), 'Fichiers importés', 'bi-file-earmark-arrow-up', 'voit_suivi_notes', 'notes_imports',
         None),
    ],
    # ---- Soutenances
    'sout_consulter': [
        ('soutenances', (), 'Liste des soutenances', 'bi-mortarboard', 'voit_soutenances', 'sout_liste', None),
        ('projets_liste', (), 'Projets de soutenance', 'bi-people', 'voit_soutenances', 'sout_projets', None),
        ('soutenances_calendrier', (), 'Calendrier', 'bi-calendar-event', 'voit_soutenances', 'sout_calendrier', None),
    ],
    'sout_saisir': [
        ('soutenances_notes', (), 'Saisie des notes', 'bi-pencil-square', 'gere_matieres', 'sout_notes', None),
        ('soutenances_importer', (), 'Importer', 'bi-upload', 'gere_matieres', 'sout_importer', None),
    ],
    # ---- Suivi des cours
    'cours_suivre': [
        ('ciaq_avancement', (), 'Avancement', 'bi-bar-chart-line', 'voit_heures', 'suivi_avancement', None),
        ('ciaq_situation', (), 'Situation des enseignants', 'bi-person-video3', 'voit_heures', 'suivi_situation',
         None),
        ('cours_dispenses', (), 'Cours dispensés', 'bi-journal-check', _cours, 'suivi_cours', None),
    ],
    'cours_parametrer': [
        ('dates_semestres', (), 'Dates des semestres', 'bi-calendar-range', 'reajuste_cours', 'suivi_dates', None),
        ('ciaq_parametres', (), 'Paramètres des heures', 'bi-sliders', 'voit_heures', 'suivi_parametres', None),
    ],
}
GARDES = ('session', 'programme', 'licence', 'semestre', 'promotion')


def groupe_de(actif):
    return next((g for g, onglets in GROUPES.items() if any(o[5] == actif for o in onglets)), None)


def _permis(profil, droit):
    return bool(droit(profil) if callable(droit) else getattr(profil, droit, False))


@register.simple_tag(takes_context=True)
def onglets_page(context, groupe=None):
    """[{'titre', 'icone', 'url', 'actif', 'compteur'}] des onglets du groupe de la page que l'utilisateur peut ouvrir."""
    profil, actif = context.get('profil'), context.get('actif')
    groupe = groupe or groupe_de(actif)
    request = context.get('request')
    # Choix à garder : ceux de la page (filtres déjà résolus, ex. session en cours) sinon ceux de l'adresse
    filtres = context.get('filtres') if isinstance(context.get('filtres'), dict) else {}
    choix = {}
    for cle in GARDES:
        v = filtres.get(cle) or (request.GET.get(cle) if request else '')
        if v:
            choix[cle] = v
    suffixe = ('?' + urlencode(choix)) if choix else ''
    if profil is None:
        return []
    return [{'titre': titre, 'icone': icone, 'actif': actif == code, 'url': reverse(nom, args=args) + suffixe,
             'compteur': context.get(compteur) if compteur else None}
            for nom, args, titre, icone, droit, code, compteur in GROUPES.get(groupe, ()) if _permis(profil, droit)]
