"""
Problèmes de bourses signalés par les étudiants sur une page publique, sans compte : l'étudiant se reconnaît par
son INE et son matricule, choisit son problème, dit s'il a reçu un message (et lequel) et décrit sa situation.
La scolarité suit les signalements dans GePed et en tire la liste Excel au format du Service de la Scolarité.
"""
import hashlib
import io
import re
import time

from django.core.cache import cache

from .models import Etudiant, Inscription, SignalementBourse

ESSAIS_APPAREIL, ATTENTE = 10, 15 * 60      # INE ou matricule faux : 10 essais, puis 15 minutes d'attente
ENVOIS_HEURE = 20                           # signalements envoyés par heure et par appareil
LONGUEUR_TEXTE = 1000


def _appareil(request):
    """Adresse vue par le serveur (REMOTE_ADDR) ; jamais X-Forwarded-For, que le client peut écrire lui-même."""
    brut = request.META.get('REMOTE_ADDR', '') or 'inconnue'
    return 'bourse:' + hashlib.sha256(brut.encode()).hexdigest()[:32]


def bloque(request):
    """Secondes d'attente avant un nouvel envoi (0 = permis)."""
    d = cache.get(_appareil(request))
    if d and d['n'] >= ESSAIS_APPAREIL:
        return max(1, int(d['depuis'] + ATTENTE - time.time()))
    t = cache.get(_appareil(request) + ':total')
    if t and t['n'] >= ENVOIS_HEURE:
        return max(1, int(t['depuis'] + 3600 - time.time()))
    return 0


def compter(request):
    cle = _appareil(request) + ':total'
    t = cache.get(cle) or {'n': 0, 'depuis': time.time()}
    t['n'] += 1
    cache.set(cle, t, max(1, int(t['depuis'] + 3600 - time.time())))


def echec(request):
    cle = _appareil(request)
    d = cache.get(cle) or {'n': 0, 'depuis': time.time()}
    d['n'] += 1
    d['depuis'] = time.time()
    cache.set(cle, d, ATTENTE)


def _cle(valeur):
    return re.sub(r'\s+', '', str(valeur or '')).upper()


def identifier(ine, matricule):
    """L'étudiant dont l'INE ET le matricule correspondent, sinon None (zéros de tête du matricule ignorés)."""
    ine, mat = _cle(ine), _cle(matricule).lstrip('0')
    if not ine or not mat:
        return None
    for e in Etudiant.objects.filter(ine__iexact=ine):
        if _cle(e.matricule).lstrip('0') == mat:
            return e
    return None


def telephone(valeur):
    """Numéro guinéen à 9 chiffres commençant par 6 (indicatif +224 ou 00224 accepté), sinon ValueError."""
    chiffres = re.sub(r'\D', '', str(valeur or ''))
    if chiffres.startswith('00224'):
        chiffres = chiffres[5:]
    elif chiffres.startswith('224') and len(chiffres) == 12:
        chiffres = chiffres[3:]
    if not re.fullmatch(r'6\d{8}', chiffres):
        raise ValueError
    return chiffres


def lire(post):
    """Valeurs du formulaire public et liste des erreurs (sans l'identification)."""
    v = {k: (post.get(k) or '').strip() for k in ('ine', 'matricule', 'probleme', 'telephone', 'nouveau_telephone',
                                                  'biometrie', 'message_recu', 'message_texte', 'description')}
    erreurs = []
    if not v['ine'] or not v['matricule']:
        erreurs.append("Indiquez votre INE et votre matricule.")
    if v['probleme'] not in dict(SignalementBourse.PROBLEMES):
        erreurs.append("Choisissez votre problème dans la liste.")
    try:
        v['telephone'] = telephone(v['telephone'])
    except ValueError:
        erreurs.append("Votre numéro de téléphone doit compter 9 chiffres et commencer par 6 (ex. 620 00 00 00).")
    if v['probleme'] in SignalementBourse.PROBLEMES_TELEPHONE or v['nouveau_telephone']:
        try:
            v['nouveau_telephone'] = telephone(v['nouveau_telephone'])
        except ValueError:
            erreurs.append("Indiquez le bon numéro (ou le nouveau) : 9 chiffres commençant par 6.")
    if v['biometrie'] not in ('oui', 'non'):
        erreurs.append("Dites si vous avez fait la biométrie (enrôlement).")
    if v['message_recu'] not in ('oui', 'non'):
        erreurs.append("Dites si vous avez reçu un message.")
    elif v['message_recu'] == 'oui' and not v['message_texte']:
        erreurs.append("Écrivez le message que vous avez reçu.")
    if v['probleme'] == 'autre' and not v['description']:
        erreurs.append("Décrivez votre problème.")
    for k in ('message_texte', 'description'):
        if len(v[k]) > LONGUEUR_TEXTE:
            erreurs.append(f"{LONGUEUR_TEXTE} caractères au plus par texte.")
            break
    return v, erreurs


def niveau_repete(etudiant):
    """Le niveau où l'étudiant a au moins deux inscriptions (redoublement), le plus récent d'abord.

    Renvoie (niveau, [années]) ou None. Un étudiant inscrit deux fois au même niveau ne peut pas
    bénéficier de la bourse : la page publique le lui dit au lieu d'enregistrer sa demande.
    """
    par_niveau = {}
    for i in etudiant.etudiant_inscription.select_related('licence', 'session').order_by('-session__annee'):
        par_niveau.setdefault(i.licence_id, (i.licence, []))[1].append(i.session.annee)
    repetes = [(niveau, sorted(annees)) for niveau, annees in par_niveau.values() if len(annees) > 1]
    return max(repetes, key=lambda x: x[1][-1]) if repetes else None


def en_cours(etudiant):
    """Le signalement de l'étudiant qui n'est pas encore réglé (un seul à la fois), sinon None."""
    return etudiant.signalements_bourse.exclude(statut=SignalementBourse.REGLE).order_by('cree_le').first()


def enregistrer(etudiant, v):
    """Nouveau signalement (la vue refuse d'abord l'étudiant qui en a déjà un en cours)."""
    s = SignalementBourse(etudiant=etudiant)
    s.probleme, s.telephone = v['probleme'], v['telephone']
    s.nouveau_telephone = v['nouveau_telephone'] if v['nouveau_telephone'] != v['telephone'] else ''
    s.biometrie = v['biometrie'] == 'oui'
    s.message_recu = v['message_recu'] == 'oui'
    s.message_texte = v['message_texte'] if s.message_recu else ''
    s.description = v['description']
    s.save()
    return s


def observation(s):
    """Colonne « Observation » de la liste : problème, numéros, message reçu, description."""
    parties = [s.get_probleme_display()]
    if s.nouveau_telephone:
        parties.append(f"numéro {s.telephone} à remplacer par {s.nouveau_telephone}")
    if s.message_recu:
        parties.append(f"Message « {s.message_texte} »")
    else:
        parties.append("aucun message reçu")
    if s.description:
        parties.append(s.description)
    return ' ; '.join(parties)


def inscriptions(etudiants):
    """Dernière inscription de chaque étudiant (niveau, programme)."""
    derniere = {}
    for i in (Inscription.objects.filter(etudiant__in=etudiants).select_related('licence', 'filiere', 'session')
              .order_by('session__annee', 'id')):
        derniere[i.etudiant_id] = i
    return derniere


BOURSIER = {'boursier': 'OUI', 'non_boursier': 'NON', 'payante': 'NON'}
ENTETES = ['N°', 'Prénoms', 'Nom', 'INE', 'Matricule', 'Niveau', 'Programme', 'Boursier', 'Biométrie', 'PV Bac',
           'Session', 'Téléphone', 'Observation']


def lignes(signalements):
    signalements = list(signalements)
    derniere = inscriptions([s.etudiant_id for s in signalements])
    for n, s in enumerate(signalements, 1):
        e, i = s.etudiant, derniere.get(s.etudiant_id)
        yield [n, (e.prenom or '').upper(), (e.nom or '').upper(), e.ine or '', e.matricule or '',
               i.licence.nom if i else '', i.filiere.nom if i and i.filiere else '',
               BOURSIER.get(e.boursier, ''), 'OUI' if s.biometrie else 'NON', e.pvbac or '',
               e.annee_obtention_bac or '', s.telephone, observation(s)]


def classeur(signalements, jour=None):
    """Liste Excel au format du Service de la Scolarité (en-tête IST de Mamou, 13 colonnes, « La Scolarité ») ;
    `jour` : les demandes de ce jour (titre « … du 21/12/2026 »)."""
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, Side
    from .tableur import proteger_classeur
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Feuil1'
    gras = Font(bold=True)
    ws['A1'], ws['A2'] = 'IST DE MAMOU', 'SERVICE DE LA SCOLARITÉ'
    ws['A1'].font = ws['A2'].font = gras
    ws['A3'] = "Difficultés d'obtention des bourses" + (f" : demandes du {jour:%d/%m/%Y}" if jour else '')
    ws['A3'].font = Font(bold=True, size=13)
    ws['A3'].alignment = Alignment(horizontal='center')
    ws.merge_cells('A3:M3')
    trait = Side(style='thin')
    cadre = Border(left=trait, right=trait, top=trait, bottom=trait)
    ws.append([])
    ws.append(ENTETES)
    for c in ws[5]:
        c.font, c.border = gras, cadre
        c.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
    n = 0
    for ligne in lignes(signalements):
        ws.append(ligne)
        n += 1
        for c in ws[ws.max_row]:
            c.border = cadre
            c.alignment = Alignment(vertical='top', wrap_text=c.column in (2, 3, 7, 13))
    ws.cell(row=5 + n + 3, column=10, value='La Scolarité').font = gras
    for col, largeur in zip('ABCDEFGHIJKLM', (5, 18, 14, 17, 14, 13, 22, 10, 10, 9, 9, 12, 48)):
        ws.column_dimensions[col].width = largeur
    ws.print_title_rows = '5:5'
    ws.page_setup.orientation = 'landscape'
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    proteger_classeur(wb)
    flux = io.BytesIO()
    wb.save(flux)
    return flux.getvalue()


# ---------------------------------------------------------------- import des demandes déjà reçues (fichier Excel)

def _sans_accent(t):
    import unicodedata
    return ''.join(c for c in unicodedata.normalize('NFD', str(t or '')) if unicodedata.category(c) != 'Mn')


def lire_observation(texte):
    """Colonne « Observation » du fichier de la scolarité → (problème, message reçu, numéros cités)."""
    brut = re.sub(r'\s+', ' ', str(texte or '')).strip()
    bas = _sans_accent(brut).lower()
    m = re.search(r'["«“]\s*([^"»”]+?)\s*["»”]', brut)
    message = m.group(1).strip() if m else ''
    numeros = re.findall(r'(?<!\d)6\d{8}(?!\d)', re.sub(r'(?<=\d)[ .](?=\d)', '', brut))
    if 'changement' in bas and ('num' in bas or 'tel' in bas) or 'erreur' in bas and 'num' in bas:
        probleme = 'changement_telephone' if 'changement' in bas else 'erreur_telephone'
    elif 'non admissible' in bas:
        probleme = 'non_admissible'
    elif 'a payer' in bas:
        probleme = 'a_payer'
    elif 'activation' in bas:
        probleme = 'activation'
    elif 'inscription' in bas:
        probleme = 'inscription'
    elif 'redoubl' in bas:
        probleme = 'redoublant'
    elif ('lien' in bas or 'sms' in bas) and ('non' in bas or 'pas' in bas):
        probleme = 'rien_recu'
    elif 'biometr' in bas or 'enrol' in bas:
        probleme = 'biometrie'
    else:
        probleme = 'autre'
    return probleme, message, numeros


class Rapport:
    def __init__(self, simulation, jour):
        self.simulation, self.jour = simulation, jour
        self.lignes = 0
        self.crees, self.deja, self.erreurs = [], [], []


def importer(fichier, utilisateur, simulation=True, jour=None):
    """Ajoute les demandes déjà reçues par la scolarité (fichier au format de la liste Excel).
    L'étudiant est reconnu par son matricule (celui de GePed fait foi), sinon par son INE ; celui qui a déjà une
    demande en cours est ignoré. Les demandes importées sont « En cours », à la date `jour` (le jour où la
    scolarité les a reçues ; aujourd'hui par défaut)."""
    from django.utils import timezone
    jour = jour or timezone.localdate()
    from .diplomes import _lignes, cle_matricule
    rapport = Rapport(simulation, jour)
    entetes, lignes, premiere = _lignes(fichier)
    if 'observation' not in entetes:
        raise ValueError("Colonne « Observation » introuvable : utilisez le format de la liste Excel des bourses.")
    tel = next((e for e in entetes if e and e.startswith('tel')), None)
    par_matricule = {cle_matricule(m): pk for pk, m in Etudiant.objects.exclude(matricule__isnull=True)
                     .exclude(matricule='').values_list('pk', 'matricule')}
    par_ine = {_cle(i): pk for pk, i in Etudiant.objects.exclude(ine__isnull=True).exclude(ine='')
               .values_list('pk', 'ine')}
    ouverts = set(SignalementBourse.objects.exclude(statut=SignalementBourse.REGLE)
                  .values_list('etudiant_id', flat=True))
    etudiants = {}
    a_creer, vus = [], set()
    for num, brut in enumerate(lignes, start=premiere):
        ligne = dict(zip(entetes, brut))
        mat, ine = str(ligne.get('matricule') or '').strip(), _cle(ligne.get('ine'))
        if mat.endswith('.0'):
            mat = mat[:-2]
        if not mat and not ine:
            continue
        rapport_nom = f"{str(ligne.get('prenoms') or '').strip()} {str(ligne.get('nom') or '').strip()}".strip()
        rapport.lignes += 1
        pk = par_matricule.get(cle_matricule(mat)) if mat else None
        pk = pk or par_ine.get(ine)
        if not pk:
            rapport.erreurs.append((num, f"{rapport_nom or mat or ine} : matricule {mat or '—'} et INE "
                                         f"{ine or '—'} inconnus dans GePed"))
            continue
        if pk in ouverts or pk in vus:
            rapport.deja.append((num, rapport_nom or mat))
            continue
        vus.add(pk)
        observation_brute = re.sub(r'\s+', ' ', str(ligne.get('observation') or '')).strip()
        probleme, message, numeros = lire_observation(observation_brute)
        try:
            telephone_col = telephone(ligne.get(tel)) if tel and ligne.get(tel) not in (None, '') else ''
        except ValueError:
            telephone_col = re.sub(r'\D', '', str(ligne.get(tel)))[:25]
        nouveau = ''
        if probleme in SignalementBourse.PROBLEMES_TELEPHONE and numeros:
            autres = [n for n in numeros if n != telephone_col]
            nouveau = autres[-1] if autres else ''
            telephone_col = telephone_col or (numeros[0] if len(numeros) > 1 else '')
        a_creer.append(SignalementBourse(
            etudiant_id=pk, probleme=probleme, telephone=telephone_col, nouveau_telephone=nouveau,
            biometrie=_sans_accent(ligne.get('biometrie')).strip().upper() == 'OUI',
            message_recu=bool(message), message_texte=message, description=observation_brute,
            statut=SignalementBourse.EN_COURS, traite_par=utilisateur, date_demande=jour,
            note_scolarite=f"Importé du fichier {getattr(fichier, 'name', '')}"[:255]))
        rapport.crees.append((num, rapport_nom or mat, dict(SignalementBourse.PROBLEMES)[probleme]))
    if not simulation:
        SignalementBourse.objects.bulk_create(a_creer)
    return rapport
