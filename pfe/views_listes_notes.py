"""
Listes des résultats des étudiants (menu Notes > Listes), calculés par pfe/notes.py :
  - par semestre : moyenne du semestre (programme, session, semestre) ;
  - par licence : moyenne de l'année (programme, session, licence) ;
  - par cycle : moyenne du cycle dans le programme, sans la soutenance, classée sur cette moyenne ;
  - par moyenne générale : moyenne du cycle, soutenance et moyenne générale, classée sur la moyenne générale.
Pour le cycle, la session est celle de la DERNIÈRE année du cycle (année de sortie de la promotion).
Filtre par promotion possible : les rangs restent ceux de tout le groupe. Impression PDF (en-tête de l'IST).
"""
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render

from .models import Inscription, Licence, Matiere, Resultat, Semestre
from .notes import recalculer, regles
from .roles import get_profil, lecture_notes_requise
from .views_notes import _contexte_filtres, _filtres, _filtres_imprimes

VUES = {
    'semestre': ('Par semestre', 'bi-calendar3', 'Moyenne de chaque étudiant sur un semestre'),
    'licence': ('Par licence', 'bi-layers', "Moyenne annuelle de chaque étudiant sur une licence (année)"),
    'cycle': ('Par cycle', 'bi-diagram-3', 'Moyenne du cycle dans le programme, sans la soutenance'),
    'generale': ('Par moyenne générale', 'bi-trophy', 'Moyenne du cycle, soutenance et moyenne générale'),
}


def _promotions(f, licence_id=None):
    """{étudiant : nom de la promotion} des inscrits du programme dans la session (et la licence)."""
    qs = Inscription.objects.filter(filiere_id=f['programme'], session_id=f['session'], etudiant__preinscrit=False,
                                    conge__isnull=True)
    if licence_id:
        qs = qs.filter(licence_id=licence_id)
    return dict(qs.values_list('etudiant_id', 'promotion__nom'))


def _classer(lignes, note):
    """Rang 1, 2, 2, 4… sur `note` (décroissante) ; les lignes sans note à la fin, sans rang."""
    lignes.sort(key=lambda r: (note(r) is None, -(note(r) or 0), r.etudiant.nom, r.etudiant.prenom))
    precedent, rang = None, 0
    for position, r in enumerate(lignes, start=1):
        if note(r) is None:
            r.rang_liste = None
            continue
        if note(r) != precedent:
            rang, precedent = position, note(r)
        r.rang_liste = rang
    return lignes


@login_required
@lecture_notes_requise
def notes_listes(request, vue='semestre'):
    if vue not in VUES:
        raise Http404
    profil = get_profil(request)
    f, sessions, programmes = _filtres(request, profil)
    contexte = {'actif': f'notes_liste_{vue}', 'vue': vue, 'vues': VUES, 'titre_vue': VUES[vue][0], 'info_vue': VUES[vue],
                **_contexte_filtres(f, sessions, programmes),
                'programme_choisi': next((p for p in programmes if p.pk == f['programme']), None),
                'session_choisie': next((s for s in sessions if s.pk == f['session']), None)}
    resultats, objet = None, None
    if vue == 'semestre' and f['session'] and f['programme'] and f['semestre']:
        objet = get_object_or_404(Semestre.objects.select_related('licence'), pk=f['semestre'])
        promos = _promotions(f, objet.licence_id)
        if Matiere.objects.filter(filiere_id=f['programme'], session_id=f['session'], semestre=objet).exists():
            recalculer(list(promos))
        resultats = Resultat.objects.filter(niveau=Resultat.SEMESTRE, filiere_id=f['programme'],
                                            session_id=f['session'], semestre=objet)
    elif vue == 'licence' and f['session'] and f['programme'] and f['licence']:
        objet = get_object_or_404(Licence, pk=f['licence'])
        promos = _promotions(f, objet.pk)
        if Matiere.objects.filter(filiere_id=f['programme'], session_id=f['session'], licence=objet).exists():
            recalculer(list(promos))
        resultats = Resultat.objects.filter(niveau=Resultat.ANNEE, filiere_id=f['programme'],
                                            session_id=f['session'], licence=objet)
    elif vue in ('cycle', 'generale') and f['session'] and f['programme']:
        promos = _promotions(f)
        recalculer(list(promos))
        resultats = Resultat.objects.filter(niveau=Resultat.CYCLE, filiere_id=f['programme'], session_id=f['session'])
    if resultats is not None:
        lignes = list(resultats.select_related('etudiant'))
        for r in lignes:
            r.promotion_nom = promos.get(r.etudiant_id)
            r.generale = r.moyenne_generale if r.moyenne_generale is not None else r.moyenne
        note = (lambda r: r.generale) if vue == 'generale' else (lambda r: r.moyenne)
        lignes = _classer(lignes, note)                     # rangs de tout le groupe, avant le filtre promotion
        if f['promotion']:
            from .models import Promotion
            nom = Promotion.objects.filter(pk=f['promotion']).values_list('nom', flat=True).first()
            lignes = [r for r in lignes if r.promotion_nom == nom]
        valeurs = [note(r) for r in lignes if note(r) is not None]
        seuil = regles()['seuil_validation']
        contexte.update({'objet': objet, 'resultats': lignes, 'seuil': seuil,
                         'nb_admis': sum(1 for v in valeurs if v >= seuil),
                         'moyenne_promo': round(sum(valeurs) / len(valeurs), 2) if valeurs else None,
                         'meilleure': max(valeurs) if valeurs else None,
                         'avec_soutenance': any(r.soutenance is not None for r in lignes)})
        if request.GET.get('imprimer') == 'pdf':
            return _imprimer(request, vue, f, sessions, programmes, contexte, note)
    return render(request, 'pfe/notes_listes.html', contexte)


def _imprimer(request, vue, f, sessions, programmes, c, note):
    from .pdf_listes import ROUGE, VERT, cellule, fmt_note, imprimer_tableau, nom_complet
    filtres = _filtres_imprimes({**f, 'semestre': f['semestre'] if vue == 'semestre' else None,
                                 'licence': f['licence'] if vue == 'licence' else None}, sessions, programmes)

    def moyenne(v, gras=False):
        return cellule(fmt_note(v), align='c', gras=gras,
                       fond=None if v is None else (VERT if v >= c['seuil'] else ROUGE))
    lignes = []
    for r in c['resultats']:
        e = r.etudiant
        debut = [cellule(r.rang_liste or '—', align='c'), cellule(e.matricule, f"INE {e.ine}" if e.ine else ''),
                 nom_complet(e.prenom, e.nom), r.promotion_nom or '']
        if vue == 'generale':
            lignes.append(debut + [moyenne(r.moyenne), cellule(fmt_note(r.soutenance), align='c'),
                                   moyenne(r.generale, gras=True), r.mention or ''])
        else:
            ligne = debut + [moyenne(r.moyenne, gras=True), cellule(f"{r.credits_valides} / {r.credits_total}",
                                                                    align='c')]
            lignes.append(ligne if vue == 'cycle' else ligne + [r.mention or ''])   # cycle : mention de la générale
    colonnes = [('Rang', 30), ('Matricule / INE', 90), ('Étudiant', 160), ('Promotion', 56)]
    if vue == 'generale':
        colonnes += [('Moyenne du cycle', 62), ('Soutenance', 58), ('Moyenne générale', 62), ('Mention', 70)]
    else:
        colonnes += [('Moyenne /10', 60), ('Crédits validés', 64)] + ([] if vue == 'cycle' else [('Mention', 70)])
    titres = {'semestre': 'RÉSULTATS PAR SEMESTRE', 'licence': 'RÉSULTATS PAR LICENCE',
              'cycle': 'RÉSULTATS PAR CYCLE', 'generale': 'CLASSEMENT PAR MOYENNE GÉNÉRALE'}
    n = len(c['resultats'])
    total = (f"{n} étudiant{'s' if n > 1 else ''} · {c['nb_admis']} avec au moins {fmt_note(c['seuil'])} · "
             f"moyenne {fmt_note(c['moyenne_promo'])}")
    return imprimer_tableau(request, f'liste_{vue}', titres[vue], filtres, colonnes, lignes, total=total,
                            vide='Aucun résultat.')
