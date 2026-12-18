"""
PDF des relevés de notes (A4 portrait, ReportLab), d'après les modèles de la scolarité :
bandeau officiel (emblème du ministère, IST Mamou, logo), filigrane, identité de l'étudiant,
QR code de vérification, tableau des matières (crédits, note chiffrée, notation, observation).

  - Relevé semestriel / annuel : un tableau, moyenne, crédits validés et mention.
  - Extrait du livret : un bloc par année (deux colonnes), tout sur UNE page (taille adaptée),
    moyenne du cycle, note de soutenance, moyenne générale et mention.

« PROVISOIRE » en filigrane tant qu'un semestre n'est pas délibéré. Sans cachet ni signature
par défaut : seul un super utilisateur peut demander la version avec cachet et signature.
"""
import io
from xml.sax.saxutils import escape

from django.conf import settings
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen.canvas import Canvas

from .attestations import _image, _nom_departement, signature_disponible
from .entete import dessiner_entete

LARGEUR, HAUTEUR = A4
G, D = 30, LARGEUR - 30
BLEU = (0.12, 0.25, 0.75)
GRIS_TETE = (0.88, 0.89, 0.91)
GRIS_TEXTE = (0.35, 0.35, 0.38)
MOIS = ['janvier', 'février', 'mars', 'avril', 'mai', 'juin', 'juillet', 'août', 'septembre', 'octobre',
        'novembre', 'décembre']


def _ressource(nom):
    return ImageReader(str(settings.BASE_DIR / 'ressources' / 'releve' / nom))


def fmt(v):
    """Deux chiffres après la virgule, TRONQUÉS (6,257 → 6,25) : jamais arrondis."""
    from .notes import arrondi
    return '—' if v is None else f"{arrondi(v):.2f}".replace('.', ',')


def _date(d):
    return f"{d.day:02d} {MOIS[d.month - 1]} {d.year}"


def _ajuste(texte, police, taille, largeur):
    """Réduit la taille (puis coupe avec « … ») pour que le texte tienne dans `largeur`."""
    while stringWidth(texte, police, taille) > largeur and taille > 5.5:
        taille -= 0.25
    while stringWidth(texte, police, taille) > largeur and len(texte) > 3:
        texte = texte[:-2] + '…'
    return texte, taille


def _texte(c, x, y, texte, police, taille, largeur=None, align='g'):
    if largeur:
        texte, taille = _ajuste(texte, police, taille, largeur)
    c.setFont(police, taille)
    {'g': c.drawString, 'c': c.drawCentredString, 'd': c.drawRightString}[align](x, y, texte)


def _entete(c, releve, contenu, url_verification):
    conf = settings.GPED_ATTESTATION
    c.drawImage(_ressource('filigrane.jpg'), 0, 0, LARGEUR, HAUTEUR)
    if contenu.get('par_ue'):
        return _entete_ue(c, releve, contenu, url_verification)
    y = dessiner_entete(c, LARGEUR, HAUTEUR, G, D,          # le logo du filigrane commence sous l'en-tête
                        signataire=contenu['signataire'])
    compact = releve.type == 'E'                         # extrait : plus de place pour les tableaux
    y -= 15
    c.setFont('Helvetica-Bold', 9)
    c.drawString(G, y, f"N° Réf : {releve.num_ref}")
    c.setFont('Helvetica', 9)
    c.drawRightString(D, y, f"{conf['ville']}, le {_date(releve.date_delivrance)}")
    y -= 24
    _texte(c, LARGEUR / 2, y, contenu['titre'], 'Helvetica-Bold', 16, align='c')
    if not contenu['definitif']:
        c.setFillColorRGB(0.75, 0.1, 0.1)
        _texte(c, LARGEUR / 2, y - 12, 'Document provisoire : notes non encore délibérées', 'Helvetica-Oblique', 8,
               align='c')
        c.setFillColorRGB(0, 0, 0)
    # Identité
    e = releve.etudiant
    programme = releve.filiere.nom          # nom réel : la description porte souvent le département
    lignes = [('Prénoms et Nom :', f"{e.prenom.upper()} {e.nom.upper()}"), ('Matricule :', e.matricule or '—')]
    if e.ine:
        lignes.append(('INE :', e.ine))
    lignes += [('Département :', _nom_departement(releve.filiere)), ('Programme :', programme)]
    if contenu.get('session'):
        lignes.append(('Année universitaire :', contenu['session']))
    y -= 26 if compact else 30
    haut_identite = y + 11
    pas = 13.5 if compact else 15.5
    for libelle, valeur in lignes:
        c.setFillColorRGB(*GRIS_TEXTE)
        _texte(c, G + 18, y, libelle, 'Helvetica', 9.5 if compact else 10)
        c.setFillColorRGB(0, 0, 0)
        _texte(c, G + 130, y, valeur, 'Times-Bold', 10.5 if compact else 11, largeur=D - G - 130 - 100)
        y -= pas
    # Niveau à droite, sur la dernière ligne de l'identité ; mais jamais sous le QR code et sa mention « Scannez pour
    # vérifier » (identité courte, sans INE ou sans année) : il descend alors juste en dessous.
    y_niveau = y + pas
    if url_verification:
        y_niveau = min(y_niveau, haut_identite - 58 - 9 - 16)
    if contenu.get('niveau'):
        texte, taille = _ajuste(contenu['niveau'], 'Times-Bold', 10.5, 150)
        c.setFont('Times-Bold', taille)
        c.drawRightString(D, y_niveau, texte)
        c.setFont('Helvetica', 9.5)
        c.setFillColorRGB(*GRIS_TEXTE)
        c.drawRightString(D - stringWidth(texte, 'Times-Bold', taille) - 4, y_niveau, 'Niveau :')
        c.setFillColorRGB(0, 0, 0)
    else:
        y_niveau = y + pas
    if url_verification:
        _qr(c, url_verification, D - 62, haut_identite - 58, 58)
    # Le bloc d'identité ne descend pas plus bas que le QR code (et sa mention), ni que le niveau
    if compact:
        return min(y + pas - 12, haut_identite - 58 - 14, y_niveau - 12)
    return min(y, y_niveau - pas) - 6


def _entete_ue(c, releve, contenu, url_verification):
    """Relevé par UE (arrêtés 878 et 879) : même en-tête, remonté et resserré pour laisser la place au tableau."""
    conf = settings.GPED_ATTESTATION
    y = dessiner_entete(c, LARGEUR, HAUTEUR, G, D, haut=6, largeur_bandeau=(D - G) * 0.84, taille_service=11,
                        ecart=13, signataire=contenu['signataire']) - 14
    c.setFont('Helvetica-Bold', 9)
    c.drawString(G, y, f"N° Réf : {releve.num_ref}")
    c.setFont('Helvetica', 9)
    c.drawRightString(D, y, f"{conf['ville']}, le {_date(releve.date_delivrance)}")
    y -= 19
    _texte(c, LARGEUR / 2, y, contenu['titre'], 'Helvetica-Bold', 14, align='c')
    if not contenu['definitif']:
        c.setFillColorRGB(0.75, 0.1, 0.1)
        _texte(c, LARGEUR / 2, y - 11, 'Document provisoire : notes non encore délibérées', 'Helvetica-Oblique', 8,
               align='c')
        c.setFillColorRGB(0, 0, 0)
    e = releve.etudiant
    lignes = [('Prénoms et Nom :', f"{e.prenom.upper()} {e.nom.upper()}"), ('Matricule :', e.matricule or '—')]
    if e.ine:
        lignes.append(('INE :', e.ine))
    lignes += [('Département :', _nom_departement(releve.filiere)), ('Programme :', releve.filiere.nom)]
    if contenu.get('session'):
        lignes.append(('Année universitaire :', contenu['session']))
    y -= 26
    haut = y + 11
    for libelle, valeur in lignes:
        c.setFillColorRGB(*GRIS_TEXTE)
        _texte(c, G + 18, y, libelle, 'Helvetica', 9.5)
        c.setFillColorRGB(0, 0, 0)
        _texte(c, G + 125, y, valeur, 'Times-Bold', 10.5, largeur=D - G - 125 - 110)
        y -= 12.5
    if url_verification:
        _qr(c, url_verification, D - 54, haut - 50, 50)
    y_niveau = min(y + 12.5, haut - 50 - 9 - 13) if url_verification else y + 12.5
    if contenu.get('niveau'):
        texte, taille = _ajuste(contenu['niveau'], 'Times-Bold', 10.5, 150)
        c.setFont('Times-Bold', taille)
        c.drawRightString(D, y_niveau, texte)
        c.setFillColorRGB(*GRIS_TEXTE)
        _texte(c, D - stringWidth(texte, 'Times-Bold', taille) - 4, y_niveau, 'Niveau :', 'Helvetica', 9.5, align='d')
        c.setFillColorRGB(0, 0, 0)
    return min(y, y_niveau - 12.5) - 6


def _qr(c, url, x, y, taille):
    """QR code de vérification (page publique), coin bas gauche en (x, y), avec sa mention."""
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    qr = QrCodeWidget(url, barLevel='M', barBorder=1)
    x0, y0, x1, y1 = qr.getBounds()
    dessin = Drawing(taille, taille, transform=[taille / (x1 - x0), 0, 0, taille / (y1 - y0), 0, 0])
    dessin.add(qr)
    c.setFillColorRGB(1, 1, 1)
    c.rect(x - 2, y - 2, taille + 4, taille + 4, stroke=0, fill=1)
    renderPDF.draw(dessin, c, x, y)
    c.setFillColorRGB(*GRIS_TEXTE)
    c.setFont('Helvetica', 6.5)
    c.drawCentredString(x + taille / 2, y - 9, 'Scannez pour vérifier')
    c.setFillColorRGB(0, 0, 0)


def _provisoire(c):
    c.saveState()
    c.setFillColorRGB(0.8, 0.1, 0.1)
    c.setFillAlpha(0.13)
    c.translate(LARGEUR / 2, HAUTEUR / 2 - 40)
    c.rotate(35)
    c.setFont('Helvetica-Bold', 92)
    c.drawCentredString(0, 0, 'PROVISOIRE')
    c.restoreState()


BAS_CADRE = 40                       # ligne bleue du bas de page : rien ne descend en dessous


def _pied(c, releve, cachet_signature, y_mention, signataire, extrait=False):
    """
    Signature à DROITE du bloc des moyennes : son titre commence au niveau de la ligne « Mention ».
    Elle reste toujours dans le cadre, au-dessus de la ligne du bas de page.
    Image « signature et cachet » : celle de la scolarité seulement (sinon fonction et nom du chef).
    """
    y = max(y_mention, BAS_CADRE + 80)
    x = D - 115
    if cachet_signature and signataire.scolarite and signature_disponible():
        largeur = 225
        hauteur = largeur * 95.4 / 343.92
        c.drawImage(_image('signature_scolarite'), x - largeur / 2, y - hauteur + 10, largeur, hauteur, mask='auto')
    else:
        _texte(c, x, y, signataire.fonction, 'Helvetica-Bold', 10, align='c', largeur=225)
        _texte(c, x, y - 62, signataire.nom, 'Helvetica', 10, align='c', largeur=225)
    c.setStrokeColorRGB(*BLEU)
    c.setLineWidth(1.6)
    c.line(G + 70, BAS_CADRE, D - 70, BAS_CADRE)
    c.setFillColorRGB(0, 0, 0)
    _texte(c, LARGEUR / 2, BAS_CADRE - 12,f"{'Cet extrait' if extrait else 'Ce relevé'} ne doit comporter ni surcharge ni rature",
           'Helvetica-Oblique', 8, align='c')


# ---------------------------------------------------------------- relevé semestriel / annuel

def _tableau_releve(c, b, y, annuel):
    detaille = b.get('detaille')                           # arrêté 877 : session normale, rattrapage, note retenue
    colonnes = [('N°', 22, 'c'), ('Matières', None, 'g')]
    if annuel:
        colonnes.append(('Sem.', 32, 'c'))
    if detaille:
        colonnes += [('Crédits', 38, 'c'), ('Normale', 42, 'c'), ('Rattr.', 38, 'c'), ('Retenue', 44, 'c'),
                     ('Notation', 44, 'c'), ('Observation', 100, 'c')]
    else:
        colonnes += [('Crédits', 40, 'c'), ('Note /10', 46, 'c'), ('Notation', 46, 'c'), ('Observation', 92, 'c')]
    fixe = sum(w for _, w, _ in colonnes if w)
    colonnes = [(t, w or (D - G - fixe), a) for t, w, a in colonnes]
    lignes = b['lignes']
    disponible = y - 205                                   # place pour moyennes + signature (côte à côte)
    hauteur = max(11, min(16, (disponible - 22) / max(1, len(lignes) + 1)))
    taille = min(9.5, hauteur * 0.62)
    # En-tête
    c.setFillColorRGB(*GRIS_TETE)
    c.rect(G, y - 20, D - G, 20, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    x = G
    for titre, w, _ in colonnes:
        _texte(c, x + w / 2, y - 13.5, titre, 'Times-Bold', 10, align='c')
        x += w
    c.setStrokeColorRGB(0.55, 0.55, 0.58)
    c.setLineWidth(0.5)
    haut_tableau = y
    y -= 20
    for i, l in enumerate(lignes, start=1):
        notes = ([fmt(l['normale']), fmt(l['rattrapage']) if l['rattrapage'] is not None else '—', fmt(l['note'])]
                 if detaille else [fmt(l['note'])])
        valeurs = [str(i), l['matiere']] + ([l['semestre']] if annuel else []) + [
            str(l['credit'])] + notes + [l['lettre'] or '—', l['observation']]
        x = G
        for (titre, w, align), v in zip(colonnes, valeurs):
            police = 'Times-Bold' if titre in ('Matières', 'Note /10', 'Retenue') else 'Times-Roman'
            if titre == 'Observation':
                c.setFillColorRGB(*((0.75, 0.1, 0.1) if not l['validee'] else (0.1, 0.45, 0.2)))
                police = 'Helvetica'
            pos = x + 4 if align == 'g' else x + w / 2
            _texte(c, pos, y - hauteur + hauteur * 0.32, v, police, taille if titre != 'Observation' else taille - 1,
                   largeur=w - 8, align=align)
            c.setFillColorRGB(0, 0, 0)
            x += w
        y -= hauteur
        c.line(G, y, D, y)
    # Total des crédits
    c.setFillColorRGB(0.96, 0.96, 0.97)
    c.rect(G, y - hauteur, D - G, hauteur, stroke=0, fill=1)
    c.setFillColorRGB(0, 0, 0)
    x_credits = G + sum(w for t, w, _ in colonnes[:colonnes.index(next(col for col in colonnes if col[0] == 'Crédits'))])
    _texte(c, x_credits - 6, y - hauteur * 0.68, 'Total des crédits', 'Times-Bold', taille, align='d')
    _texte(c, x_credits + 20, y - hauteur * 0.68, str(b['credits_total']), 'Times-Bold', taille, align='c')
    y -= hauteur
    c.line(G, y, D, y)
    # Grille verticale
    x = G
    c.rect(G, y, D - G, haut_tableau - y, stroke=1, fill=0)
    for _, w, _ in colonnes[:-1]:
        x += w
        c.line(x, haut_tableau, x, y + hauteur)
    return y


def _resume(c, y, lignes, pas=16, police=('Helvetica', 'Times-Bold'), couleur=GRIS_TEXTE):
    """Bloc « Moyenne… / Crédits validés / Mention » sous le tableau, à gauche."""
    y -= 20
    for libelle, valeur in lignes:
        c.setFillColorRGB(*couleur)
        _texte(c, G + 8, y, libelle, police[0], 10)
        c.setFillColorRGB(0, 0, 0)
        _texte(c, G + 135, y, valeur, police[1], 11.5, largeur=D - G - 135 - 240)
        y -= pas
    return y + pas                                       # hauteur de la dernière ligne (« Mention »)


# ---------------------------------------------------------------- relevé par UE (arrêtés 878 et 879)
# Colonnes, polices, trames et couleurs du relevé ci-dessus ; la colonne UE (code, intitulé, nature) remplace le N°.
# Relevé annuel : un bandeau « SEMESTRE n » sur toute la largeur, puis l'en-tête des colonnes, pour chaque semestre.

W_UE = 118
COLONNES_UE = [('UE', W_UE, 'c'), ('Matières', None, 'g'), ('Crédits', 42, 'c'), ('Note /10', 48, 'c'),
               ('Notation', 48, 'c'), ('Observation', 104, 'c')]
H_TETE_UE, H_BANDE_UE = 18, 17
COULEURS_ETAT = {'ok': (0.1, 0.45, 0.2), 'ko': (0.75, 0.1, 0.1), 'neutre': (0.35, 0.35, 0.38)}
POLICES_CASE = {'b': 'Times-Bold', 'r': 'Times-Roman', 'i': 'Times-Italic'}


def _couper(texte, police, taille, largeur):
    lignes, courante = [], ''
    for mot in texte.split():
        essai = f"{courante} {mot}".strip()
        if stringWidth(essai, police, taille) > largeur and courante:
            lignes.append(courante)
            courante = mot
        else:
            courante = essai
    return lignes + [courante] if courante else lignes


def _case_ue(u, t_ue):
    """Lignes de la case UE : l'intitulé est coupé sur la largeur de la colonne."""
    lignes = []
    for texte, style in u['cellule']:
        if style == 'r':
            lignes += [(l, 'r') for l in _couper(texte, 'Times-Roman', t_ue, W_UE - 8)]
        else:
            lignes.append((texte, style))
    return lignes


def _hauteur_ue(sections, h, t_ue):
    total = 0
    for s in sections:
        total += (H_BANDE_UE if s['titre'] else 0) + H_TETE_UE
        for u in s['unites']:
            total += max(h * len(u['lignes']), len(_case_ue(u, t_ue)) * (t_ue + 1.5) + 6)
    return total


def _tableau_ue(c, y, sections, y_min, t_ue_fixe=None):
    h, taille = 17, 10.5
    t_ue = min(t_ue_fixe or 99, taille - 0.5)          # la case UE ne grossit jamais avec le reste
    while _hauteur_ue(sections, h, t_ue) > y - y_min and h > 9:
        h -= 0.5
        taille = min(10.5, h * 0.66)
        t_ue = min(t_ue_fixe or 99, taille - 0.5)
    fixe = sum(w for _, w, _ in COLONNES_UE if w)
    cols = [(t, w or (D - G - fixe), a) for t, w, a in COLONNES_UE]
    c.setStrokeColorRGB(0.55, 0.55, 0.58)
    c.setLineWidth(0.5)
    haut_tableau = y
    for s in sections:
        if s['titre']:                                       # bandeau du semestre, sur toute la largeur
            c.setFillColorRGB(*GRIS_TETE)
            c.rect(G, y - H_BANDE_UE, D - G, H_BANDE_UE, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            _texte(c, LARGEUR / 2, y - H_BANDE_UE + 5, s['titre'], 'Times-Bold', 10.5, align='c')
            y -= H_BANDE_UE
            c.line(G, y, D, y)
        c.setFillColorRGB(*GRIS_TETE)                        # en-tête des colonnes
        c.rect(G, y - H_TETE_UE, D - G, H_TETE_UE, stroke=0, fill=1)
        c.setFillColorRGB(0, 0, 0)
        x = G
        for titre, w, _ in cols:
            _texte(c, x + w / 2, y - 12.5, titre, 'Times-Bold', 10, align='c')
            x += w
        haut_lignes = y
        y -= H_TETE_UE
        c.line(G, y, D, y)
        for u in s['unites']:
            case = _case_ue(u, t_ue)
            n = len(u['lignes'])
            hl = max(h, (len(case) * (t_ue + 1.5) + 6) / n)
            bas = y - hl * n
            c.setFillColorRGB(0.96, 0.96, 0.97)
            c.rect(G, bas, W_UE, y - bas, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            pas = t_ue + 1.5
            yt = (y + bas) / 2 + len(case) * pas / 2 - pas + 2.5
            for texte, style in case:
                _texte(c, G + W_UE / 2, yt, texte, POLICES_CASE[style], t_ue, align='c', largeur=W_UE - 6)
                yt -= pas
            for i, l in enumerate(u['lignes']):
                x = G + W_UE
                valeurs = [l['matiere'], str(l['credit']), fmt(l['note']), l['lettre'], l['observation']]
                for (titre, w, align), v in zip(cols[1:], valeurs):
                    police, t_police = ('Times-Bold' if titre in ('Matières', 'Note /10') else 'Times-Roman'), taille
                    if titre == 'Observation':
                        c.setFillColorRGB(*COULEURS_ETAT[l['etat']])
                        police, t_police = 'Helvetica', taille - 1
                    _texte(c, x + 4 if align == 'g' else x + w / 2, y - hl + hl * 0.32, v, police, t_police,
                           largeur=w - 8, align=align)
                    c.setFillColorRGB(0, 0, 0)
                    x += w
                y -= hl
                c.line(G + W_UE if i < n - 1 else G, y, D, y)
        x = G
        for _, w, _ in cols[:-1]:
            x += w
            c.line(x, haut_lignes, x, y)
    c.rect(G, y, D - G, haut_tableau - y, stroke=1, fill=0)
    return y


def _pdf_releve_ue(c, releve, contenu, url, cachet_signature):
    from .models import ReleveNote
    y = _entete(c, releve, contenu, url)
    b = contenu['blocs'][0]
    annuel = releve.type == ReleveNote.ANNUEL
    cumul = contenu.get('cumul')
    if annuel:
        semestres = sorted(b['semestres'], key=lambda s: s.pk)
        sections = [{'titre': s.nom.upper(), 'unites': [u for u in b['unites'] if u['semestre_id'] == s.pk]}
                    for s in semestres]
        moyennes = '   ·   '.join(f"{s.abrege or s.nom} : {fmt(b['par_semestre'][s.pk]['moyenne'])}"
                                   for s in semestres if s.pk in b['par_semestre'])
        lignes = [('Moyennes', f"{moyennes}   ·   Année : {fmt(contenu['moyenne'])}"),
                  ('Crédits validés', f"{b['credits_valides']} / {b['credits_total']}"
                   + (f"   ·   cumulés : {cumul['credits_valides']} / {cumul['credits_total']}" if cumul else ''))]
        if cumul:
            lignes.append(('Moyenne cumulative', f"{fmt(cumul['moyenne'])}/10"))
        if contenu.get('decision'):
            lignes.append(('Décision', contenu['decision']))
    else:
        sections = [{'titre': None, 'unites': b['unites']}]
        lignes = [('Moyenne du semestre', f"{fmt(contenu['moyenne'])}/10"),
                  ('Crédits validés', f"{b['credits_valides']} / {b['credits_total']}")]
        if cumul:
            lignes += [('Moyenne cumulative', f"{fmt(cumul['moyenne'])}/10"),
                       ('Crédits cumulés', f"{cumul['credits_valides']} / {cumul['credits_total']}")]
    if b['notes_manquantes']:
        lignes.insert(0, ('Notes manquantes', str(b['notes_manquantes'])))
    lignes.append(('Mention', contenu['mention'] or '—'))
    y = _tableau_ue(c, y, sections, BAS_CADRE + 80 + 20 + 16 * (len(lignes) - 1), t_ue_fixe=7.8 if annuel else None)
    _pied(c, releve, cachet_signature, _resume(c, y, lignes), contenu['signataire'])


def _pdf_releve(c, releve, contenu, url, cachet_signature):
    from .models import ReleveNote
    if contenu.get('par_ue'):
        return _pdf_releve_ue(c, releve, contenu, url, cachet_signature)
    y = _entete(c, releve, contenu, url)
    b = contenu['blocs'][0]
    y = _tableau_releve(c, b, y - 8, annuel=releve.type == ReleveNote.ANNUEL)
    y_mention = _resume(c, y, ([('Notes manquantes', str(b['notes_manquantes']))] if b['notes_manquantes'] else [])
                        + [(contenu['libelle_moyenne'], f"{fmt(contenu['moyenne'])}/10"),
                           ('Crédits validés', f"{b['credits_valides']} / {b['credits_total']}")]
                        # Arrêté 879 (art. 51) : moyenne cumulative et crédits cumulés ; « Mention » reste la
                        # dernière ligne (la signature s'aligne sur elle)
                        + ([('Moyenne cumulative', f"{fmt(contenu['cumul']['moyenne'])}/10"),
                            ('Crédits cumulés', f"{contenu['cumul']['credits_valides']} / "
                                                f"{contenu['cumul']['credits_total']}")]
                           if contenu.get('cumul') else [])
                        + [('Mention', contenu['mention'] or '—')])
    _pied(c, releve, cachet_signature, y_mention, contenu['signataire'])


# ---------------------------------------------------------------- extrait du livret

# Couleurs de l'ancien extrait de la scolarité
GRIS_BLOC = (0.86, 0.86, 0.86)        # bandeau « SESSION … | LICENCE … »
BORDEAUX = (0.5, 0.06, 0.06)          # « Moyenne Annuelle »
TRAIT = (0.25, 0.25, 0.25)            # quadrillage
FOND_NON_VALIDEE = (0.99, 0.85, 0.85)  # fond rouge clair : matière notée mais non validée


def _pdf_extrait(c, releve, contenu, url, cachet_signature):
    y = _entete(c, releve, contenu, url)
    blocs = contenu['blocs']
    largeur_col = (D - G) / 2
    rangees = [blocs[i:i + 2] for i in range(0, len(blocs), 2)]
    disponible = y - 205                                   # moyennes + signature (côte à côte) en dessous
    tete, pied = 15, 13
    total_lignes = sum(max(len(b['lignes']) for b in r) + 1 for r in rangees) or 1
    hauteur = max(7, min(13.5, (disponible - len(rangees) * (tete + pied)) / total_lignes))
    taille = min(8.5, hauteur * 0.7)
    colonnes = [('Matières', largeur_col - 30 - 22 - 34 - 34, 'g'), ('Notes', 30, 'c'), ('Cr.', 22, 'c'),
                ('Notations', 34, 'c'), ('Semestres', 34, 'c')]
    c.setStrokeColorRGB(*TRAIT)
    for rangee in rangees:
        nb = max(len(b['lignes']) for b in rangee)
        bas_bloc = y - tete - hauteur * (nb + 1) - pied
        for k, b in enumerate(rangee):
            x0 = G + k * largeur_col
            insc = b['inscription']
            c.setFillColorRGB(*GRIS_BLOC)
            c.rect(x0, y - tete, largeur_col, tete, stroke=0, fill=1)
            c.setFillColorRGB(0, 0, 0)
            _texte(c, x0 + largeur_col / 2, y - tete + 4.2,
                   f"SESSION : {insc.session.annee} |  {insc.licence.nom.upper()}", 'Times-Bold', 9.5,
                   largeur=largeur_col - 8, align='c')
            yy = y - tete
            x = x0
            for titre, w, align in colonnes:
                _texte(c, x + w / 2, yy - hauteur * 0.72, titre, 'Helvetica-Bold' if titre in ('Matières', 'Notes')
                       else 'Helvetica', taille - 1, largeur=w - 3, align='c')
                x += w
            yy -= hauteur
            c.setLineWidth(0.4)
            c.line(x0, yy, x0 + largeur_col, yy)
            for l in b['lignes']:
                x = x0
                # Matière notée mais non validée : fond rouge clair sur toute la ligne, pour la distinguer
                if l['note'] is not None and not l['validee']:
                    c.setFillColorRGB(*FOND_NON_VALIDEE)
                    c.rect(x0, yy - hauteur, largeur_col, hauteur, stroke=0, fill=1)
                c.setFillColorRGB(0, 0, 0)
                for (titre, w, align), v in zip(colonnes, [l['matiere'], fmt(l['note']), str(l['credit']),
                                                           l['lettre'] or '—', l['semestre']]):
                    _texte(c, x + (3 if align == 'g' else w / 2), yy - hauteur * 0.74, v,
                           'Helvetica-Bold' if titre in ('Matières', 'Notes') else 'Helvetica', taille,
                           largeur=w - 5, align=align)
                    x += w
                c.setFillColorRGB(0, 0, 0)
                yy -= hauteur
                c.line(x0, yy, x0 + largeur_col, yy)
            # Bloc plus court que son voisin : lignes vides quadrillées, pour que les deux blocs aient le même cadre
            for _ in range(nb - len(b['lignes'])):
                yy -= hauteur
                c.line(x0, yy, x0 + largeur_col, yy)
            # Colonnes et cadre du bloc
            x = x0
            for _, w, _ in colonnes[:-1]:
                x += w
                c.line(x, y - tete, x, y - tete - hauteur * (nb + 1))
            c.setFillColorRGB(*BORDEAUX)
            _texte(c, x0 + colonnes[0][1] / 2, bas_bloc + 4, 'Moyenne Annuelle', 'Helvetica-Bold', 8, align='c')
            _texte(c, x0 + colonnes[0][1] + (largeur_col - colonnes[0][1]) / 2, bas_bloc + 4,
                   f"{fmt(b['moyenne'])}/10 · {b['credits_valides']}/{b['credits_total']} cr.", 'Helvetica-Bold', 8,
                   align='c')
            c.setFillColorRGB(0, 0, 0)
            c.setLineWidth(0.6)
            c.line(x0 + colonnes[0][1], bas_bloc, x0 + colonnes[0][1], bas_bloc + pied)
            c.rect(x0, bas_bloc, largeur_col, y - bas_bloc, stroke=1, fill=0)
        y = bas_bloc
    lignes = [(contenu.get('libelle_cycle', 'Moyenne du cycle'), f"{fmt(contenu['moyenne_cycle'])}/10")]
    if contenu['soutenance'] is not None:
        lignes.append(('Moyenne de soutenance', f"{fmt(contenu['soutenance'])}/10"
                       + (' (Session)' if contenu['soutenance_session'] else '')))
    if contenu.get('libelle_cycle', 'Moyenne du cycle') == 'Moyenne du cycle':      # arrêté 877 : déjà la générale
        lignes.append(('Moyenne générale', f"{fmt(contenu['moyenne'])}/10"))
    lignes += [('Crédits validés', f"{contenu['credits_valides']} / {contenu['credits_total']}"),
               ('Mention', contenu['mention'] or '—')]
    y_mention = _resume(c, y + 4, lignes, pas=14.5, police=('Times-Roman', 'Times-Bold'), couleur=(0, 0, 0))
    if not blocs:
        _texte(c, LARGEUR / 2, y + 40, "Aucune note enregistrée pour ce programme.", 'Helvetica-Oblique', 10, align='c')
    _pied(c, releve, cachet_signature, y_mention, contenu['signataire'], extrait=True)


def pdf_releve(releve, contenu, url_verification=None, cachet_signature=False):
    from .models import ReleveNote
    from .signataires import signataire_releve
    contenu = {**contenu, 'signataire': signataire_releve(releve, contenu)}
    flux = io.BytesIO()
    c = Canvas(flux, pagesize=A4)
    e = releve.etudiant
    c.setTitle(f"{contenu['titre'].title()} – {e.prenom} {e.nom} – {releve.num_ref}")
    c.setAuthor('GePed – IST de Mamou')
    if releve.type == ReleveNote.EXTRAIT:
        _pdf_extrait(c, releve, contenu, url_verification, cachet_signature)
    else:
        _pdf_releve(c, releve, contenu, url_verification, cachet_signature)
    if not contenu['definitif']:
        _provisoire(c)
    c.showPage()
    c.save()
    return flux.getvalue()
