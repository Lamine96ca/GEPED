import re

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.contrib.auth.models import User

# Cycles d'étude (communs aux services/programmes, inscriptions et attestations)
CYCLE_CHOICES = [
    ('DUT', 'DUT'),
    ('Tronc commun', 'Tronc commun'),
    ('Licence', 'Licence'),
    ('Ingénieur', 'Ingénieur'),
    ('Master', 'Master'),
    ('Doctorat', 'Doctorat'),
]


# Create your models here.
class Service(models.Model):
    nom = models.CharField(max_length=100, unique=True, verbose_name="Nom de la service")
    description = models.TextField(blank=True, null=True, verbose_name="Description de la service")
    programme = models.BooleanField(default=False, verbose_name="Programme : Oui/Non")
    code = models.CharField(max_length=5,default='0000')
    image = models.ImageField(upload_to="filiere/images", default="filiere/images/default.jpg", verbose_name="Image de la service")
    cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, verbose_name="Cycle", blank=True, null=True)
    # Département du programme (un autre Service, ou lui-même : Génie Informatique est à la fois
    # département et programme). Vide : le programme sert de département.
    departement = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, db_column='departement',
                                    related_name='programmes_rattaches', verbose_name="Département")

    def __str__(self):
        return self.nom

    @property
    def departement_effectif(self):
        """Le département du programme ; à défaut, le programme lui-même."""
        return self.departement or self
#PERSONNEL
class Personnel(models.Model):
    CIVILITE_CHOICES = [('M.', 'M.'), ('Mme', 'Mme'), ('Dr', 'Dr'), ('Pr', 'Pr')]
    # Devant le nom du signataire sur les documents (« Dre Mariame CAMARA »)
    civilite = models.CharField(max_length=5, choices=CIVILITE_CHOICES, blank=True, default='', verbose_name="Civilité")
    prenom = models.CharField(max_length=100, verbose_name="Prénom")
    nom = models.CharField(max_length=50, verbose_name="Nom")
    telephone = models.CharField(max_length=25, unique=True, verbose_name="Téléphone")
    email = models.CharField(max_length=150, unique=True, verbose_name="E-mail")
    fonc = models.CharField(max_length=100, verbose_name="Fonction")
    bio = models.CharField(max_length=200,blank=True,null=True, verbose_name="Biographie")
    service = models.ManyToManyField(Service, verbose_name="Service", related_name="personnel_service")
    photo = models.ImageField(upload_to="personnel/photo", default="", null=True, blank=True, verbose_name="Photo du personnel")

    utilisateur = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profil_personnel')
    # Chef du Service Scolarité, ou chef d'un département (programme qui est son propre département) :
    # seul un chef (ou un super utilisateur) modifie les notes d'une année écoulée. Coché par un super utilisateur.
    chef = models.BooleanField(default=False, verbose_name="Chef de service ou de département")

    def __str__(self):
        return f"{self.prenom} {self.nom}"

    @property
    def nom_signature(self):
        """Nom imprimé sous la signature : civilité, prénom, NOM (« Dre Mariame CAMARA »)."""
        return ' '.join(x for x in (self.civilite, self.prenom.strip(), self.nom.strip().upper()) if x)

#SESSION
class Session(models.Model):
    annee = models.CharField(max_length=20, unique=True, verbose_name="Année académique")
    en_cours = models.BooleanField(default=False, verbose_name="Session en cours")
    # Espace étudiant (sans compte) : ouverture des dépôts pour cette session, par la scolarité
    inscriptions_ouvertes = models.BooleanField(default=False, verbose_name="Inscriptions ouvertes (espace étudiant)")
    reinscriptions_ouvertes = models.BooleanField(default=False,
                                                  verbose_name="Réinscriptions ouvertes (espace étudiant)")

    def __str__(self):
        return self.annee

#LICENCE
class Licence(models.Model):
    nom = models.CharField(max_length=100, unique=True, verbose_name="Nom de la licence")
    description = models.TextField(blank=True, null=True, verbose_name="Description de la licence")

    def __str__(self):
        return self.nom

#PROMOTION
class Promotion(models.Model):
    nom = models.CharField(max_length=100, unique=True, verbose_name="Nom de la promotion")
    description = models.TextField(blank=True, null=True, verbose_name="Description de la promotion")
    
    def __str__(self):
        return self.nom

#SEMESTRE
class Semestre(models.Model):
    # Identifié partout par son id ; le nom n'est unique que dans son niveau (« SEMESTRE 1 » existe en
    # LICENCE 1 comme en MASTER 1)
    nom = models.CharField(max_length=100, verbose_name="Nom du semestre")
    abrege = models.CharField(max_length=5, default="")
    description = models.TextField(blank=True, null=True, verbose_name="Description du semestre")
    programme = models.BooleanField(default=False, verbose_name="Programme : Oui/Non")
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, related_name='licence_semestre', verbose_name="Licence")

    class Meta:
        constraints = [models.UniqueConstraint(fields=['nom', 'licence'], name='semestre_unique_par_niveau')]

    def __str__(self):
        return self.nom

#ETUDIANT  
class Etudiant(models.Model):
    matricule = models.CharField(max_length=25, unique=True, verbose_name="Matricule", blank=True, null=True)
    prenom = models.CharField(max_length=100, verbose_name="Prénom")
    nom = models.CharField(max_length=50, verbose_name="Nom")
    date_de_naissance = models.DateField(verbose_name="Date de naissance", default=None, blank=True, null=True)
    lieu_de_naissance = models.CharField(max_length=100, verbose_name="Lieu de naissance", blank=True, null=True)
    SEXE_CHOICES = [
        ('M', 'Masculin'),
        ('F', 'Féminin'),
    ]
    sexe = models.CharField( max_length=1,choices=SEXE_CHOICES,default='M',verbose_name="Sexe")
    pere = models.CharField(max_length=100, verbose_name="Nom du père", blank=True, null=True)
    mere = models.CharField(max_length=100, verbose_name="Nom de la mère", blank=True, null=True)
    nationalite = models.CharField(max_length=50,verbose_name="Nationalité", blank=True, null=True)
   
    photo = models.ImageField(upload_to="etudiant/photo", default="etudiant/photo/default.jpg", null=True, blank=True, verbose_name="Photo de l'étudiant")
    utilisateur = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profil_etudiant', blank=True, null=True)
    # Compte de l'espace étudiant (créé par l'étudiant : matricule + e-mail de la fiche) ; la scolarité peut le bloquer
    compte_bloque = models.BooleanField('Compte étudiant bloqué', default=False)
    compte_bloque_motif = models.CharField('Motif du blocage', max_length=255, blank=True, default='')
    compte_bloque_le = models.DateTimeField('Bloqué le', null=True, blank=True)

    ine = models.CharField(max_length=25, verbose_name="INE", blank=True, null=True, default="")
    pvbac = models.CharField(max_length=25, verbose_name="PV Baccalauréat", blank=True, null=True)
    annee_obtention_bac = models.CharField(max_length=4, verbose_name="Année d'obtention bac", blank=True, null=True)
    annee_orientation = models.CharField(max_length=4, verbose_name="Année d'orientation", blank=True, null=True)
    option_de_bac = models.CharField(max_length=100, verbose_name="Option du Baccalauréat", blank=True, null=True)
    moyenne_au_bac = models.DecimalField(max_digits=4, decimal_places=2, verbose_name="Moyenne au Baccalauréat", blank=True, null=True)
    ecole_origine = models.CharField(max_length=150, verbose_name="École d'origine", blank=True, null=True)
    centre_de_bac = models.CharField(max_length=150, verbose_name="Centre du Baccalauréat", blank=True, null=True)
    ville = models.CharField(max_length=100,verbose_name="Ville/Commune",blank=True,null=True)

    telephone = models.CharField(max_length=25, verbose_name="Téléphone", blank=True, null=True, default="")
    email = models.CharField(max_length=150, unique=True, verbose_name="E-mail")

    tuteur = models.CharField(max_length=100, verbose_name="Nom du tuteur", blank=True, null=True)
    contact_de_tuteur = models.CharField(max_length=25, verbose_name="Contact du tuteur", blank=True, null=True)
    adresse = models.CharField(max_length=200, verbose_name="Adresse", blank=True, null=True)

    
    preinscrit = models.BooleanField(default=0,verbose_name="Préinscrit")

    # Cochés sur la fiche d'inscription (vides : cases laissées à cocher à la main)
    BOURSIER_CHOICES = [
        ('boursier', 'Boursier'),
        ('non_boursier', 'Non boursier'),
        ('payante', 'Formation payante'),
    ]
    TYPE_FORMATION_CHOICES = [
        ('initiale', 'Initiale'),
        ('continue', 'Continue'),
    ]
    boursier = models.CharField(max_length=20, choices=BOURSIER_CHOICES, blank=True, default='', verbose_name="Bourse")
    type_formation = models.CharField(max_length=20, choices=TYPE_FORMATION_CHOICES, blank=True, default='',
                                      verbose_name="Type de formation")

    # Situation de handicap (donnée sensible : affichée à la scolarité seulement, comptée dans les statistiques)
    TYPE_HANDICAP_CHOICES = [
        ('moteur', 'Moteur'),
        ('visuel', 'Visuel'),
        ('auditif', 'Auditif'),
        ('psychique', 'Psychique ou cognitif'),
        ('autre', 'Autre'),
    ]
    handicap = models.BooleanField(default=False, verbose_name="Situation de handicap")
    type_handicap = models.CharField(max_length=20, choices=TYPE_HANDICAP_CHOICES, blank=True, default='',
                                     verbose_name="Type de handicap")
    amenagements = models.CharField(max_length=255, blank=True, default='', verbose_name="Aménagements nécessaires")


    def __str__(self):
        return self.matricule or f"{self.prenom} {self.nom}"

#INSCRIPTION
class Inscription(models.Model):
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='etudiant_inscription', verbose_name="Étudiant")
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='session_inscription', verbose_name="Session")
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, related_name='licence_inscription', verbose_name="Licence")
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE,null=True,blank=True)
    promotion = models.ForeignKey(Promotion, on_delete=models.CASCADE, related_name='promotion_inscription', verbose_name="Promotion", blank=True, null=True)
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='filiere_etudiant', blank=True, null=True, verbose_name="Programme")
    date_inscription = models.DateField(auto_now_add=True, verbose_name="Date d'inscription")
    redouble = models.BooleanField(verbose_name="Redoublant", default=0)
    CYCLE_CHOICES = CYCLE_CHOICES
    cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, verbose_name="Cycle d'étude", blank=True, null=True)

    class Meta:
        unique_together = ('etudiant', 'session', 'licence',)

    def __str__(self):
        return f"Inscription de {self.etudiant} en {self.licence} - {self.semestre} pour la session {self.session}"
    
#PROMOTION_LICENCE_SESSION
class Promotion_Licence_Session(models.Model):
    promotion = models.ForeignKey(Promotion, on_delete=models.CASCADE, related_name='promotion_licence_session', verbose_name="Promotion")
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, related_name='licence_promotion_session', verbose_name="Licence")
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='session_promotion_licence', verbose_name="Session")

    class Meta:
        unique_together = ('promotion', 'licence', 'session')
        verbose_name = "Niveau d'une promotion (promotion · licence · session)"
        verbose_name_plural = "Niveaux des promotions (promotion · licence · session)"

    def __str__(self):
        return f"{self.promotion} · {self.licence} · {self.session}"

#ATTESTATION
def nouveau_code_verification():
    """22 caractères aléatoires (128 bits) pour l'URL publique de vérification d'un document."""
    import secrets
    return secrets.token_urlsafe(16)


class CompteurAttestation(models.Model):
    """
    COMPTEUR UNIQUE de la scolarité pour une année : attestations, relevés de notes et documents administratifs
    saisis à la main (registre) prennent leur numéro dans la même suite, jamais réutilisée (voir
    dernier_numero_scolarite). Le nom vient de l'époque où il ne servait qu'aux attestations.
    """
    annee = models.PositiveIntegerField(unique=True, verbose_name="Année")
    dernier = models.PositiveIntegerField(default=0, verbose_name="Dernier numéro attribué")

    def __str__(self):
        return f"{self.annee} : {self.dernier}"


# Sigle des numéros de référence de la scolarité : 0001/IST/SS/26 (« ISTM » jusqu'en décembre 2026)
SIGLE_REF = 'IST'


class Attestation(models.Model):
    num_ref = models.CharField(max_length=50, verbose_name="N° de référence")
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='etudiant_attestation', verbose_name="Matricule" , blank=True, null=True)
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, related_name='licence_attestation', verbose_name="Licence" , blank=True, null=True)
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, verbose_name="Programme" , blank=True, null=True)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name="Session", related_name='Session_session', blank=True, null=True)
    session_actuelle = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='session_attestation', verbose_name='Session actuelle', blank=True, null=True)
    ORIENTATION, INSCRIPTION, NIVEAU, FIN_ETUDES, SOUTENANCE = '1', '2', '3', '4', '5'
    type_attestation = [
        (ORIENTATION, 'Orientation'),
        (INSCRIPTION, 'Inscription'),
        (NIVEAU, 'Niveau'),
        (FIN_ETUDES, "Fin d'études"),
        (SOUTENANCE, 'Soutenance'),            # cycle = celui de la soutenance (une par étudiant et par cycle)
    ]
    type = models.CharField(max_length=1, choices=type_attestation, verbose_name="Type d'attestation", blank=True, null=True)
    date_delivrance = models.DateField(auto_now_add=True)
    # Cycle attesté (attestation de fin d'études : « Premier cycle LMD », etc.)
    cycle = models.CharField(max_length=20, choices=Inscription.CYCLE_CHOICES, blank=True, null=True,
                             verbose_name="Cycle")
    # Code du QR de vérification (page publique). Aléatoire : impossible de deviner celui d'un autre document.
    code_verification = models.CharField(max_length=32, unique=True, editable=False,
                                         default=nouveau_code_verification, verbose_name="Code de vérification")
    # Attestation d'inscription téléchargée par l'étudiant depuis son espace (une seule fois par inscription ;
    # un autre exemplaire est délivré par la scolarité)
    telechargee_par_etudiant_le = models.DateTimeField(null=True, blank=True, editable=False,
                                                       verbose_name="Téléchargée par l'étudiant le")
    # Attestations de niveau (année) et de fin d'études (cycle) : moyenne et mention FIGÉES à la délivrance (pfe/attestations.py,
    # resultat_a_imprimer), seulement si l'année est délibérée ; vide sinon (rien n'est imprimé)
    moyenne = models.FloatField('Moyenne (sur 10)', null=True, blank=True, editable=False)
    mention = models.CharField('Mention', max_length=20, blank=True, default='', editable=False)

    # Suffixe du n° selon le type (l'orientation est en DG, les autres en SS — Service de la Scolarité —, ou en SEA pour le Master).
    # Le NUMÉRO, lui, est continu pour tous : 0139/IST/SS/26, 0140/IST/DG/26, 0141/IST/SEA/26, etc.
    # Les numéros déjà délivrés en « ISTM » restent tels qu'ils ont été imprimés et comptent toujours (MOTIF_REFERENCE).
    SUFFIXES_REF = {ORIENTATION: f'/{SIGLE_REF}/DG/'}
    SUFFIXE_REF = f'/{SIGLE_REF}/SS/'
    SUFFIXE_MASTER = f'/{SIGLE_REF}/SEA/'

    @classmethod
    def suffixe_pour(cls, type_attestation, annee, master=False):
        defaut = cls.SUFFIXE_MASTER if master else cls.SUFFIXE_REF
        return f"{cls.SUFFIXES_REF.get(type_attestation, defaut)}{str(annee)[-2:]}"

    @classmethod
    def _dernier_numero(cls, annee):
        """Plus grand numéro de la scolarité cette année (attestations, relevés, documents du registre)."""
        return dernier_numero_scolarite(annee)

    @classmethod
    def prochaine_reference(cls, type_attestation=None, annee=None, master=False):
        """
        N° suivant, CONTINU pour tous les documents de la scolarité (attestations, relevés, documents du
        registre) et repris à 0001 chaque année : 0139/IST/SS/26 (SEA en Master).
        Un compteur par année garde le dernier numéro attribué : même après la suppression
        d'un document, son numéro n'est jamais réattribué.
        """
        annee = annee or timezone.localdate().year
        return f"{cls._dernier_numero(annee) + 1:04d}{cls.suffixe_pour(type_attestation, annee, master)}"

    def save(self, *args, **kwargs):
        if not self.num_ref:
            from django.db import transaction
            from .signataires import est_master
            annee = timezone.localdate().year
            master = est_master(self.cycle, self.licence, self.filiere)
            with transaction.atomic():
                self.num_ref = f"{attribuer_numero_scolarite(annee):04d}{Attestation.suffixe_pour(self.type, annee, master)}"
                super().save(*args, **kwargs)
            return
        super().save(*args, **kwargs)


    def __str__(self):
        return self.num_ref

#MATIERE
class Matiere(models.Model):
    nom = models.CharField(max_length=100, verbose_name="Matière")
    code = models.CharField(max_length=10, verbose_name="Code", blank=True,null=True)
    credit = models.IntegerField(default=0)
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE,verbose_name="Semestre")
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, verbose_name="Licence")
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, verbose_name="Programme", blank=True, null=True)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name="Session")
    description = models.TextField(verbose_name="Description",blank=True,null=True)
    promotion = models.ForeignKey(Promotion, on_delete=models.CASCADE, blank=True, null=True)
    # Cycle de la matière (vide à la saisie ou à l'import → cycle du programme)
    cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, verbose_name="Cycle", blank=True, null=True)
    # Arrêtés 878 et 879 (Licence et DUT, nouveaux étudiants) : la matière est un ECUE de son UE (art. 16). Les
    # matières d'un même semestre qui ont le même code d'UE forment l'UE ; sans code, la matière est sa propre UE.
    # Les anciens règlements n'en tiennent aucun compte.
    ue_code = models.CharField("Code de l'UE", max_length=20, blank=True, default='')
    ue_intitule = models.CharField("Intitulé de l'UE", max_length=150, blank=True, default='')
    ue_compensable = models.BooleanField("UE compensable", default=True,
                                         help_text="Non : stage, mémoire, SAE, PPP… chaque ECUE doit avoir 5/10.")
    # Type de cours (art. 6) : les cours optionnels, d'appoint et hors programme n'apparaissent au relevé que si
    # l'étudiant les a suivis ; appoint et hors programme restent hors moyenne et hors crédits (art. 21).
    OBLIGATOIRE, OPTIONNEL, PREALABLE, APPOINT, HORS_PROGRAMME = 'O', 'P', 'Q', 'A', 'H'
    TYPES_COURS = [(OBLIGATOIRE, 'Obligatoire'), (OPTIONNEL, 'Optionnel'), (PREALABLE, 'Préalable'),
                   (APPOINT, "D'appoint"), (HORS_PROGRAMME, 'Hors programme')]
    type_cours = models.CharField('Type de cours', max_length=1, choices=TYPES_COURS, default=OBLIGATOIRE)

    class Meta:
        # Une même matière peut exister à deux niveaux (ou pour deux promotions) d'un programme la même année :
        # ex. « Machines Electriques » en L2 S4 et en L3 S5 en 2022-2023. Doublon = même nom, programme, session,
        # licence ET promotion. Une promotion vide n'est pas comparée par la base (NULL) : les formulaires et
        # l'import la comparent eux-mêmes, voir cle_doublon().
        constraints = [models.UniqueConstraint(fields=['nom', 'filiere', 'session', 'licence', 'promotion'],
                                               name='matiere_unique_niveau_promotion')]

    def __str__(self):
        return self.nom

    @staticmethod
    def cle_doublon(nom, filiere_id, session_id, licence_id, promotion_id):
        """Identité d'une matière, sans tenir compte des majuscules, des accents ni des espaces."""
        from .importer import cle
        return cle(nom), filiere_id, session_id, licence_id, promotion_id

#NOTES
# Barème et règles de calcul : settings.GPED_NOTES (notes sur 10, matière validée à partir de 5).
# Les calculs eux-mêmes sont dans pfe/notes.py.

def stockage_prive():
    """Justificatifs : dossier NON servi par le site (documents internes)."""
    from django.conf import settings
    from django.core.files.storage import FileSystemStorage
    return FileSystemStorage(location=settings.BASE_DIR / 'prive')


NOTE_SUR_10 = [MinValueValidator(0), MaxValueValidator(10)]


class Note(models.Model):
    """
    Note d'un étudiant dans une matière. La matière porte déjà la session, le programme, la
    licence, le semestre et les crédits : rien n'est recopié ici.

    - moyenne : déposée par le programme (moyenne_deposee) ou calculée à partir des notes
      données : contrôle 25 % + TP 35 % + examen 40 % ; sans TP : contrôle 40 % + examen 60 % ;
    - rattrapage : note de la session de rattrapage ; on garde la meilleure des deux, avec la
      mention « Session » (par_session) si c'est le rattrapage qui est retenu ;
    - un absent a 0.
    """
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='notes', verbose_name='Étudiant')
    matiere = models.ForeignKey(Matiere, on_delete=models.PROTECT, related_name='notes', verbose_name='Matière')
    controle = models.FloatField('Contrôle', null=True, blank=True, validators=NOTE_SUR_10)
    tp = models.FloatField('TP', null=True, blank=True, validators=NOTE_SUR_10)
    examen = models.FloatField('Examen', null=True, blank=True, validators=NOTE_SUR_10)
    moyenne = models.FloatField('Moyenne', null=True, blank=True, validators=NOTE_SUR_10)
    moyenne_deposee = models.BooleanField('Moyenne déposée', default=False,
                                          help_text="Moyenne donnée directement par le programme (pas recalculée).")
    rattrapage = models.FloatField('Rattrapage', null=True, blank=True, validators=NOTE_SUR_10)
    moyenne_finale = models.FloatField('Moyenne finale', null=True, blank=True, editable=False)
    par_session = models.BooleanField('Validée en session', default=False, editable=False)
    date_maj = models.DateTimeField('Dernière modification', auto_now=True)
    # Première saisie : qui, quand, et l'import d'où elle vient (fichier Excel et PDF de l'enseignant)
    saisie_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Saisie par')
    date_saisie = models.DateTimeField('Saisie le', null=True, blank=True)
    import_saisie = models.ForeignKey('ImportNotes', on_delete=models.SET_NULL, null=True, blank=True,
                                      related_name='notes_creees', verbose_name='Import de la saisie')
    # Règlement suivi (settings.GPED_NOTES['reglements'], ex. « 877 ») : celui de l'inscription de
    # l'étudiant dans la session, le programme et le niveau de la matière ; '' = règles générales
    reglement = models.CharField('Règlement', max_length=10, blank=True, default='', editable=False)
    # Mention spéciale du relevé (arrêtés 878 et 879, art. 48) ; vide = note ordinaire. Sans effet sur les anciens
    # règlements.
    MENTIONS_SPECIALES = [('K', 'Exemption (K)'), ('S', 'Exigences satisfaites (S)'), ('R', 'Remise différée (R)'),
                          ('X', 'Annulation autorisée (X)'), ('F', 'Échec par annulation ou infraction (F)')]
    mention_speciale = models.CharField('Mention spéciale', max_length=1, choices=MENTIONS_SPECIALES, blank=True,
                                        default='')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['etudiant', 'matiere'], name='note_unique_par_matiere')]
        ordering = ['etudiant', 'matiere']

    def __str__(self):
        return f"{self.etudiant} · {self.matiere} : {self.moyenne_finale if self.moyenne_finale is not None else '—'}"

    def calculer(self):
        """Moyenne (si elle n'est pas déposée) puis note finale = meilleure de la moyenne et du rattrapage
        (arrêté 877 : rattrapage plafonné à 5), selon le règlement de la note."""
        from .notes import moyenne_des_notes, note_retenue
        if not self.moyenne_deposee:
            self.moyenne = moyenne_des_notes(self.controle, self.tp, self.examen, self.reglement)
        self.moyenne_finale, self.par_session = note_retenue(self.moyenne, self.rattrapage, self.reglement)

    def save(self, *args, **kwargs):
        from .notes import reglement_de_note
        self.reglement = reglement_de_note(self)
        self.calculer()
        super().save(*args, **kwargs)

    @property
    def validee(self):
        from .notes import est_validee
        return est_validee(self.moyenne_finale)

    @property
    def mention(self):
        from .notes import mention
        return mention(self.moyenne_finale, self.reglement)

    @property
    def lettre(self):
        from .notes import lettre
        return lettre(self.moyenne_finale, self.reglement)

    @property
    def verrouillee(self):
        """Semestre délibéré : seule la scolarité peut encore modifier la note (avec justificatif)."""
        m = self.matiere
        return Deliberation.objects.filter(filiere_id=m.filiere_id, session_id=m.session_id,
                                           semestre_id=m.semestre_id).exists()


class Deliberation(models.Model):
    """Délibération d'un semestre pour un programme et une session : les notes sont alors verrouillées."""
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='deliberations', verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name='Session')
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE, verbose_name='Semestre')
    date = models.DateTimeField('Date de délibération', auto_now_add=True)
    par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Par')

    class Meta:
        constraints = [models.UniqueConstraint(fields=['filiere', 'session', 'semestre'], name='deliberation_unique')]

    def __str__(self):
        return f"Délibération {self.filiere} · {self.semestre} · {self.session}"


class ValidationSemestre(models.Model):
    """
    Validation des notes d'un semestre (programme, session) par le chef de département, avant la délibération
    par la scolarité. Après validation, le directeur de programme ne modifie plus ces notes ; le chef de
    département peut encore les corriger, ou annuler sa validation.
    """
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='validations', verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name='Session')
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE, verbose_name='Semestre')
    date = models.DateTimeField('Date de validation', auto_now_add=True)
    par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Par')

    class Meta:
        verbose_name = 'Validation de semestre'
        verbose_name_plural = 'Validations de semestre'
        constraints = [models.UniqueConstraint(fields=['filiere', 'session', 'semestre'], name='validation_semestre_unique')]

    def __str__(self):
        return f"Validation {self.filiere} · {self.semestre} · {self.session}"


class NoteHistorique(models.Model):
    """Trace de chaque modification d'une note : avant / après, auteur, date, motif et justificatif."""
    note = models.ForeignKey(Note, on_delete=models.CASCADE, related_name='historique')
    date = models.DateTimeField(auto_now_add=True)
    utilisateur = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Modifiée par')
    avant = models.JSONField('Avant', default=dict, blank=True)
    apres = models.JSONField('Après', default=dict)
    apres_deliberation = models.BooleanField('Après délibération', default=False)
    motif = models.TextField('Motif', blank=True)
    justificatif = models.FileField('Justificatif', upload_to='justificatifs/notes/%Y', storage=stockage_prive,
                                    blank=True, max_length=255)
    import_notes =models.ForeignKey('ImportNotes', on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='modifications', verbose_name='Import')

    class Meta:
        ordering = ['-date']


class AutorisationNotes(models.Model):
    """
    Période accordée par le chef de la scolarité pendant laquelle des programmes peuvent saisir,
    modifier ou importer les notes d'un niveau déjà délibéré (ou d'une année écoulée).
    """
    programmes = models.ManyToManyField(Service, related_name='autorisations_notes', verbose_name='Programmes',
                                        limit_choices_to={'programme': True})
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='autorisations_notes',
                                verbose_name='Session')
    licences = models.ManyToManyField(Licence, related_name='autorisations_notes', verbose_name='Niveaux')
    date_debut = models.DateField('Du')
    date_fin = models.DateField('Au')
    motif = models.TextField('Motif', blank=True)
    accordee_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                     verbose_name='Accordée par')
    date_creation = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date_debut', '-id']

    def __str__(self):
        return f"Autorisation {self.session} du {self.date_debut:%d/%m/%Y} au {self.date_fin:%d/%m/%Y}"

    @property
    def etat(self):
        from django.utils import timezone
        aujourd_hui = timezone.localdate()
        if aujourd_hui < self.date_debut:
            return 'a_venir'
        return 'en_cours' if aujourd_hui <= self.date_fin else 'terminee'


class PieceDossier(models.Model):
    """
    Pièce du dossier d'un étudiant (acte de naissance, diplôme et relevé du bac, relevé de notes…),
    toujours rangée en PDF compressé dans le stockage privé (jamais publiée). Déposée par l'étudiant
    depuis l'espace d'inscription, ou par la scolarité depuis la fiche.
    """
    ACTE_NAISSANCE, DIPLOME_BAC, RELEVE_BAC, RELEVE_NOTES, DIPLOME_LICENCE, AUTRE = (
        'acte_naissance', 'diplome_bac', 'releve_bac', 'releve_notes', 'diplome_licence', 'autre')
    # Dossier d'inscription en Master (appel à candidature du Service des Études Avancées)
    RELEVES_LICENCE, DEMANDE_MANUSCRITE, LETTRE_MOTIVATION, PROJET_RECHERCHE, RECOMMANDATION_1, RECOMMANDATION_2, \
        LETTRE_ENGAGEMENT, CV = (
            'releves_licence', 'demande_manuscrite', 'lettre_motivation', 'projet_recherche', 'recommandation_1',
            'recommandation_2', 'lettre_engagement', 'cv')
    TYPES = [
        (ACTE_NAISSANCE, 'Acte de naissance'),
        (DIPLOME_BAC, 'Diplôme du baccalauréat'),
        (RELEVE_BAC, 'Relevé de notes du baccalauréat'),
        (RELEVE_NOTES, "Relevé de notes de la dernière année"),
        (DIPLOME_LICENCE, 'Diplôme de licence ou équivalent'),
        (RELEVES_LICENCE, 'Relevés de notes de la licence'),
        (DEMANDE_MANUSCRITE, 'Demande manuscrite'),
        (LETTRE_MOTIVATION, 'Lettre de motivation'),
        (PROJET_RECHERCHE, 'Projet de recherche'),
        (RECOMMANDATION_1, 'Lettre de recommandation 1'),
        (RECOMMANDATION_2, 'Lettre de recommandation 2'),
        (LETTRE_ENGAGEMENT, "Lettre d'engagement"),
        (CV, 'Curriculum Vitae (CV)'),
        (AUTRE, 'Autre pièce'),
    ]
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='pieces', verbose_name='Étudiant')
    type = models.CharField('Pièce', max_length=20, choices=TYPES)
    libelle = models.CharField('Précision', max_length=120, blank=True)
    session = models.ForeignKey(Session, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Session')
    fichier = models.FileField('Fichier (PDF)', upload_to='dossiers/%Y', storage=stockage_prive)
    pages = models.PositiveSmallIntegerField('Pages', default=1)
    taille = models.PositiveIntegerField('Taille (octets)', default=0)
    par_etudiant = models.BooleanField("Déposée par l'étudiant", default=False)
    utilisateur = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Déposée par')
    date = models.DateTimeField('Date', auto_now_add=True)

    class Meta:
        ordering = ['type', '-date']

    def __str__(self):
        return f"{self.get_type_display()} · {self.etudiant}"


class CongeAcademique(models.Model):
    """
    Congé académique d'un étudiant : l'inscription de l'année concernée est SUSPENDUE (gardée, jamais
    supprimée). Elle ne figure plus dans la liste des étudiants, les statistiques, les grilles de notes
    ni les résultats ; les relevés et les attestations restent possibles. Tant que le congé n'est pas
    levé, aucune nouvelle inscription n'est possible. Après la levée, la reprise se fait au même niveau.
    Accordé, levé ou annulé par le chef de la scolarité ou un super utilisateur.
    Justificatif : un seul fichier, mêmes règles que les pièces du dossier (PDF compressé, stockage privé).
    """
    inscription = models.OneToOneField(Inscription, on_delete=models.CASCADE, related_name='conge',
                                       verbose_name='Inscription suspendue')
    motif = models.TextField('Motif')
    date_debut = models.DateField('Début du congé')
    date_fin = models.DateField('Fin du congé', null=True, blank=True)
    justificatif = models.FileField('Justificatif (PDF)', upload_to='conges/%Y', storage=stockage_prive, blank=True)
    pages = models.PositiveSmallIntegerField('Pages', default=0)
    taille = models.PositiveIntegerField('Taille (octets)', default=0)
    accorde_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Enregistré par')
    date_creation = models.DateTimeField('Enregistré le', auto_now_add=True)
    levee_le = models.DateTimeField('Levé le', null=True, blank=True)
    levee_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                  verbose_name='Levé par')

    class Meta:
        verbose_name = 'Congé académique'
        verbose_name_plural = 'Congés académiques'
        ordering = ['-date_debut', '-id']

    def __str__(self):
        return f"Congé académique {self.inscription.session} · {self.inscription.etudiant}"

    @property
    def en_cours(self):
        return self.levee_le is None


class Diplome(models.Model):
    """
    Diplôme délivré par l'IST (registre des diplômés), importé depuis Excel par la scolarité. Deux formats :
      - ancien  : identifié par le MATRICULE et une référence (ex. AB/06/18/0001), avec la nationalité ;
      - nouveau : identifié par l'INE et un numéro (ex. ISTM-1000000001), avec la finalité, l'année universitaire,
                  la date du PV de délibération (le QR code imprimé renvoie à la base du ministère).
    Une page PUBLIQUE permet à toute structure de vérifier un diplôme (matricule ou INE du diplômé), voir
    pfe/diplomes.py ; chaque vérification est enregistrée (VerificationDiplome).
    """
    ANCIEN, NOUVEAU = 'ancien', 'nouveau'
    FORMATS = [(ANCIEN, 'Ancien format (matricule)'), (NOUVEAU, 'Nouveau format (INE)')]
    format = models.CharField('Format', max_length=10, choices=FORMATS, default=NOUVEAU)
    # Facultatif : les diplômés connus seulement par la note de service n'ont pas de numéro (NULL : plusieurs permis)
    numero = models.CharField('Numéro du diplôme', max_length=60, unique=True, null=True, blank=True,
                              help_text="Référence (ancien format, ex. AB/06/18/0001) ou numéro ISTM-… (nouveau).")
    numero_cle = models.CharField(max_length=60, db_index=True, editable=False, blank=True, default='')
    etudiant = models.ForeignKey(Etudiant, on_delete=models.SET_NULL, null=True, blank=True, related_name='diplomes',
                                 verbose_name="Fiche de l'étudiant")
    matricule = models.CharField('Matricule', max_length=30, blank=True, default='', db_index=True)
    ine = models.CharField('INE', max_length=30, blank=True, default='', db_index=True)
    civilite = models.CharField('Civilité', max_length=5, blank=True, default='')
    sexe = models.CharField('Sexe', max_length=1, blank=True, default='', choices=[('M', 'Masculin'), ('F', 'Féminin')])
    nom = models.CharField('Nom', max_length=100)
    prenoms = models.CharField('Prénoms', max_length=150, blank=True, default='')
    date_naissance = models.DateField('Né(e) le', null=True, blank=True)
    # « Né(e) en 1988 » : certains anciens diplômes ne portent que l'année (tenue à jour depuis la date sinon)
    annee_naissance = models.PositiveSmallIntegerField('Né(e) en', null=True, blank=True)
    lieu_naissance = models.CharField('À', max_length=120, blank=True, default='')
    nationalite = models.CharField('Nationalité', max_length=60, blank=True, default='')
    filiere = models.ForeignKey(Service, on_delete=models.SET_NULL, null=True, blank=True, related_name='diplomes',
                                verbose_name='Programme (GePed)')
    programme = models.CharField('Programme / option', max_length=150, blank=True, default='')
    intitule = models.CharField('Diplôme', max_length=150, blank=True, default='',
                                help_text="Ex. Licence en ingénierie (premier cycle LMD).")
    grade = models.CharField('Grade', max_length=60, blank=True, default='')
    finalite = models.CharField('Finalité', max_length=60, blank=True, default='')
    mention = models.CharField('Mention', max_length=40, blank=True, default='')
    moyenne = models.DecimalField('Moyenne générale', max_digits=5, decimal_places=2, null=True, blank=True)
    annee_universitaire = models.CharField('Année universitaire', max_length=20, blank=True, default='')
    promotion = models.CharField('Promotion', max_length=20, blank=True, default='')
    lieu_delivrance = models.CharField('Fait à', max_length=60, blank=True, default='')
    date_delivrance = models.DateField('Délivré le', null=True, blank=True)
    date_pv = models.DateField('Date du PV de délibération', null=True, blank=True)
    chef_departement = models.CharField('Chef de département (signataire)', max_length=120, blank=True, default='')
    directeur_general = models.CharField('Directeur général (signataire)', max_length=120, blank=True, default='')
    annee_obtention = models.PositiveSmallIntegerField("Année d'obtention", null=True, blank=True, db_index=True,
                                                       editable=False)
    annule = models.BooleanField('Annulé', default=False)
    motif_annulation = models.TextField("Motif de l'annulation", blank=True, default='')
    annule_le = models.DateTimeField('Annulé le', null=True, blank=True)
    annule_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    importe_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Enregistré par')
    date_creation = models.DateTimeField('Enregistré le', auto_now_add=True)

    class Meta:
        ordering = ['-annee_obtention', 'nom', 'prenoms']
        verbose_name = 'Diplôme'

    def __str__(self):
        return f"Diplôme {self.numero or 'sans numéro'} · {self.nom} {self.prenoms}"

    @staticmethod
    def cle(numero):
        import re
        return re.sub(r'\s+', '', str(numero or '')).upper()

    def save(self, *args, **kwargs):
        import re
        self.numero = ' '.join((self.numero or '').split()) or None
        self.numero_cle = self.cle(self.numero)
        self.ine = re.sub(r'\s+', '', self.ine or '').upper()
        self.matricule = re.sub(r'\s+', '', self.matricule or '')
        if self.date_naissance:
            self.annee_naissance = self.date_naissance.year
        annee = self.date_delivrance.year if self.date_delivrance else None
        if annee is None:
            fin = re.findall(r'(\d{4})', self.annee_universitaire or '')
            annee = int(fin[-1]) if fin else None
        self.annee_obtention = annee
        super().save(*args, **kwargs)


class VerificationDiplome(models.Model):
    """Une vérification faite sur la page publique : structure, ce qu'elle a saisi, résultat (journal)."""
    AUTHENTIQUE, ANNULE, INTROUVABLE = 'authentique', 'annule', 'introuvable'
    RESULTATS = [(AUTHENTIQUE, 'Authentique'), (ANNULE, 'Diplôme annulé'), (INTROUVABLE, 'Aucun diplôme trouvé')]
    structure = models.CharField('Structure', max_length=150)
    contact = models.CharField('Contact', max_length=150, blank=True, default='')
    identifiant = models.CharField('Matricule ou INE saisi', max_length=40)
    numero = models.CharField('Numéro saisi', max_length=60)
    resultat = models.CharField('Résultat', max_length=12, choices=RESULTATS)
    diplome = models.ForeignKey(Diplome, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name='verifications')
    date = models.DateTimeField('Date', auto_now_add=True)

    class Meta:
        ordering = ['-date']


class Exclusion(models.Model):
    """
    Exclusion d'un étudiant d'un programme, prononcée par la scolarité : dettes académiques non résorbées (GePed
    propose la liste, voir pfe/exclusions.py), indiscipline, abandon… Elle reste en vigueur jusqu'à la
    réintégration, que seuls le chef de la scolarité et l'administrateur peuvent décider. Les autres espaces la voient
    sans la modifier ; la fiche de l'étudiant porte un badge.
    """
    DETTES, INDISCIPLINE, ABANDON, FRAUDE, AUTRE = 'dettes', 'indiscipline', 'abandon', 'fraude', 'autre'
    MOTIFS = [(DETTES, 'Dettes académiques non résorbées'), (INDISCIPLINE, 'Indiscipline'), (ABANDON, 'Abandon'),
              (FRAUDE, 'Fraude aux examens'), (AUTRE, 'Autre motif')]
    inscription = models.ForeignKey(Inscription, on_delete=models.CASCADE, related_name='exclusions',
                                    verbose_name="Inscription (année de l'exclusion)")
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='exclusions', verbose_name='Étudiant')
    filiere = models.ForeignKey(Service, on_delete=models.PROTECT, related_name='exclusions', verbose_name='Programme')
    motif = models.CharField('Motif', max_length=20, choices=MOTIFS)
    details = models.TextField('Précisions', blank=True, default='')
    credits_dettes = models.PositiveSmallIntegerField('Crédits de dettes', null=True, blank=True)
    date = models.DateField("Date de l'exclusion")
    prononcee_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                      verbose_name='Enregistrée par')
    date_creation = models.DateTimeField('Enregistrée le', auto_now_add=True)
    reintegre_le = models.DateTimeField('Réintégré le', null=True, blank=True)
    reintegre_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                      verbose_name='Réintégré par')
    motif_reintegration = models.TextField('Motif de la réintégration', blank=True, default='')

    class Meta:
        ordering = ['-date', '-pk']
        verbose_name = "Exclusion d'un programme"
        verbose_name_plural = "Exclusions d'un programme"

    def __str__(self):
        return f"Exclusion de {self.etudiant} ({self.filiere})"

    @property
    def en_vigueur(self):
        return self.reintegre_le is None


class DemandeEtudiant(models.Model):
    """
    Demande déposée par l'étudiant depuis l'espace étudiant (sans compte) :
      - inscription (préinscrit, identifié par INE + PV du bac) ;
      - réinscription (identifié par INE + matricule), avec le niveau demandé.
    Les contacts, la bourse, le type de formation et la photo proposés restent EN ATTENTE : ils ne
    sont appliqués à la fiche qu'à la validation par la scolarité (« Inscrire » pour un préinscrit,
    « Valider » pour une réinscription, qui crée alors l'inscription de la session).
    Les pièces scannées vont directement dans le dossier (PieceDossier).
    """
    INSCRIPTION, REINSCRIPTION = 'inscription', 'reinscription'
    TYPES = [(INSCRIPTION, 'Inscription'), (REINSCRIPTION, 'Réinscription')]
    EN_ATTENTE, VALIDEE, REFUSEE = 'en_attente', 'validee', 'refusee'
    STATUTS = [(EN_ATTENTE, 'En attente'), (VALIDEE, 'Validée'), (REFUSEE, 'Refusée')]
    CHAMPS_CONTACTS = ['telephone', 'email', 'adresse', 'tuteur', 'contact_de_tuteur']   # la ville n'est pas demandée

    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='demandes', verbose_name='Étudiant')
    type = models.CharField('Demande', max_length=15, choices=TYPES)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name='Session')
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default=EN_ATTENTE)
    contacts = models.JSONField('Contacts proposés', default=dict, blank=True)
    # Boursier et formation initiale par défaut ; la scolarité peut changer avant de valider
    boursier = models.CharField('Bourse', max_length=20, choices=Etudiant.BOURSIER_CHOICES, blank=True,
                                default='boursier')
    type_formation = models.CharField('Type de formation', max_length=20, choices=Etudiant.TYPE_FORMATION_CHOICES,
                                      blank=True, default='initiale')
    licence = models.ForeignKey(Licence, on_delete=models.SET_NULL, null=True, blank=True,
                                verbose_name='Niveau demandé')
    derniere_inscription = models.ForeignKey(Inscription, on_delete=models.SET_NULL, null=True, blank=True,
                                             related_name='+', verbose_name='Dernière inscription')
    photo = models.FileField('Nouvelle photo proposée', upload_to='demandes/photos/%Y', storage=stockage_prive,
                             blank=True)
    date_depot = models.DateTimeField('Déposée le', auto_now_add=True)
    date_maj = models.DateTimeField('Mise à jour le', auto_now=True)
    traitee_le = models.DateTimeField('Traitée le', null=True, blank=True)
    traitee_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Traitée par')
    motif_refus = models.TextField('Motif du refus', blank=True)
    # Signature électronique simple de l'étudiant (dessinée), obligatoire à chaque envoi : image, date,
    # appareil et empreinte des informations signées ; reprise sur la fiche d'inscription
    signature = models.FileField('Signature', upload_to='demandes/signatures/%Y', storage=stockage_prive, blank=True)
    signee_le = models.DateTimeField('Signée le', null=True, blank=True)
    signature_ip = models.CharField('Adresse IP', max_length=45, blank=True)
    signature_appareil = models.CharField('Appareil', max_length=255, blank=True)
    empreinte = models.CharField('Empreinte des informations signées', max_length=64, blank=True)

    class Meta:
        ordering = ['-date_maj']
        constraints = [models.UniqueConstraint(fields=['etudiant', 'session', 'type'], name='demande_unique')]

    def __str__(self):
        return f"{self.get_type_display()} {self.session} · {self.etudiant}"


class ImportNotes(models.Model):
    """
    Journal des imports de notes : qui, quand, quel fichier, et le PDF de l'enseignant (fiche de notes
    signée), obligatoire pour un département ou un programme. Il sert aussi de justificatif aux notes
    modifiées par cet import.
    """
    date = models.DateTimeField(auto_now_add=True)
    utilisateur = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Importé par')
    fichier = models.CharField('Fichier importé', max_length=255, blank=True)
    # Le fichier importé lui-même (Excel ou CSV), gardé tel quel : téléchargeable, jamais remplacé
    fichier_importe = models.FileField('Fichier Excel importé', upload_to='imports_notes/%Y', storage=stockage_prive,
                                       blank=True, max_length=255)
    pdf_enseignant = models.FileField("PDF de l'enseignant", upload_to='justificatifs/imports_notes/%Y',
                                      storage=stockage_prive, blank=True, max_length=255)
    creees = models.PositiveIntegerField('Notes créées', default=0)
    modifiees = models.PositiveIntegerField('Notes modifiées', default=0)
    programmes = models.CharField('Programmes', max_length=255, blank=True)
    # Service(s) de la personne qui importe (son programme, ou le Service Scolarité)
    services = models.ManyToManyField(Service, blank=True, related_name='imports_notes',
                                      verbose_name="Service de l'importateur")

    class Meta:
        ordering = ['-date']

    def __str__(self):
        return f"Import {self.fichier} · {self.date:%d/%m/%Y %H:%M}"


class Resultat(models.Model):
    """
    Résultats calculés (pfe/notes.py, jamais saisis) : semestre, année (licence) ou cycle.
    Moyennes pondérées par les crédits ; une matière sans note compte 0.
    Cycle : moyenne des années du cycle + soutenance → moyenne générale.
    """
    SEMESTRE, ANNEE, CYCLE = 'S', 'A', 'C'
    NIVEAUX = [(SEMESTRE, 'Semestre'), (ANNEE, 'Année'), (CYCLE, 'Cycle')]

    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='resultats')
    niveau = models.CharField(max_length=1, choices=NIVEAUX)
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, null=True, blank=True, verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, null=True, blank=True,
                                help_text="Pour un cycle : la session de la dernière année.")
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, null=True, blank=True)
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE, null=True, blank=True)
    cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, null=True, blank=True)
    moyenne = models.FloatField(null=True, blank=True)
    credits_valides = models.PositiveIntegerField(default=0)
    credits_total = models.PositiveIntegerField(default=0)
    notes_manquantes = models.PositiveIntegerField(default=0)
    soutenance = models.FloatField(null=True, blank=True)            # cycle uniquement
    moyenne_generale = models.FloatField(null=True, blank=True)      # cycle : cycle × 0,87 + soutenance × 0,13
    mention = models.CharField(max_length=20, blank=True)
    rang = models.PositiveIntegerField(null=True, blank=True)
    date_calcul = models.DateTimeField(auto_now=True)

    class Meta:
        indexes = [models.Index(fields=['niveau', 'filiere', 'session'])]

    def __str__(self):
        return f"{self.get_niveau_display()} {self.etudiant} : {self.moyenne}"


class EtatCalcul(models.Model):
    """
    Une seule ligne : dernière modification des données qui font les moyennes (matières, inscriptions, notes,
    soutenances, congés) et empreinte des règles de calcul. Les listes de moyennes ne recalculent à l'affichage que
    si une modification est plus récente que les résultats enregistrés (voir notes.a_recalculer).
    """
    modifie_le = models.DateTimeField('Dernière modification des données de notes')
    regles = models.CharField('Empreinte des règles de calcul', max_length=64, blank=True, default='')

    class Meta:
        verbose_name = 'État du calcul des moyennes'


class ProjetSoutenance(models.Model):
    """
    Projet de soutenance : 1 à 5 étudiants ou plus (les membres sont leurs Soutenance).
    Tout est en texte libre et facultatif, pour pouvoir reprendre les anciens étudiants.
    L'encadreur et le chef de département signent le PV.
    """
    PROGRAMMEE, SOUTENUE, REPORTEE, AJOURNEE = 'programmee', 'soutenue', 'reportee', 'ajournee'
    STATUTS = [(PROGRAMMEE, 'Programmée'), (SOUTENUE, 'Soutenue'), (REPORTEE, 'Reportée'), (AJOURNEE, 'Ajournée')]

    intitule = models.CharField('Projet', max_length=120, help_text="Nom ou numéro du projet, ex. « Projet 12 ».")
    theme = models.TextField('Thème', blank=True)
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='projets_soutenance',
                                verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='projets_soutenance',
                                verbose_name='Session')
    promotion = models.ForeignKey(Promotion, on_delete=models.PROTECT, related_name='projets_soutenance',
                                  verbose_name='Promotion')
    cycle = models.CharField('Cycle', max_length=20, choices=CYCLE_CHOICES, blank=True)
    encadreur = models.CharField('Encadreur', max_length=150, blank=True)
    maitre_stage = models.CharField('Maître de stage', max_length=150, blank=True)
    entreprise = models.CharField('Entreprise / structure d’accueil', max_length=150, blank=True)
    chef_departement = models.CharField('Chef de département', max_length=150, blank=True)
    president_jury = models.CharField('Président du jury', max_length=150, blank=True)
    examinateur = models.CharField('Examinateur', max_length=150, blank=True)
    rapporteur = models.CharField('Rapporteur', max_length=150, blank=True)
    date = models.DateField('Date de soutenance', null=True, blank=True)
    heure = models.TimeField('Heure', null=True, blank=True)
    salle = models.CharField('Salle', max_length=60, blank=True)
    statut = models.CharField('Statut', max_length=12, choices=STATUTS, default=PROGRAMMEE)

    class Meta:
        verbose_name = 'projet de soutenance'
        verbose_name_plural = 'projets de soutenance'
        constraints = [models.UniqueConstraint(fields=['intitule', 'filiere', 'session', 'promotion'],
                                               name='projet_soutenance_unique')]

    def __str__(self):
        return self.intitule

    @property
    def jury(self):
        return [(titre, nom) for titre, nom in (('Président', self.president_jury), ('Examinateur', self.examinateur),
                                               ('Rapporteur', self.rapporteur)) if nom]


class Soutenance(models.Model):
    """
    Soutenance d'un étudiant (une par cycle), notée sur 10. Une seconde note (« note de session »)
    peut être donnée s'il la repasse : on garde la meilleure, avec la mention « Session ».
    La note retenue entre dans la moyenne générale du cycle. Notes verrouillées : par le bouton
    « Verrouiller » ou d'office à l'import ; ensuite seule la scolarité les modifie (avec motif).
    """
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='soutenances', verbose_name='Étudiant')
    cycle = models.CharField(max_length=20, choices=CYCLE_CHOICES, verbose_name='Cycle')
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, verbose_name='Session')
    promotion = models.ForeignKey(Promotion, on_delete=models.PROTECT, verbose_name='Promotion')
    projet = models.ForeignKey(ProjetSoutenance, on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='membres', verbose_name='Projet de soutenance')
    note = models.FloatField('Note de soutenance', null=True, blank=True, validators=NOTE_SUR_10)
    note_session = models.FloatField('Note de session', null=True, blank=True, validators=NOTE_SUR_10)
    note_finale = models.FloatField('Note retenue', null=True, blank=True, editable=False)
    par_session = models.BooleanField('Validée en session', default=False, editable=False)
    verrouillee = models.BooleanField('Note verrouillée', default=False)
    verrouillee_le = models.DateTimeField('Verrouillée le', null=True, blank=True)
    verrouillee_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                        verbose_name='Verrouillée par')
    date_maj = models.DateTimeField('Dernière modification', auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['etudiant', 'cycle'], name='soutenance_unique_par_cycle')]

    def __str__(self):
        return f"Soutenance de {self.etudiant} ({self.get_cycle_display()})"

    def calculer(self):
        from .notes import arrondi
        self.par_session = self.note_session is not None and (self.note is None or self.note_session > self.note)
        self.note_finale = arrondi(self.note_session if self.par_session else self.note)

    def save(self, *args, **kwargs):
        self.calculer()
        super().save(*args, **kwargs)

    @property
    def validee(self):
        from .notes import est_validee
        return est_validee(self.note_finale)

    @property
    def reglement(self):
        """Règlement du cycle de l'étudiant (877, 878, 879, master ou '') : il fixe les mentions."""
        if not hasattr(self, '_reglement'):
            from .notes import code_soutenance
            self._reglement = code_soutenance(self)
        return self._reglement

    @property
    def mention(self):
        from .notes import mention
        return mention(self.note_finale, self.reglement)


class SoutenanceHistorique(models.Model):
    """Trace de chaque modification d'une note de soutenance (avant / après, auteur, motif, justificatif)."""
    soutenance = models.ForeignKey(Soutenance, on_delete=models.CASCADE, related_name='historique')
    date = models.DateTimeField(auto_now_add=True)
    utilisateur = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, verbose_name='Modifiée par')
    avant = models.JSONField('Avant', default=dict, blank=True)
    apres = models.JSONField('Après', default=dict)
    note_verrouillee = models.BooleanField('Note verrouillée', default=False)
    motif = models.TextField('Motif', blank=True)
    justificatif = models.FileField('Justificatif', upload_to='justificatifs/soutenances/%Y', storage=stockage_prive,
                                    blank=True)

    class Meta:
        ordering = ['-date']

#RELEVÉS DE NOTES
from django.utils import timezone


class CompteurReleve(models.Model):
    """
    ANCIEN compteur propre aux relevés (jusqu'en décembre 2026) : il n'avance plus, les relevés prennent leur
    numéro dans le compteur unique de la scolarité (CompteurAttestation). Gardé pour que la suite reparte
    au-delà des numéros déjà délivrés.
    """
    annee = models.PositiveIntegerField(unique=True, verbose_name="Année")
    dernier = models.PositiveIntegerField(default=0, verbose_name="Dernier numéro attribué")

    def __str__(self):
        return f"{self.annee} : {self.dernier}"


class ReleveNote(models.Model):
    """
    Relevé délivré (le contenu est recalculé à chaque impression, d'après les notes) :
      - semestre : matières d'un semestre, dans le programme, la session et la licence d'une inscription ;
      - annuel   : toutes les matières de la licence de l'inscription ;
      - extrait  : tout le parcours de l'étudiant dans UN programme (le Tronc commun a son propre extrait).
    N° 0001/IST/SS/26 (SEA en Master), pris dans le compteur unique de la scolarité (attestations, relevés et
    documents du registre), repris à 0001 chaque année.
    """
    SEMESTRE, ANNUEL, EXTRAIT = 'S', 'A', 'E'
    TYPES = [(SEMESTRE, 'Relevé semestriel'), (ANNUEL, 'Relevé annuel'), (EXTRAIT, 'Extrait du livret')]

    num_ref = models.CharField('N° de référence', max_length=50, unique=True, editable=False)
    type = models.CharField('Type', max_length=1, choices=TYPES)
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='releves', verbose_name='Étudiant')
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, verbose_name='Programme')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, null=True, blank=True, verbose_name='Session')
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, null=True, blank=True, verbose_name='Licence')
    semestre = models.ForeignKey(Semestre, on_delete=models.CASCADE, null=True, blank=True, verbose_name='Semestre')
    date_delivrance = models.DateField('Délivré le', auto_now_add=True)
    code_verification = models.CharField(max_length=32, unique=True, editable=False,
                                         default=nouveau_code_verification, verbose_name='Code de vérification')

    class Meta:
        ordering = ['-date_delivrance', '-id']

    def __str__(self):
        return self.num_ref

    @classmethod
    def suffixe_pour(cls, annee, master=False):
        return f"{Attestation.SUFFIXE_MASTER if master else Attestation.SUFFIXE_REF}{str(annee)[-2:]}"

    @classmethod
    def prochaine_reference(cls, annee=None, master=False):
        annee = annee or timezone.localdate().year
        return f"{dernier_numero_scolarite(annee) + 1:04d}{cls.suffixe_pour(annee, master)}"

    def save(self, *args, **kwargs):
        if self.num_ref:
            return super().save(*args, **kwargs)
        from django.db import transaction
        from .signataires import releve_est_master
        annee = timezone.localdate().year
        master = releve_est_master(self)
        with transaction.atomic():
            self.num_ref = f"{attribuer_numero_scolarite(annee):04d}{ReleveNote.suffixe_pour(annee, master)}"
            super().save(*args, **kwargs)

#REGISTRE DES RÉFÉRENCES (scolarité)
# Sigle « IST » ; les anciens numéros « ISTM » sont toujours reconnus (compteur, recherche, registre)
MOTIF_REFERENCE = re.compile(r'^(\d{1,5})/(?:ISTM|IST)/([A-Z]{2,4})/(\d{2})$')


def dernier_numero_scolarite(annee):
    """
    Plus grand numéro déjà attribué cette année par la scolarité, tous documents et tous suffixes confondus
    (SS, ancien SC, DG, SEA) : compteur unique, ancien compteur des relevés, attestations, relevés et documents du
    registre. Le numéro suivant est celui-là + 1 : aucun numéro ne sert deux fois.
    """
    fin = f"/{str(annee)[-2:]}"
    numeros = [0]
    for modele in (Attestation, ReleveNote, DocumentScolarite):
        numeros += [int(m.group(1)) for ref in modele.objects.filter(num_ref__endswith=fin).values_list('num_ref', flat=True)
                    if (m := MOTIF_REFERENCE.match(ref))]
    for compteur in (CompteurAttestation, CompteurReleve):
        numeros.append(compteur.objects.filter(annee=annee).values_list('dernier', flat=True).first() or 0)
    return max(numeros)


def attribuer_numero_scolarite(annee):
    """Réserve le numéro suivant du compteur unique (à appeler dans une transaction : la ligne du compteur est
    verrouillée jusqu'à l'enregistrement du document, deux documents ne peuvent pas recevoir le même numéro)."""
    compteur, _ = CompteurAttestation.objects.select_for_update().get_or_create(annee=annee)
    compteur.dernier = dernier_numero_scolarite(annee) + 1
    compteur.save(update_fields=['dernier'])
    return compteur.dernier


class DocumentScolarite(models.Model):
    """
    Document administratif sorti de la scolarité et numéroté hors des attestations et relevés (lettre
    d'authentification, note de service, bordereau…). Son numéro est pris dans le MÊME compteur que les attestations
    et les relevés (« réservé »), ou repris tel qu'il a été écrit à la main sur un document déjà sorti (« existant »).
    Un numéro n'est jamais supprimé : le chef de la scolarité peut l'annuler, avec un motif.
    """
    RESERVE, EXISTANT = 'reserve', 'existant'
    MODES = [(RESERVE, 'Numéro réservé dans GePed'), (EXISTANT, 'Document déjà numéroté')]
    SUFFIXES = [('SS', 'SS · Service de la Scolarité'), ('SEA', 'SEA · Master'), ('DG', 'DG · Direction Générale')]

    num_ref = models.CharField('N° de référence', max_length=50, unique=True)
    annee = models.PositiveSmallIntegerField('Année', db_index=True)
    numero = models.PositiveIntegerField('Numéro', db_index=True)
    intitule = models.CharField('Document', max_length=150)
    objet = models.CharField('Objet', max_length=255, blank=True, default='')
    destinataire = models.CharField('Destinataire', max_length=200, blank=True, default='')
    etudiants = models.ManyToManyField(Etudiant, blank=True, related_name='documents_scolarite',
                                       verbose_name='Étudiants concernés')
    date_document = models.DateField('Date du document')
    mode = models.CharField('Numérotation', max_length=10, choices=MODES, default=RESERVE)
    scan = models.FileField('Document signé (PDF)', upload_to='registre/%Y', storage=stockage_prive, blank=True)
    cree_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                 verbose_name='Enregistré par')
    date_creation = models.DateTimeField('Enregistré le', auto_now_add=True)
    annule = models.BooleanField('Annulé', default=False)
    motif_annulation = models.CharField("Motif de l'annulation", max_length=255, blank=True, default='')
    annule_le = models.DateTimeField('Annulé le', null=True, blank=True)
    annule_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Annulé par')

    class Meta:
        ordering = ['-annee', '-numero', '-id']
        verbose_name = 'document de la scolarité'
        verbose_name_plural = 'documents de la scolarité'

    def __str__(self):
        return f"{self.num_ref} · {self.intitule}"


#ORIENTATION
class CritereAdmission(models.Model):
    filiere = models.ForeignKey(
        Service,
        on_delete=models.CASCADE,
        related_name="criteres"
    )
    matiere = models.ForeignKey(
        Matiere,
        on_delete=models.CASCADE
    )
    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )
    promotion = models.ForeignKey(
        Promotion,
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )
    note_min = models.FloatField()
    # option avancée (tu vas en avoir besoin)
    coefficient = models.FloatField(default=1)

    class Meta:
        unique_together = ('filiere', 'matiere', 'promotion')

    def __str__(self):
        return f"{self.filiere.nom} - {self.matiere.nom} ≥ {self.note_min}"

class CritereAdmissionMoyenne(models.Model):

    filiere = models.ForeignKey(
        Service,
        on_delete=models.CASCADE
    )

    promotion = models.ForeignKey(
        Promotion,
        on_delete=models.CASCADE
    )

    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        blank=True,
        null=True
    )

    moyenne_generale = models.FloatField()
    nombre_place = models.PositiveIntegerField(default=0)


    class Meta:
        unique_together = ('filiere', 'promotion')

    def __str__(self):

        return (
            f"{self.filiere.nom} "
            f"- {self.promotion.nom} "
            f"- Moyenne ≥ {self.moyenne_generale}"
        )

class Choix(models.Model):

    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE)
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE)
    choix = models.IntegerField()
    compatibilite = models.IntegerField(default=0)
    statut = models.CharField(max_length=30,
        choices=[
            ('attente','En attente'),
            ('valide','Validé'),
            ('refuse','Refusé')
        ],
        default='attente'
    )
    moyenne = models.FloatField( null=True, blank=True)
    date_choix = models.DateTimeField(auto_now_add=True)
    session = models.ForeignKey(Session,on_delete=models.CASCADE,null=True,blank=True)
    promotion = models.ForeignKey( Promotion, on_delete=models.CASCADE, null=True, blank=True)
    valide = models.BooleanField(
        default=False
    )
    date_validation = models.DateTimeField(null=True, blank=True)

    class Meta:

        unique_together = (
            'etudiant',
            'choix',
            'session'
        )

        ordering = ['choix']

    def __str__(self):

        return f"""
        {self.etudiant}
        - Choix {self.choix}
        - {self.filiere}
        """

class ChoixOrientation(models.Model):

    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE)
    filiere = models.ForeignKey(Service,on_delete=models.CASCADE)
    ordre = models.PositiveIntegerField()
    compatibilite = models.FloatField(default=0)
    session = models.ForeignKey(Session, on_delete=models.CASCADE, blank=True, null=True)
    promotion = models.ForeignKey( Promotion, on_delete=models.CASCADE, blank=True, null=True)
    valide = models.BooleanField(default=False)
    date_choix = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = (
            'etudiant',
            'ordre',
            'session'
        )
        ordering = ['ordre']

    def __str__(self):
        return (
            f"{self.etudiant} "
            f"- Choix {self.ordre} "
            f"- {self.filiere.nom}"
        )

class Notification(models.Model):

    TYPE_CHOIX = 'choix'
    TYPE_ORIENTATION = 'orientation'
    TYPE_RESULTAT = 'resultat'
    TYPE_INFO = 'info'

    TYPE_CHOICES = (
        (TYPE_CHOIX, 'Choix'),
        (TYPE_ORIENTATION, 'Orientation'),
        (TYPE_RESULTAT, 'Résultat'),
        (TYPE_INFO, 'Information'),
    )

    etudiant = models.ForeignKey(
        Etudiant,
        on_delete=models.CASCADE
    )

    titre = models.CharField(max_length=255)

    message = models.TextField()

    type_notification = models.CharField(
        max_length=20,
        choices=TYPE_CHOICES,
        default=TYPE_INFO
    )

    lu = models.BooleanField(default=False)

    date_creation = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        ordering = ['-date_creation']

    def __str__(self):
        return self.titre


class OrientationFinale(models.Model):

    etudiant = models.ForeignKey(
        Etudiant,
        on_delete=models.CASCADE
    )
    filiere = models.ForeignKey(
        Service,
        on_delete=models.CASCADE
    )
    choix = models.ForeignKey(
        ChoixOrientation,
        on_delete=models.SET_NULL,
        null=True,
        blank=True
    )
    session = models.ForeignKey(
        Session,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )
    promotion = models.ForeignKey(
        Promotion,
        on_delete=models.CASCADE,
        null=True,
        blank=True
    )
    moyenne = models.FloatField(
        default=0
    )
    compatibilite = models.FloatField(
        default=0
    )
    rang = models.IntegerField(
        default=0
    )

    date_orientation = models.DateTimeField(
        auto_now_add=True
    )

    class Meta:
        unique_together = ( 'etudiant','session')

    def __str__(self):

        return (
            f"{self.etudiant} "
            f"-> {self.filiere.nom}"
        )


class ReglageAffichage(models.Model):
    """
    Réglages d'affichage communs à tous les comptes, modifiables seulement dans l'espace admin.
    Une seule ligne ; tant qu'elle n'existe pas, les valeurs par défaut s'appliquent.
    """
    nb_releves = models.PositiveSmallIntegerField(
        'Relevés délivrés affichés', default=50, validators=[MinValueValidator(1), MaxValueValidator(500)],
        help_text="Nombre de relevés (les plus récents) affichés dans la liste « Relevés délivrés » "
                  "pour tout le monde. Les relevés délivrés ensuite s'y ajoutent (30 + 1 nouveau = 31). "
                  "Les autres ne sont trouvés que par la recherche.")
    # Dernier relevé existant quand le nombre a été fixé : ceux d'après s'ajoutent à la liste
    dernier_releve = models.PositiveIntegerField(null=True, blank=True, editable=False)

    class Meta:
        verbose_name = "Réglage d'affichage"
        verbose_name_plural = "Réglages d'affichage"

    def __str__(self):
        return "Réglages d'affichage"

    def save(self, *args, **kwargs):
        # Nouveau nombre : le décompte repart d'ici (réenregistrer le même nombre ne change rien)
        avant = ReglageAffichage.objects.filter(pk=self.pk).values_list('nb_releves', flat=True).first()
        if self.pk is None or avant != self.nb_releves or self.dernier_releve is None:
            self.dernier_releve = ReleveNote.objects.aggregate(m=models.Max('pk'))['m'] or 0
        super().save(*args, **kwargs)

    @classmethod
    def actuel(cls):
        return cls.objects.first() or cls()

    def releves_affiches(self, releves):
        """Les `nb_releves` derniers au moment du réglage, plus tous ceux délivrés depuis."""
        if self.dernier_releve is None:                       # rien d'enregistré : les N derniers
            return list(releves[:self.nb_releves])
        anciens = list(releves.filter(pk__lte=self.dernier_releve).values_list('pk', flat=True)[:self.nb_releves])
        return list(releves.filter(models.Q(pk__gt=self.dernier_releve) | models.Q(pk__in=anciens)))



class GuideUtilisation(models.Model):
    """
    Guide d'utilisation (PDF) d'un type de compte, déposé par le super utilisateur dans le stockage privé (jamais
    public ni dans Git : les captures montrent des étudiants). Chaque dépôt est une nouvelle version, avec ses
    nouveautés ; c'est la plus récente qui s'ouvre. Voir pfe/guides.py.
    """
    SCOLARITE, CHEF_DEPARTEMENT, DIRECTEUR, DGE = 'scolarite', 'chef_departement', 'directeur', 'dge'
    ENSEIGNANT, CIAQ, MASTER, DG = 'enseignant', 'ciaq', 'master', 'dg'
    PUBLICS = [(SCOLARITE, 'Scolarité'), (CHEF_DEPARTEMENT, 'Chef de département'),
               (DIRECTEUR, 'Directeur de programme'), (DG, 'Direction Générale'), (DGE, 'Direction Générale des Études'),
               (MASTER, 'Directeur de Master'), (ENSEIGNANT, 'Enseignant'),
               (CIAQ, 'Cellule Interne de Contrôle de Qualité (CIAQ)')]
    public = models.CharField('Comptes concernés', max_length=20, choices=PUBLICS)
    fichier = models.FileField('Guide (PDF)', upload_to='guides/%Y', storage=stockage_prive)
    nouveautes = models.TextField('Nouveautés de cette version', blank=True,
                                  help_text="Affichées aux utilisateurs tant qu'ils n'ont pas ouvert cette version.")
    taille = models.PositiveIntegerField('Taille (octets)', default=0)
    date = models.DateTimeField('Déposé le', auto_now_add=True)
    depose_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Déposé par')

    class Meta:
        verbose_name = "Guide d'utilisation"
        verbose_name_plural = "Guides d'utilisation"
        ordering = ['public', '-date', '-id']

    def __str__(self):
        return f"Guide {self.get_public_display()} du {self.date:%d/%m/%Y}"


class LectureGuide(models.Model):
    """Ouverture d'une version d'un guide par un utilisateur : le bandeau « Nouveautés » disparaît alors."""
    utilisateur = models.ForeignKey(User, on_delete=models.CASCADE, related_name='lectures_guides')
    guide = models.ForeignKey(GuideUtilisation, on_delete=models.CASCADE, related_name='lectures')
    date = models.DateTimeField('Ouvert le', auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['utilisateur', 'guide'], name='lecture_guide_unique')]


class TexteReglementaire(models.Model):
    """
    Texte réglementaire (loi, décret, arrêté, règlement intérieur…) déposé en PDF par la scolarité ou le super
    utilisateur. Publié, il se lit dans l'espace de chaque utilisateur et sur les pages publiques /textes/, ouvertes
    aux moteurs de recherche (sitemap.xml). Non publié : visible des seuls gestionnaires. Le PDF est rangé dans le
    stockage privé et servi par GePed (pfe/views_textes.py).
    """
    LOI, ORDONNANCE, DECRET, ARRETE, DECISION = 'loi', 'ordonnance', 'decret', 'arrete', 'decision'
    CIRCULAIRE, NOTE_SERVICE, REGLEMENT_INTERIEUR, REGLEMENT_ETUDES, AUTRE = (
        'circulaire', 'note_service', 'reglement_interieur', 'reglement_etudes', 'autre')
    TYPES = [(LOI, 'Loi'), (ORDONNANCE, 'Ordonnance'), (DECRET, 'Décret'), (ARRETE, 'Arrêté'), (DECISION, 'Décision'),
             (CIRCULAIRE, 'Circulaire'), (NOTE_SERVICE, 'Note de service'),
             (REGLEMENT_INTERIEUR, 'Règlement intérieur'), (REGLEMENT_ETUDES, 'Règlement des études'),
             (AUTRE, 'Autre texte')]

    type = models.CharField('Type de texte', max_length=20, choices=TYPES, default=ARRETE)
    numero = models.CharField('Numéro', max_length=120, blank=True, default='',
                              help_text='Tel qu’il figure sur le texte, ex. A/2026/877/MESRS/CAB/SGG')
    titre = models.CharField('Objet', max_length=400,
                             help_text='Ce que porte le texte, ex. « portant règlement des études de Licence »')
    date_signature = models.DateField('Date de signature', null=True, blank=True)
    autorite = models.CharField('Autorité signataire', max_length=200, blank=True, default='',
                                help_text='Ex. Ministère de l’Enseignement Supérieur et de la Recherche Scientifique')
    resume = models.TextField('Résumé', blank=True, default='',
                              help_text='Quelques lignes : elles s’affichent dans la liste et dans les résultats '
                                        'des moteurs de recherche.')
    fichier = models.FileField('Texte (PDF)', upload_to='textes/%Y', storage=stockage_prive)
    taille = models.PositiveIntegerField('Taille (octets)', default=0)
    slug = models.SlugField('Adresse', max_length=220, unique=True, editable=False)
    publie = models.BooleanField('Publié', default=True,
                                 help_text='Visible de tous les utilisateurs et du public ; sinon des seuls gestionnaires.')
    date_ajout = models.DateTimeField('Ajouté le', auto_now_add=True)
    date_modification = models.DateTimeField('Modifié le', auto_now=True)
    ajoute_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Ajouté par')

    class Meta:
        verbose_name = 'Texte réglementaire'
        verbose_name_plural = 'Textes réglementaires'
        ordering = ['-date_signature', '-date_ajout', '-id']

    def __str__(self):
        return self.intitule_complet

    @property
    def intitule(self):
        """« Arrêté n° A/2026/877/MESRS/CAB/SGG du 20 octobre 2026 »."""
        from django.utils.dateformat import format as formater
        texte = self.get_type_display()
        if self.numero:
            texte += f' n° {self.numero}'
        if self.date_signature:
            jour = '1er' if self.date_signature.day == 1 else str(self.date_signature.day)
            texte += f" du {jour} {formater(self.date_signature, 'F Y')}"
        return texte

    @property
    def intitule_complet(self):
        return f'{self.intitule} {self.titre}'.strip()

    def save(self, *args, **kwargs):
        if not self.slug:
            from django.utils.text import slugify
            base = slugify(f'{self.get_type_display()} {self.numero} {self.titre}')[:200].strip('-') or 'texte'
            slug, n = base, 2
            while TexteReglementaire.objects.filter(slug=slug).exclude(pk=self.pk).exists():
                slug, n = f'{base}-{n}', n + 1
            self.slug = slug
        super().save(*args, **kwargs)

    def get_absolute_url(self):
        from django.urls import reverse
        return reverse('texte_public', args=[self.slug])


class Enseignant(models.Model):
    """
    Enseignant de l'établissement, affecté à un département. UN SEUL COMPTE PAR PERSONNE : un membre du personnel
    qui enseigne (chef de département, directeur de programme…) garde son compte, auquel on rattache cette fiche ;
    un enseignant qui n'est pas du personnel a un compte sans service, qui n'ouvre que l'espace enseignant.
    Gérés par le chef de département et le directeur de programme (leur département) et l'administrateur
    (pfe/views_enseignants.py).
    """
    PERMANENT, VACATAIRE = 'permanent', 'vacataire'
    STATUTS = [(PERMANENT, 'Permanent'), (VACATAIRE, 'Vacataire')]
    GRADES = [('professeur', 'Professeur'), ('maitre_conferences', 'Maître de conférences'),
              ('maitre_assistant', 'Maître-assistant'), ('assistant', 'Assistant'), ('docteur', 'Docteur'),
              ('ingenieur', 'Ingénieur'), ('master', 'Titulaire d’un master'), ('autre', 'Autre')]

    utilisateur = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profil_enseignant')
    civilite = models.CharField(max_length=5, choices=Personnel.CIVILITE_CHOICES, blank=True, default='',
                                verbose_name="Civilité")
    prenom = models.CharField(max_length=100, verbose_name="Prénom")
    nom = models.CharField(max_length=50, verbose_name="Nom")
    telephone = models.CharField(max_length=25, blank=True, default='', verbose_name="Téléphone")
    email = models.CharField(max_length=150, unique=True, verbose_name="E-mail")
    grade = models.CharField(max_length=20, choices=GRADES, blank=True, default='', verbose_name="Grade")
    statut = models.CharField(max_length=10, choices=STATUTS, default=PERMANENT, verbose_name="Statut")
    specialite = models.CharField(max_length=150, blank=True, default='', verbose_name="Spécialité")
    fonction_administrative = models.BooleanField(
        default=False, verbose_name="Fonction administrative",
        help_text="Chef de département, doyen, chef de division… : service statutaire réduit (paramètre de la CIAQ).")
    departement = models.ForeignKey(Service, on_delete=models.PROTECT, related_name='enseignants',
                                    verbose_name="Département")
    actif = models.BooleanField(default=True, verbose_name="Actif",
                                help_text="Décoché : plus d'accès à l'espace enseignant (le compte du personnel reste).")
    date_creation = models.DateTimeField(auto_now_add=True, verbose_name="Enregistré le")
    cree_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                 verbose_name="Enregistré par")

    class Meta:
        ordering = ['nom', 'prenom']

    def __str__(self):
        return ' '.join(x for x in (self.civilite, self.prenom, self.nom.upper()) if x)

    @property
    def compte_existant(self):
        """
        Vrai si la personne avait DÉJÀ un compte GePed (membre du personnel…) quand on l'a enregistrée comme enseignant :
        la fiche a été rattachée à ce compte, il ne lui en faut pas d'autre. Faux : compte créé pour l'enseignant seul.
        """
        from datetime import timedelta
        u = self.utilisateur
        if hasattr(u, 'profil_personnel'):
            return True
        return bool(self.date_creation and u.date_joined < self.date_creation - timedelta(minutes=1))


class Batiment(models.Model):
    """Bâtiment de l'établissement : il regroupe des salles (page « Salles et bâtiments »)."""
    nom = models.CharField(max_length=100, unique=True, verbose_name="Nom")
    code = models.CharField(max_length=20, blank=True, default='', verbose_name="Code court",
                            help_text="Ex. BA : affiché dans l'emploi du temps à côté du nom de la salle.")
    description = models.CharField(max_length=200, blank=True, default='', verbose_name="Description / emplacement")

    class Meta:
        ordering = ['nom']

    def __str__(self):
        return self.nom


class Salle(models.Model):
    """Salle de cours, d'un bâtiment, avec sa capacité d'accueil (places). Désactivée : plus proposée."""
    COURS, AMPHI, LABO, INFO, ATELIER = 'cours', 'amphi', 'labo', 'informatique', 'atelier'
    TYPES = [(COURS, 'Salle de cours'), (AMPHI, 'Amphithéâtre'), (LABO, 'Laboratoire (TP)'),
             (INFO, 'Salle informatique'), (ATELIER, 'Atelier')]

    batiment = models.ForeignKey(Batiment, on_delete=models.PROTECT, related_name='salles', verbose_name="Bâtiment")
    nom = models.CharField(max_length=60, verbose_name="Salle", help_text="Ex. Salle 12, Amphi 1, Labo de chimie.")
    capacite = models.PositiveIntegerField(verbose_name="Capacité (places)")
    type = models.CharField(max_length=15, choices=TYPES, default=COURS, verbose_name="Type")
    equipements = models.CharField(max_length=200, blank=True, default='', verbose_name="Équipements",
                                   help_text="Ex. vidéoprojecteur, climatisation, tableau numérique.")
    disponible = models.BooleanField(default=True, verbose_name="Disponible",
                                     help_text="Décoché (travaux, fermeture…) : la salle n'est plus proposée.")

    class Meta:
        ordering = ['batiment__nom', 'nom']
        constraints = [models.UniqueConstraint(fields=['batiment', 'nom'], name='salle_unique_par_batiment')]

    def __str__(self):
        return f"{self.nom} ({self.batiment.code or self.batiment.nom})"


class Seance(models.Model):
    """
    Cours de l'emploi du temps : une SEMAINE TYPE par semestre (elle se répète chaque semaine). La classe est celle
    de la matière (programme, niveau, semestre, session). Plusieurs enseignants possibles. Horaires en minutes depuis
    minuit, par pas de 30 minutes, de 7 h à 22 h, du lundi (1) au samedi (6). Un conflit (enseignant ou salle déjà
    pris, salle trop petite, deux cours en même temps) peut être forcé : on garde qui l'a forcé et quand.
    """
    CM, TD, TP, TOUT = 'CM', 'TD', 'TP', 'TOUT'
    TYPES = [(CM, 'Cours magistral'), (TD, 'Travaux dirigés'), (TP, 'Travaux pratiques'),
             (TOUT, 'CM, TD et TP (tout)')]
    COURTS = {CM: 'CM', TD: 'TD', TP: 'TP', TOUT: 'CM·TD·TP'}          # affiché dans la grille
    JOURS = [(1, 'Lundi'), (2, 'Mardi'), (3, 'Mercredi'), (4, 'Jeudi'), (5, 'Vendredi'), (6, 'Samedi')]
    DEBUT_JOURNEE, FIN_JOURNEE, PAS = 7 * 60, 22 * 60, 30

    matiere = models.ForeignKey(Matiere, on_delete=models.CASCADE, related_name='seances', verbose_name="Matière")
    type = models.CharField(max_length=4, choices=TYPES, default=CM, verbose_name="Type")
    jour = models.PositiveSmallIntegerField(choices=JOURS, verbose_name="Jour")
    debut = models.PositiveSmallIntegerField(verbose_name="Début (minutes)")
    fin = models.PositiveSmallIntegerField(verbose_name="Fin (minutes)")
    salle = models.ForeignKey('Salle', on_delete=models.PROTECT, null=True, blank=True, related_name='seances',
                              verbose_name="Salle")
    enseignants = models.ManyToManyField('Enseignant', blank=True, related_name='seances', verbose_name="Enseignants")
    conflit_force = models.BooleanField(default=False, verbose_name="Conflit forcé")
    force_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                  verbose_name="Conflit forcé par")
    force_le = models.DateTimeField(null=True, blank=True, verbose_name="Conflit forcé le")
    modifie_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name="Modifiée par")
    date_maj = models.DateTimeField(auto_now=True, verbose_name="Dernière modification")

    class Meta:
        ordering = ['jour', 'debut']

    def __str__(self):
        return f"{self.matiere} · {self.get_jour_display()} {self.heure(self.debut)}-{self.heure(self.fin)}"

    @staticmethod
    def heure(minutes):
        return f"{minutes // 60:02d}h{minutes % 60:02d}"


# ------------------------------------------------------------------ espace enseignant : délégués et plans de cours

class DelegueClasse(models.Model):
    """
    Délégué d'une classe (programme, niveau, session) : désigné par le directeur du programme ou le chef de
    département, deux au plus par classe. Il valide, par un lien reçu par e-mail (72 h), chaque cours dispensé déclaré
    par l'enseignant : contenus, heure d'arrivée et heure de départ (voir pfe/plans_cours.py).
    """
    MAXIMUM = 2
    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='delegations', verbose_name='Étudiant')
    filiere = models.ForeignKey(Service, on_delete=models.CASCADE, related_name='delegues', verbose_name='Programme')
    licence = models.ForeignKey(Licence, on_delete=models.CASCADE, related_name='delegues', verbose_name='Niveau')
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='delegues', verbose_name='Session')
    designe_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Désigné par')
    date = models.DateTimeField('Désigné le', auto_now_add=True)

    class Meta:
        verbose_name = 'Délégué de classe'
        unique_together = [('etudiant', 'filiere', 'licence', 'session')]

    def __str__(self):
        return f"{self.etudiant} · délégué {self.filiere} {self.licence} {self.session}"


class PlanCours(models.Model):
    """
    Plan de cours d'une matière, déposé par son enseignant (document Word) : GePed le découpe en chapitres et contenus,
    que l'enseignant corrige puis soumet ; le chef de département (ou le directeur du programme) l'approuve. Ensuite,
    chaque cours dispensé (SeanceCours) coche des contenus, signé par l'enseignant puis validé par un délégué : c'est
    l'avancement du cours.
    """
    BROUILLON, SOUMIS, APPROUVE, REFUSE = 'brouillon', 'soumis', 'approuve', 'refuse'
    STATUTS = [(BROUILLON, 'Brouillon'), (SOUMIS, 'Soumis'), (APPROUVE, 'Approuvé'), (REFUSE, 'À corriger')]
    matiere = models.ForeignKey(Matiere, on_delete=models.CASCADE, related_name='plans_cours', verbose_name='Matière')
    enseignant = models.ForeignKey('Enseignant', on_delete=models.CASCADE, related_name='plans_cours',
                                   verbose_name='Enseignant')
    fichier = models.FileField('Document Word', upload_to='plans_cours/%Y', storage=stockage_prive, blank=True)
    nom_fichier = models.CharField('Nom du document', max_length=150, blank=True, default='')
    statut = models.CharField('Statut', max_length=10, choices=STATUTS, default=BROUILLON)
    soumis_le = models.DateTimeField('Soumis le', null=True, blank=True)
    decide_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                   verbose_name='Approuvé (ou renvoyé) par')
    decide_le = models.DateTimeField('Décision le', null=True, blank=True)
    motif_refus = models.TextField('À corriger', blank=True, default='')
    date_creation = models.DateTimeField('Créé le', auto_now_add=True)
    date_maj = models.DateTimeField('Modifié le', auto_now=True)

    class Meta:
        verbose_name = 'Plan de cours'
        unique_together = [('matiere', 'enseignant')]

    def __str__(self):
        return f"Plan de cours · {self.matiere} · {self.enseignant}"

    @property
    def modifiable(self):
        """L'enseignant corrige son plan tant qu'il n'est pas soumis ou approuvé."""
        return self.statut in (self.BROUILLON, self.REFUSE)

    def etats_contenus(self):
        """
        {pk du contenu : (état, cours, commencé le)}. Un contenu peut s'étaler sur plusieurs cours : l'enseignant le
        coche « à suivre » chaque jour, puis « terminé » le dernier jour. États :
        - 'fait' : terminé dans un cours validé par un délégué (verrouillé) ; cours = celui qui l'a terminé ;
        - 'attente' : dans un cours en attente du délégué ;
        - 'en_cours' : commencé (« à suivre ») dans un cours validé, pas encore terminé.
        Les contenus jamais cochés n'y figurent pas.
        """
        fait, attente, debut = {}, {}, {}
        for s in (self.seances.select_related('validee_par').prefetch_related('elements', 'elements_a_suivre')
                  .order_by('date', 'pk')):
            suite = {e.pk for e in s.elements_a_suivre.all()}
            for e in s.elements.all():
                if s.statut == SeanceCours.VALIDEE:
                    debut.setdefault(e.pk, s.date)
                    if e.pk not in suite:
                        fait.setdefault(e.pk, s)
                else:
                    attente[e.pk] = s
        etats = {}
        for pk in set(fait) | set(attente) | set(debut):
            if pk in fait:
                etats[pk] = ('fait', fait[pk], debut.get(pk))
            elif pk in attente:
                etats[pk] = ('attente', attente[pk], debut.get(pk))
            else:
                etats[pk] = ('en_cours', None, debut[pk])
        return etats

    def avancement(self):
        """Contenus terminés (cours validés par un délégué) sur le total des contenus du plan ; commencés à part."""
        elements = list(ElementPlan.objects.filter(partie__plan=self).values_list('pk', flat=True))
        etats = self.etats_contenus()
        faits = sum(1 for pk in elements if etats.get(pk, ('',))[0] == 'fait')
        en_cours = sum(1 for pk in elements if etats.get(pk, ('',))[0] == 'en_cours')
        attente = SeanceCours.objects.filter(plan=self, statut__in=SeanceCours.EN_COURS).count()
        return {'confirmees': faits, 'total': len(elements), 'attente': attente, 'en_cours': en_cours,
                'pct': round(100 * faits / len(elements)) if elements else 0}


class PartiePlan(models.Model):
    """Un CHAPITRE (grande ligne) du plan de cours ; ses contenus sont des ElementPlan."""
    plan = models.ForeignKey(PlanCours, on_delete=models.CASCADE, related_name='parties', verbose_name='Plan')
    ordre = models.PositiveSmallIntegerField('Ordre', default=0)
    titre = models.CharField('Chapitre', max_length=255)
    heures_prevues = models.DecimalField('Heures prévues', max_digits=5, decimal_places=1, null=True, blank=True)

    class Meta:
        verbose_name = 'Chapitre du plan de cours'
        ordering = ['ordre', 'pk']

    def __str__(self):
        return self.titre


class ElementPlan(models.Model):
    """Un contenu d'un chapitre (sous-partie, notion, exercice…) : coché par l'enseignant quand il l'a dispensé."""
    partie = models.ForeignKey(PartiePlan, on_delete=models.CASCADE, related_name='elements', verbose_name='Chapitre')
    ordre = models.PositiveSmallIntegerField('Ordre', default=0)
    texte = models.CharField('Contenu', max_length=500)

    class Meta:
        verbose_name = 'Contenu du plan de cours'
        ordering = ['ordre', 'pk']

    def __str__(self):
        return self.texte


class SeanceCours(models.Model):
    """
    Cours dispensé, déclaré par l'enseignant (contenus cochés d'un chapitre, type, date, signature), puis validé par
    un délégué de la classe dans les 72 h (heures d'arrivée et de départ de l'enseignant, signature) : ce sont ces
    heures qui comptent (heures faites). Réajustement possible par la Direction des Études (après la procédure
    administrative) : les nouvelles heures doivent être signées de nouveau par l'enseignant puis par un délégué.
    """
    CM, TD, TP, CONTROLE, TOUT = 'CM', 'TD', 'TP', 'CTRL', 'TOUT'
    TYPES = [(CM, 'Cours magistral (CM)'), (TD, 'Travaux dirigés (TD)'), (TP, 'Travaux pratiques (TP)'),
             (CONTROLE, 'Contrôle'), (TOUT, 'CM, TD et TP')]
    COURTS = {CM: 'CM', TD: 'TD', TP: 'TP', CONTROLE: 'Contrôle', TOUT: 'CM·TD·TP'}
    ATTENTE, VALIDEE, A_RESIGNER, ATTENTE_DELEGUE_REAJ = 'attente', 'validee', 'resigner', 'reaj_delegue'
    STATUTS = [(ATTENTE, 'En attente du délégué'), (VALIDEE, 'Validé'),
               (A_RESIGNER, "Réajusté : à signer par l'enseignant"),
               (ATTENTE_DELEGUE_REAJ, 'Réajusté : en attente du délégué')]
    EN_COURS = (ATTENTE, A_RESIGNER, ATTENTE_DELEGUE_REAJ)
    plan = models.ForeignKey(PlanCours, on_delete=models.CASCADE, related_name='seances', verbose_name='Plan de cours')
    matiere = models.ForeignKey(Matiere, on_delete=models.CASCADE, related_name='seances_dispensees',
                                verbose_name='Matière')
    enseignant = models.ForeignKey('Enseignant', on_delete=models.CASCADE, related_name='seances_dispensees',
                                   verbose_name='Enseignant')
    date = models.DateField('Date du cours')
    type = models.CharField('Type', max_length=4, choices=TYPES, default=CM)
    elements = models.ManyToManyField(ElementPlan, related_name='seances', verbose_name='Contenus dispensés')
    # Parmi les contenus dispensés, ceux qui ne sont pas terminés ce jour-là (« à suivre » au cours suivant) : ils ne
    # se verrouillent pas et ne comptent pas encore dans l'avancement
    elements_a_suivre = models.ManyToManyField(ElementPlan, blank=True, related_name='seances_a_suivre',
                                               verbose_name='Contenus à suivre (non terminés)')
    declaree_le = models.DateTimeField('Déclaré le', auto_now_add=True)
    signature_enseignant = models.FileField("Signature de l'enseignant", upload_to='plans_cours/signatures/%Y',
                                            storage=stockage_prive, blank=True)
    statut = models.CharField('Statut', max_length=14, choices=STATUTS, default=ATTENTE)
    lien_envoye_le = models.DateTimeField('Lien envoyé aux délégués le', null=True, blank=True)
    expire_le = models.DateTimeField('Le délégué valide avant le', null=True, blank=True)
    heure_arrivee = models.TimeField("Heure d'arrivée de l'enseignant", null=True, blank=True)
    heure_depart = models.TimeField("Heure de départ de l'enseignant", null=True, blank=True)
    validee_le = models.DateTimeField('Validé le', null=True, blank=True)
    validee_par = models.ForeignKey(Etudiant, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Validé par (délégué)')
    signature_delegue = models.FileField('Signature du délégué', upload_to='plans_cours/signatures/%Y',
                                         storage=stockage_prive, blank=True)
    signature_ip = models.CharField('Adresse IP du délégué', max_length=45, blank=True, default='')

    class Meta:
        verbose_name = 'Cours dispensé'
        ordering = ['-date', '-pk']

    def __str__(self):
        return f"{self.matiere} · {self.date:%d/%m/%Y} · {self.COURTS.get(self.type, self.type)}"

    @property
    def duree(self):
        """Durée en heures (départ − arrivée, fournies par le délégué) ; None tant qu'elles ne sont pas données."""
        if not (self.heure_arrivee and self.heure_depart):
            return None
        m = (self.heure_depart.hour * 60 + self.heure_depart.minute) - (self.heure_arrivee.hour * 60
                                                                         + self.heure_arrivee.minute)
        return round(m / 60, 2) if m > 0 else 0

    @property
    def expiree(self):
        from django.utils import timezone
        return self.statut in (self.ATTENTE, self.ATTENTE_DELEGUE_REAJ) and bool(self.expire_le) \
            and timezone.now() > self.expire_le


class ReajustementSeance(models.Model):
    """Réajustement des heures d'un cours par la Direction des Études, après la procédure administrative."""
    seance = models.ForeignKey(SeanceCours, on_delete=models.CASCADE, related_name='reajustements', verbose_name='Cours')
    ancienne_arrivee = models.TimeField('Arrivée (avant)', null=True, blank=True)
    ancien_depart = models.TimeField('Départ (avant)', null=True, blank=True)
    nouvelle_arrivee = models.TimeField('Arrivée (après)')
    nouveau_depart = models.TimeField('Départ (après)')
    motif = models.TextField('Motif (procédure administrative)')
    justificatif = models.FileField('Pièce justificative (PDF)', upload_to='plans_cours/reajustements/%Y',
                                    storage=stockage_prive, blank=True)
    par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                            verbose_name='Réajusté par')
    le = models.DateTimeField('Réajusté le', auto_now_add=True)
    signe_enseignant_le = models.DateTimeField("Signé de nouveau par l'enseignant le", null=True, blank=True)
    signe_delegue_le = models.DateTimeField('Signé de nouveau par le délégué le', null=True, blank=True)

    class Meta:
        verbose_name = "Réajustement des heures d'un cours"
        ordering = ['-le']


class DatesSemestre(models.Model):
    """Début et fin des semestres impairs et pairs d'une session (saisis par la Direction des Études)."""
    IMPAIR, PAIR = 'impair', 'pair'
    PERIODES = [(IMPAIR, 'Semestres impairs (1, 3, 5…)'), (PAIR, 'Semestres pairs (2, 4, 6…)')]
    session = models.ForeignKey(Session, on_delete=models.CASCADE, related_name='dates_semestres',
                                verbose_name='Session')
    periode = models.CharField('Semestres', max_length=6, choices=PERIODES)
    debut = models.DateField('Début')
    fin = models.DateField('Fin')

    class Meta:
        verbose_name = 'Dates des semestres'
        unique_together = [('session', 'periode')]


class ParametresHeures(models.Model):
    """
    Paramètres des heures des enseignants (un seul enregistrement, pk = 1), STRICTEMENT ceux des textes :

    - Arrêté A/2024/108/MESRSI/SGG du 9 février 2024 :
      art. 1 : deux semestres de 15 semaines (30 semaines d'enseignement et d'évaluation) ;
      art. 3 : conversion en équivalent TD : 1 h de CM = 1 h 30 de TD ; 1 h de TD = 1 h 30 de TP (1 h de TP = 2/3 h) ;
      art. 4 et 5 : charge statutaire en équivalent TD, par semaine (5, 6, 7, 8 h) et par année (150, 180, 210,
      240 h) selon le grade ; elle s'étend sur les deux semestres ; au moins la moitié en CM pour le rang A ;
      art. 6 : charge réduite de moitié pour une fonction administrative (chef de département et au-dessus) ;
      art. 8 : heures supplémentaires seulement après la charge statutaire épuisée, au plus la moitié de celle-ci.
    - Décret D/2024/0027 du 24 janvier 2024, art. 16 : taux des heures supplémentaires et de vacation par grade ;
      6 heures supplémentaires par semaine au plus ; paiement après service fait, dûment constaté.

    La CIAQ peut mettre à jour ces valeurs si un nouveau texte les change ; aucune autre règle n'est appliquée.
    """
    semaines_semestre = models.PositiveSmallIntegerField('Semaines par semestre (arrêté, art. 1)', default=15)
    coef_cm = models.DecimalField('1 h de CM vaut, en heures de TD (arrêté, art. 3)', max_digits=4, decimal_places=3,
                                  default=1.5)
    coef_tp = models.DecimalField('1 h de TP vaut, en heures de TD (arrêté, art. 3)', max_digits=4, decimal_places=3,
                                  default=0.667)
    reduction_fonction = models.PositiveSmallIntegerField(
        'Réduction de la charge pour une fonction administrative, en % (arrêté, art. 6)', default=50)
    hs_plafond_pct = models.PositiveSmallIntegerField(
        'Heures supplémentaires : au plus, en % de la charge statutaire (arrêté, art. 8)', default=50)
    hs_plafond_hebdo = models.DecimalField('Heures supplémentaires : au plus par semaine (décret, art. 16)',
                                           max_digits=4, decimal_places=1, default=6)
    cm_rang_a_pct = models.PositiveSmallIntegerField('Rang A : part minimale de CM, en % (arrêté, art. 5)', default=50)
    # Par grade (code de Enseignant.GRADES) : {'charge': heures équivalent TD par année, 'taux': GNF par heure}
    grades = models.JSONField('Charge annuelle et taux par grade', default=dict, blank=True)
    modifie_le = models.DateTimeField('Modifié le', auto_now=True)
    modifie_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')

    # Arrêté, art. 5 (charge annuelle) et décret, art. 16 (taux). Les autres grades ne sont pas dans les textes.
    GRADES_PAR_DEFAUT = {
        'professeur': {'charge': 150, 'taux': 200000}, 'maitre_conferences': {'charge': 180, 'taux': 200000},
        'maitre_assistant': {'charge': 210, 'taux': 150000}, 'assistant': {'charge': 240, 'taux': 100000},
    }
    GRADES_TEXTES = tuple(GRADES_PAR_DEFAUT)

    class Meta:
        verbose_name = 'Paramètres des heures (arrêté et décret)'

    @classmethod
    def actuels(cls):
        p, cree = cls.objects.get_or_create(pk=1)
        if cree or not p.grades:
            p.grades = {k: dict(v) for k, v in cls.GRADES_PAR_DEFAUT.items()}
            p.save(update_fields=['grades'])
        return p

    @property
    def semaines_annee(self):
        return 2 * self.semaines_semestre

    def grade(self, code):
        """{'charge': heures par an ou None, 'taux': GNF par heure ou None} : seulement les grades des textes."""
        if code not in self.GRADES_TEXTES:
            return {'charge': None, 'taux': None}
        return {**self.GRADES_PAR_DEFAUT[code], **(self.grades or {}).get(code, {})}

    def coefficient(self, type_cours):
        """Équivalent TD d'une heure (arrêté, art. 3). Un contrôle et une séance mêlant CM, TD et TP : 1 h de TD."""
        c = float({SeanceCours.CM: self.coef_cm, SeanceCours.TP: self.coef_tp}.get(type_cours, 1))
        return 2 / 3 if abs(c - 2 / 3) < 0.001 else c          # 0,667 saisi : exactement 2/3 (3 h de TP = 2 h)


# ------------------------------------------------------------------ messagerie entre collègues (personnel)

def _chemin_piece_jointe(instance, nom):
    from django.utils import timezone
    from django.utils.text import get_valid_filename
    return f"messages/{timezone.now():%Y/%m}/{get_valid_filename(nom)[:120]}"


class Conversation(models.Model):
    """
    Conversation entre collègues du personnel (pas les étudiants, ni les enseignants sans fiche de personnel) : à
    deux, ou en groupe (titre, membres ajoutés par son créateur). Voir pfe/views_messages.py.
    """
    titre = models.CharField('Titre du groupe', max_length=120, blank=True, default='')
    est_groupe = models.BooleanField('Groupe', default=False)
    cree_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                 verbose_name='Créée par')
    date_creation = models.DateTimeField('Créée le', auto_now_add=True)
    derniere_activite = models.DateTimeField('Dernier message', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Conversation'
        ordering = ['-derniere_activite']

    def __str__(self):
        return self.titre or f"Conversation {self.pk}"


class Participation(models.Model):
    """Membre d'une conversation. Pour les coches (comme WhatsApp) : « dernier reçu » (il a ouvert GePed depuis) et
    « dernier lu » (il a ouvert la conversation) ; « dernier lu » sert aussi aux non-lus."""
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='participations')
    utilisateur = models.ForeignKey(User, on_delete=models.CASCADE, related_name='participations_messages')
    ajoute_le = models.DateTimeField(auto_now_add=True)
    dernier_recu = models.PositiveBigIntegerField('Dernier message reçu (id)', default=0)
    dernier_lu = models.PositiveBigIntegerField('Dernier message lu (id)', default=0)

    class Meta:
        verbose_name = 'Membre de conversation'
        constraints = [models.UniqueConstraint(fields=['conversation', 'utilisateur'], name='participation_unique')]


class MessageCollegue(models.Model):
    """Message d'une conversation : texte et / ou pièce jointe (stockage privé, téléchargée par ses seuls membres)."""
    conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
    auteur = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='messages_collegues')
    texte = models.TextField('Message', blank=True, default='')
    fichier = models.FileField('Pièce jointe', upload_to=_chemin_piece_jointe, storage=stockage_prive, blank=True)
    nom_fichier = models.CharField('Nom du fichier', max_length=200, blank=True, default='')
    taille = models.PositiveIntegerField('Taille (octets)', default=0)
    date = models.DateTimeField('Envoyé le', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Message entre collègues'
        ordering = ['pk']

    def __str__(self):
        return f"{self.auteur} · {self.date:%d/%m/%Y %H:%M}"

    @property
    def extension(self):
        return self.nom_fichier.rsplit('.', 1)[-1].lower() if '.' in self.nom_fichier else ''


class SignalementBourse(models.Model):
    """Problème de bourse signalé par un étudiant sur la page publique (sans compte : INE + matricule)."""
    PROBLEMES = [
        ('non_admissible', 'Message « Non admissible » reçu'),
        ('a_payer', 'Message « À payer » reçu, mais rien reçu'),
        ('rien_recu', 'Aucun lien ni SMS reçu'),
        ('erreur_telephone', 'Erreur sur le numéro de téléphone'),
        ('changement_telephone', 'Changement de numéro de téléphone'),
        ('activation', "Problème d'activation du compte"),
        ('inscription', 'Inscription non validée'),
        ('redoublant', 'Redoublant'),
        ('biometrie', 'Biométrie (enrôlement) non faite ou non prise en compte'),
        ('identite', "Erreur sur l'identité (nom, prénom, INE)"),
        ('reorientation', 'Réorientation ou changement de programme'),
        ('mobile_money', 'Compte Mobile Money inactif ou au nom d’une autre personne'),
        ('montant', 'Montant reçu incomplet'),
        ('autre', 'Autre problème'),
    ]
    PROBLEMES_TELEPHONE = ('erreur_telephone', 'changement_telephone')
    NOUVEAU, EN_COURS, REGLE = 'nouveau', 'en_cours', 'regle'
    STATUTS = [(NOUVEAU, 'Nouveau'), (EN_COURS, 'En cours'), (REGLE, 'Réglé')]

    etudiant = models.ForeignKey(Etudiant, on_delete=models.CASCADE, related_name='signalements_bourse',
                                 verbose_name="Étudiant")
    probleme = models.CharField('Problème', max_length=30, choices=PROBLEMES)
    telephone = models.CharField('Téléphone', max_length=25)
    nouveau_telephone = models.CharField('Nouveau numéro', max_length=25, blank=True, default='')
    biometrie = models.BooleanField('Biométrie faite', default=False)
    message_recu = models.BooleanField('Message reçu', default=False)
    message_texte = models.TextField('Message reçu (texte)', blank=True, default='')
    description = models.TextField('Description', blank=True, default='')
    statut = models.CharField('Suivi', max_length=10, choices=STATUTS, default=NOUVEAU)
    note_scolarite = models.CharField('Note de la scolarité', max_length=255, blank=True, default='')
    traite_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # jour de la demande : la scolarité traite les demandes par jour (page publique : le jour de l'envoi ;
    # import : la date choisie, celle du fichier)
    date_demande = models.DateField('Date de la demande', default=timezone.localdate, db_index=True)
    cree_le = models.DateTimeField('Signalé le', auto_now_add=True)
    modifie_le = models.DateTimeField('Mis à jour le', auto_now=True)

    class Meta:
        ordering = ['-date_demande', '-modifie_le']
        verbose_name = 'Signalement de bourse'
        verbose_name_plural = 'Signalements de bourse'

    def __str__(self):
        return f"{self.etudiant} · {self.get_probleme_display()}"


class ReglageBourses(models.Model):
    """Ouverture du lien public de signalement des problèmes de bourse (une seule ligne)."""
    lien_ouvert = models.BooleanField('Lien public ouvert', default=True)
    modifie_par = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
                                    verbose_name='Modifié par')
    modifie_le = models.DateTimeField('Modifié le', auto_now=True)

    class Meta:
        verbose_name = 'Réglage des bourses'
        verbose_name_plural = 'Réglages des bourses'

    def __str__(self):
        return 'Lien des bourses ouvert' if self.lien_ouvert else 'Lien des bourses fermé'

    @classmethod
    def actuel(cls):
        return cls.objects.get_or_create(pk=1)[0]
