"""
Listes des résultats des étudiants (menu Notes > Listes), calculés par pfe/notes.py :
  - par semestre : moyenne du semestre (programme, session, semestre) ;
  - par licence : moyenne de l'année (programme, session, licence) ;
  - par cycle : moyenne du cycle dans le programme, sans la soutenance, classée sur cette moyenne ;
  - par moyenne générale : moyenne du cycle, soutenance et moyenne générale, classée sur la moyenne générale.
Pour le cycle, la session est celle de la DERNIÈRE année du cycle (année de sortie de la promotion).
Filtre par promotion et recherche par matricule possibles : les rangs restent ceux de tout le groupe.
Tri : par rang (défaut), par matricule ou par nom. Impression PDF (en-tête de l'IST), dans le même ordre.
"""
import re

from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, render

from .models import Inscription, Licence, Matiere, Resultat, Semestre
from .notes import matieres_non_validees, recalculer_si_besoin, regles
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


# Tri de la liste : clé du paramètre `tri` → libellé
VALIDATIONS_LISTE = {'toutes': 'Toutes matières validées', 'non': 'Au moins une non validée'}
TRIS_LISTE = {'rang': 'Rang', 'matricule': 'Matricule', 'nom': 'Nom'}


def _cle_matricule(r):
    """Ordre naturel des matricules (« 2-9 » avant « 2-10 ») ; sans matricule : à la fin."""
    m = (r.etudiant.matricule or '').strip().upper()
    return (not m, [(0, int(b), '') if b.isdigit() else (1, 0, b) for b in re.split(r'(\d+)', m) if b])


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


def _marquer_non_validees(lignes, niveau):
    """`r.non_validees` : matières non validées de chaque ligne, dans la portée de la liste (même groupe)."""
    if not lignes:
        return
    r0 = lignes[0]
    par_etudiant = matieres_non_validees([r.etudiant_id for r in lignes], r0.filiere_id, niveau,
                                         session_id=r0.session_id, semestre_id=r0.semestre_id,
                                         licence_id=r0.licence_id if niveau != Resultat.CYCLE else None)
    for r in lignes:
        r.non_validees = par_etudiant.get(r.etudiant_id, [])


def _choix_complets(vue, f):
    """Les choix qui forment une liste de groupe : sans eux, un matricule tapé cherche l'étudiant seul."""
    requis = {'semestre': ('session', 'programme', 'semestre'), 'licence': ('session', 'programme', 'licence')}
    return all(f[c] for c in requis.get(vue, ('session', 'programme')))


def _trouver_etudiant(terme, programmes):
    """Étudiant d'un des programmes du profil : matricule exact, sinon le seul matricule qui contient le terme."""
    from .models import Etudiant
    visibles = Etudiant.objects.filter(etudiant_inscription__filiere__in=programmes).distinct()
    exact = list(visibles.filter(matricule__iexact=terme)[:2])
    if len(exact) == 1:
        return exact[0], ''
    proches = list(visibles.filter(matricule__icontains=terme)[:2])
    if len(proches) == 1:
        return proches[0], ''
    if proches:
        return None, f"Plusieurs matricules contiennent « {terme} » : tapez le matricule complet."
    return None, f"Aucun étudiant de vos programmes n'a le matricule « {terme} »."


def _par_matricule(vue, f, programmes, actualiser):
    """
    Résultats d'un seul étudiant (tous ses semestres, toutes ses années ou ses cycles ; dans le programme choisi
    s'il y en a un). Seul cet étudiant est recalculé, et seulement si ses résultats sont périmés ; son rang est
    celui de son groupe, lu dans les résultats enregistrés des autres étudiants.
    """
    etudiant, erreur = _trouver_etudiant(f['q'], programmes)
    contexte = {'par_matricule': True, 'etudiant_cherche': etudiant, 'erreur_matricule': erreur, 'resultats': []}
    if etudiant is None:
        return contexte
    recalculer_si_besoin([etudiant.pk], forcer=actualiser)
    niveau = {'semestre': Resultat.SEMESTRE, 'licence': Resultat.ANNEE}.get(vue, Resultat.CYCLE)
    qs = (Resultat.objects.filter(etudiant=etudiant, niveau=niveau, filiere__in=programmes)
          .select_related('etudiant', 'filiere', 'session', 'semestre', 'licence'))
    if f['programme']:
        qs = qs.filter(filiere_id=f['programme'])
    promotions = dict(Inscription.objects.filter(etudiant=etudiant).values_list('session_id', 'promotion__nom'))
    lignes = sorted(qs, key=lambda r: (r.session.annee, r.semestre_id or 0, r.licence_id or 0))
    champ = 'moyenne'
    for r in lignes:
        r.promotion_nom = promotions.get(r.session_id)
        r.generale = r.moyenne_generale if r.moyenne_generale is not None else r.moyenne
        r.periode = (f"{r.semestre.nom} ({r.licence.nom if r.licence else ''})".replace(' ()', '') if r.semestre
                     else r.licence.nom if r.licence else (r.get_cycle_display() if r.cycle else 'Cycle'))
        note = r.generale if vue == 'generale' else r.moyenne
        if note is None:
            r.rang_liste = None
            continue
        # Rang dans son groupe (même programme, session, semestre / licence / cycle), comme dans la liste complète
        groupe = Resultat.objects.filter(niveau=niveau, filiere_id=r.filiere_id, session_id=r.session_id,
                                         semestre_id=r.semestre_id, etudiant__preinscrit=False)
        if niveau == Resultat.ANNEE:
            groupe = groupe.filter(licence_id=r.licence_id)
        if vue == 'generale':
            from django.db.models import Q
            devant = groupe.filter(Q(moyenne_generale__gt=note) | Q(moyenne_generale__isnull=True, moyenne__gt=note))
        else:
            devant = groupe.filter(**{f'{champ}__gt': note})
        r.rang_liste = devant.count() + 1
        r.effectif = groupe.exclude(moyenne__isnull=True, moyenne_generale__isnull=True).count()
    for r in lignes:                                         # chaque ligne a sa portée (semestre, année, cycle)
        _marquer_non_validees([r], niveau)
    contexte.update({'resultats': lignes, 'seuil': regles()['seuil_validation'],
                     'non_validees': {str(r.pk): r.non_validees for r in lignes if r.non_validees}})
    return contexte


@login_required
@lecture_notes_requise
def notes_listes(request, vue='semestre'):
    if vue not in VUES:
        raise Http404
    profil = get_profil(request)
    f, sessions, programmes = _filtres(request, profil)
    tri = request.GET.get('tri') if request.GET.get('tri') in TRIS_LISTE else 'rang'
    actualiser = request.GET.get('actualiser') == '1'     # bouton « Actualiser les moyennes » : recalcul forcé
    # Moyenne générale : ceux qui ont validé toutes leurs matières (ou au moins une non validée)
    validation = request.GET.get('validation') if vue == 'generale' and request.GET.get('validation') in \
        VALIDATIONS_LISTE else ''
    contexte = {'tri_liste': tri, 'tris_liste': TRIS_LISTE, 'validation_liste': validation, 'libelle_validation': VALIDATIONS_LISTE.get(validation, ''),
                'validations_liste': VALIDATIONS_LISTE if vue == 'generale' else None, 'actif': f'notes_liste_{vue}', 'vue': vue, 'vues': VUES, 'titre_vue': VUES[vue][0], 'info_vue': VUES[vue],
                **_contexte_filtres(f, sessions, programmes),
                'programme_choisi': next((p for p in programmes if p.pk == f['programme']), None),
                'session_choisie': next((s for s in sessions if s.pk == f['session']), None)}
    resultats, objet = None, None
    if f['q'] and not _choix_complets(vue, f):
        # Matricule seul : les résultats de cet étudiant, sans calculer tout un groupe
        contexte.update(_par_matricule(vue, f, programmes, actualiser))
        return render(request, 'pfe/notes_listes.html', contexte)
    if vue == 'semestre' and f['session'] and f['programme'] and f['semestre']:
        objet = get_object_or_404(Semestre.objects.select_related('licence'), pk=f['semestre'])
        promos = _promotions(f, objet.licence_id)
        if Matiere.objects.filter(filiere_id=f['programme'], session_id=f['session'], semestre=objet).exists():
            recalculer_si_besoin(list(promos), forcer=actualiser)
        resultats = Resultat.objects.filter(niveau=Resultat.SEMESTRE, filiere_id=f['programme'],
                                            session_id=f['session'], semestre=objet)
    elif vue == 'licence' and f['session'] and f['programme'] and f['licence']:
        objet = get_object_or_404(Licence, pk=f['licence'])
        promos = _promotions(f, objet.pk)
        if Matiere.objects.filter(filiere_id=f['programme'], session_id=f['session'], licence=objet).exists():
            recalculer_si_besoin(list(promos), forcer=actualiser)
        resultats = Resultat.objects.filter(niveau=Resultat.ANNEE, filiere_id=f['programme'],
                                            session_id=f['session'], licence=objet)
    elif vue in ('cycle', 'generale') and f['session'] and f['programme']:
        promos = _promotions(f)
        recalculer_si_besoin(list(promos), forcer=actualiser)
        resultats = Resultat.objects.filter(niveau=Resultat.CYCLE, filiere_id=f['programme'], session_id=f['session'])
    if resultats is not None:
        lignes = list(resultats.select_related('etudiant'))
        for r in lignes:
            r.promotion_nom = promos.get(r.etudiant_id)
            r.generale = r.moyenne_generale if r.moyenne_generale is not None else r.moyenne
        note = (lambda r: r.generale) if vue == 'generale' else (lambda r: r.moyenne)
        lignes = _classer(lignes, note)                     # rangs de tout le groupe, avant le filtre promotion
        total_groupe = len(lignes)                          # cartes : « affichés / tout le groupe »
        if f['promotion']:
            from .models import Promotion
            nom = Promotion.objects.filter(pk=f['promotion']).values_list('nom', flat=True).first()
            lignes = [r for r in lignes if r.promotion_nom == nom]
        if f['q']:                                          # recherche sur le seul matricule
            terme = f['q'].upper()
            lignes = [r for r in lignes if terme in (r.etudiant.matricule or '').upper()]
        if tri == 'matricule':
            lignes.sort(key=_cle_matricule)
        elif tri == 'nom':
            lignes.sort(key=lambda r: (r.etudiant.nom.upper(), r.etudiant.prenom.upper()))
        niveau = {'semestre': Resultat.SEMESTRE, 'licence': Resultat.ANNEE}.get(vue, Resultat.CYCLE)
        _marquer_non_validees(lignes, niveau)
        if validation:
            lignes = [r for r in lignes if bool(r.non_validees) == (validation == 'non')]
        valeurs = [note(r) for r in lignes if note(r) is not None]
        seuil = regles()['seuil_validation']
        contexte.update({'objet': objet, 'resultats': lignes, 'seuil': seuil,
                         'non_validees': {str(r.pk): r.non_validees for r in lignes if r.non_validees},
                         'nb_admis': sum(1 for v in valeurs if v >= seuil), 'total_groupe': total_groupe,
                         'moyenne_promo': round(sum(valeurs) / len(valeurs), 2) if valeurs else None,
                         'meilleure': max(valeurs) if valeurs else None,
                         'avec_soutenance': any(r.soutenance is not None for r in lignes)})
        if request.GET.get('imprimer') == 'pdf':
            return _imprimer(request, vue, f, sessions, programmes, contexte, note, tri, validation)
    return render(request, 'pfe/notes_listes.html', contexte)


def _imprimer(request, vue, f, sessions, programmes, c, note, tri='rang', validation=''):
    from .pdf_listes import ROUGE, VERT, cellule, fmt_note, imprimer_tableau, nom_complet
    filtres = _filtres_imprimes({**f, 'semestre': f['semestre'] if vue == 'semestre' else None,
                                 'licence': f['licence'] if vue == 'licence' else None}, sessions, programmes)
    filtres = [('Matricule' if lib == 'Recherche' else lib, val) for lib, val in filtres]
    if tri != 'rang':
        filtres.append(('Tri', TRIS_LISTE[tri]))
    if validation:
        filtres.append(('Matières', VALIDATIONS_LISTE[validation]))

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
    if validation == 'toutes':
        titres['generale'] = 'ÉTUDIANTS AYANT VALIDÉ TOUTES LES MATIÈRES'
    n = len(c['resultats'])
    total = (f"{n} étudiant{'s' if n > 1 else ''} · {c['nb_admis']} avec au moins {fmt_note(c['seuil'])} · "
             f"moyenne {fmt_note(c['moyenne_promo'])}")
    return imprimer_tableau(request, f'liste_{vue}', titres[vue], filtres, colonnes, lignes, total=total,
                            vide='Aucun résultat.')
