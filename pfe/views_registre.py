"""
Registre des références de la scolarité (règles : pfe/registre.py) : recherche par numéro dans les attestations,
les relevés et les documents administratifs ; réservation ou enregistrement d'un document manuel ; scan signé ;
annulation par le chef de la scolarité ; export Excel.
"""
import datetime
import io

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.http import FileResponse, Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render

from . import registre
from .models import SIGLE_REF, DocumentScolarite, Etudiant, dernier_numero_scolarite
from .roles import get_profil, registre_lecture_requise

XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def _date(valeur):
    try:
        return datetime.date.fromisoformat((valeur or '').strip())
    except ValueError:
        return None


def _etudiants(texte):
    """Matricules séparés par des virgules, espaces ou retours à la ligne → étudiants ; erreur si l'un est inconnu."""
    matricules = [m for m in str(texte or '').replace(',', ' ').replace(';', ' ').split() if m]
    trouves = {e.matricule.upper(): e for e in Etudiant.objects.filter(matricule__in=matricules)}
    inconnus = [m for m in matricules if m.upper() not in trouves]
    if inconnus:
        raise ValidationError(f"Matricule inconnu : {', '.join(inconnus)}.")
    return list(trouves.values())


def _filtres(request):
    g = request.GET
    return {'numero': (g.get('numero') or '').strip(), 'qui': (g.get('qui') or '').strip(),
            'annee': g.get('annee') if (g.get('annee') or '').isdigit() else '',
            'type': g.get('type') if g.get('type') in dict(registre.TYPES) else ''}


def _gestion(request):
    """Toute modification du registre : la scolarité seulement."""
    if not get_profil(request).gere_registre:
        raise PermissionDenied("Registre des références : la Direction consulte, seule la scolarité le modifie.")


@login_required
@registre_lecture_requise
def registre_liste(request):
    saisie = {}
    if request.method == 'POST':
        _gestion(request)
        p = request.POST
        saisie = p
        date_doc = _date(p.get('date_document'))
        try:
            etudiants = _etudiants(p.get('matricules'))
            champs = dict(intitule=p.get('intitule', ''), date_document=date_doc, user=request.user,
                          objet=p.get('objet', ''), destinataire=p.get('destinataire', ''), etudiants=etudiants)
            if p.get('mode') == DocumentScolarite.EXISTANT:
                doc = registre.enregistrer_existant(p.get('reference', ''), **champs)
                autres = [r for r in registre.numero_deja_utilise(doc.numero, doc.annee) if r != doc.num_ref]
                messages.success(request, f"Document n° {doc.num_ref} enregistré dans le registre.")
                if autres:
                    messages.warning(request, f"Le numéro {doc.numero} sert aussi, avec un autre suffixe, à : "
                                              f"{', '.join(autres[:5])}.")
            else:
                doc = registre.reserver(suffixe=p.get('suffixe', 'SS'), **champs)
                messages.success(request, f"Numéro réservé : {doc.num_ref}. Recopiez-le sur le document, puis "
                                          f"joignez ici le scan signé.")
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        else:
            return redirect('registre_document', doc.pk)

    f = _filtres(request)
    lignes = registre.rechercher(f['numero'], f['qui'], f['annee'], f['type'])
    if request.GET.get('export') == 'xlsx':
        return _export(lignes)
    annee = datetime.date.today().year
    return render(request, 'pfe/registre.html', {
        'f': f, 'page': Paginator(lignes, 25).get_page(request.GET.get('page')), 'types': registre.TYPES,
        'annees': registre.annees_du_registre(), 'suggestions': registre.SUGGESTIONS,
        'suffixes': DocumentScolarite.SUFFIXES, 'modes': DocumentScolarite.MODES,
        'prochain': f"{dernier_numero_scolarite(annee) + 1:04d}/{SIGLE_REF}/SS/{str(annee)[-2:]}",
        'saisie': saisie, 'ouvrir_formulaire': bool(saisie) or request.GET.get('nouveau') == '1',
        'aujourdhui': datetime.date.today().isoformat(), 'actif': 'registre',
    })


def _export(lignes):
    import openpyxl
    from openpyxl.styles import Font, PatternFill
    from .tableur import proteger_classeur
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = 'Registre'
    ws.append(['N° de référence', 'Genre', 'Document', 'Objet / détail', 'Concerne', 'Date', 'État'])
    for c in ws[1]:
        c.font, c.fill = Font(bold=True, color='FFFFFF'), PatternFill('solid', fgColor='41627C')
    for x in lignes:
        ws.append([x['num_ref'], x['genre'], x['titre'], x['objet'], x['concerne'], x['date'],
                   'Annulé' if x['annule'] else 'Valide'])
    for col, largeur in zip('ABCDEFG', (20, 12, 36, 36, 36, 12, 10)):
        ws.column_dimensions[col].width = largeur
    proteger_classeur(wb)
    flux = io.BytesIO()
    wb.save(flux)
    r = HttpResponse(flux.getvalue(), content_type=XLSX)
    r['Content-Disposition'] = 'attachment; filename="registre_references_geped.xlsx"'
    return r


@login_required
@registre_lecture_requise
def registre_document(request, pk):
    doc = get_object_or_404(DocumentScolarite.objects.prefetch_related('etudiants'), pk=pk)
    profil = get_profil(request)
    if request.method == 'POST':
        _gestion(request)
        action = request.POST.get('action')
        try:
            if action == 'scan':
                from .notes import verifier_pdf
                try:
                    fichier = verifier_pdf(request.FILES.get('scan'), 'Le document signé')
                except ValueError as e:
                    raise ValidationError(str(e))
                if doc.scan:
                    doc.scan.delete(save=False)
                doc.scan.save(f"{doc.num_ref.replace('/', '-')}.pdf", fichier, save=True)
                messages.success(request, "Document signé joint.")
            elif action == 'annuler':
                if not profil.est_chef_scolarite:
                    raise PermissionDenied("Seul le chef de la scolarité annule un numéro.")
                registre.annuler(doc, request.POST.get('motif', ''), request.user)
                messages.success(request, f"Numéro {doc.num_ref} annulé. Il ne sera pas réattribué.")
            elif action == 'modifier':
                doc.objet = (request.POST.get('objet') or '').strip()[:255]
                doc.destinataire = (request.POST.get('destinataire') or '').strip()[:200]
                doc.save(update_fields=['objet', 'destinataire'])
                messages.success(request, "Objet et destinataire enregistrés.")
        except ValidationError as e:
            messages.error(request, ' '.join(e.messages))
        return redirect('registre_document', doc.pk)
    return render(request, 'pfe/registre_document.html', {'doc': doc, 'actif': 'registre'})


@login_required
@registre_lecture_requise
def registre_scan(request, pk):
    doc = get_object_or_404(DocumentScolarite, pk=pk)
    if not doc.scan:
        raise Http404
    nom = f"{doc.num_ref.replace('/', '-')}.pdf"
    reponse = FileResponse(doc.scan.open('rb'), content_type='application/pdf', filename=nom)
    reponse['Content-Disposition'] = f'inline; filename="{nom}"'
    reponse['X-Content-Type-Options'] = 'nosniff'
    reponse['Cache-Control'] = 'private, no-store'
    return reponse
