"""
Contenu des relevés de notes (calculé à chaque impression, d'après les notes enregistrées).

  - Relevé semestriel : les matières DONT LE SEMESTRE est celui demandé, dans le programme,
    la session et la licence de l'inscription de l'étudiant (pas le semestre de l'inscription).
  - Relevé annuel : toutes les matières de la licence de l'inscription (S1 et S2…).
  - Extrait du livret : tout le parcours de l'étudiant dans UN programme, une année par licence
    (licence redoublée : la dernière année seulement), moyenne du cycle, soutenance du programme,
    moyenne générale (= moyenne du cycle s'il n'y a pas de soutenance). Le Tronc commun a donc son
    propre extrait, et le programme d'orientation le sien.

Moyennes pondérées par les crédits (6 par défaut), tronquées à 2 décimales ; une matière sans
note compte 0 et est signalée. « PROVISOIRE » tant qu'un semestre n'est pas délibéré : une session
antérieure à la session en cours est considérée comme délibérée (notes importées des anciennes années).

Arrêté 877 (Tronc commun et cycle Ingénieur, voir settings.GPED_NOTES) : chaque matière montre la note de
session normale, le rattrapage et la note retenue (rattrapage plafonné à 5), la notation A+ … E et l'état
(Validée, Validée au rattrapage, À rattraper, Non validée, Dette). Les relevés semestriel et annuel
n'ont que la moyenne et les crédits de leur période ; l'extrait du livret donne la moyenne générale
cumulative du programme (CPC pour le Tronc commun, cycle ingénieur sinon), sans soutenance à part.
"""
from django.db.models import Q

from .models import Deliberation, Inscription, Matiere, Note, ReleveNote, Session, Soutenance
from .notes import (SANS_NOTE, _agreger, annees_retenues, arrondi, code_inscription, decision_passage,
                    est_validee, lettre, mention, moyenne_generale, observation, regles, resume_unites, unites)


def session_courante():
    return Session.objects.filter(en_cours=True).first() or Session.objects.order_by('-annee').first()


def _semestres_definitifs(filiere_id, session, semestre_ids):
    """Semestres définitifs : tous si la session est antérieure à la session en cours, sinon les délibérés."""
    courante = session_courante()
    if courante and session.annee < courante.annee:
        return set(semestre_ids)
    if not semestre_ids:
        return set()
    return set(Deliberation.objects.filter(filiere_id=filiere_id, session=session, semestre_id__in=semestre_ids)
               .values_list('semestre_id', flat=True))


def _definitif(filiere_id, session, semestre_ids):
    """Session antérieure à la session en cours, ou tous les semestres délibérés."""
    courante = session_courante()
    if courante and session.annee < courante.annee:
        return True
    if not semestre_ids:
        return False
    return set(semestre_ids) <= _semestres_definitifs(filiere_id, session, semestre_ids)


def bloc(inscription, semestre=None):
    """Matières, notes et moyenne d'une inscription (un semestre, ou toute l'année)."""
    code = code_inscription(inscription)
    matieres = Matiere.objects.filter(filiere_id=inscription.filiere_id, session_id=inscription.session_id,
                                      licence_id=inscription.licence_id).select_related('semestre')
    if semestre is not None:
        matieres = matieres.filter(semestre=semestre)
    matieres = sorted(matieres, key=lambda m: (m.semestre_id, m.nom.lower()))
    notes = {n.matiere_id: n for n in Note.objects.filter(etudiant_id=inscription.etudiant_id,
                                                           matiere__in=[m.pk for m in matieres])}
    semestres = sorted({m.semestre_id for m in matieres})
    definitifs = _semestres_definitifs(inscription.filiere_id, inscription.session, semestres)
    lignes = []
    for m in matieres:
        n = notes.get(m.pk)
        valeur = n.moyenne_finale if n else None
        lignes.append({'matiere': m.nom, 'credit': m.credit, 'semestre': m.semestre.abrege or m.semestre.nom,
                       'note': valeur, 'lettre': lettre(valeur, code),
                       'normale': n.moyenne if n else None, 'rattrapage': n.rattrapage if n else None,
                       'observation': observation(n, m.semestre_id in definitifs),
                       'validee': est_validee(valeur)})
    etu = inscription.etudiant_id
    speciales = {(etu, k): v.mention_speciale for k, v in notes.items() if v.mention_speciale}
    resultat = _agreger(matieres, {(etu, k): v.moyenne_finale for k, v in notes.items()
                                   if v.moyenne_finale is not None}, etu, code, speciales)
    b = {'inscription': inscription, 'lignes': lignes, **resultat, 'reglement': code,
         'detaille': bool(regles(code).get('dettes')),
         'semestres': [m.semestre for m in {m.semestre_id: m for m in matieres}.values()],
         'definitif': _definitif(inscription.filiere_id, inscription.session, semestres)}
    # Arrêtés 878 et 879 : relevé présenté par UE, dès que les matières portent leur code d'UE
    if regles(code).get('par_ue') and any((m.ue_code or '').strip() for m in matieres):
        ues = unites(matieres, {(etu, k): v.moyenne_finale for k, v in notes.items()}, etu, speciales)
        # Par semestre : les UE dans l'ordre de leur code, puis les matières sans UE, l'appoint et le hors programme
        ues.sort(key=lambda u: (u['semestre_id'], u['hors_cursus'], not u['code'], u['code'].upper()))
        b['unites'] = [_bloc_ue(u, notes, u['semestre_id'] in definitifs, code) for u in ues]
        b['par_semestre'] = {s: resume_unites([u for u in ues if u['semestre_id'] == s], code) for s in semestres}
    return b


NATURE_HORS_CURSUS = {'A': ["Cours d'appoint", 'hors moyenne'], 'H': ['Hors programme', 'hors moyenne']}
OBSERVATIONS_SPECIALES = {'K': ('Exemption (K)', 'ok'), 'S': ('Satisfait (S)', 'ok'), 'R': ('Note attendue (R)', 'neutre'),
                          'X': ('Annulé (X)', 'neutre'), 'F': ('Échec (F)', 'ko')}


def _observation_ue(e, u, note, definitif, code):
    """(observation, état 'ok' | 'ko' | 'neutre') d'un ECUE au relevé par UE."""
    if e['speciale']:
        return OBSERVATIONS_SPECIALES[e['speciale']]
    valeur = e['note']
    if valeur is None:
        return 'Note manquante', 'ko'
    if u['hors_cursus']:
        return ('Réussi', 'ok') if est_validee(valeur) else ('Non réussi', 'ko')
    if est_validee(valeur):
        return (regles(code)['libelle_session'] if note is not None and note.par_session else 'Validée'), 'ok'
    if u['validee']:
        return 'Compensée', 'ok'
    if definitif:
        return 'Dette', 'ko'
    return ('Non validée' if note is not None and note.rattrapage is not None else 'À rattraper'), 'ko'


def _bloc_ue(u, notes, definitif, code):
    """Une UE du relevé : sa case (code, intitulé, nature) et ses lignes d'ECUE."""
    types = {e['matiere'].type_cours for e in u['ecues']}
    if u['hors_cursus']:
        cellule = [(t, 'i') for t in NATURE_HORS_CURSUS[next(iter(types & set(NATURE_HORS_CURSUS)))]]
    else:
        cellule = ([(u['code'], 'b')] if u['code'] else []) + ([(u['intitule'], 'r')] if u['intitule'] else [])
        if not cellule:                                    # matière sans UE : son nom tient lieu d'intitulé
            cellule = [(u['ecues'][0]['matiere'].nom, 'r')]
        nature = ('non compensable' if not u['compensable'] else 'Cours optionnel' if 'P' in types
                  else 'dont un cours préalable' if 'Q' in types else '')
        if nature:
            cellule.append((nature, 'i'))
    lignes = []
    for e in u['ecues']:
        m, n = e['matiere'], notes.get(e['matiere'].pk)
        obs, etat = _observation_ue(e, u, n, definitif, code)
        valeur = 0 if e['speciale'] == 'F' else (None if e['speciale'] in SANS_NOTE else e['note'])
        lt = (e['speciale'] or ('H' if m.type_cours == 'H' else lettre(valeur, code)) or '—')
        lignes.append({'matiere': m.nom + (' (préal.)' if m.type_cours == 'Q' else ''), 'credit': m.credit,
                       'note': valeur, 'lettre': lt, 'observation': obs, 'etat': etat})
    return {'semestre_id': u['semestre_id'], 'cellule': cellule, 'lignes': lignes}


def libelle_cumul(inscription):
    """Arrêté 877 : la moyenne cumulative du Tronc commun est celle du CPC, sinon celle du cycle."""
    if inscription.cycle == 'Tronc commun':
        return 'Moyenne générale du CPC'
    return 'Moyenne générale du cycle'


def cumul(inscription, jusqu_au_semestre=None):
    """
    Arrêtés 877 et 879 : moyenne générale cumulative (pondérée par les crédits) et crédits cumulés de
    l'étudiant dans le programme de l'inscription, jusqu'à cette inscription comprise ; une année par niveau
    (redoublement : la dernière, jusqu'à cette session). `jusqu_au_semestre` : pour l'année de l'inscription,
    seulement les semestres jusqu'à celui-ci (relevé semestriel).
    """
    code = code_inscription(inscription)
    inscriptions = list(Inscription.objects.filter(etudiant_id=inscription.etudiant_id,
                                                   filiere_id=inscription.filiere_id, conge__isnull=True,
                                                   session__annee__lte=inscription.session.annee)
                        .select_related('session'))
    if inscription.pk not in {i.pk for i in inscriptions}:
        inscriptions.append(inscription)
    retenues = [i for i, _ in annees_retenues([(i.session.annee, i, None) for i in inscriptions]).values()]
    matieres = []
    for i in retenues:
        qs = Matiere.objects.filter(filiere_id=i.filiere_id, session_id=i.session_id, licence_id=i.licence_id)
        if jusqu_au_semestre is not None and i.pk == inscription.pk:
            qs = qs.filter(semestre_id__lte=jusqu_au_semestre.pk)
        matieres.extend(qs)
    notes, speciales = {}, {}
    for mat, v, sp in Note.objects.filter(etudiant_id=inscription.etudiant_id, matiere__in=[m.pk for m in matieres]
                                          ).values_list('matiere_id', 'moyenne_finale', 'mention_speciale'):
        if v is not None:
            notes[(inscription.etudiant_id, mat)] = v
        if sp:
            speciales[(inscription.etudiant_id, mat)] = sp
    r = _agreger(matieres, notes, inscription.etudiant_id, code, speciales)
    return {'libelle': libelle_cumul(inscription), 'moyenne': r['moyenne'], 'mention': r['mention'],
            'credits_valides': r['credits_valides'], 'credits_total': r['credits_total']}


def inscription_du_releve(releve):
    return (Inscription.objects.filter(etudiant_id=releve.etudiant_id, filiere_id=releve.filiere_id,
                                       session_id=releve.session_id, licence_id=releve.licence_id)
            .select_related('session', 'licence', 'filiere', 'promotion').first())


def contenu(releve):
    """Tout ce que le PDF imprime, pour les trois types de relevé."""
    if releve.type == ReleveNote.EXTRAIT:
        return contenu_extrait(releve)
    insc = inscription_du_releve(releve)
    if insc is None:
        raise ValueError("L'inscription de ce relevé n'existe plus.")
    if releve.type == ReleveNote.SEMESTRE:
        b = bloc(insc, releve.semestre)
        c = {'titre': 'RELEVÉ DE NOTES', 'niveau': releve.semestre.nom, 'libelle_moyenne': 'Moyenne semestrielle',
             'session': insc.session.annee, 'blocs': [b], 'definitif': b['definitif'], 'promotion': insc.promotion,
             'moyenne': b['moyenne'], 'mention': b['mention']}
    else:
        b = bloc(insc)
        abreges = ' et '.join(s.abrege or s.nom for s in sorted(b['semestres'], key=lambda s: s.pk))
        c = {'titre': 'RELEVÉ DE NOTES', 'niveau': f"{insc.licence.nom}" + (f" ({abreges})" if abreges else ''),
             'libelle_moyenne': 'Moyenne annuelle', 'session': insc.session.annee, 'blocs': [b],
             'definitif': b['definitif'], 'promotion': insc.promotion, 'moyenne': b['moyenne'],
             'mention': b['mention']}
    # Arrêté 879 (art. 51) : le relevé porte aussi la moyenne cumulative et le cumul des crédits. Les autres
    # règlements (anciens étudiants de Licence, arrêté 877) gardent le relevé de la période seule.
    if regles(b['reglement']).get('releve_cumul'):
        c['cumul'] = cumul(insc, releve.semestre if releve.type == ReleveNote.SEMESTRE else None)
    if 'unites' in b:
        c['par_ue'] = True
        if releve.type == ReleveNote.SEMESTRE:
            c['titre'] = f"RELEVÉ DE NOTES DU {releve.semestre.nom.upper()}"
            c['niveau'] = f"{insc.licence.nom} · {releve.semestre.abrege or releve.semestre.nom}"
        else:
            c['titre'] = 'RELEVÉ DE NOTES ANNUEL'
            c['niveau'] = insc.licence.nom
            if b['definitif']:
                c['decision'] = decision_passage(b['credits_valides'], b['credits_total'], b['reglement'],
                                                 feminin=insc.etudiant.sexe == 'F')
    return c


def contenu_extrait(releve):
    inscriptions = list(Inscription.objects.filter(etudiant_id=releve.etudiant_id, filiere_id=releve.filiere_id)
                        .select_related('session', 'licence', 'promotion'))
    blocs_tous = [(i.session.annee, i, bloc(i)) for i in inscriptions]
    retenues = annees_retenues(blocs_tous)                        # une année par licence : la dernière
    blocs = sorted((b for _, b in retenues.values()), key=lambda b: b['inscription'].session.annee)
    blocs = [b for b in blocs if b['lignes']]
    derniere = blocs[-1]['inscription'] if blocs else None
    s = (Soutenance.objects.filter(etudiant_id=releve.etudiant_id, filiere_id=releve.filiere_id)
         .order_by('-session__annee').first())
    note_soutenance = s.note_finale if s else None
    code = code_inscription(derniere) if derniere else ''
    libelle_cycle = 'Moyenne du cycle'
    if regles(code)['moyenne_cycle'] == 'cumulative':
        # Arrêté 877 : moyenne cumulative pondérée par les crédits ; le PFE comptera comme une matière de S10
        c = cumul(derniere)
        moyenne_cycle = generale = c['moyenne']
        libelle_cycle, note_soutenance = c['libelle'], None
    else:
        moyennes = [b['moyenne'] for b in blocs if b['moyenne'] is not None]
        moyenne_cycle = arrondi(sum(moyennes) / len(moyennes)) if moyennes else None
        generale = moyenne_generale(moyenne_cycle, note_soutenance)
    return {'titre': 'EXTRAIT DU LIVRET UNIVERSITAIRE', 'niveau': '', 'blocs': blocs,
            'definitif': all(b['definitif'] for b in blocs) if blocs else False,
            'promotion': derniere.promotion if derniere else None, 'session': '',
            'moyenne_cycle': moyenne_cycle, 'libelle_cycle': libelle_cycle, 'reglement': code,
            'soutenance': note_soutenance, 'soutenance_session': s.par_session if s else False,
            'moyenne': generale, 'mention': mention(generale, code), 'libelle_moyenne': 'Moyenne générale',
            'credits_valides': sum(b['credits_valides'] for b in blocs),
            'credits_total': sum(b['credits_total'] for b in blocs)}


def parcours(etudiant, profil=None):
    """
    Ce que l'on peut délivrer à un étudiant : pour chaque inscription (avec programme), les semestres
    qui ont des matières, le relevé annuel ; et un extrait par programme.
    """
    inscriptions = list(Inscription.objects.filter(etudiant=etudiant, filiere__isnull=False)
                        .select_related('session', 'licence', 'filiere').order_by('session__annee', 'licence_id'))
    triplets = {(i.filiere_id, i.session_id, i.licence_id) for i in inscriptions}
    semestres = {}
    if triplets:
        for m in (Matiere.objects.filter(filiere_id__in={t[0] for t in triplets},
                                         session_id__in={t[1] for t in triplets},
                                         licence_id__in={t[2] for t in triplets}).select_related('semestre')):
            cle = (m.filiere_id, m.session_id, m.licence_id)
            if cle in triplets:
                semestres.setdefault(cle, {})[m.semestre_id] = m.semestre
    for i in inscriptions:
        i.semestres_releve = sorted(semestres.get((i.filiere_id, i.session_id, i.licence_id), {}).values(),
                                    key=lambda s: s.pk)
    programmes = []
    for i in inscriptions:
        if i.filiere not in programmes:
            programmes.append(i.filiere)
    return inscriptions, programmes


def a_des_notes(etudiant, filiere, session=None, licence=None, semestre=None):
    """Au moins une note (moyenne finale) dans le périmètre du relevé : sinon, pas de relevé."""
    qs = Note.objects.filter(etudiant=etudiant, moyenne_finale__isnull=False, matiere__filiere=filiere)
    if session is not None:
        qs = qs.filter(matiere__session=session, matiere__licence=licence)
    if semestre is not None:
        qs = qs.filter(matiere__semestre=semestre)
    return qs.exists()


def perimetres_notes(etudiant):
    """{(programme, session, licence, semestre)} où l'étudiant a au moins une note (boutons du parcours)."""
    return set(Note.objects.filter(etudiant=etudiant, moyenne_finale__isnull=False)
               .values_list('matiere__filiere_id', 'matiere__session_id', 'matiere__licence_id', 'matiere__semestre_id'))


def releve_existant(type_, etudiant, filiere, session=None, licence=None, semestre=None):
    """Un relevé déjà délivré pour le même objet : on le réimprime (même numéro)."""
    return ReleveNote.objects.filter(type=type_, etudiant=etudiant, filiere=filiere, session=session,
                                     licence=licence, semestre=semestre).first()


def infos_publiques_releve(releve):
    """Page publique (QR) : titre et informations IMPRIMÉES sur le relevé, pour comparaison."""
    from .attestations import _nom_departement
    try:
        c = contenu(releve)
    except ValueError:                     # inscription supprimée depuis la délivrance : plus de notes à montrer
        c = None
    e = releve.etudiant
    if releve.type == ReleveNote.SEMESTRE:
        titre = f"Relevé de notes · {releve.semestre.nom}"
    elif releve.type == ReleveNote.ANNUEL:
        titre = f"Relevé de notes · {c['niveau'] if c else releve.licence.nom}"
    else:
        titre = "Extrait du livret universitaire"
    infos = [('Étudiant(e)', f"{e.prenom.upper()} {e.nom.upper()}"), ('Matricule', e.matricule or '—'),
             ('Département', _nom_departement(releve.filiere)), ('Programme', releve.filiere.nom)]
    if c is None:
        if releve.session:
            infos.append(('Année universitaire', releve.session.annee))
        infos.append(('Statut', "Relevé délivré, mais l'inscription a été supprimée depuis : notes non disponibles"))
        return titre, infos
    if c.get('session'):
        infos.append(('Année universitaire', c['session']))
    if releve.type == ReleveNote.EXTRAIT:
        infos.append(('Années', ', '.join(f"{b['inscription'].licence.nom} ({b['inscription'].session.annee})"
                                          for b in c['blocs']) or '—'))
    from .pdf_releves import fmt
    infos += [(c['libelle_moyenne'], f"{fmt(c['moyenne'])}/10"), ('Mention', c['mention'] or '—'),
              ('Statut', 'Définitif' if c['definitif'] else 'Provisoire (notes non encore délibérées)')]
    return titre, infos


def recherche(q):
    qs = Q()
    for terme in q.split()[:4]:
        qs &= (Q(matricule__icontains=terme) | Q(nom__icontains=terme) | Q(prenom__icontains=terme)
               | Q(ine__icontains=terme))
    return qs
