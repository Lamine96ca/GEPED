"""
Guides d'utilisation (PDF) dans chaque compte.

- Chaque type de compte a son guide : scolarité (et super utilisateur), chef de département, directeur de
  programme, Direction Générale, Direction Générale des Études, enseignant. Dans l'espace enseignant, c'est le guide de l'enseignant
  qui s'ouvre, même pour un membre du personnel qui enseigne (son autre guide reste dans son espace habituel).
- Le super utilisateur dépose les PDF (page « Guides d'utilisation ») ; chaque dépôt est une nouvelle version,
  avec ses nouveautés ; ils sont rangés dans le stockage privé (jamais publics : les captures montrent des
  étudiants).
- Le guide s'ouvre depuis le tableau de bord, le menu du compte et le menu latéral. Tant qu'un utilisateur n'a
  pas ouvert la dernière version de son guide, un bandeau « Nouveautés du guide » s'affiche sur toutes les pages.
"""
from .models import GuideUtilisation, LectureGuide


def dans_espace_enseignant(request, profil):
    """La page est celle de l'espace enseignant (compte seulement enseignant, adresse /enseignant/…, ou une page
    ouverte depuis l'espace avec ?espace=enseignant)."""
    return profil.est_enseignant and (profil.role == 'enseignant' or request.path.startswith('/enseignant/')
                                      or request.GET.get('espace') == 'enseignant')


def public_du_profil(profil, espace_enseignant=False):
    """Guide de ce profil (un code de GuideUtilisation.PUBLICS), ou '' s'il n'y en a pas encore."""
    if espace_enseignant or profil.role == 'enseignant':
        return GuideUtilisation.ENSEIGNANT
    if profil.est_scolarite:
        return GuideUtilisation.SCOLARITE
    if profil.masters_diriges:                  # directeur d'un Master : il gère aussi ses étudiants
        return GuideUtilisation.MASTER
    if profil.est_chef_departement:
        return GuideUtilisation.CHEF_DEPARTEMENT
    if profil.role == 'programme':
        return GuideUtilisation.DIRECTEUR
    if profil.est_dge:                          # Direction Générale des Études (même si aussi à la DG)
        return GuideUtilisation.DGE
    if profil.est_dg:
        return GuideUtilisation.DG
    if profil.est_ciaq:
        return GuideUtilisation.CIAQ
    return ''


def guide_courant(public):
    """Dernière version déposée du guide de ce public (ou None)."""
    if not public:
        return None
    guide = GuideUtilisation.objects.filter(public=public).order_by('-date', '-id').first()
    if guide is None and public == GuideUtilisation.DG:   # pas encore de guide propre : celui de la DGE
        return guide_courant(GuideUtilisation.DGE)
    return guide


def etat_pour(user, profil, espace_enseignant=False):
    """{'guide': dernière version (ou None), 'nouveau': True si l'utilisateur ne l'a pas encore ouverte}."""
    guide = guide_courant(public_du_profil(profil, espace_enseignant))
    if guide is None:
        return {'guide': None, 'nouveau': False}
    return {'guide': guide, 'nouveau': not LectureGuide.objects.filter(utilisateur=user, guide=guide).exists()}


def noter_lecture(user, guide):
    LectureGuide.objects.get_or_create(utilisateur=user, guide=guide)


def ouvrir(guide):
    from .models import stockage_prive
    return stockage_prive().open(guide.fichier.name, 'rb')
