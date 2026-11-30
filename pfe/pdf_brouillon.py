"""
Relevé de notes BROUILLON de l'espace étudiant (PDF), dans un format propre à l'espace étudiant, différent du relevé
de la scolarité pour éviter toute confusion :
- grand filigrane « BROUILLON » sur chaque page ;
- QR code vers une page publique qui dit « Ce relevé est un brouillon » ;
- ni numéro de référence, ni nom ou signature du chef de la scolarité, ni cachet ;
- chaque note porte son état : provisoire (semestre pas encore délibéré) ou définitive.
"""
import io

from django.utils import timezone
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ENCRE, GRIS, VERT, ROUGE, BLEU_DOUX = '#2f3f4e', '#6c7a87', '#15803d', '#b91c1c', '#eef3f7'


def _fmt(v):
    return '—' if v is None else f"{v:.2f}".replace('.', ',')


def _qr(c, url, x, y, taille):
    from reportlab.graphics import renderPDF
    from reportlab.graphics.barcode.qr import QrCodeWidget
    from reportlab.graphics.shapes import Drawing
    qr = QrCodeWidget(url, barLevel='M', barBorder=1)
    x0, y0, x1, y1 = qr.getBounds()
    d = Drawing(taille, taille, transform=[taille / (x1 - x0), 0, 0, taille / (y1 - y0), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, x, y)


def pdf_releve_brouillon(etudiant, inscription, blocs, url_qr):
    flux = io.BytesIO()
    largeur, hauteur = A4
    genere = timezone.localtime()

    def fond(c, doc):
        c.saveState()
        # Filigrane
        c.setFillColor(colors.Color(0.85, 0.2, 0.2, alpha=0.10))
        c.setFont('Helvetica-Bold', 92)
        c.translate(largeur / 2, hauteur / 2)
        c.rotate(40)
        c.drawCentredString(0, -35, 'BROUILLON')
        c.restoreState()
        c.saveState()
        # Bandeau du haut : espace étudiant (pas l'en-tête officiel de la scolarité)
        c.setFillColor(colors.HexColor(BLEU_DOUX))
        c.rect(0, hauteur - 22 * mm, largeur, 22 * mm, stroke=0, fill=1)
        c.setFillColor(colors.HexColor(ENCRE))
        c.setFont('Helvetica-Bold', 11)
        c.drawString(15 * mm, hauteur - 11 * mm, 'GePed · Espace étudiant')
        c.setFont('Helvetica', 8.5)
        c.setFillColor(colors.HexColor(GRIS))
        c.drawString(15 * mm, hauteur - 16 * mm, 'Institut Supérieur de Technologie de Mamou')
        c.setFillColor(colors.HexColor(ROUGE))
        c.setFont('Helvetica-Bold', 9)
        c.drawRightString(largeur - 15 * mm, hauteur - 11 * mm, 'DOCUMENT NON OFFICIEL')
        # Pied : QR code et mention
        _qr(c, url_qr, largeur - 15 * mm - 22 * mm, 10 * mm, 22 * mm)
        c.setFont('Helvetica-Bold', 8)
        c.setFillColor(colors.HexColor(ROUGE))
        c.drawRightString(largeur - 39 * mm, 24 * mm, 'Ce relevé est un brouillon.')
        c.setFont('Helvetica', 7.5)
        c.setFillColor(colors.HexColor(GRIS))
        c.drawRightString(largeur - 39 * mm, 20 * mm, "Sans valeur officielle : seul le relevé délivré par le")
        c.drawRightString(largeur - 39 * mm, 16.5 * mm, 'Service de la Scolarité fait foi.')
        c.drawString(15 * mm, 12 * mm, f"Imprimé par l'étudiant le {genere:%d/%m/%Y à %H:%M} · page {doc.page}")
        c.restoreState()

    st = {'titre': ParagraphStyle('t', fontName='Helvetica-Bold', fontSize=15, textColor=colors.HexColor(ENCRE),
                                  spaceAfter=2 * mm),
          'sous': ParagraphStyle('s', fontName='Helvetica', fontSize=9, textColor=colors.HexColor(GRIS), leading=12),
          'sem': ParagraphStyle('m', fontName='Helvetica-Bold', fontSize=11, textColor=colors.HexColor(ENCRE),
                                spaceBefore=4 * mm, spaceAfter=2 * mm),
          'cel': ParagraphStyle('c', fontName='Helvetica', fontSize=8.5, leading=10)}
    e, i = etudiant, inscription
    contenu = [
        Paragraph('Relevé de notes · BROUILLON', st['titre']),
        Paragraph(f"<b>{e.prenom} {e.nom.upper()}</b> · matricule {e.matricule or '—'}"
                  + (f" · INE {e.ine}" if e.ine else ''), st['sous']),
        Paragraph(f"{i.filiere.nom if i.filiere else '—'} · {i.licence.nom} · année {i.session.annee}", st['sous']),
        Spacer(1, 3 * mm),
    ]
    for b in blocs:
        etat = 'notes définitives (semestre délibéré)' if b['definitif'] else 'notes PROVISOIRES (pas encore délibéré)'
        contenu.append(Paragraph(f"{b['semestre'].nom} <font size=8 color='{GRIS}'>· {etat}</font>", st['sem']))
        donnees = [['Matière', 'Crédits', 'Contrôle', 'TP', 'Examen', 'Rattrapage', 'Note', 'État']]
        for l in b['lignes']:
            n = l['note']
            donnees.append([Paragraph(l['matiere'].nom, st['cel']), str(l['matiere'].credit or ''),
                            _fmt(n.controle) if n else '—', _fmt(n.tp) if n else '—', _fmt(n.examen) if n else '—',
                            _fmt(n.rattrapage) if n else '—', _fmt(l['finale']),
                            'Définitive' if b['definitif'] and l['finale'] is not None
                            else ('Provisoire' if l['finale'] is not None else 'Pas de note')])
        r = b['resultat']
        donnees.append(['Moyenne du semestre', f"{r['credits_valides']}/{r['credits_total']}", '', '', '', '',
                        _fmt(r['moyenne']), 'Définitive' if b['definitif'] else 'Provisoire'])
        t = Table(donnees, colWidths=[62 * mm, 14 * mm, 16 * mm, 13 * mm, 15 * mm, 18 * mm, 14 * mm, 22 * mm],
                  repeatRows=1)
        style = [('FONT', (0, 0), (-1, 0), 'Helvetica-Bold', 8), ('FONT', (0, 1), (-1, -1), 'Helvetica', 8.5),
                 ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor(ENCRE)), ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                 ('ALIGN', (1, 0), (-1, -1), 'CENTER'), ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
                 ('GRID', (0, 0), (-1, -1), 0.3, colors.HexColor('#d3dbe3')),
                 ('FONT', (0, -1), (-1, -1), 'Helvetica-Bold', 8.5),
                 ('BACKGROUND', (0, -1), (-1, -1), colors.HexColor(BLEU_DOUX))]
        for k, l in enumerate(b['lignes'], start=1):
            if l['finale'] is not None:
                style.append(('TEXTCOLOR', (6, k), (6, k), colors.HexColor(VERT if l['validee'] else ROUGE)))
        t.setStyle(TableStyle(style))
        contenu.append(t)
    if not blocs:
        contenu.append(Paragraph('Aucune matière pour cette inscription.', st['sous']))
    SimpleDocTemplate(flux, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=30 * mm,
                      bottomMargin=38 * mm, title=f"Relevé brouillon · {e.prenom} {e.nom}",
                      author='GePed · espace étudiant').build(contenu, onFirstPage=fond, onLaterPages=fond)
    return flux.getvalue()
