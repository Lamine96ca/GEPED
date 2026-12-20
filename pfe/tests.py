import io
import os
import re
from pathlib import Path as pathlib_path
from urllib.parse import quote

import openpyxl
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .importer import importer_etudiants
from .models import Etudiant, Inscription, Licence, Personnel, Promotion, Promotion_Licence_Session, Service, Session


def fichier_xlsx(lignes, nom='import.xlsx'):
    wb = openpyxl.Workbook()
    for l in lignes:
        wb.active.append(l)
    flux = io.BytesIO()
    wb.save(flux)
    return SimpleUploadedFile(nom, flux.getvalue())


def photo_jpeg(nom='moi.jpg'):
    """Photo d'identité JPEG valide (espace étudiant : la photo est obligatoire)."""
    from PIL import Image
    flux = io.BytesIO()
    Image.new('RGB', (600, 800), (180, 150, 120)).save(flux, 'JPEG')
    return SimpleUploadedFile(nom, flux.getvalue(), 'image/jpeg')


def signer(vide=False):
    """Certification + signature dessinée (data URL PNG, comme le cadre de signature de l'espace)."""
    import base64
    from PIL import Image, ImageDraw
    img = Image.new('RGBA', (600, 180), (255, 255, 255, 0))
    if not vide:
        d = ImageDraw.Draw(img)
        d.line([(40, 120), (120, 40), (200, 130), (300, 50), (420, 120), (540, 60)], fill=(17, 24, 39, 255), width=5)
    flux = io.BytesIO()
    img.save(flux, 'PNG')
    return {'certifie': 'on', 'signature': 'data:image/png;base64,' + base64.b64encode(flux.getvalue()).decode()}


class GpedTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.session = Session.objects.create(annee='2025-2026', en_cours=True)
        cls.licence = Licence.objects.create(nom='Licence 1')
        cls.scol = Service.objects.create(nom='Scolarité', code='SCOL')
        cls.dep = Service.objects.create(nom='Département', code='DEP')
        cls.info = Service.objects.create(nom='Informatique', code='INFO', programme=True)
        cls.gc = Service.objects.create(nom='Génie civil', code='GC', programme=True)
        for i, (login, service) in enumerate([('scol', cls.scol), ('dep', cls.dep), ('info', cls.info)]):
            u = User.objects.create_user(login, password='x')
            p = Personnel.objects.create(utilisateur=u, prenom=login, nom='T', telephone=str(i),
                                         email=f'{login}@t.local', fonc='Agent')
            p.service.add(service)
        User.objects.create_user('sans_service', password='x')
        for k, prog in enumerate([cls.info, cls.info, cls.gc]):
            e = Etudiant.objects.create(matricule=f'M{k}', prenom='P', nom=f'N{k}', email=f'e{k}@t.local')
            Inscription.objects.create(etudiant=e, session=cls.session, licence=cls.licence, filiere=prog)

        # Parcours des promotions (Promotion_Licence_Session)
        cls.s2324 = Session.objects.create(annee='2023-2024')
        cls.s2425 = Session.objects.create(annee='2024-2025')
        cls.l2 = Licence.objects.create(nom='Licence 2')
        cls.l3 = Licence.objects.create(nom='Licence 3')
        cls.p18 = Promotion.objects.create(nom='P18')      # 3 niveaux
        cls.p20 = Promotion.objects.create(nom='P20')      # 1 niveau
        Promotion.objects.create(nom='P21')                # aucun niveau défini
        for promo, lic, ses in [(cls.p18, cls.licence, cls.s2324), (cls.p18, cls.l2, cls.s2425),
                                (cls.p18, cls.l3, cls.session), (cls.p20, cls.licence, cls.session)]:
            Promotion_Licence_Session.objects.create(promotion=promo, licence=lic, session=ses)

    def connecter(self, login):
        self.client.login(username=login, password='x')

    def donnees(self, **params):
        return self.client.get(reverse('etudiants_donnees'), params).json()

    def test_perimetre_par_role(self):
        self.connecter('scol')
        self.assertEqual(self.donnees()['total'], 3)
        self.connecter('dep')
        self.assertEqual(self.donnees()['total'], 3)
        self.connecter('info')
        self.assertEqual(self.donnees()['total'], 2)
        # un programme ne peut pas élargir son périmètre via les filtres
        self.assertEqual(self.donnees(programme=self.gc.id)['total'], 0)

    def test_guide_du_directeur_de_master(self):
        """Le directeur d'un Master a son guide ; les autres directeurs de programme gardent le leur."""
        from .guides import public_du_profil
        from .models import GuideUtilisation
        from .roles import _calculer_profil
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        p = Personnel.objects.create(utilisateur=User.objects.create_user('directeur', password='x'), prenom='Awa',
                                     nom='Bah', telephone='901', email='dir@t.local', fonc='Directeur', chef=True)
        p.service.add(master)
        self.assertEqual(public_du_profil(_calculer_profil(p.utilisateur)), GuideUtilisation.MASTER)
        self.assertEqual(public_du_profil(_calculer_profil(User.objects.get(username='info'))),
                         GuideUtilisation.DIRECTEUR)

    def test_recherche_des_fonctionnalites_selon_les_droits(self):
        """Chacun ne trouve que ce qu'il peut ouvrir : tout ce qui est proposé s'ouvre, le reste est refusé."""
        from .fonctionnalites import CATALOGUE
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        p = Personnel.objects.create(utilisateur=User.objects.create_user('directeur', password='x'), prenom='Awa',
                                     nom='Bah', telephone='901', email='dir@t.local', fonc='Directeur', chef=True)
        p.service.add(master)
        User.objects.create_superuser('admin', password='x')
        tous = {reverse(nom, args=args) for _, _, _, _, nom, args, _, _ in CATALOGUE} - {reverse('espace_accueil')}
        attendus = {
            'scol': ({"Importer une liste d'étudiants", 'Ouvrir ou fermer les inscriptions en ligne', 'Relevés de notes',
                      "Attestation d'inscription", 'Saisie des notes'}, {'Personnel', 'Sessions (années académiques)'}),
            'dep': ({'Liste des étudiants', 'Matières', 'Statistiques', 'Mon compte'},
                    {'Relevés de notes', "Attestation d'inscription", 'Saisie des notes', 'Demandes en ligne'}),
            'info': ({'Saisie des notes', 'Résultats et délibérations', 'Liste des soutenances'},
                     {'Relevés de notes', "Attestation de niveau", 'Inscrire un étudiant', 'Demandes en ligne'}),
            'directeur': ({'Relevés de notes', "Attestation d'inscription", 'Demandes en ligne', 'Inscrire un étudiant'},
                          {"Importer une liste d'étudiants", 'Ouvrir ou fermer les inscriptions en ligne', 'Personnel'}),
            'admin': ({'Personnel', 'Sessions (années académiques)', "Réglages d'affichage", 'Espace administration'},
                      set()),
        }
        for login, (oui, non) in attendus.items():
            self.connecter(login)
            r = self.client.get(reverse('tableau_de_bord'))
            self.assertContains(r, 'id="rf-catalogue"')
            fonctions = r.context['fonctionnalites']
            titres = {f['t'] for f in fonctions}
            self.assertLessEqual(oui, titres, login)
            self.assertFalse(non & titres, login)
            for f in fonctions:
                self.assertEqual(self.client.get(f['u']).status_code, 200, (login, f['t']))
            for url in tous - {f['u'] for f in fonctions}:
                self.assertIn(self.client.get(url).status_code, (302, 403), (login, url))
        # Pas connecté : ni champ ni catalogue
        self.client.logout()
        self.assertNotContains(self.client.get(reverse('login')), 'rf-catalogue')

    def test_scolarite_reconnue_par_son_nom(self):
        """« Service Scolarité » (code 0000, comme dans la base de l'IST) donne le rôle scolarité."""
        svc = Service.objects.create(nom='Service Scolarité', code='0000')
        u = User.objects.create_user('sc_nom', password='x')
        Personnel.objects.create(utilisateur=u, prenom='S', nom='C', telephone='99', email='sc@t.local',
                                 fonc='Agent').service.add(svc)
        self.connecter('sc_nom')
        self.assertEqual(self.client.get(reverse('importer')).status_code, 200)
        # un autre service au code 0000 reste un simple service
        dg = Service.objects.create(nom='Direction Générale', code='0000')
        u2 = User.objects.create_user('dg', password='x')
        Personnel.objects.create(utilisateur=u2, prenom='D', nom='G', telephone='98', email='dg@t.local',
                                 fonc='Agent').service.add(dg)
        self.connecter('dg')
        self.assertEqual(self.client.get(reverse('importer')).status_code, 403)
        self.assertEqual(self.client.get(reverse('etudiants_liste')).status_code, 200)

    def test_attestations_sans_image_de_signature(self):
        """Serveur où l'image de signature (hors Git) n'a pas encore été copiée : les PDF s'impriment quand même."""
        import datetime
        import shutil
        import tempfile
        from django.conf import settings
        from django.test import override_settings
        from .attestations import pdf_attestation, signature_disponible
        from .models import Attestation
        dossier = pathlib_path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dossier, True)
        for image in settings.GPED_ATTESTATION['dossier_images'].glob('*.png'):
            if image.name != 'signature_scolarite.png':
                shutil.copy(image, dossier / image.name)
        e = Etudiant.objects.get(matricule='M0')
        with override_settings(GPED_ATTESTATION={**settings.GPED_ATTESTATION, 'dossier_images': dossier}):
            self.assertFalse(signature_disponible())
            for type_ in (Attestation.ORIENTATION, Attestation.INSCRIPTION, Attestation.NIVEAU, Attestation.FIN_ETUDES):
                a = Attestation(num_ref='0001/ISTM/SC/26', type=type_, etudiant=e, licence=self.licence,
                                session=self.session, filiere=self.info, cycle='Licence')
                a.date_delivrance = datetime.date(2026, 10, 22)
                pdf = pdf_attestation(a, 'https://exemple/v/abc', cachet_signature=True)
                self.assertEqual(pdf[:4], b'%PDF', type_)

    def test_attestation_inscription_titre_numero_et_pdf(self):
        from pfe.attestations import contenu_inscription, titre_inscription
        from .models import Attestation, Semestre
        Semestre.objects.create(nom='Semestre 3', abrege='S3', licence=self.l2)
        Semestre.objects.create(nom='Semestre 4', abrege='S4', licence=self.l2)
        # Titre selon le niveau
        self.assertEqual(titre_inscription(self.licence), "ATTESTATION D'INSCRIPTION")          # Licence 1
        self.assertEqual(titre_inscription(Licence(nom='1ère Année')), "ATTESTATION D'INSCRIPTION")
        self.assertEqual(titre_inscription(Licence(nom='M1')), "ATTESTATION D'INSCRIPTION")
        self.assertEqual(titre_inscription(self.l2), "ATTESTATION DE REINSCRIPTION")

        e = Etudiant.objects.get(matricule='M0')
        insc_l2 = Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info)
        insc_l1 = Inscription.objects.get(etudiant=e, licence=self.licence)
        self.connecter('scol')

        url = reverse('attestations_type', args=['inscription'])

        # Formulaire « Enregistrer » : matricule + licence ; session et programme viennent de l'inscription
        r = self.client.get(url, {'matricule': 'M0', 'licence': self.l2.pk})
        self.assertContains(r, 'Enregistrer')
        self.assertContains(r, 'value="M0"')
        r = self.client.post(url, {'matricule': 'm0', 'licence': self.l2.pk})
        a1 = Attestation.objects.get()
        self.assertRedirects(r, f'{url}?imprimer={a1.pk}', fetch_redirect_response=False)
        self.assertEqual((a1.type, a1.etudiant, a1.session, a1.filiere, a1.licence),
                         (Attestation.INSCRIPTION, e, self.s2425, self.info, self.l2))
        self.assertEqual(a1.session_actuelle, self.session)
        self.assertTrue(a1.num_ref.startswith('0001/IST/SS/'))
        self.assertContains(self.client.get(f'{url}?imprimer={a1.pk}'), 'prête')
        # Les anciens numéros « SC » (avant le passage à « SS ») comptent toujours : la suite continue
        from django.utils import timezone
        an = str(timezone.localdate().year)[-2:]
        Attestation.objects.filter(pk=a1.pk).update(num_ref=f'0007/ISTM/SC/{an}')
        self.assertEqual(Attestation.prochaine_reference(Attestation.INSCRIPTION), f'0008/IST/SS/{an}')
        Attestation.objects.filter(pk=a1.pk).update(num_ref=a1.num_ref)
        r = self.client.get(reverse('attestation_pdf', args=[a1.pk]))
        self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'))

        # Doublon refusé (même étudiant, licence, session) ; erreurs claires
        r = self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk})
        self.assertContains(r, 'existe déjà')
        self.assertContains(self.client.post(url, {'matricule': 'XXX', 'licence': self.l2.pk}), 'Aucun étudiant')
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'licence': self.l3.pk}), "aucune inscription")
        self.assertEqual(Attestation.objects.count(), 1)

        # Deuxième attestation : n° suivant
        self.client.post(url, {'matricule': 'M0', 'licence': self.licence.pk})
        a2 = Attestation.objects.order_by('id').last()
        self.assertEqual(a2.num_ref[:4], '0002')

        # Modification : le n° ne change pas, session/programme recalculés
        r = self.client.post(f'{url}?modifier={a2.pk}', {'matricule': 'M1', 'licence': self.licence.pk})
        a2.refresh_from_db()
        self.assertEqual((a2.num_ref[:4], a2.etudiant.matricule), ('0002', 'M1'))

        # Suppression de la DERNIÈRE attestation : son n° n'est pas réattribué
        self.client.post(reverse('attestation_supprimer', args=[a2.pk]))
        self.assertEqual(Attestation.objects.count(), 1)
        self.assertEqual(Attestation.prochaine_reference()[:4], '0003')

        # Le n° suit le plus grand numéro de l'année, tous types confondus (jamais réutilisé)
        Attestation.objects.create(type=Attestation.NIVEAU, etudiant=e)                    # 0003
        Attestation.objects.create(type=Attestation.NIVEAU, etudiant=e)                    # 0004
        Attestation.objects.filter(num_ref__startswith='0004').delete()
        self.assertEqual(Attestation.prochaine_reference()[:4], '0005')

        # Contenu : semestres et année, programme, session
        titre, (texte, _) = contenu_inscription(a1)
        self.assertEqual(titre, 'ATTESTATION DE REINSCRIPTION')
        for attendu in ('<b>Semestres S3 et S4</b> (Licence 2)', 'Matricule : <b>M0</b>, INE : <b>—</b>,',
                        'Programme <b>Informatique</b>', '<b>2024-2025</b>'):
            self.assertIn(attendu, texte)
        # Niveau réel, tel qu'enregistré (jamais converti en « 4ème Année »)
        from .attestations import niveau_reel
        self.assertEqual(niveau_reel(Licence(nom='LICENCE 4')), 'LICENCE 4')
        self.assertEqual(niveau_reel(Licence(nom=' 1ère  Année ')), '1ère Année')

        # Réservé à la scolarité ; liste et recherche
        r = self.client.get(reverse('attestations'), {'etudiant': 'M0'})
        self.assertContains(r, a1.num_ref)
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('attestations')).status_code, 403)
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[a1.pk])).status_code, 403)

    def test_attestation_inscription_session_du_redoublant(self):
        """Session vide : la dernière inscription au niveau ; une autre session au choix pour un redoublant."""
        from .models import Attestation
        e = Etudiant.objects.get(matricule='M0')
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info)
        Inscription.objects.create(etudiant=e, session=self.session, licence=self.l2, filiere=self.info)
        self.connecter('scol')
        url = reverse('attestations_type', args=['inscription'])
        self.assertContains(self.client.get(url), '>La dernière<')
        # « Choisir » dans la recherche reprend la session de la ligne ; le formulaire la présélectionne
        self.assertContains(self.client.get(url, {'etudiant': 'M0'}), f'&annee={self.s2425.pk}')
        r = self.client.get(url, {'matricule': 'M0', 'licence': self.l2.pk, 'annee': self.s2425.pk})
        self.assertContains(r, f'<option value="{self.s2425.pk}" selected>')
        # Par défaut : la dernière session
        self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk, 'session': ''})
        self.assertEqual(Attestation.objects.get().session, self.session)
        # Redoublant : l'attestation de l'année précédente dans le même niveau
        self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk, 'session': self.s2425.pk})
        self.assertEqual(sorted(a.session.annee for a in Attestation.objects.all()), ['2024-2025', '2025-2026'])
        # Session sans inscription à ce niveau : refus, avec les années où il est inscrit
        r = self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk, 'session': self.s2324.pk})
        self.assertContains(r, "pas inscrit(e) en Licence 2 pour 2023-2024")
        self.assertContains(r, '2025-2026, 2024-2025')
        self.assertEqual(Attestation.objects.count(), 2)

    def test_attestation_orientation(self):
        from pfe.attestations import contenu_orientation
        from .models import Attestation
        e = Etudiant.objects.get(matricule='M0')
        Etudiant.objects.filter(pk=e.pk).update(ine='INE1', pvbac='303462', option_de_bac='Sciences mathématiques',
                                                centre_de_bac='GSP LE MERITE', annee_orientation='2023')
        Inscription.objects.create(etudiant=e, session=self.s2324, licence=self.l2, filiere=self.gc)  # plus ancienne
        self.connecter('scol')
        url = reverse('attestations_type', args=['orientation'])

        # Une inscription d'abord : la numérotation est continue entre les types
        self.client.post(reverse('attestations_type', args=['inscription']), {'matricule': 'M1', 'licence': self.licence.pk})

        r = self.client.get(url)
        self.assertContains(r, 'Enregistrer')
        self.assertContains(r, '0002/IST/DG/')                       # n° suivant, suffixe DG
        r = self.client.post(url, {'matricule': 'M0'})
        a = Attestation.objects.get(type=Attestation.ORIENTATION)
        self.assertRedirects(r, f'{url}?imprimer={a.pk}', fetch_redirect_response=False)
        self.assertTrue(a.num_ref.startswith('0002/IST/DG/'))
        # Département = programme de la DERNIÈRE inscription (2025-2026, Informatique)
        self.assertEqual((a.filiere, a.session, a.licence), (self.info, self.session, self.licence))

        titre, (texte, _), _style = contenu_orientation(a)
        self.assertEqual(titre[0][:30], 'ATTESTATION DE REUSSITE A LA S')
        for attendu in ('INE : <b>INE1</b>', 'PV Bac Unique : <b>303462</b>', 'Profil : <b>Sciences mathématiques</b>',
                        'Centre : <b>GSP LE MERITE</b>', 'Session : <b>2023</b>', 'Département : <b>Informatique</b>'):
            self.assertIn(attendu, texte)
        r = self.client.get(reverse('attestation_pdf', args=[a.pk]))
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

        # Une seule par étudiant ; fiche incomplète -> avertissement, « — » à l'impression
        self.assertContains(self.client.post(url, {'matricule': 'M0'}), "déjà une attestation d&#x27;orientation")
        r = self.client.post(url, {'matricule': 'M2'}, follow=True)
        self.assertContains(r, 'Informations absentes')
        self.assertEqual(Attestation.objects.filter(type=Attestation.ORIENTATION).count(), 2)

    def test_attestation_niveau(self):
        from pfe.attestations import contenu_niveau
        from .models import Attestation, Semestre
        Semestre.objects.create(nom='Semestre 3', abrege='S3', licence=self.l2)
        Semestre.objects.create(nom='Semestre 4', abrege='S4', licence=self.l2)
        e = Etudiant.objects.get(matricule='M0')
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info)
        self.connecter('scol')
        url = reverse('attestations_type', args=['niveau'])

        # Inscription puis niveau pour la même année : autorisé (types différents), n° continus
        self.client.post(reverse('attestations_type', args=['inscription']), {'matricule': 'M0', 'licence': self.l2.pk})
        self.assertContains(self.client.get(url), 'Enregistrer')
        # Pas d'attestation de niveau sans matières, ni tant qu'une matière du niveau n'est pas validée
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk}),
                            'Aucune matière n&#x27;est enregistrée pour Licence 2 (2024-2025)')
        from .models import Matiere, Note
        s3 = Semestre.objects.get(abrege='S3', licence=self.l2)
        reseaux = Matiere.objects.create(nom='Réseaux', filiere=self.info, semestre=s3, licence=self.l2,
                                         session=self.s2425, credit=6)
        systemes = Matiere.objects.create(nom='Systèmes', filiere=self.info, semestre=s3, licence=self.l2,
                                          session=self.s2425, credit=6)
        notes = {}
        for m, v in ((reseaux, 7), (systemes, 4)):
            notes[m] = Note.objects.create(etudiant=e, matiere=m, moyenne=v, moyenne_deposee=True)
            notes[m].calculer()
            notes[m].save()
        r = self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk})
        self.assertContains(r, 'n&#x27;a pas validé toutes les matières de Licence 2 (2024-2025) : 1 sur 2')
        # Les matières non validées s'affichent avec leurs notes ; les validées n'y sont pas
        self.assertContains(r, '1 matière non validée sur 2')
        self.assertContains(r, 'Systèmes<div class="small text-secondary">S3 · 6 crédits</div>')
        self.assertContains(r, '<td class="text-end fw-bold text-danger">4</td>', html=False)
        self.assertNotContains(r, 'Réseaux<div')
        self.assertContains(r, reverse('etudiant_fiche', args=[Inscription.objects.get(etudiant=e, licence=self.l2).pk]))
        self.assertFalse(Attestation.objects.filter(type=Attestation.NIVEAU).exists())
        notes[systemes].rattrapage = 6
        notes[systemes].calculer()
        notes[systemes].save()
        # Un camarade de la même classe (aucun rang n'est imprimé)
        from .notes import recalculer
        e1 = Etudiant.objects.get(matricule='M1')
        Inscription.objects.create(etudiant=e1, session=self.s2425, licence=self.l2, filiere=self.info)
        for m in (reseaux, systemes):
            n = Note.objects.create(etudiant=e1, matiere=m, moyenne=9, moyenne_deposee=True)
            n.calculer()
            n.save()
        recalculer([e1.pk])
        r = self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk})
        a = Attestation.objects.get(type=Attestation.NIVEAU)
        self.assertRedirects(r, f'{url}?imprimer={a.pk}', fetch_redirect_response=False)
        self.assertTrue(a.num_ref.startswith('0002/IST/SS/'))
        self.assertEqual((a.session, a.filiere, a.licence), (self.s2425, self.info, self.l2))

        titre, (texte, _) = contenu_niveau(a)
        self.assertEqual(titre, 'ATTESTATION DE NIVEAU')
        for attendu in ('Je soussigné, atteste', '<b>P N0</b>', 'Matricule : <b>M0</b>, INE : <b>—</b>,',
                        'Programme : <b>Informatique</b>',
                        'cours théoriques et pratiques des Semestres <b>S3 et S4</b> (Licence 2)', '<b>2024-2025</b>'):
            self.assertIn(attendu, texte)
        # Année écoulée (donc délibérée) : moyenne annuelle et mention figées sur l'attestation, pas de rang
        self.assertEqual((a.moyenne, a.mention), (6.5, 'Assez bien'))
        self.assertIn('<b>2024-2025</b>, avec une moyenne annuelle de <b>6,50/10</b>, mention <b>Assez bien</b>.',
                      texte)
        self.assertNotIn('rang', texte)
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[a.pk])).content[:4], b'%PDF')

        # Doublon de niveau refusé ; page publique de vérification
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk}), 'attestation de niveau existe')
        self.client.logout()
        r = self.client.get(reverse('verifier_document', args=[a.code_verification]))
        self.assertContains(r, 'ATTESTATION DE NIVEAU')
        self.assertContains(r, 'Semestres S3 et S4 (Licence 2)')
        self.assertContains(r, '6,50/10')
        self.assertNotContains(r, 'Rang')

        # Attestation délivrée avant l'ajout du résultat : la commande la complète (simulation d'abord : rien)
        from io import StringIO
        from django.core.management import call_command
        Attestation.objects.filter(pk=a.pk).update(moyenne=None, mention='')
        sortie = StringIO()
        call_command('gped_resultats_attestations', '--simuler', stdout=sortie)
        self.assertIn('1 attestation(s) seraient complétées', sortie.getvalue())
        self.assertIsNone(Attestation.objects.get(pk=a.pk).moyenne)
        call_command('gped_resultats_attestations', stdout=StringIO())
        a.refresh_from_db()
        self.assertEqual((a.moyenne, a.mention), (6.5, 'Assez bien'))

    def test_attestation_fin_etudes_avec_cycle(self):
        from pfe.attestations import contenu_fin_etudes, placer_texte, titre_document
        from .models import Attestation
        e = Etudiant.objects.get(matricule='M0')
        Etudiant.objects.filter(pk=e.pk).update(ine='DIHO0807698329')
        Inscription.objects.filter(etudiant=e).update(cycle='Licence')
        Inscription.objects.create(etudiant=e, session=self.s2324, licence=self.l2, filiere=self.gc, cycle='Licence')
        self.connecter('scol')
        url = reverse('attestations_type', args=['fin-etudes'])
        self.assertContains(self.client.get(url), 'Cycle terminé')

        # Toutes les matières du cycle doivent être validées : d'abord, rien à vérifier
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'cycle': ''}),
                            'Aucune matière n&#x27;est enregistrée pour')
        from .models import Matiere, Note, Semestre
        notes = []
        for k, insc in enumerate(Inscription.objects.filter(etudiant=e).select_related('licence'), start=1):
            sem = Semestre.objects.create(nom=f'Semestre {insc.licence.nom}', abrege=f'SX{k}', licence=insc.licence)
            m = Matiere.objects.create(nom=f'Matière {insc.licence.nom}', filiere=insc.filiere, semestre=sem,
                                       licence=insc.licence, session=insc.session, credit=6)
            n = Note.objects.create(etudiant=e, matiere=m, moyenne=3 if insc.licence == self.l2 else 8,
                                    moyenne_deposee=True)
            n.calculer()
            n.save()
            notes.append(n)
        # Une matière non validée (Licence 2) : refus, avec la matière et sa note
        r = self.client.post(url, {'matricule': 'M0', 'cycle': ''})
        self.assertContains(r, 'n&#x27;a pas validé toutes les matières du cycle Licence : 1 sur 2')
        self.assertContains(r, '1 matière non validée sur 2')
        self.assertContains(r, 'Matière Licence 2<div')
        self.assertNotContains(r, 'Matière Licence 1<div')
        self.assertFalse(Attestation.objects.filter(type=Attestation.FIN_ETUDES).exists())
        for n in notes:
            n.rattrapage = 7
            n.calculer()
            n.save()
        # Toutes les matières validées, mais pas de soutenance validée : refus
        from .models import Soutenance
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'cycle': ''}),
                            'aucune soutenance enregistrée pour le cycle Licence')
        s = Soutenance.objects.create(etudiant=e, cycle='Licence', filiere=self.info, session=self.session,
                                      promotion=self.p18, note=4)
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'cycle': ''}),
                            'n&#x27;est pas validée (note 4/10)')
        s.note = 8
        s.save()

        # Sans choix de cycle : celui de la dernière inscription (Licence 2025-2026, Informatique)
        r = self.client.post(url, {'matricule': 'M0', 'cycle': ''})
        a = Attestation.objects.get(type=Attestation.FIN_ETUDES)
        self.assertRedirects(r, f'{url}?imprimer={a.pk}', fetch_redirect_response=False)
        # Dernière année (2025-2026, en cours) pas encore délibérée : ni moyenne, ni mention, ni rang
        self.assertIsNone(a.moyenne)
        self.assertIn('2025-2026) n&#x27;est pas encore délibérée',
                      self.client.get(f'{url}?imprimer={a.pk}').content.decode())
        self.assertEqual((a.cycle, a.filiere, a.session), ('Licence', self.info, self.session))
        self.assertTrue(a.num_ref.startswith('0001/IST/SS/'))

        titre, (texte, fin) = contenu_fin_etudes(a)
        self.assertEqual(titre, "ATTESTATION DE FIN D'ETUDES SUPERIEURES")
        for attendu in ('M ou Mme', '<b>P N0</b>', 'INE : <b>DIHO0807698329</b>', 'Programme <b>Informatique</b>',
                        'pratiques du <b>Premier cycle LMD (Licence)</b> de notre institution'):
            self.assertIn(attendu, texte)
        self.assertEqual(titre_document(a), "ATTESTATION DE FIN D'ETUDES SUPERIEURES (Premier cycle LMD)")
        self.assertIn('de notre institution.', texte)
        # Une fois la dernière année délibérée : moyenne générale du cycle et mention
        from pfe.attestations import figer_resultat
        from .models import Deliberation
        for m in Matiere.objects.filter(filiere=a.filiere, session=a.session, licence=a.licence):
            Deliberation.objects.create(filiere=m.filiere, session=m.session, semestre=m.semestre)
        self.assertEqual(figer_resultat(a), '')
        a.save()
        self.assertEqual((a.moyenne, a.mention), (8.0, 'Très bien'))
        self.assertIn('de notre institution, avec une moyenne générale de <b>8,00/10</b>, mention <b>Très bien</b>.',
                      contenu_fin_etudes(a)[1][0])
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[a.pk])).content[:4], b'%PDF')

        # Un seul par cycle ; un autre cycle sans inscription est refusé
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'cycle': 'Licence'}), 'déjà une attestation de fin')
        self.assertContains(self.client.post(url, {'matricule': 'M0', 'cycle': 'Master'}), 'aucune inscription en Master')
        # Cycle absent de l'inscription et non choisi : on demande de le préciser
        self.assertContains(self.client.post(url, {'matricule': 'M1', 'cycle': ''}), "Le cycle n&#x27;est pas renseigné")

        # Page publique : cycle validé
        self.client.logout()
        r = self.client.get(reverse('verifier_document', args=[a.code_verification]))
        self.assertContains(r, 'Premier cycle LMD (Licence)')
        self.assertContains(r, 'DIHO0807698329')

    def test_commande_annuler_import_p10_2022(self):
        """Notes S6 de la P10 importées par erreur en 2022 - 2023 : la commande retire ces notes et inscriptions."""
        import datetime
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from .models import Matiere, Note, Promotion, Semestre
        gi = Service.objects.create(nom='Génie informatique', code='04', programme=True)
        p10, p15 = Promotion.objects.create(nom='P10'), Promotion.objects.create(nom='P15')
        s1617, s2223 = Session.objects.create(annee='2016 - 2017'), Session.objects.create(annee='2022 - 2023')
        ancien, vrai_p15 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        Inscription.objects.create(etudiant=ancien, session=s1617, licence=self.l3, filiere=gi, promotion=p10)
        fausse = Inscription.objects.create(etudiant=ancien, session=s2223, licence=self.l3, filiere=gi, promotion=p15)
        vraie = Inscription.objects.create(etudiant=vrai_p15, session=s2223, licence=self.l3, filiere=gi, promotion=p15)
        Inscription.objects.filter(pk__in=[fausse.pk, vraie.pk]).update(date_inscription=datetime.date(2026, 10, 26))
        sem = Semestre.objects.create(nom='Semestre 6', abrege='S6X', licence=self.l3)
        m = Matiere.objects.create(nom='Windev', filiere=gi, semestre=sem, licence=self.l3, session=s2223, credit=6)
        for e in (ancien, vrai_p15):
            Note.objects.create(etudiant=e, matiere=m, moyenne=7, moyenne_deposee=True)
        le_26 = datetime.datetime(2026, 10, 26, 23, 42, tzinfo=datetime.timezone.utc)
        Note.objects.update(date_maj=le_26)

        def lancer(*options):
            sortie = StringIO()
            call_command('gped_annuler_import_p10_2022', *options, stdout=sortie)
            return sortie.getvalue()
        # Simulation : rien ne change
        self.assertIn('1 inscription(s) LICENCE 3 2022 - 2023 et 1 note(s) à supprimer', lancer('--simuler'))
        self.assertEqual(Note.objects.count(), 2)
        # Une note modifiée un autre jour : arrêt, rien n'est supprimé
        Note.objects.filter(etudiant=ancien).update(date_maj=le_26 + datetime.timedelta(days=6))
        with self.assertRaises(CommandError):
            lancer()
        self.assertTrue(Inscription.objects.filter(pk=fausse.pk).exists())
        Note.objects.filter(etudiant=ancien).update(date_maj=le_26)
        # Correction : seule l'inscription et la note de l'ancien P10 disparaissent ; le vrai P15 est intact
        self.assertIn('Supprimé : 1 note(s) et 1 inscription(s)', lancer())
        self.assertFalse(Inscription.objects.filter(pk=fausse.pk).exists())
        self.assertTrue(Inscription.objects.filter(pk=vraie.pk).exists())
        self.assertEqual(list(Note.objects.values_list('etudiant__matricule', flat=True)), ['M1'])
        self.assertIn('Rien à corriger', lancer())

    def test_recherche_dans_les_messages(self):
        """Recherche (comme WhatsApp) : texte des messages, fichiers, nom ; dans ses conversations seulement."""
        from .models import Conversation, MessageCollegue, Participation
        from .views_messages import NB_MESSAGES
        scol, info, dep = (User.objects.get(username=x) for x in ('scol', 'info', 'dep'))
        c = Conversation.objects.create(est_groupe=False)
        Participation.objects.bulk_create([Participation(conversation=c, utilisateur=u) for u in (scol, info)])
        autre = Conversation.objects.create(est_groupe=False)                     # conversation sans la scolarité
        Participation.objects.bulk_create([Participation(conversation=autre, utilisateur=u) for u in (info, dep)])
        ancien = MessageCollegue.objects.create(conversation=c, auteur=info, texte='Le PV de *délibération* du S5 est prêt')
        MessageCollegue.objects.create(conversation=c, auteur=scol, texte='', nom_fichier='Notes_S5_EXEMPLE.xlsx', taille=10)
        MessageCollegue.objects.create(conversation=autre, auteur=info, texte='délibération confidentielle')
        MessageCollegue.objects.bulk_create([MessageCollegue(conversation=c, auteur=info, texte=f'message {i}')
                                             for i in range(NB_MESSAGES + 5)])
        self.connecter('scol')
        r = self.client.get(reverse('messages_liste'), {'q': 'délibération'})
        self.assertEqual([m.pk for m in r.context['trouves']], [ancien.pk])           # pas l'autre conversation
        self.assertContains(r, '<mark>délibération</mark>')
        self.assertNotContains(r, 'confidentielle')
        lien = f"{reverse('conversation', args=[c.pk])}?vers={ancien.pk}#m{ancien.pk}"
        self.assertContains(r, lien)
        self.assertEqual(len(r.context['lignes']), 1)                                  # la conversation reste listée
        r = self.client.get(reverse('messages_liste'), {'q': 'notes_s5'})                # nom d'un fichier joint
        self.assertEqual(len(r.context['trouves']), 1)
        r = self.client.get(reverse('messages_liste'), {'q': 'rien de tel'})
        self.assertContains(r, 'Aucun message ne contient')
        # Limitée à une conversation ; une conversation dont on n'est pas membre est ignorée
        r = self.client.get(reverse('messages_liste'), {'q': 'délibération', 'c': autre.pk})
        self.assertIsNone(r.context['dans'])
        self.assertEqual([m.pk for m in r.context['trouves']], [ancien.pk])
        r = self.client.get(reverse('messages_liste'), {'q': 'message 3', 'c': c.pk})
        self.assertContains(r, 'Recherche limitée à la conversation')
        # « Voir dans la conversation » : un message plus ancien que les 200 derniers est affiché et mis en évidence
        r = self.client.get(reverse('conversation', args=[c.pk]))
        self.assertNotContains(r, f'id="m{ancien.pk}"')
        r = self.client.get(reverse('conversation', args=[c.pk]), {'vers': ancien.pk})
        self.assertContains(r, f'id="m{ancien.pk}"')
        self.assertContains(r, f'data-vers="{ancien.pk}"')
        self.assertContains(r, 'Rechercher dans la conversation')

    def test_messagerie_entre_collegues(self):
        """Conversations du personnel, fichiers privés aux membres, non-lus, groupes, suppression de ses messages."""
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import Conversation, MessageCollegue, Participation
        self.addCleanup(lambda: [m.fichier.delete(save=False) for m in MessageCollegue.objects.exclude(fichier='')])
        scol, info, dep = (User.objects.get(username=x) for x in ('scol', 'info', 'dep'))
        # Pas de messagerie sans fiche de personnel
        self.connecter('sans_service')
        self.assertNotEqual(self.client.get(reverse('messages_liste')).status_code, 200)
        self.assertNotIn('class="bouton-messages', self.client.get(reverse('tableau_de_bord')).content.decode())
        # Bouton flottant d'accès à la messagerie sur les pages du personnel (pas sur la messagerie elle-même)
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('etudiants_liste')), 'class="bouton-messages')
        self.assertNotContains(self.client.get(reverse('messages_liste')), 'class="bouton-messages')
        # La scolarité écrit à un collègue et lui envoie un Excel de notes
        r = self.client.get(reverse('messages_nouvelle'))
        self.assertContains(r, 'info T')
        self.assertNotContains(r, 'scol T</b>')                                    # pas soi-même
        r = self.client.post(reverse('messages_nouvelle'), {'membres': [info.pk]})
        c = Conversation.objects.get()
        self.assertRedirects(r, reverse('conversation', args=[c.pk]))
        self.assertFalse(c.est_groupe)
        # Plus de bouton flottant « Nouvelle conversation » (place laissée au fil) : le bouton du haut de la liste reste
        self.assertNotContains(self.client.get(reverse('conversation', args=[c.pk])), 'bouton-nouvelle-conversation')
        self.assertNotContains(self.client.get(reverse('messages_liste')), 'bouton-nouvelle-conversation')
        self.assertContains(self.client.get(reverse('messages_liste')), 'href="' + reverse('messages_nouvelle') + '"')
        # Rouvrir avec le même collègue : la même conversation
        self.client.post(reverse('messages_nouvelle'), {'membres': [info.pk]})
        self.assertEqual(Conversation.objects.count(), 1)
        excel = SimpleUploadedFile('notes S5.xlsx', b'PK fichier excel', content_type='application/vnd.ms-excel')
        self.client.post(reverse('conversation', args=[c.pk]), {'texte': 'Voici les notes du S5', 'fichier': excel})
        m = MessageCollegue.objects.get()
        self.assertEqual((m.nom_fichier, m.auteur, m.texte), ('notes S5.xlsx', scol, 'Voici les notes du S5'))
        self.assertTrue(m.fichier.name.startswith('messages/'))
        # Type de fichier refusé, message vide refusé
        self.client.post(reverse('conversation', args=[c.pk]), {'fichier': SimpleUploadedFile('virus.exe', b'MZ')})
        self.client.post(reverse('conversation', args=[c.pk]), {'texte': '   '})
        self.assertEqual(MessageCollegue.objects.count(), 1)
        # Plusieurs fichiers en un envoi (comme WhatsApp) : un message par fichier, le texte avec le premier ;
        # un seul fichier refusé et rien ne part
        r = self.client.post(reverse('conversation', args=[c.pk]), {'texte': 'Les deux fiches', 'fichier': [
            SimpleUploadedFile('fiche S5.pdf', b'%PDF-1.4'), SimpleUploadedFile('fiche S6.pdf', b'%PDF-1.4'),
            SimpleUploadedFile('virus.exe', b'MZ')]}, follow=True)
        self.assertContains(r, "« virus.exe » : type de fichier non accepté")
        self.assertEqual(MessageCollegue.objects.count(), 1)
        self.client.post(reverse('conversation', args=[c.pk]), {'texte': 'Les deux fiches', 'fichier': [
            SimpleUploadedFile('fiche S5.pdf', b'%PDF-1.4'), SimpleUploadedFile('fiche S6.pdf', b'%PDF-1.4')]})
        envoyes = list(MessageCollegue.objects.exclude(pk=m.pk).order_by('pk'))
        self.assertEqual([(x.nom_fichier, x.texte) for x in envoyes],
                         [('fiche S5.pdf', 'Les deux fiches'), ('fiche S6.pdf', '')])
        for x in envoyes:
            x.fichier.delete(save=False)
        MessageCollegue.objects.filter(pk__in=[x.pk for x in envoyes]).delete()
        # Coches comme WhatsApp chez l'auteur : ✓ envoyé, puis ✓✓ reçu (le collègue ouvre GePed), ✓✓ bleu lu
        coches = lambda etat: f'moi etat-{etat}" id="m{m.pk}"'                      # noqa: E731
        self.assertContains(self.client.get(reverse('conversation', args=[c.pk])), coches('envoye'))
        # Le destinataire : 1 non lu dans le menu, puis plus rien après lecture ; il télécharge le fichier
        self.connecter('info')
        self.assertContains(self.client.get(reverse('messages_liste')), 'data-compteur-messages>1</span>')
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('conversation', args=[c.pk])), coches('recu'))
        self.connecter('info')
        r = self.client.get(reverse('conversation', args=[c.pk]))
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('conversation', args=[c.pk])), coches('lu'))
        d = self.client.get(reverse('conversation_nouveaux', args=[c.pk]), {'apres': m.pk}).json()
        self.assertEqual((d['recu'], d['lu']), (m.pk, m.pk))
        self.connecter('info')
        self.assertContains(r, 'Voici les notes du S5')
        self.assertContains(r, 'notes S5.xlsx')
        self.assertEqual(self.client.get(reverse('messages_compteur')).json(), {'non_lus': 0})
        r = self.client.get(reverse('message_fichier', args=[m.pk]))
        self.assertEqual(b''.join(r.streaming_content), b'PK fichier excel')
        self.assertIn('attachment', r['Content-Disposition'])
        # Nouveaux messages (actualisation) : ceux après le dernier connu
        # Mise en forme comme WhatsApp ; le HTML saisi reste du texte ; les liens ne sont pas touchés
        self.client.post(reverse('conversation', args=[c.pk]), {
            'texte': '*Notes* du _S5_ ~S6~ `REF-12` <b>x</b>\n- un\nhttps://exemple.org/a_b_c'})
        r = self.client.get(reverse('conversation', args=[c.pk]))
        self.assertContains(r, '<strong>Notes</strong> du <em>S5</em> <s>S6</s> <code>REF-12</code> &lt;b&gt;x&lt;/b&gt;'
                               '<br>• un<br><a href="https://exemple.org/a_b_c"')
        self.assertContains(r, 'data-forme="*"')                                 # la barre de mise en forme
        self.assertContains(self.client.get(reverse('messages_liste')), 'Notes du S5 S6 REF-12')   # aperçu sans marques
        self.client.post(reverse('conversation', args=[c.pk]), {'texte': 'Bien reçu, merci'})
        d = self.client.get(reverse('conversation_nouveaux', args=[c.pk]), {'apres': m.pk}).json()
        self.assertIn('Bien reçu, merci', d['html'])
        # Un collègue qui n'est pas membre : ni la conversation, ni le fichier
        self.connecter('dep')
        self.assertEqual(self.client.get(reverse('conversation', args=[c.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('message_fichier', args=[m.pk])).status_code, 404)
        # On ne supprime que ses propres messages
        self.connecter('info')
        self.assertEqual(self.client.post(reverse('message_supprimer', args=[m.pk])).status_code, 403)
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('conversation_fichiers', args=[c.pk])), 'notes S5.xlsx')
        nom = m.fichier.name
        self.client.post(reverse('message_supprimer', args=[m.pk]))
        self.assertFalse(MessageCollegue.objects.filter(pk=m.pk).exists())
        self.assertFalse(m.fichier.storage.exists(nom))
        # Groupe : un nom obligatoire ; le créateur gère les membres ; quitter transmet la gestion
        self.assertContains(self.client.post(reverse('messages_nouvelle'), {'membres': [info.pk, dep.pk]}),
                            'Donnez un nom au groupe')
        self.client.post(reverse('messages_nouvelle'), {'membres': [info.pk, dep.pk], 'titre': 'Notes S5'})
        g = Conversation.objects.get(est_groupe=True)
        self.assertEqual(set(g.participations.values_list('utilisateur__username', flat=True)), {'scol', 'info', 'dep'})
        self.client.post(reverse('conversation_membres', args=[g.pk]), {'action': 'retirer', 'utilisateur': dep.pk})
        self.assertFalse(Participation.objects.filter(conversation=g, utilisateur=dep).exists())
        self.connecter('info')
        self.assertEqual(self.client.post(reverse('conversation_membres', args=[g.pk]),
                                          {'action': 'ajouter', 'membres': [dep.pk]}).status_code, 403)
        self.connecter('scol')
        self.client.post(reverse('conversation_quitter', args=[g.pk]))
        g.refresh_from_db()
        self.assertEqual(g.cree_par, info)
        # Supprimer le groupe : seul son créateur ; messages et fichiers effacés pour tous
        self.client.post(reverse('messages_nouvelle'), {'membres': [info.pk, dep.pk], 'titre': 'À supprimer'})
        g2 = Conversation.objects.get(titre='À supprimer')
        self.client.post(reverse('conversation', args=[g2.pk]), {
            'texte': 'Fiche', 'fichier': SimpleUploadedFile('fiche.pdf', b'%PDF-1.4', content_type='application/pdf')})
        piece = MessageCollegue.objects.get(conversation=g2)
        self.assertContains(self.client.get(reverse('conversation', args=[g2.pk])), reverse('conversation_supprimer', args=[g2.pk]))
        self.connecter('info')                                        # membre, pas créateur
        self.assertNotContains(self.client.get(reverse('conversation', args=[g2.pk])), 'Supprimer le groupe')
        self.assertEqual(self.client.post(reverse('conversation_supprimer', args=[g2.pk])).status_code, 403)
        self.assertEqual(self.client.post(reverse('conversation_supprimer', args=[c.pk])).status_code, 403)  # à deux
        self.connecter('scol')
        r = self.client.post(reverse('conversation_supprimer', args=[g2.pk]))
        self.assertRedirects(r, reverse('messages_liste'))
        self.assertFalse(Conversation.objects.filter(pk=g2.pk).exists())
        self.assertFalse(MessageCollegue.objects.filter(pk=piece.pk).exists())
        self.assertFalse(piece.fichier.storage.exists(piece.fichier.name))
        # Compte en consultation seule (Direction Générale des Études) : il écrit aussi
        dge = Service.objects.create(nom='Direction Générale Des Etudes', code='0000')
        u = User.objects.create_user('dge_msg', password='x')
        Personnel.objects.create(utilisateur=u, prenom='D', nom='GE', telephone='77', email='dge@t.local',
                                 fonc='Directeur').service.add(dge)
        self.connecter('dge_msg')
        self.client.post(reverse('messages_nouvelle'), {'membres': [scol.pk]})
        c2 = Conversation.objects.get(est_groupe=False, participations__utilisateur=u)
        self.assertEqual(self.client.post(reverse('conversation', args=[c2.pk]), {'texte': 'Bonjour'}).status_code, 302)
        self.assertTrue(MessageCollegue.objects.filter(conversation=c2, texte='Bonjour').exists())


    def test_commande_marquer_redoublants(self):
        """Même niveau et même programme une année plus tard : « Redoublant » ; pas après un congé académique."""
        import datetime
        from io import StringIO
        from django.core.management import call_command
        from .models import CongeAcademique
        Inscription.objects.all().delete()
        e0, e1, e2 = (Etudiant.objects.get(matricule=m) for m in ('M0', 'M1', 'M2'))
        cree = lambda e, s, licence=None, **x: Inscription.objects.create(          # noqa: E731
            etudiant=e, session=s, licence=licence or self.licence, filiere=self.info, **x)
        premiere, reprise = cree(e0, self.s2425), cree(e0, self.session)         # redouble la Licence 1
        suivante = cree(e1, self.s2425)
        cree(e1, self.session, licence=self.l2)                                  # passe en Licence 2 : rien
        en_conge, apres_conge = cree(e2, self.s2425), cree(e2, self.session)     # reprise après un congé : rien
        CongeAcademique.objects.create(inscription=en_conge, date_debut=datetime.date(2024, 11, 1))
        autre = Inscription.objects.create(etudiant=e1, session=self.session, licence=self.licence, filiere=self.gc)

        def lancer(*options):
            sortie = StringIO()
            call_command('gped_marquer_redoublants', *options, stdout=sortie)
            return sortie.getvalue()
        self.assertIn('1 inscription(s) à marquer', lancer('--simuler'))
        self.assertFalse(Inscription.objects.get(pk=reprise.pk).redouble)
        self.assertIn('Fait : 1 inscription(s)', lancer())
        etats = {i.pk: i.redouble for i in Inscription.objects.all()}
        self.assertEqual((etats[premiere.pk], etats[reprise.pk], etats[suivante.pk], etats[apres_conge.pk],
                          etats[autre.pk]), (False, True, False, False, False))   # autre programme : pas un redoublement
        self.assertIn('0 inscription(s) à marquer', lancer())


    def test_commande_stage_vers_soutenance(self):
        """Matière « STAGE » d'un programme : ses notes deviennent des soutenances, la matière est retirée."""
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from .models import Matiere, Note, Resultat, Semestre, Soutenance
        Service.objects.filter(pk=self.info.pk).update(code='99')
        Inscription.objects.filter(filiere=self.info).update(cycle='Licence', promotion=self.p18)
        sem = Semestre.objects.create(nom='SEMESTRE 8', abrege='S8X', licence=self.licence)
        stage = Matiere.objects.create(nom='Stage ', filiere=self.info, semestre=sem, licence=self.licence,
                                       session=self.session, credit=6)
        python = Matiere.objects.create(nom='Python', filiere=self.info, semestre=sem, licence=self.licence,
                                        session=self.session, credit=6)
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        for e, v in ((e0, 8.5), (e1, 7)):
            Note.objects.create(etudiant=e, matiere=stage, moyenne=v, moyenne_deposee=True)
            Note.objects.create(etudiant=e, matiere=python, moyenne=6, moyenne_deposee=True)

        def lancer(*options):
            sortie = StringIO()
            call_command('gped_stage_vers_soutenance', '--programme', '99', *options, stdout=sortie)
            return sortie.getvalue()
        self.assertIn('2 soutenance(s) à créer (0 sans note), 2 note(s) et 1 matière(s)', lancer('--simuler'))
        self.assertTrue(Matiere.objects.filter(pk=stage.pk).exists())
        # Déjà une soutenance dans ce cycle : arrêt, rien n'est changé
        deja = Soutenance.objects.create(etudiant=e1, cycle='Licence', filiere=self.info, session=self.session,
                                         promotion=self.p18, note=5)
        with self.assertRaises(CommandError):
            lancer()
        self.assertEqual(Note.objects.filter(matiere=stage).count(), 2)
        deja.delete()
        self.assertIn('Fait : 2 soutenance(s) créée(s)', lancer())
        self.assertFalse(Matiere.objects.filter(pk=stage.pk).exists())
        self.assertEqual(Note.objects.filter(matiere=python).count(), 2)          # les autres matières restent
        s = Soutenance.objects.get(etudiant=e0)
        self.assertEqual((s.note_finale, s.session, s.promotion, s.cycle, s.verrouillee),
                         (8.5, self.session, self.p18, 'Licence', True))
        # Le semestre 8 ne compte plus le stage ; la soutenance entre dans la moyenne générale
        self.assertEqual(Resultat.objects.get(etudiant=e0, niveau=Resultat.SEMESTRE, semestre=sem).moyenne, 6)
        self.assertEqual(Resultat.objects.get(etudiant=e0, niveau=Resultat.CYCLE).soutenance, 8.5)
        self.assertIn('Rien à faire', lancer())


    def test_commande_supprimer_fiches_fausses(self):
        """Fiches créées par erreur à la reprise (matricule négatif, ligne d'en-tête) : supprimées si rien n'en dépend."""
        from io import StringIO
        from django.core.management import call_command
        from django.core.management.base import CommandError
        from .models import Matiere, Note, Semestre
        fausses = [Etudiant.objects.create(matricule=m, nom=nom, prenom=prenom, email=f'f{k}@t.local')
                   for k, (m, nom, prenom) in enumerate((('-11111111', 'FICTIF', 'UN'), ('-22222222', 'FICTIF', 'DEUX'),
                                                         ('MATRICULE', 'NOM', 'PRENOMS')))]
        for e in fausses:
            Inscription.objects.create(etudiant=e, session=self.session, licence=self.licence, filiere=self.info)
        # Pas des fiches fausses : un matricule « MATRICULE » avec un vrai nom, un matricule ordinaire
        autre = Etudiant.objects.create(matricule='MATRICULES', nom='EXEMPLE', prenom='VRAI', email='v@t.local')

        def lancer(*options):
            sortie = StringIO()
            call_command('gped_supprimer_fiches_fausses', *options, stdout=sortie)
            return sortie.getvalue()
        self.assertIn('3 fiche(s) et 3 inscription(s) à supprimer', lancer('--simuler'))
        self.assertEqual(Etudiant.objects.filter(pk__in=[e.pk for e in fausses]).count(), 3)
        # Une note sur une fiche : arrêt, rien n'est supprimé
        sem = Semestre.objects.create(nom='Semestre X', abrege='SXF', licence=self.licence)
        m = Matiere.objects.create(nom='Matière X', filiere=self.info, semestre=sem, licence=self.licence,
                                   session=self.session, credit=6)
        note = Note.objects.create(etudiant=fausses[0], matiere=m, moyenne=6, moyenne_deposee=True)
        with self.assertRaises(CommandError):
            lancer()
        self.assertEqual(Etudiant.objects.filter(pk__in=[e.pk for e in fausses]).count(), 3)
        note.delete()
        self.assertIn('Supprimé : 3 fiche(s) et 3 inscription(s)', lancer())
        self.assertFalse(Etudiant.objects.filter(pk__in=[e.pk for e in fausses]).exists())
        self.assertTrue(Etudiant.objects.filter(pk=autre.pk).exists())
        self.assertTrue(Etudiant.objects.filter(matricule='M0').exists())
        self.assertIn('Rien à supprimer', lancer())

    def test_fin_etudes_cachet_signature_reserves_au_super_utilisateur(self):
        from .models import Attestation
        e = Etudiant.objects.get(matricule='M0')
        Inscription.objects.filter(etudiant=e).update(cycle='Licence')
        a = Attestation.objects.create(type=Attestation.FIN_ETUDES, etudiant=e, licence=self.licence,
                                       session=self.session, filiere=self.info, cycle='Licence',
                                       num_ref=Attestation.prochaine_reference(Attestation.FIN_ETUDES))
        pdf = reverse('attestation_pdf', args=[a.pk])
        liste = reverse('attestations_type', args=['fin-etudes'])
        images = lambda r: r.content.count(b'/Subtype /Image')            # noqa: E731

        # Scolarité : sans cachet ni signature, même en ajoutant « ?signature=1 » à la main
        self.connecter('scol')
        sans = self.client.get(pdf)
        force = self.client.get(pdf + '?signature=1')
        self.assertEqual(images(force), images(sans))
        self.assertNotIn('signee', force['Content-Disposition'])
        self.assertEqual(sans['Cache-Control'], 'no-store, private')
        self.assertNotContains(self.client.get(liste), '?signature=1')

        # Super utilisateur : bouton et version avec cachet et signature (image en plus)
        User.objects.create_superuser('admin', password='x')
        self.client.login(username='admin', password='x')
        self.assertContains(self.client.get(liste), f'{pdf}?signature=1')
        avec = self.client.get(pdf + '?signature=1')
        self.assertGreater(images(avec), images(sans))
        self.assertIn('_signee.pdf', avec['Content-Disposition'])
        self.assertEqual(images(self.client.get(pdf)), images(sans))     # « Imprimer » : sans, pour lui aussi

        # Les autres attestations gardent leur signature, et l'option ne s'y applique pas
        insc = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=e, licence=self.licence,
                                          session=self.session, filiere=self.info,
                                          num_ref=Attestation.prochaine_reference(Attestation.INSCRIPTION))
        r_insc = reverse('attestation_pdf', args=[insc.pk])
        self.assertEqual(images(self.client.get(r_insc)), images(self.client.get(r_insc + '?signature=1')))
        self.assertGreater(images(self.client.get(r_insc)), images(sans))

    def test_texte_trop_long_jamais_perdu(self):
        """Un texte qui déborde est réduit, jamais tronqué (tous les paragraphes sont dessinés)."""
        import io as _io
        from reportlab.pdfgen.canvas import Canvas
        from pfe.attestations import STYLE_TEXTE, placer_texte
        c = Canvas(_io.BytesIO(), pageCompression=0)
        long = 'Département ' + 'TRES LONG NOM ' * 60
        placer_texte(c, [long, 'En foi de quoi, dernier paragraphe.'], STYLE_TEXTE, 60, 240, 700, 405)
        c.showPage()
        self.assertIn(b'En foi de quoi', c.getpdfdata().replace(b'\\', b''))

    def test_verification_publique_par_qr_code(self):
        from .models import Attestation
        a = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=Etudiant.objects.get(matricule='M0'),
                                       licence=self.licence, filiere=self.info, session=self.session)
        b = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=Etudiant.objects.get(matricule='M1'),
                                       licence=self.licence, filiere=self.info, session=self.session)
        self.assertEqual(len(a.code_verification), 22)
        self.assertNotEqual(a.code_verification, b.code_verification)     # aléatoire, non déductible

        # Page publique : sans connexion, elle confirme et affiche le contenu du document
        self.client.logout()
        r = self.client.get(reverse('verifier_document', args=[a.code_verification]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r['X-Robots-Tag'], 'noindex, nofollow')
        for attendu in ('Document authentique', a.num_ref, "ATTESTATION D&#x27;INSCRIPTION", 'P N0', 'M0',
                        'Informatique', '2025-2026'):
            self.assertContains(r, attendu)
        self.assertNotContains(r, 'e0@t.local')                           # rien d'autre sur l'étudiant

        # Code absent de la base (inventé, trafiqué, trop long, injection…) : page GePed « non reconnu »
        for faux in ['CodeInventeABCDEFGHIJ12', 'faux-code', 'x', 'A' * 300, '<script>alert(1)</script>',
                     "1' OR '1'='1", 'a/b/c', a.code_verification[:-1] + ('A' if a.code_verification[-1] != 'A' else 'B')]:
            r = self.client.get('/verifier/' + quote(faux, safe='') + '/')
            self.assertContains(r, 'Document non reconnu', status_code=404, msg_prefix=faux)
            self.assertNotContains(r, '<script>alert', status_code=404)
        code = b.code_verification
        b.delete()
        self.assertEqual(self.client.get(reverse('verifier_document', args=[code])).status_code, 404)

        # Le PDF contient le QR code : on vérifie que l'adresse publique est bien utilisée
        from pfe.views import url_verification
        from django.test import RequestFactory, override_settings
        req = RequestFactory().get('/')
        self.assertEqual(url_verification(req, a), f'http://testserver/verifier/{a.code_verification}/')
        with override_settings(GPED_URL_PUBLIQUE='https://geped.istmamou.org'):
            self.assertEqual(url_verification(req, a), f'https://geped.istmamou.org/verifier/{a.code_verification}/')
        self.connecter('scol')
        r = self.client.get(reverse('attestation_pdf', args=[a.pk]))
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

    def test_sans_service_refuse(self):
        self.connecter('sans_service')
        self.assertEqual(self.client.get(reverse('etudiants_liste')).status_code, 403)

    def test_actions_reservees_scolarite(self):
        insc = Inscription.objects.filter(filiere=self.info).first()
        for login in ('dep', 'info'):
            self.connecter(login)
            self.assertEqual(self.client.get(reverse('importer')).status_code, 403)
            self.assertEqual(self.client.get(reverse('inscription_creer')).status_code, 403)
            self.assertEqual(self.client.get(reverse('inscription_modifier', args=[insc.pk])).status_code, 403)
        self.connecter('scol')
        self.assertEqual(self.client.get(reverse('importer')).status_code, 200)

    def test_fiche_hors_perimetre_404(self):
        autre = Inscription.objects.get(filiere=self.gc)
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('etudiant_fiche', args=[autre.pk])).status_code, 404)

    def test_export_respecte_perimetre(self):
        self.connecter('info')
        r = self.client.get(reverse('etudiants_export'), {'format': 'csv'})
        contenu = b''.join(r.streaming_content).decode('utf-8-sig')
        self.assertEqual(len(contenu.strip().splitlines()), 3)   # en-tête + 2
        r = self.client.get(reverse('etudiants_export'), {'format': 'xlsx'})
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        self.assertEqual(ws.max_row, 3)

    def test_recherche_et_tri(self):
        self.connecter('scol')
        self.assertEqual(self.donnees(q='N2')['total'], 1)
        d = self.donnees(tri='nom', ordre='desc')
        self.assertEqual(d['lignes'][0][3], 'N2')

    def test_import_une_ligne_une_inscription(self):
        entetes = ['matricule', 'prenom', 'nom', 'sexe', 'date_de_naissance', 'email',
                   'programme', 'promotion', 'session', 'licence']
        f = fichier_xlsx([
            entetes,
            ['2601', 'Awa', 'NOUVELLE', 'Femme', None, None, 'Génie civil', 'p 18', '2023 - 2024', 'L1'],   # 2 crée
            [2601, 'Awa', 'NOUVELLE', 'F', None, None, 'Génie civil', 'P18', '2024-2025', 'Licence 2'],     # 3 crée
            ['2601', 'Awa', 'NOUVELLE', 'F', None, None, 'INFO', 'P18', '2025/2026', 'LICENCE 3'],          # 4 crée
            ['M0', 'Paul', 'CHANGE', 'M', None, None, 'INFO', 'P20', '2025-2026', 'Licence 1'],             # 5 déjà en base
            ['2601', 'Awa', 'NOUVELLE', 'F', None, None, 'INFO', 'P18', '2023-2024', 'Licence 1'],          # 6 doublon fichier
            [None] * 10,                                                                                   # 7 vide
            ['M9', 'X', 'Y', 'M', None, None, 'INCONNU', 'P20', '2025-2026', 'L1'],
            ['M8', 'X', 'Y', 'M', None, None, 'INFO', 'P99', '2025-2026', 'L1'],
            ['M7', 'X', 'Y', 'M', None, None, 'INFO', 'P20', '2030-2031', 'L1'],
            ['M6', 'X', 'Y', 'M', None, None, 'INFO', 'P20', '2025-2026', 'Licence 9'],
            ['', 'X', 'Y', 'M', None, None, 'INFO', None, '2025-2026', 'L1'],
            ['M5', 'X', 'Y', 'M', 'pas une date', None, 'INFO', 'P20', '2025-2026', 'L1'],
            ['M4', 'Z', 'Z', 'M', None, 'e0@t.local', 'INFO', 'P20', '2025-2026', 'L1'],                     # e-mail pris
        ])
        total = Inscription.objects.count()
        rapport = importer_etudiants(f, simulation=True)
        self.assertEqual((rapport.lignes, rapport.inscriptions_creees, rapport.etudiants_crees,
                          rapport.etudiants_existants, rapport.nb_doublons, rapport.nb_erreurs), (12, 3, 1, 1, 2, 7))
        messages = ' '.join(m for _, m in rapport.erreurs)
        for attendu in ('programme inconnu « INCONNU »',
                        'promotion inconnue « P99 »', 'session inconnue « 2030-2031 »', 'licence inconnue « Licence 9 »',
                        'valeur manquante : matricule, promotion', 'date invalide', 'e-mail e0@t.local déjà utilisé'):
            self.assertIn(attendu, messages)
        self.assertEqual([n for n, _ in rapport.erreurs], [8, 9, 10, 11, 12, 13, 14])
        # Doublons (en base ou répétés dans le fichier) : ignorés, ce ne sont pas des erreurs
        self.assertEqual(rapport.doublons, [(5, 'M0 · Licence 1 · 2025-2026 : déjà inscrit(e) dans GePed'),
                                            (6, '2601 · Licence 1 · 2023-2024 : déjà présente à la ligne 2 du fichier')])
        self.assertFalse(Etudiant.objects.filter(matricule='2601').exists())       # simulation : rien d'écrit

        f.seek(0)
        rapport = importer_etudiants(f)
        self.assertEqual((rapport.inscriptions_creees, rapport.nb_doublons), (3, 2))
        # Chaque ligne telle quelle : session, licence, programme et promotion du fichier
        lignes = Inscription.objects.filter(etudiant__matricule='2601').order_by('session__annee')
        self.assertEqual([(i.session.annee, i.licence.nom, i.filiere.nom, i.promotion.nom) for i in lignes],
                         [('2023-2024', 'Licence 1', 'Génie civil', 'P18'),
                          ('2024-2025', 'Licence 2', 'Génie civil', 'P18'),
                          ('2025-2026', 'Licence 3', 'Informatique', 'P18')])
        nouvelle = Etudiant.objects.get(matricule='2601')
        self.assertEqual((nouvelle.sexe, nouvelle.email), ('F', '2601@etudiant.gped'))
        # L'étudiant existant n'est pas modifié, son inscription n'est pas dupliquée
        m0 = Etudiant.objects.get(matricule='M0')
        self.assertEqual((m0.nom, Inscription.objects.filter(etudiant=m0).count()), ('N0', 1))
        self.assertEqual(Inscription.objects.count(), total + 3)

        # Réimport : tout est déjà là
        f.seek(0)
        rapport = importer_etudiants(f)
        self.assertEqual((rapport.inscriptions_creees, rapport.etudiants_crees, rapport.nb_doublons), (0, 0, 5))
        self.assertEqual(Inscription.objects.count(), total + 3)

    def test_import_doublons_vus_en_simulation_ignores_a_l_import(self):
        csv = ('matricule;prenom;nom;programme;promotion;session;licence\n'
               'M0;Paul;N0;Informatique;P20;2025-2026;Licence 1\n'           # 2 déjà en base
               'D1;Ana;BAH;Informatique;P20;2025-2026;Licence 1\n'           # 3 nouvelle
               'D1;Ana;BAH;Informatique;P20;2025-2026;Licence 1\n').encode('utf-8')   # 4 répétée
        fichier = lambda: SimpleUploadedFile('l.csv', csv)                 # noqa: E731
        self.connecter('scol')
        # Simulation : la liste des doublons est affichée
        r = self.client.post(reverse('importer'), {'fichier': fichier(), 'simulation': 'on'})
        self.assertContains(r, 'Inscription déjà existante')
        self.assertContains(r, 'déjà présente à la ligne 3 du fichier')
        self.assertEqual(r.context['rapport'].nb_erreurs, 0)
        # Import réel : les doublons sont ignorés (compteur seulement), les autres lignes enregistrées
        r = self.client.post(reverse('importer'), {'fichier': fichier()})
        self.assertNotContains(r, 'Inscription déjà existante')
        self.assertContains(r, '2 doublons ignorés')
        self.assertEqual(Inscription.objects.filter(etudiant__matricule='D1').count(), 1)
        self.assertEqual(Inscription.objects.filter(etudiant__matricule='M0').count(), 1)

    def test_import_preinscription_genere_les_matricules(self):
        from .importer import code_lettre
        self.assertEqual((code_lettre('Ana'), code_lettre('éric'), code_lettre('  moussa')), ('35', '39', '47'))
        tc = Service.objects.create(nom='Tronc commun', code='1', programme=True)      # code « 1 » → « 01 »
        Etudiant.objects.create(matricule='2601000135', prenom='Déjà', nom='PRIS', email='pris@t.local')
        entete = 'prenom;nom;date_de_naissance;email;programme;promotion;session;licence\n'
        lignes = ('Ana;BAH;01/01/2005;;TRONC COMMUN;P20;2025-2026;Licence 1\n'       # 2
                  'Éric;SOW;;Eric@T.local;Tronc commun;P20;2025-2026;Licence 1\n'     # 3
                  'Ana;BAH;01/01/2005;;Tronc commun;P20;2025-2026;Licence 1\n'        # 4 doublon fichier
                  'Moussa;DIALLO;;;INFO;P20;2025 - 2026;L1\n')                          # 5
        f = lambda texte: SimpleUploadedFile('p.csv', (entete + texte).encode('utf-8'))  # noqa: E731

        # Inscrits : le matricule reste obligatoire
        with self.assertRaisesMessage(ValueError, '« matricule »'):
            importer_etudiants(f(lignes))

        r = importer_etudiants(f(lignes), preinscription=True)
        self.assertEqual((r.etudiants_crees, r.inscriptions_creees, r.nb_erreurs, r.nb_doublons), (3, 3, 0, 1))
        self.assertIn('déjà présente à la ligne 2 du fichier', r.doublons[0][1])
        # session 26 + code programme + compteur (inscriptions du programme + 1) + lettre du prénom ;
        # 2601000135 est déjà pris : on passe au compteur suivant
        self.assertEqual([(n, m) for n, _, _, m in r.matricules_generes],
                         [(2, '2601000235'), (3, '2601000339'), (5, '26INFO000347')])
        ana = Etudiant.objects.get(matricule='2601000235')
        self.assertEqual((ana.prenom, ana.preinscrit, ana.email), ('Ana', True, '2601000235@etudiant.gped'))
        self.assertEqual(Inscription.objects.get(etudiant=ana).filiere, tc)

        # Réimport : reconnus par date de naissance + nom + prénom, ou par e-mail → pas de doublon
        r = importer_etudiants(f(lignes.split('Ana;BAH;01/01/2005;;Tronc commun')[0]), preinscription=True)
        self.assertEqual((r.etudiants_crees, r.inscriptions_creees, r.nb_doublons, r.matricules_generes), (0, 0, 2, []))

    def test_import_preinscrit_reconnu_par_ine(self):
        csv = ('prenom;nom;ine;email;programme;promotion;session;licence\n'
               'Awa;DIALLO;diho0807698329;awa@t.local;Informatique;P20;2025-2026;Licence 1\n').encode('utf-8')
        importer_etudiants(SimpleUploadedFile('p.csv', csv), preinscription=True)
        awa = Etudiant.objects.get(nom='DIALLO')
        self.assertEqual(awa.ine, 'DIHO0807698329')                      # INE enregistré (en majuscules)
        # Même INE, e-mail différent, autre année : même étudiant, nouvelle inscription, pas de 2e matricule
        csv = ('prenom;nom;ine;email;programme;promotion;session;licence\n'
               'Awa;DIALLO;DIHO0807698329;autre@t.local;Informatique;P20;2024-2025;Licence 2\n').encode('utf-8')
        r = importer_etudiants(SimpleUploadedFile('p.csv', csv), preinscription=True)
        self.assertEqual((r.etudiants_crees, r.inscriptions_creees, r.matricules_generes), (0, 1, []))
        self.assertEqual(Etudiant.objects.filter(nom='DIALLO').count(), 1)
        self.assertEqual(awa.etudiant_inscription.count(), 2)
        awa.refresh_from_db()
        self.assertEqual(awa.email, 'autre@t.local')                       # fiche mise à jour

    def test_import_preinscription_ine_connu_met_a_jour_sans_toucher_au_matricule(self):
        # Étudiant déjà inscrit (matricule M0), fiche en partie remplie ; son INE revient en préinscription
        Etudiant.objects.filter(matricule='M0').update(ine='INE000', telephone='600', adresse='Mamou', preinscrit=False)
        Etudiant.objects.create(matricule='X9', prenom='Autre', nom='ETU', email='pris@t.local')
        entete = 'matricule;prenom;nom;ine;email;telephone;adresse;ville;programme;promotion;session;licence\n'
        # Autre matricule dans le fichier, même INE ; adresse vide ; e-mail d'un autre étudiant
        csv = entete + 'NOUVEAU1;P;N0;ine000;pris@t.local;622 00 00 00;;Labé;Informatique;P20;2024-2025;Licence 2\n'
        r = importer_etudiants(SimpleUploadedFile('p.csv', csv.encode('utf-8')), preinscription=True)
        self.assertEqual((r.etudiants_crees, r.etudiants_existants, r.etudiants_mis_a_jour, r.inscriptions_creees),
                         (0, 1, 1, 1))
        self.assertFalse(Etudiant.objects.filter(matricule='NOUVEAU1').exists())
        e = Etudiant.objects.get(ine='INE000')
        self.assertEqual((e.matricule, e.telephone, e.ville, e.adresse, e.email, e.preinscrit),
                         ('M0', '622 00 00 00', 'Labé', 'Mamou', 'e0@t.local', False))   # statut inchangé
        self.assertEqual(e.etudiant_inscription.count(), 2)
        # Simulation : rien n'est modifié
        csv = entete + ';P;N0;INE000;;699;;;Informatique;P20;2023-2024;Licence 1\n'
        r = importer_etudiants(SimpleUploadedFile('p.csv', csv.encode('utf-8')), simulation=True, preinscription=True)
        self.assertEqual(r.etudiants_mis_a_jour, 1)
        self.assertEqual(Etudiant.objects.get(matricule='M0').telephone, '622 00 00 00')
        # Import « inscription » : l'INE ne sert pas, la fiche n'est pas modifiée (comportement inchangé)
        csv = entete + 'M0;P;N0;INE000;;611;;;Informatique;P20;2023-2024;Licence 1\n'
        importer_etudiants(SimpleUploadedFile('p.csv', csv.encode('utf-8')))
        self.assertEqual(Etudiant.objects.get(matricule='M0').telephone, '622 00 00 00')

    def test_import_colonnes_obligatoires(self):
        csv = 'matricule;prenom;nom;promotion\nC1;Ana;BAH;P20\n'.encode('utf-8')
        with self.assertRaisesMessage(ValueError, '« programme », « session », « licence »'):
            importer_etudiants(SimpleUploadedFile('l.csv', csv))

    def test_import_csv_preinscription_et_cycle(self):
        csv = ('matricule;prenom;nom;programme;promotion;session;licence;cycle\n'
               'P1;Ana;BAH;Informatique;P20;2025-2026;Licence 1;\n'
               'P2;Ali;SOW;GENIE CIVIL;P20;2025-2026;Licence 1;Ingénieur\n'
               'P3;Awa;BARRY;Informatique;P20;2025-2026;Licence 1;Inconnu\n').encode('utf-8-sig')
        rapport = importer_etudiants(SimpleUploadedFile('l.csv', csv), cycle='DUT', preinscription=True)
        self.assertEqual((rapport.etudiants_crees, rapport.nb_erreurs), (2, 1))
        self.assertTrue(rapport.preinscription)
        p1 = Inscription.objects.get(etudiant__matricule='P1')
        self.assertEqual((p1.cycle, p1.filiere, p1.etudiant.preinscrit), ('DUT', self.info, True))  # cycle du formulaire
        p2 = Inscription.objects.get(etudiant__matricule='P2')
        self.assertEqual((p2.cycle, p2.filiere), ('Ingénieur', self.gc))      # colonne du fichier, programme sans accents

        # Import « inscription » d'une autre année : nouvelle inscription, l'étudiant n'est plus préinscrit,
        # le reste de sa fiche ne change pas
        csv = ('matricule;prenom;nom;programme;promotion;session;licence\n'
               'P1;Autre;NOM;Informatique;P20;2024-2025;Licence 2\n').encode('utf-8')
        importer_etudiants(SimpleUploadedFile('l.csv', csv))
        e = Etudiant.objects.get(matricule='P1')
        self.assertEqual((e.prenom, e.nom, e.preinscrit, e.etudiant_inscription.count()), ('Ana', 'BAH', False, 2))

    def test_inscription_formulaire(self):
        self.connecter('scol')
        r = self.client.post(reverse('inscription_creer'), {
            'etu-prenom': 'Ana', 'etu-nom': 'SOW', 'etu-sexe': 'F', 'etu-email': 'ana@t.local',
            'insc-session': self.session.id, 'insc-licence': self.licence.id, 'insc-filiere': self.info.id,
        })
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Inscription.objects.get(etudiant__email='ana@t.local').redouble)

    def _media_temporaire(self):
        import shutil, tempfile
        from django.test import override_settings
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        reglage = override_settings(MEDIA_ROOT=dossier)
        reglage.enable()
        self.addCleanup(reglage.disable)
        return dossier

    @staticmethod
    def _image(format_='PNG', taille=(60, 80), mode='RGB', nom=None, **options):
        from PIL import Image
        flux = io.BytesIO()
        couleur = (65, 98, 124, 120) if mode == 'RGBA' else (65, 98, 124)
        Image.new(mode, taille, couleur).save(flux, format_, **options)
        return SimpleUploadedFile(nom or f'photo.{format_.lower()}', flux.getvalue(), content_type=f'image/{format_.lower()}')

    def test_compression_photo(self):
        from django.core.exceptions import ValidationError
        from PIL import Image
        from .photos import POIDS_CIBLE, compresser

        # Grande photo de téléphone « couchée » (EXIF orientation 6) et très chargée (bruit) avec EXIF
        img = Image.effect_noise((2400, 1800), 90).convert('RGB')
        exif = Image.Exif()
        exif[0x0112] = 6                      # orientation : à tourner de 90°
        exif[0x010F] = 'Telephone test'       # marque de l'appareil
        flux = io.BytesIO()
        img.save(flux, 'JPEG', quality=95, exif=exif)
        resultat = compresser(SimpleUploadedFile('p.jpg', flux.getvalue()))
        sortie = Image.open(io.BytesIO(resultat))
        self.assertEqual((sortie.format, sortie.size), ('JPEG', (600, 800)))      # redressée puis réduite
        self.assertFalse(sortie.info.get('exif'))                                # métadonnées supprimées
        self.assertLessEqual(len(resultat), POIDS_CIBLE)
        # Au-delà de 10 Mo : refusé
        with self.assertRaisesMessage(ValidationError, '10 Mo maximum'):
            compresser(SimpleUploadedFile('lourde.jpg', b'0' * (10 * 1024 * 1024 + 1)))

        # PNG transparent → JPEG sur fond blanc
        sortie = Image.open(io.BytesIO(compresser(self._image('PNG', mode='RGBA'))))
        self.assertEqual((sortie.format, sortie.mode), ('JPEG', 'RGB'))
        # Déjà conforme (JPEG léger, sans EXIF, ≤ 600 × 800) : gardé tel quel
        deja = self._image('JPEG', (300, 400))
        brut = deja.read()
        self.assertEqual(compresser(deja), brut)
        # Pas une image
        with self.assertRaisesMessage(ValidationError, "pas une image lisible"):
            compresser(SimpleUploadedFile('cv.pdf', b'%PDF-1.4 pas une image'))

    def test_photo_formulaire_inscription(self):
        from .photos import POIDS_CIBLE
        self._media_temporaire()
        base = {'etu-prenom': 'Ana', 'etu-nom': 'SOW', 'etu-sexe': 'F', 'etu-email': 'photo@t.local',
                'insc-session': self.session.id, 'insc-licence': self.licence.id, 'insc-filiere': self.info.id}
        self.connecter('scol')
        html = self.client.get(reverse('inscription_creer')).content.decode()
        self.assertIn('Prendre ou charger une photo', html)
        self.assertIn('cropper.min.js', html)
        # Fichier qui n'est pas une image : refusé
        r = self.client.post(reverse('inscription_creer'),
                             {**base, 'etu-photo': SimpleUploadedFile('cv.pdf', b'%PDF', content_type='application/pdf')})
        self.assertContains(r, 'image lisible : choisissez une photo JPG, PNG ou WEBP')
        # Grande photo : compressée en JPEG à l'enregistrement, nommée d'après l'étudiant
        r = self.client.post(reverse('inscription_creer'), {**base, 'etu-photo': self._image('PNG', (1800, 2400))})
        insc = Inscription.objects.get(etudiant__email='photo@t.local')
        self.assertRedirects(r, reverse('etudiant_fiche', args=[insc.pk]) + '?imprimer=1', fetch_redirect_response=False)
        photo = insc.etudiant.photo
        self.assertRegex(photo.name, r'^etudiant/photo/etudiant-\d+_\d{14}\.jpg$')
        self.assertLessEqual(photo.size, POIDS_CIBLE)
        self.assertContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk])), photo.url)
        # Après l'inscription : la fiche propose d'imprimer la fiche d'inscription (PDF léger, avec la photo)
        self.assertContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk]), {'imprimer': 1}),
                            'Imprimer la fiche')
        r = self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk]))
        self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'))
        self.assertIn('fiche_inscription_', r['Content-Disposition'])                 # Licence 1 : inscription
        self.assertIn(b'/Subtype /Image', r.content)
        self.assertLess(len(r.content), 120 * 1024)
        # Bourse et type de formation : cochés sur la fiche (formulaire → fiche de l'étudiant → PDF)
        from . import fiche_inscription
        cochees = []
        original = fiche_inscription._case
        fiche_inscription._case = lambda c, x, y, libelle, l, cochee=False: (cochees.append(libelle) if cochee else None,
                                                                             original(c, x, y, libelle, l, cochee))
        try:
            Etudiant.objects.filter(pk=insc.etudiant_id).update(boursier='payante', type_formation='initiale')
            self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk]))
        finally:
            fiche_inscription._case = original
        self.assertEqual(cochees, ['Formation payante', 'Initiale'])
        # Autre niveau : fiche de réinscription
        from .fiche_inscription import titre_fiche
        self.assertEqual(titre_fiche(self.l2), "FICHE DE RÉINSCRIPTION")
        self.assertEqual(titre_fiche(Licence(nom='1ère Année')), "FICHE D'INSCRIPTION")
        self.connecter('dep')                                                     # réservé à la scolarité
        self.assertEqual(self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk])).status_code, 403)
        self.connecter('scol')
        # Modification : « Retirer la photo » supprime aussi le fichier
        chemin = photo.path
        self.client.post(reverse('inscription_modifier', args=[insc.pk]), {**base, 'etu-retirer_photo': 'on'})
        insc.etudiant.refresh_from_db()
        self.assertFalse(insc.etudiant.photo)
        self.assertFalse(os.path.exists(chemin))

        # Étudiant existant : la page de modification enregistre (ou retire) la photo IMMÉDIATEMENT…
        modifier = reverse('inscription_modifier', args=[insc.pk])
        self.assertContains(self.client.get(modifier), f'data-photo-url="{reverse("etudiant_photo", args=[insc.etudiant_id])}"')
        self.client.post(reverse('etudiant_photo', args=[insc.etudiant_id]), {'photo': self._image()})
        insc.etudiant.refresh_from_db()
        self.assertTrue(insc.etudiant.photo)
        # … et enregistrer ensuite le formulaire (ouvert avant) ne remet jamais une ancienne photo
        self.client.post(reverse('etudiant_photo', args=[insc.etudiant_id]), {'retirer': '1'})
        self.client.post(modifier, base)
        insc.etudiant.refresh_from_db()
        self.assertFalse(insc.etudiant.photo)

    def test_photo_directe_et_droits(self):
        import os as _os
        self._media_temporaire()
        e = Etudiant.objects.get(matricule='M0')
        url = reverse('etudiant_photo', args=[e.pk])
        fiche = reverse('etudiant_fiche', args=[Inscription.objects.get(etudiant=e).pk])

        # Département : voit la fiche mais ne peut pas changer la photo
        self.connecter('dep')
        self.assertNotContains(self.client.get(fiche), 'data-photo-ouvrir')
        self.assertEqual(self.client.post(url, {'photo': self._image()}).status_code, 403)

        # Scolarité : enregistre ; une nouvelle photo remplace (et supprime) l'ancienne
        self.connecter('scol')
        self.assertContains(self.client.get(fiche), 'data-photo-ouvrir')
        d = self.client.post(url, {'photo': self._image()}).json()
        e.refresh_from_db()
        self.assertEqual(d['url'], e.photo.url)
        ancienne = e.photo.path
        d = self.client.post(url, {'photo': self._image('JPEG')}).json()
        e.refresh_from_db()
        self.assertFalse(_os.path.exists(ancienne))
        self.assertTrue(_os.path.exists(e.photo.path))
        r = self.client.post(url, {'photo': SimpleUploadedFile('x.txt', b'texte')})
        self.assertEqual((r.status_code, 'image lisible' in r.json()['erreur']), (400, True))

        # L'étudiant lui-même (compte lié à sa fiche) peut changer sa photo, pas celle d'un autre
        u = User.objects.create_user('etu_m0', password='x')
        Etudiant.objects.filter(pk=e.pk).update(utilisateur=u)
        self.client.login(username='etu_m0', password='x')
        self.assertEqual(self.client.post(url, {'retirer': '1'}).json(), {'url': None})
        autre = Etudiant.objects.get(matricule='M1')
        self.assertEqual(self.client.post(reverse('etudiant_photo', args=[autre.pk]),
                                          {'photo': self._image()}).status_code, 403)

    def test_photo_mon_compte(self):
        self._media_temporaire()
        self.connecter('info')
        self.assertContains(self.client.get(reverse('mon_compte')), 'data-photo-ouvrir')
        d = self.client.post(reverse('mon_compte_photo'), {'photo': self._image()}).json()
        p = Personnel.objects.get(utilisateur__username='info')
        self.assertEqual(d['url'], p.photo.url)
        self.assertTrue(p.photo.name.startswith('personnel/photo/info_'))
        # La photo s'affiche dans l'en-tête et le menu de toutes les pages
        self.assertContains(self.client.get(reverse('tableau_de_bord')), p.photo.url, count=2)
        # Compte sans fiche (ni personnel ni étudiant) : refus explicite
        self.client.login(username='sans_service', password='x')
        r = self.client.post(reverse('mon_compte_photo'), {'photo': self._image()})
        self.assertEqual(r.status_code, 400)

    def test_case_redoublant_decochee_par_defaut(self):
        self.connecter('scol')
        html = self.client.get(reverse('inscription_creer')).content.decode()
        champ = html.split('id="id_insc-redouble"')[0].rsplit('<input', 1)[1]
        self.assertNotIn('checked', champ)

    def test_filtres_cycle_et_statut(self):
        Inscription.objects.filter(etudiant__matricule='M0').update(cycle='Master')
        Etudiant.objects.filter(matricule='M1').update(preinscrit=True)
        self.connecter('scol')
        self.assertEqual(self.donnees(cycle='Master')['total'], 1)
        self.assertEqual(self.donnees(statut='preinscrit')['total'], 1)
        self.assertEqual(self.donnees(statut='inscrit')['total'], 2)
        # Liste des étudiants : jamais les préinscrits (ils ont leur page), export compris
        self.assertEqual(self.donnees()['total'], 2)
        self.assertEqual(self.donnees(statut='redoublant')['total'] + self.donnees(statut='passant')['total'], 2)
        r = self.client.get(reverse('etudiants_export'), {'format': 'csv', 'cycle': 'Master'})
        contenu = b''.join(r.streaming_content).decode('utf-8-sig')
        self.assertIn(';Master;', contenu)
        r = self.client.get(reverse('etudiants_export'), {'format': 'csv'})
        self.assertNotIn('M1;', b''.join(r.streaming_content).decode('utf-8-sig'))
        # Session : aucune par défaut (toutes) ; dès qu'une session est choisie, la liste s'y limite
        Inscription.objects.create(etudiant=Etudiant.objects.get(matricule='M0'), session=self.s2425,
                                   licence=self.l2, filiere=self.info)
        self.assertEqual(self.donnees()['total'], 3)
        self.assertEqual(self.donnees(session=self.session.pk)['total'], 2)
        self.assertEqual(self.donnees(session=self.s2425.pk)['total'], 1)
        self.assertEqual(self.donnees(session='toutes')['total'], 3)          # ancien lien
        html = self.client.get(reverse('etudiants_liste')).content.decode()
        filtre_session = html.split('name="session"', 1)[1].split('</select>', 1)[0]
        self.assertNotIn('selected', filtre_session)
        self.assertIn('<option value="">Toutes les sessions</option>', filtre_session)

    def test_mon_compte_coordonnees_seulement(self):
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('mon_compte')).status_code, 200)
        r = self.client.post(reverse('mon_compte'), {
            'coordonnees': '1', 'email': 'Nouveau@T.local', 'telephone': '620 11 22 33', 'mot_de_passe': 'x',
            # champs non autorisés : doivent être ignorés
            'nom': 'PIRATE', 'fonc': 'Directeur', 'username': 'autre', 'service': self.scol.id,
        })
        self.assertEqual(r.status_code, 302)
        p = Personnel.objects.get(utilisateur__username='info')
        self.assertEqual((p.email, p.telephone, p.nom, p.fonc), ('nouveau@t.local', '620 11 22 33', 'T', 'Agent'))
        self.assertEqual(list(p.service.all()), [self.info])
        self.assertEqual(p.utilisateur.email, 'nouveau@t.local')
        self.assertEqual(p.utilisateur.username, 'info')

    def test_mon_compte_email_ou_telephone_deja_pris(self):
        self.connecter('info')
        r = self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'scol@t.local', 'telephone': '0'})
        self.assertEqual(r.status_code, 200)
        self.assertIn('email', r.context['form_coord'].errors)
        self.assertIn('telephone', r.context['form_coord'].errors)
        self.assertEqual(Personnel.objects.get(utilisateur__username='info').email, 'info@t.local')

    def test_mon_compte_mot_de_passe(self):
        self.connecter('info')
        r = self.client.post(reverse('mon_compte'), {
            'mot_de_passe': '1', 'old_password': 'mauvais', 'new_password1': 'Nv@2026xyz', 'new_password2': 'Nv@2026xyz'})
        self.assertEqual(r.status_code, 200)               # ancien mot de passe faux
        r = self.client.post(reverse('mon_compte'), {
            'mot_de_passe': '1', 'old_password': 'x', 'new_password1': 'Nv@2026xyz', 'new_password2': 'Nv@2026xyz'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(User.objects.get(username='info').check_password('Nv@2026xyz'))
        # toujours connecté après le changement
        self.assertEqual(self.client.get(reverse('etudiants_liste')).status_code, 200)

    def test_mot_de_passe_oublie_parcours_complet(self):
        from django.core import mail
        # L'e-mail n'est que sur la fiche personnel (User.email vide)
        self.assertEqual(User.objects.get(username='info').email, '')
        r = self.client.post(reverse('password_reset'), {'email': 'INFO@t.local'})
        self.assertRedirects(r, reverse('password_reset_done'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['info@t.local'])
        lien = re.search(r'https?://[^/]+(/reinitialiser/\S+/)', mail.outbox[0].body).group(1)

        r = self.client.get(lien, follow=True)                 # redirige vers .../set-password/
        self.assertTrue(r.context['validlink'])
        r = self.client.post(r.redirect_chain[-1][0], {'new_password1': 'Oubli@2026x', 'new_password2': 'Oubli@2026x'})
        self.assertRedirects(r, reverse('password_reset_complete'))
        self.assertTrue(User.objects.get(username='info').check_password('Oubli@2026x'))
        # Le lien ne peut pas resservir
        self.assertFalse(self.client.get(lien, follow=True).context['validlink'])

    def test_mot_de_passe_oublie_adresse_inconnue(self):
        from django.core import mail
        r = self.client.post(reverse('password_reset'), {'email': 'personne@nulle.part'})
        self.assertRedirects(r, reverse('password_reset_done'))   # même réponse : ne révèle rien
        self.assertEqual(len(mail.outbox), 0)

    def test_tableau_de_bord_par_role(self):
        self.connecter('scol')
        r = self.client.get(reverse('tableau_de_bord'))
        self.assertEqual(r.context['total'], 3)
        self.assertEqual({g['nom']: g['n'] for g in r.context['inscrits']['par_programme']}, {'Informatique': 2, 'Génie civil': 1})
        self.connecter('info')
        r = self.client.get(reverse('tableau_de_bord'))
        self.assertEqual(r.context['total'], 2)
        self.assertEqual([g['nom'] for g in r.context['inscrits']['par_programme']], ['Informatique'])
        self.assertNotContains(r, 'Nouvelle inscription')

    def test_preinscriptions_liste_et_inscription_directe(self):
        Etudiant.objects.filter(matricule__in=['M0', 'M2']).update(preinscrit=True)
        i0 = Inscription.objects.get(etudiant__matricule='M0')
        i2 = Inscription.objects.get(etudiant__matricule='M2')    # Génie civil

        # Un programme voit la page mais seulement ses préinscrits, et ne peut pas inscrire
        self.connecter('info')
        r = self.client.get(reverse('preinscriptions_liste'))
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.context['peut_inscrire'])
        self.assertEqual(r.context['nb_preinscrits'], 1)
        self.assertEqual(self.donnees(statut='preinscrit')['total'], 1)
        r = self.client.post(reverse('valider_preinscriptions'), {'ids': [i0.pk]})
        self.assertEqual(r.status_code, 403)

        # La scolarité inscrit directement (AJAX) ; un id déjà inscrit est ignoré
        self.connecter('scol')
        self.assertTrue(self.client.get(reverse('preinscriptions_liste')).context['peut_inscrire'])
        i1 = Inscription.objects.get(etudiant__matricule='M1')
        r = self.client.post(reverse('valider_preinscriptions'), {'ids': [i0.pk, i1.pk]},
                             HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(r.json(), {'inscrits': 1})
        self.assertFalse(Etudiant.objects.get(matricule='M0').preinscrit)

        # Depuis la fiche : formulaire classique avec retour sur la fiche
        fiche = reverse('etudiant_fiche', args=[i2.pk])
        r = self.client.post(reverse('valider_preinscriptions'), {'ids': [i2.pk], 'suivant': fiche})
        self.assertRedirects(r, fiche)
        self.assertFalse(Etudiant.objects.get(matricule='M2').preinscrit)
        # Redirection externe refusée
        r = self.client.post(reverse('valider_preinscriptions'), {'ids': [i2.pk], 'suivant': '//evil.example'})
        self.assertRedirects(r, reverse('preinscriptions_liste'))

    # ---------------------------------------------------------------- matières

    def _semestres(self):
        from .models import Semestre
        Service.objects.filter(pk__in=[self.info.pk, self.gc.pk]).update(cycle='Licence')   # cycle des programmes
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        s3 = Semestre.objects.create(nom='SEMESTRE 3', abrege='S3', licence=self.l2)
        return s1, s3

    def _matiere(self, nom, programme, semestre, **extra):
        from .models import Matiere
        return Matiere.objects.create(nom=nom, filiere=programme, semestre=semestre, licence=semestre.licence,
                                      session=self.session, credit=extra.pop('credit', 6), **extra)

    def test_matieres_droits_par_role(self):
        s1, _ = self._semestres()
        m_info = self._matiere('Algorithmique', self.info, s1)
        m_gc = self._matiere('Résistance des matériaux', self.gc, s1)
        liste = reverse('matieres_liste')

        # Scolarité : tout voir, tout gérer
        self.connecter('scol')
        r = self.client.get(liste)
        self.assertContains(r, 'Algorithmique')
        self.assertContains(r, 'Résistance des matériaux')
        self.assertContains(r, reverse('matiere_creer'))

        # Autre service (département) : voit tout, ne modifie rien
        self.connecter('dep')
        r = self.client.get(liste)
        self.assertContains(r, 'Résistance des matériaux')
        self.assertNotContains(r, reverse('matiere_creer'))
        self.assertEqual(self.client.get(reverse('matiere_creer')).status_code, 403)
        self.assertEqual(self.client.get(reverse('matiere_modifier', args=[m_info.pk])).status_code, 403)

        # Chef de programme (Informatique) : uniquement ses matières ; celles des autres « n'existent pas »
        self.connecter('info')
        r = self.client.get(liste)
        self.assertContains(r, 'Algorithmique')
        self.assertNotContains(r, 'Résistance des matériaux')
        self.assertEqual(self.client.get(reverse('matiere_modifier', args=[m_gc.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('matiere_supprimer', args=[m_gc.pk])).status_code, 404)
        # Liste déroulante : son seul programme, choisi d'office ; un autre programme est refusé
        r = self.client.get(reverse('matiere_creer'))
        self.assertEqual(list(r.context['form'].fields['filiere'].queryset), [self.info])
        self.assertEqual(r.context['form'].initial['filiere'], self.info.pk)
        r = self.client.post(reverse('matiere_creer'), {'nom': 'Pirate', 'filiere': self.gc.pk, 'session': self.session.pk,
                                                        'licence': self.licence.pk, 'semestre': s1.pk})
        self.assertIn('filiere', r.context['form'].errors)

    def test_description_repliee_dans_la_liste(self):
        s1, _ = self._semestres()
        self._matiere('Chimie', self.info, s1)
        self.connecter('scol')
        r = self.client.get(reverse('matieres_liste'))
        self.assertNotContains(r, 'id="tout-deplier"')                        # aucune description : pas de bouton
        m = self._matiere('Biologie', self.info, s1, description='Cours magistral\net travaux dirigés')
        r = self.client.get(reverse('matieres_liste'))
        self.assertContains(r, 'id="tout-deplier"')
        self.assertContains(r, f'id="description-{m.pk}"')
        self.assertContains(r, 'class="collapse description-matiere"')          # repliée par défaut
        self.assertContains(r, 'Cours magistral<br>et travaux dirigés')
        self.assertContains(r, '<div class="collapse" id="detail-credits">')        # crédits par semestre repliés
        self.assertContains(r, 'cr. (2)')

    def test_tri_des_matieres(self):
        s1, s3 = self._semestres()
        self._matiere('Chimie', self.info, s1, credit=2, code='C3')
        self._matiere('Algèbre', self.gc, s3, credit=6, code='A1')
        self._matiere('Biologie', self.info, s1, credit=4, code='B2')
        self.connecter('scol')
        noms = lambda **p: [m.nom for m in self.client.get(reverse('matieres_liste'), p).context['page']]  # noqa: E731
        self.assertEqual(noms(tri='nom'), ['Algèbre', 'Biologie', 'Chimie'])
        self.assertEqual(noms(tri='nom', ordre='desc'), ['Chimie', 'Biologie', 'Algèbre'])
        self.assertEqual(noms(tri='credit', ordre='desc'), ['Algèbre', 'Biologie', 'Chimie'])
        self.assertEqual(noms(tri='code'), ['Algèbre', 'Biologie', 'Chimie'])
        self.assertEqual(noms(tri='semestre', ordre='desc')[0], 'Algèbre')
        # Par défaut (ou tri inconnu) : programme, licence, semestre, nom
        self.assertEqual(noms(), ['Algèbre', 'Biologie', 'Chimie'])            # Génie civil avant Informatique
        self.assertEqual(noms(tri='pirate'), noms())
        # Le lien du titre actif inverse l'ordre, et le tri suit les filtres
        r = self.client.get(reverse('matieres_liste'), {'tri': 'credit', 'programme': self.info.pk})
        credit = next(c for c in r.context['colonnes'] if c['cle'] == 'credit')
        self.assertTrue(credit['actif'])
        self.assertIn('ordre=desc', credit['url'])
        self.assertIn(f'programme={self.info.pk}', credit['url'])
        self.assertEqual([m.nom for m in r.context['page']], ['Chimie', 'Biologie'])

    def test_matiere_formulaire_et_suppression_protegee(self):
        from .models import Matiere, Note
        s1, s3 = self._semestres()
        self.connecter('scol')
        base = {'nom': 'Bases de données', 'filiere': self.info.pk, 'session': self.session.pk,
                'licence': self.licence.pk, 'semestre': s1.pk, 'credit': ''}
        # Semestre d'une autre licence : refusé
        r = self.client.post(reverse('matiere_creer'), {**base, 'semestre': s3.pk})
        self.assertIn("SEMESTRE 3 n'appartient pas à Licence 1", r.context['form'].errors['semestre'][0])
        # Crédit vide : 6 ; cycle vide : celui du programme
        self.client.post(reverse('matiere_creer'), base)
        m = Matiere.objects.get(nom='Bases de données')
        self.assertEqual((m.credit, m.filiere, m.semestre, m.cycle), (6, self.info, s1, 'Licence'))
        # Cycle choisi : gardé
        self.client.post(reverse('matiere_creer'), {**base, 'nom': 'Réseaux', 'cycle': 'Ingénieur'})
        self.assertEqual(Matiere.objects.get(nom='Réseaux').cycle, 'Ingénieur')
        # Programme sans cycle et cycle vide : refusé
        Service.objects.filter(pk=self.gc.pk).update(cycle=None)
        r = self.client.post(reverse('matiere_creer'), {**base, 'nom': 'Topographie', 'filiere': self.gc.pk})
        self.assertIn("Précisez le cycle", r.context['form'].errors['cycle'][0])
        # Même nom (autre casse), même programme, même session : refusé
        r = self.client.post(reverse('matiere_creer'), {**base, 'nom': '  BASES  de donnees '})
        self.assertIn('existe déjà', r.context['form'].errors['nom'][0])
        # Modification
        self.client.post(reverse('matiere_modifier', args=[m.pk]), {**base, 'credit': 4, 'code': 'INF102'})
        m.refresh_from_db()
        self.assertEqual((m.credit, m.code), (4, 'INF102'))
        # Suppression refusée si la matière a des notes, possible sinon
        e = Etudiant.objects.get(matricule='M0')
        Note.objects.create(etudiant=e, matiere=m, controle=6, examen=7)
        r = self.client.post(reverse('matiere_supprimer', args=[m.pk]), follow=True)
        self.assertContains(r, 'Suppression impossible')
        self.assertTrue(Matiere.objects.filter(pk=m.pk).exists())
        Note.objects.all().delete()
        self.client.post(reverse('matiere_supprimer', args=[m.pk]))
        self.assertFalse(Matiere.objects.filter(pk=m.pk).exists())

    def test_import_matieres(self):
        from .import_matieres import ImportRefuse, importer_matieres
        from .models import Matiere
        from .roles import get_profil
        s1, s3 = self._semestres()
        self._matiere('Algorithmique', self.info, s1, credit=4, code='ALG')
        entetes = ['matiere', 'programme', 'licence', 'semestre', 'session', 'code', 'credits', 'description']
        fichier = lambda *lignes: fichier_xlsx([entetes, *lignes])           # noqa: E731
        lignes = [
            ['ALGORITHMIQUE', 'INFO', 'Licence 1', 'S1', '2025 - 2026', None, 5, None],            # 2 mise à jour
            ['Réseaux', 'Informatique', 'L1', 'SEMESTRE 1', '2025-2026', 'RES1', None, 'Intro'],   # 3 crédit vide → 6
            [None] * 8,                                                                            # 4 vide
            ['Béton armé', 'Génie civil', 'Licence 2', 'S3', '2025-2026', None, '3', None],       # 5
            ['Réseaux', 'Informatique', 'Licence 1', 'S1', '2025-2026', None, 6, None],            # 6 doublon fichier
            ['Analyse', 'Informatique', 'Licence 1', 'S3', '2025-2026', None, None, None],         # 7 S3 ≠ L1
            ['Physique', 'MEDECINE', 'Licence 1', 'S1', '2025-2026', None, None, None],            # 8 programme inconnu
            ['Chimie', 'Informatique', 'Licence 1', 'S1', '2025-2026', None, 'beaucoup', None],    # 9 crédit invalide
        ]
        self.connecter('scol')
        profil_scol = get_profil(self.client.get(reverse('matieres_liste')).wsgi_request)
        r = importer_matieres(fichier(*lignes), profil_scol, simulation=True)
        self.assertEqual((r.lignes, r.creees, r.mises_a_jour, r.nb_erreurs), (7, 2, 1, 4))
        self.assertEqual([n for n, _ in r.erreurs], [6, 7, 8, 9])
        messages = ' '.join(m for _, m in r.erreurs)
        for attendu in ('doublon dans le fichier', "SEMESTRE 3 n'appartient pas à Licence 1", 'programme inconnu',
                        'crédit invalide'):
            self.assertIn(attendu, messages)
        self.assertFalse(Matiere.objects.filter(nom='Réseaux').exists())                  # simulation

        r = importer_matieres(fichier(*lignes), profil_scol)
        algo = Matiere.objects.get(nom='Algorithmique')
        self.assertEqual((algo.credit, algo.code), (5, 'ALG'))          # mis à jour ; code vide : conservé
        reseaux = Matiere.objects.get(nom='Réseaux')
        self.assertEqual((reseaux.credit, reseaux.code, reseaux.description, reseaux.cycle), (6, 'RES1', 'Intro', 'Licence'))
        self.assertEqual(Matiere.objects.get(nom='Béton armé').filiere, self.gc)
        self.assertEqual(algo.cycle, 'Licence')          # matière existante sans cycle : celui du programme

        # Colonne « cycle » : prise telle quelle ; programme sans cycle et colonne vide : ligne rejetée
        Service.objects.filter(pk=self.gc.pk).update(cycle=None)
        avec_cycle = fichier_xlsx([entetes + ['cycle'],
                                   ['Mécanique', 'GENIE CIVIL', 'Licence 1', 'S1', '2025-2026', None, None, None, 'ING'],
                                   ['Hydraulique', 'GENIE CIVIL', 'Licence 1', 'S1', '2025-2026', None, None, None, None]])
        r = importer_matieres(avec_cycle, profil_scol)
        self.assertEqual(Matiere.objects.get(nom='Mécanique').cycle, 'Ingénieur')
        self.assertEqual(r.erreurs, [(3, "cycle manquant : le programme Génie civil n'en a pas, "
                                         "précisez-le dans la colonne « cycle »")])
        Service.objects.filter(pk=self.gc.pk).update(cycle='Licence')
        # Réimport : rien ne change
        r = importer_matieres(fichier(*lignes), profil_scol)
        self.assertEqual((r.creees, r.mises_a_jour, r.inchangees), (0, 0, 3))

        # Chef de programme : une ligne d'un autre programme → tout l'import est refusé
        self.connecter('info')
        profil_info = get_profil(self.client.get(reverse('matieres_liste')).wsgi_request)
        mix = fichier(['Compilation', 'Informatique', 'Licence 1', 'S1', '2025-2026', None, None, None],
                      ['Topographie', 'GENIE CIVIL', 'Licence 1', 'S1', '2025-2026', None, None, None])
        with self.assertRaisesMessage(ImportRefuse, 'ligne 3 (GENIE CIVIL)'):
            importer_matieres(mix, profil_info)
        self.assertFalse(Matiere.objects.filter(nom__in=['Compilation', 'Topographie']).exists())
        r = self.client.post(reverse('matieres_importer'), {'fichier': fichier(
            ['Compilation', 'Informatique', 'Licence 1', 'S1', '2025-2026', None, None, None],
            ['Topographie', 'MEDECINE', 'Licence 1', 'S1', '2025-2026', None, None, None])})
        self.assertContains(r, 'Import refusé')
        self.assertFalse(Matiere.objects.filter(nom='Compilation').exists())
        # Son programme uniquement : accepté
        r = importer_matieres(fichier(['Compilation', 'INFO', 'Licence 1', 'S1', '2025-2026', None, None, None]),
                              profil_info)
        self.assertEqual(r.creees, 1)
        self.assertEqual(self.client.get(reverse('matieres_modele')).status_code, 200)

    def test_meme_matiere_a_deux_niveaux_ou_deux_promotions(self):
        """Doublon de matière = même nom, programme, session, licence ET promotion (pas la session seule)."""
        self._prive()
        from .import_matieres import importer_matieres
        from .import_notes import importer_notes
        from .models import Matiere, Note
        from .roles import get_profil
        s1, s3 = self._semestres()
        # Même nom la même année à deux niveaux du programme : accepté (ex. Machines Electriques L2 et L3)
        l1 = self._matiere('Machines Electriques', self.info, s1)
        l2 = self._matiere('Machines Electriques', self.info, s3)
        self.assertNotEqual(l1.pk, l2.pk)
        # Formulaire : même nom, même licence, même session, sans promotion → refusé ; avec une promotion → accepté
        self.connecter('scol')
        base = {'nom': 'machines  électriques', 'filiere': self.info.pk, 'session': self.session.pk,
                'licence': self.licence.pk, 'semestre': s1.pk, 'credit': 6}
        r = self.client.post(reverse('matiere_creer'), base)
        self.assertIn('existe déjà', r.context['form'].errors['nom'][0])
        self.client.post(reverse('matiere_creer'), {**base, 'promotion': self.p20.pk})
        p20 = Matiere.objects.get(licence=self.licence, promotion=self.p20)
        self.assertEqual(p20.nom, 'machines électriques')
        r = self.client.post(reverse('matiere_creer'), {**base, 'promotion': self.p20.pk})
        self.assertIn('promotion P20', r.context['form'].errors['nom'][0])

        # Import des matières : chaque ligne met à jour la matière de SON niveau et de SA promotion
        scol = get_profil(self.client.get(reverse('matieres_liste')).wsgi_request)
        entetes = ['nom', 'programme', 'licence', 'semestre', 'session', 'credit', 'promotion']
        self._matiere('Optique', self.info, s3, promotion=self.p18)
        self._matiere('Optique', self.info, s3, promotion=self.p20)
        r = importer_matieres(fichier_xlsx([entetes,
                                            ['Machines Electriques', 'INFO', 'Licence 2', 'S3', '2025-2026', 4, None],
                                            ['Machines Electriques', 'INFO', 'Licence 1', 'S1', '2025-2026', 5, None],
                                            ['Machines Electriques', 'INFO', 'Licence 1', 'S1', '2025-2026', 3, 'P20'],
                                            ['Optique', 'INFO', 'Licence 2', 'S3', '2025-2026', 2, None]]), scol)
        self.assertEqual((r.creees, r.mises_a_jour), (0, 3))
        self.assertIn('précisez la promotion', dict(r.erreurs)[5])        # deux promotions, aucune sans promotion
        l2.refresh_from_db(); p20.refresh_from_db(); l1.refresh_from_db()
        self.assertEqual((l2.credit, l1.credit, p20.credit, l2.licence), (4, 5, 3, self.l2))

        # Import des notes : même nom pour deux promotions du niveau → la matière de la promotion de l'inscription
        Inscription.objects.filter(etudiant__matricule='M0', session=self.session).update(promotion=self.p20)
        r = importer_notes(fichier_xlsx([['matricule', 'matiere', 'session', 'moyenne'],
                                         ['M0', 'Machines Electriques', '2025-2026', 7],
                                         ['M1', 'Machines Electriques', '2025-2026', 6]]), scol)
        self.assertEqual(Note.objects.get(etudiant__matricule='M0').matiere, p20)
        self.assertEqual(Note.objects.get(etudiant__matricule='M1').matiere, l1)     # sans promotion → la commune
        self.assertEqual(r.nb_erreurs, 0)

    # ---------------------------------------------------------------- notes

    def test_moyenne_d_une_matiere_et_mentions(self):
        from .notes import mention, moyenne_des_notes
        self.assertEqual(moyenne_des_notes(8, 6, 7), 6.9)          # 25 % + 35 % + 40 %
        self.assertEqual(moyenne_des_notes(8, None, 7), 7.4)       # sans TP : 40 % + 60 %
        self.assertEqual(moyenne_des_notes(None, None, 6), 6)      # une seule note : elle-même
        self.assertEqual(moyenne_des_notes(None, 6, 7), 6.53)      # poids ramenés aux notes données
        self.assertIsNone(moyenne_des_notes(None, None, None))
        for moyenne, attendu in ((4.99, ''), (5, 'Passable'), (6, 'Assez bien'), (7, 'Bien'),
                                 (7.99, 'Bien'), (8, 'Très bien'), (10, 'Très bien'), (None, '')):
            self.assertEqual(mention(moyenne), attendu, moyenne)

    def test_notes_tronquees_jamais_arrondies(self):
        """Saisie, import et relevés : deux décimales TRONQUÉES (6,257 → 6,25), jamais arrondies."""
        from .notes import en_note
        from .pdf_releves import fmt
        self.assertEqual([en_note(v) for v in ('6,257', '6.999', '5,005', '7,2', 'ABS')], [6.25, 6.99, 5.0, 7.2, 0.0])
        self.assertEqual([fmt(v) for v in (6.257, 6.999, 7.19999999, 10, None)], ['6,25', '6,99', '7,20', '10,00', '—'])

    def test_note_moyenne_deposee_rattrapage_absent(self):
        from django.core.exceptions import ValidationError
        from .models import Note
        s1, _ = self._semestres()
        m = self._matiere('Électronique', self.info, s1)
        e0, e1, e2 = (Etudiant.objects.get(matricule=f'M{k}') for k in range(3))
        # Moyenne déposée par le programme : gardée telle quelle, même si des notes sont données
        n = Note.objects.create(etudiant=e0, matiere=m, controle=2, examen=2, moyenne=6.4, moyenne_deposee=True)
        self.assertEqual((n.moyenne, n.moyenne_finale, n.validee, n.mention), (6.4, 6.4, True, 'Assez bien'))
        # Rattrapage meilleur : retenu, mention « Session »
        n = Note.objects.create(etudiant=e1, matiere=m, controle=4, examen=4, rattrapage=7)
        self.assertEqual((n.moyenne, n.moyenne_finale, n.par_session, n.validee), (4.0, 7, True, True))
        # Rattrapage moins bon : on garde la moyenne
        n.rattrapage = 3
        n.save()
        self.assertEqual((n.moyenne_finale, n.par_session), (4.0, False))
        # Absent = 0 : matière non validée
        n = Note.objects.create(etudiant=e2, matiere=m, examen=0)
        self.assertEqual((n.moyenne_finale, n.validee, n.mention), (0, False, ''))
        # Barème sur 10
        with self.assertRaises(ValidationError):
            Note(etudiant=e2, matiere=m, examen=11).full_clean()

    def test_resultats_semestre_annee_cycle_et_soutenance(self):
        from .models import Deliberation, Note, Resultat, Semestre, Soutenance
        from .notes import recalculer
        s1, _ = self._semestres()
        s2 = Semestre.objects.create(nom='SEMESTRE 2', abrege='S2', licence=self.licence)
        Inscription.objects.filter(filiere=self.info).update(cycle='Licence')
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        m1 = self._matiere('Algorithmique', self.info, s1, credit=6)
        m2 = self._matiere('Anglais', self.info, s1, credit=4)
        m3 = self._matiere('Réseaux', self.info, s2, credit=6)
        Note.objects.create(etudiant=e0, matiere=m1, moyenne=8, moyenne_deposee=True)
        Note.objects.create(etudiant=e0, matiere=m2, controle=4, examen=4)
        Note.objects.create(etudiant=e1, matiere=m1, moyenne=9, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=m2, moyenne=9, moyenne_deposee=True)
        recalculer([e0.pk, e1.pk])
        res = lambda etu, niveau, **f: Resultat.objects.get(etudiant=etu, niveau=niveau, **f)   # noqa: E731

        # Semestre 1 : pondéré par les crédits (8×6 + 4×4) / 10 = 6,4 ; seule la matière ≥ 5 est validée
        s1_e0 = res(e0, Resultat.SEMESTRE, semestre=s1)
        self.assertEqual((s1_e0.moyenne, s1_e0.credits_valides, s1_e0.credits_total, s1_e0.mention, s1_e0.rang),
                         (6.4, 6, 10, 'Assez bien', 2))
        self.assertEqual(res(e1, Resultat.SEMESTRE, semestre=s1).rang, 1)
        # Semestre 2 sans aucune note : pas de moyenne, note manquante signalée
        s2_e0 = res(e0, Resultat.SEMESTRE, semestre=s2)
        self.assertEqual((s2_e0.moyenne, s2_e0.notes_manquantes), (None, 1))
        # Année : la matière sans note compte 0 → (48 + 16 + 0) / 16 = 4,0
        a = res(e0, Resultat.ANNEE)
        self.assertEqual((a.moyenne, a.credits_valides, a.credits_total, a.notes_manquantes, a.mention), (4.0, 6, 16, 1, ''))

        # Note ajoutée en S2, soutenance : année 6,25 ; générale = 6,25 × 0,87 + 9 × 0,13 = 6,61
        Note.objects.create(etudiant=e0, matiere=m3, moyenne=6, moyenne_deposee=True)
        Soutenance.objects.create(etudiant=e0, cycle='Licence', filiere=self.info, session=self.session,
                                  promotion=self.p18, note=9)
        recalculer([e0.pk])
        self.assertEqual(res(e0, Resultat.ANNEE).moyenne, 6.25)
        c = res(e0, Resultat.CYCLE)
        # 6,25 × 0,87 + 9 × 0,13 = 6,6075 → tronqué à 6,60 (jamais arrondi au-dessus)
        self.assertEqual((c.moyenne, c.soutenance, c.moyenne_generale, c.mention, c.session), (6.25, 9, 6.6, 'Assez bien', self.session))

        # Licence redoublée : le cycle prend la dernière année de chaque licence
        Inscription.objects.create(etudiant=e0, session=self.s2425, licence=self.licence, filiere=self.info, cycle='Licence')
        from .models import Matiere
        ancienne = Matiere.objects.create(nom='Algorithmique', filiere=self.info, semestre=s1, licence=self.licence,
                                          session=self.s2425, credit=6)
        Note.objects.create(etudiant=e0, matiere=ancienne, moyenne=2, moyenne_deposee=True)
        recalculer([e0.pk])
        self.assertEqual(res(e0, Resultat.ANNEE, session=self.s2425).moyenne, 2.0)
        self.assertEqual(res(e0, Resultat.CYCLE).moyenne, 6.25)

        # Délibération : la note est verrouillée
        n = Note.objects.get(etudiant=e0, matiere=m1)
        self.assertFalse(n.verrouillee)
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=s1)
        self.assertTrue(n.verrouillee)
        self.assertFalse(Note.objects.get(etudiant=e0, matiere=m3).verrouillee)       # S2 pas délibéré

    # ---------------------------------------------------------------- écrans des notes

    def _preparer_notes(self):
        s1, _ = self._semestres()
        Inscription.objects.update(cycle='Licence')
        algo = self._matiere('Algorithmique', self.info, s1, credit=6, code='ALG1')
        anglais = self._matiere('Anglais', self.info, s1, credit=4)
        return s1, algo, anglais

    def test_listes_matieres_non_validees(self):
        """Listes de moyennes : ligne colorée et fenêtre des matières non validées (semestre, licence, cycle,
        générale, matricule seul) ; règles par UE : une matière compensée dans une UE validée est acquise."""
        from .models import Note
        from .notes import matieres_non_validees
        from .models import Resultat
        s1, _ = self._semestres()
        Inscription.objects.filter(filiere=self.info).update(cycle='Licence')
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        algo = self._matiere('Algorithmique', self.info, s1, credit=6)
        anglais = self._matiere('Anglais', self.info, s1, credit=4)
        Note.objects.create(etudiant=e0, matiere=algo, moyenne=7, moyenne_deposee=True)
        Note.objects.create(etudiant=e0, matiere=anglais, moyenne=3, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=algo, moyenne=8, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=anglais, moyenne=6, moyenne_deposee=True)
        self.connecter('scol')
        base = {'session': self.session.pk, 'programme': self.info.pk}
        for vue, f in (('semestre', {'semestre': s1.pk}), ('licence', {'licence': self.licence.pk}), ('cycle', {}),
                       ('generale', {})):
            r = self.client.get(reverse('notes_listes', args=[vue]), {**base, **f})
            lignes = {x.etudiant.matricule: x.non_validees for x in r.context['resultats']}
            self.assertEqual([m['matiere'] for m in lignes['M0']], ['Anglais'], vue)
            self.assertEqual((lignes['M0'][0]['note'], lignes['M0'][0]['motif']), (3, 'Sous le seuil'), vue)
            self.assertEqual(lignes['M1'], [], vue)
            self.assertContains(r, 'class="ligne-non-validee"', count=1)
            self.assertContains(r, '1 matière non validée')
            self.assertContains(r, 'id="modal-non-validees"')
        # Moyenne générale : ceux qui ont validé toutes leurs matières, ou au moins une non validée (rang conservé)
        url = reverse('notes_listes', args=['generale'])
        r = self.client.get(url, {**base, 'validation': 'toutes'})
        self.assertEqual([x.etudiant.matricule for x in r.context['resultats']], ['M1'])
        self.assertContains(r, 'toutes matières validées')
        r = self.client.get(url, {**base, 'validation': 'non'})
        self.assertEqual([(x.etudiant.matricule, x.rang_liste) for x in r.context['resultats']], [('M0', 2)])
        r = self.client.get(url, {**base, 'validation': 'toutes', 'imprimer': 'pdf'})
        self.assertEqual(r['Content-Type'], 'application/pdf')
        r = self.client.get(reverse('notes_listes', args=['cycle']), {**base, 'validation': 'toutes'})
        self.assertEqual(len(r.context['resultats']), 2)       # filtre propre à la moyenne générale
        self.assertNotContains(r, 'name="validation"')
        # Matricule seul : même fenêtre
        r = self.client.get(reverse('notes_listes', args=['generale']), {'session': self.session.pk, 'q': 'M0'})
        self.assertEqual([[m['matiere'] for m in x.non_validees] for x in r.context['resultats']], [['Anglais']])
        self.assertContains(r, 'id="donnees-non-validees"')
        # Note manquante (la matière est notée pour d'autres) : non validée, motif propre ; matière sans aucune
        # note : pas encore évaluée, ignorée
        histoire = self._matiere('Histoire', self.info, s1, credit=2)
        Note.objects.filter(etudiant=e1, matiere=anglais).delete()
        nv = matieres_non_validees([e1.pk], self.info.pk, Resultat.SEMESTRE, self.session.pk, s1.pk, self.licence.pk)
        self.assertEqual([(m['matiere'], m['motif']) for m in nv[e1.pk]], [('Anglais', 'Note manquante')])
        self.assertNotIn('Histoire', [m['matiere'] for m in nv[e1.pk]])
        histoire.delete()
        # Règlement par UE (Licence 2026, arrêté 879) : Anglais compensé dans l'UE validée → acquis
        from django.test import override_settings
        from django.conf import settings
        reglements = {**settings.GPED_NOTES.get('reglements', {}), 'test_ue': {'par_ue': True}}
        algo.ue_code = anglais.ue_code = 'UE1'
        algo.save()
        anglais.save()
        from . import notes as module_notes
        from unittest import mock
        with override_settings(GPED_NOTES={**settings.GPED_NOTES, 'reglements': reglements}), \
                mock.patch.object(module_notes, 'code_inscription', lambda insc, debuts=None: 'test_ue'):
            nv = matieres_non_validees([e0.pk], self.info.pk, Resultat.SEMESTRE, self.session.pk, s1.pk,
                                       self.licence.pk)
            self.assertEqual(nv, {})                     # UE : (7 × 6 + 3 × 4) / 10 = 5,4 ≥ 5
            Note.objects.filter(etudiant=e0, matiere=algo).update(moyenne_finale=4)
            nv = matieres_non_validees([e0.pk], self.info.pk, Resultat.SEMESTRE, self.session.pk, s1.pk,
                                       self.licence.pk)
            self.assertEqual([m['matiere'] for m in nv[e0.pk]], ['Algorithmique', 'Anglais'])   # UE à 3,6

    def test_listes_par_semestre_licence_cycle_et_moyenne_generale(self):
        """Menu Notes > Listes : semestre, licence, cycle (sans soutenance) et moyenne générale (avec), rangs, PDF."""
        from .models import Note, Soutenance
        s1, _ = self._semestres()
        Inscription.objects.filter(filiere=self.info).update(cycle='Licence')
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        m = self._matiere('Algorithmique', self.info, s1, credit=6)
        Note.objects.create(etudiant=e0, matiere=m, moyenne=7, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=m, moyenne=8, moyenne_deposee=True)
        # Soutenances : e0 passe devant e1 à la moyenne générale (7 × 0,87 + 10 × 0,13 = 7,39 > 8 × 0,87 + 2 × 0,13
        # = 7,22)
        for e, note in ((e0, 10), (e1, 2)):
            Soutenance.objects.create(etudiant=e, cycle='Licence', filiere=self.info, session=self.session,
                                      promotion=self.p18, note=note)
        self.connecter('scol')
        base = {'session': self.session.pk, 'programme': self.info.pk}

        def ordre(vue, **f):
            r = self.client.get(reverse('notes_listes', args=[vue]), {**base, **f})
            self.assertEqual(r.status_code, 200, vue)
            return [(x.etudiant.matricule, x.rang_liste) for x in r.context['resultats']]
        self.assertEqual(ordre('semestre', semestre=s1.pk), [('M1', 1), ('M0', 2)])
        self.assertEqual(ordre('licence', licence=self.licence.pk), [('M1', 1), ('M0', 2)])
        self.assertEqual(ordre('cycle'), [('M1', 1), ('M0', 2)])              # sans la soutenance
        self.assertEqual(ordre('generale'), [('M0', 1), ('M1', 2)])           # avec la soutenance
        # Recherche sur le seul matricule (le rang reste celui du groupe) ; tri par matricule ou par nom
        self.assertEqual(ordre('cycle', q='m0'), [('M0', 2)])
        self.assertEqual(ordre('cycle', q=e1.nom), [])                       # le nom n'est pas cherché
        self.assertEqual(ordre('cycle', tri='matricule'), [('M0', 2), ('M1', 1)])
        self.assertEqual(ordre('cycle', tri='inconnu'), [('M1', 1), ('M0', 2)])
        r = self.client.get(reverse('notes_listes', args=['cycle']), {**base, 'q': 'M9'})
        self.assertContains(r, 'matricule contenant « M9 »')
        self.assertContains(r, 'name="tri"')
        r = self.client.get(reverse('notes_listes', args=['cycle']), {**base, 'q': 'M1', 'tri': 'matricule',
                                                                       'imprimer': 'pdf'})
        self.assertEqual(r.content[:4], b'%PDF')
        # Matricule seul (sans programme ni semestre) : les résultats de l'étudiant, rang dans son groupe
        seul = {'session': self.session.pk, 'q': 'm0'}
        r = self.client.get(reverse('notes_listes', args=['semestre']), seul)
        self.assertTrue(r.context['par_matricule'])
        self.assertEqual([(x.semestre_id, x.rang_liste, x.effectif) for x in r.context['resultats']], [(s1.pk, 2, 2)])
        self.assertContains(r, 'recherche par matricule')
        r = self.client.get(reverse('notes_listes', args=['generale']), seul)
        self.assertEqual([(x.rang_liste, x.generale) for x in r.context['resultats']], [(1, 7.39)])
        r = self.client.get(reverse('notes_listes', args=['cycle']), seul)
        self.assertEqual([x.rang_liste for x in r.context['resultats']], [2])
        self.assertContains(self.client.get(reverse('notes_listes', args=['cycle']), {'q': 'M'}),
                            'tapez le matricule complet')
        self.assertContains(self.client.get(reverse('notes_listes', args=['cycle']), {'q': 'X9'}),
                            'le matricule « X9 »')
        # Liste légère : pas de recalcul tant que rien n'a changé ; une note modifiée ou « Actualiser » le relance
        from unittest import mock
        from . import notes as module_notes
        url = reverse('notes_listes', args=['cycle'])
        self.client.get(url, base)
        with mock.patch.object(module_notes, 'recalculer', wraps=module_notes.recalculer) as espion:
            self.client.get(url, base)
            self.assertEqual(espion.call_count, 0)
            self.client.get(url, {**base, 'actualiser': '1'})
            self.assertEqual(espion.call_count, 1)
            n = Note.objects.get(etudiant=e1, matiere=m)
            n.moyenne = 3
            n.save()                                     # signal : résultats périmés
            r = self.client.get(url, base)
            self.assertEqual(espion.call_count, 2)
            self.assertEqual([x.etudiant.matricule for x in r.context['resultats']], ['M0', 'M1'])
            self.client.get(url, base)
            self.assertEqual(espion.call_count, 2)
        n.moyenne = 8
        n.save()
        self.client.get(url, base)
        # Étudiant d'un programme hors du périmètre : introuvable (ici, un seul programme : sa liste, filtrée)
        self.connecter('info')
        self.assertContains(self.client.get(reverse('notes_listes', args=['cycle']), {'q': 'M2'}),
                            'matricule contenant « M2 »')
        self.connecter('scol')
        r = self.client.get(reverse('notes_listes', args=['generale']), base)
        self.assertContains(r, '7,39')
        # Choix incomplet : invitation à choisir ; vue inconnue : 404 ; PDF
        self.assertContains(self.client.get(reverse('notes_listes', args=['semestre']), base), 'sélectionnez')
        self.assertEqual(self.client.get(reverse('notes_listes', args=['autre'])).status_code, 404)
        for vue, f in (('semestre', {'semestre': s1.pk}), ('licence', {'licence': self.licence.pk}), ('cycle', {}),
                       ('generale', {})):
            r = self.client.get(reverse('notes_listes', args=[vue]), {**base, **f, 'imprimer': 'pdf'})
            self.assertEqual(r.content[:4], b'%PDF', vue)
        # Menu Notes : une entrée par groupe (Consulter, Saisir, Délibérer, Suivre) ; les pages du groupe en onglets
        r = self.client.get(reverse('notes_listes', args=['cycle']), base)
        for separateur in ('Consulter', 'Saisir', 'Délibérer', 'Suivre'):
            self.assertContains(r, f'<span>{separateur}</span>')
        for entree, nom in (('Listes des notes', 'notes_liste'), ('Saisie et import', 'notes_matieres'),
                            ('Résultats et délibération', 'notes_resultats'), ('Historique et fichiers', 'notes_historique')):
            self.assertContains(r, f'href="{reverse(nom)}">{entree}</a>', count=1)
        for onglet in ('Par matière', 'Par semestre', 'Par licence', 'Par cycle', 'Par moyenne générale'):
            self.assertContains(r, f'<span>{onglet}</span></a>')
        self.assertContains(r, 'class="onglet active" href="', count=1)
        # Les onglets gardent la session et le programme choisis
        self.assertContains(r, f'href="{reverse("notes_listes", args=["generale"])}?session={self.session.pk}'
                               f'&amp;programme={self.info.pk}"')
        # Autres groupes : saisie (saisie, import, autorisations), résultats (résultats, délibération), suivi
        for nom, onglets in (('notes_matieres', ('Saisie des notes', 'Importer des notes', 'Autorisations')),
                             ('notes_resultats', ('Résultats', 'Espace de délibération')),
                             ('notes_historique', ('Historique des notes', 'Fichiers importés'))):
            r = self.client.get(reverse(nom))
            for onglet in onglets:
                self.assertContains(r, f'<span>{onglet}</span></a>', msg_prefix=nom)
        self.assertNotContains(self.client.get(reverse('notes_resultats')), '<span>Validation des semestres</span>')
        # Autres sous-menus regroupés de la même façon : Étudiants, Soutenances (onglets des pages voisines)
        r = self.client.get(reverse('etudiants_liste'))
        for entree in ('Liste et statistiques', 'Inscriptions', 'Congés, exclusions, délégués'):
            self.assertContains(r, entree)
        for onglet in ('Liste des étudiants', 'Statistiques'):
            self.assertContains(r, f'<span>{onglet}</span>')
        r = self.client.get(reverse('inscription_creer'))
        for onglet in ('Préinscription', 'Inscription', 'Importer une liste', 'Demandes en ligne'):
            self.assertContains(r, f'<span>{onglet}</span>')
        r = self.client.get(reverse('soutenances_importer'))
        self.assertContains(r, '<span>Saisie des notes</span>')
        self.assertContains(r, 'class="onglet active" href="' + reverse('soutenances_importer'))

    def test_saisie_des_notes_par_matiere(self):
        import shutil, tempfile
        from django.test import override_settings
        from .models import Deliberation, Note, NoteHistorique, Resultat
        s1, algo, _ = self._preparer_notes()
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        url = reverse('notes_saisie', args=[algo.pk])

        self.connecter('dep')                                     # autre service : pas d'accès aux notes
        self.assertEqual(self.client.get(url).status_code, 403)
        self.connecter('info')                                    # chef de programme : ses matières
        r = self.client.get(url)
        self.assertContains(r, 'N0')
        self.assertContains(r, 'N1')
        self.assertNotContains(r, '>N2</b>')                      # inscrit en Génie civil (pas « N2 » seul :
                                                                  # le jeton CSRF aléatoire peut le contenir)
        gc = self._matiere('Topographie', self.gc, s1)
        self.assertEqual(self.client.get(reverse('notes_saisie', args=[gc.pk])).status_code, 404)

        # Une note invalide : rien n'est enregistré
        r = self.client.post(url, {f'controle_{e0.pk}': '6', f'examen_{e0.pk}': 'x'})
        self.assertContains(r, 'note invalide')
        self.assertFalse(Note.objects.exists())
        # Sans TP : 40 % + 60 % → 7,2 ; moyenne déposée 6,5 + rattrapage 7 → 7 « Session »
        r = self.client.post(url, {f'controle_{e0.pk}': '6', f'examen_{e0.pk}': '8',
                                   f'moyenne_{e1.pk}': '6,5', f'rattrapage_{e1.pk}': '7'})
        self.assertRedirects(r, url)
        n0, n1 = Note.objects.get(etudiant=e0, matiere=algo), Note.objects.get(etudiant=e1, matiere=algo)
        self.assertEqual((n0.saisie_par.username, n0.import_saisie), ('info', None))     # auteur de la saisie
        self.assertIsNotNone(n0.date_saisie)
        self.assertEqual((n0.moyenne, n0.moyenne_finale, n0.moyenne_deposee), (7.2, 7.2, False))
        self.assertEqual((n1.moyenne, n1.moyenne_finale, n1.par_session), (6.5, 7, True))
        self.assertTrue(Resultat.objects.filter(etudiant=e0, niveau=Resultat.SEMESTRE, semestre=s1).exists())
        # Modifier une note déjà saisie : motif ET justificatif PDF obligatoires, puis tracée
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        modif = {f'controle_{e0.pk}': '6', f'examen_{e0.pk}': '9', f'moyenne_{e1.pk}': '6,5', f'rattrapage_{e1.pk}': '7'}
        self.assertContains(self.client.post(url, modif), 'indiquez le motif et joignez le justificatif PDF')
        r = self.client.post(url, {**modif, 'motif': 'Erreur de report',
                                   'justificatif': SimpleUploadedFile('pv.txt', b'pas un pdf')})
        self.assertContains(r, 'doit être un fichier PDF')
        self.assertFalse(NoteHistorique.objects.exists())
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            self.client.post(url, {**modif, 'motif': 'Erreur de report',
                                   'justificatif': SimpleUploadedFile('pv.pdf', b'%PDF-1.4 pv')})
        h = NoteHistorique.objects.get()
        self.assertEqual((h.avant['examen'], h.apres['examen'], h.apres_deliberation), (8, 9, False))
        self.assertEqual((h.utilisateur.username, h.motif), ('info', 'Erreur de report'))
        self.assertTrue((pathlib_path(dossier) / 'prive' / h.justificatif.name).exists())

        # Délibéré : fermé au chef de programme, sauf pendant une autorisation du chef de la scolarité
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=s1)
        r = self.client.get(url)
        self.assertContains(r, 'disabled')
        self.assertContains(r, 'autorisation du chef de la scolarité')
        self.assertNotContains(r, 'bi-clock-history')                         # historique : pas pour un programme
        modif_jury = {**modif, f'examen_{e0.pk}': '10', 'motif': 'PV du jury'}
        self.assertEqual(self.client.post(url, {**modif_jury, 'justificatif': SimpleUploadedFile('pv.pdf', b'%PDF-1.4 pv')})
                         .status_code, 403)
        import datetime
        from django.utils import timezone
        from .models import AutorisationNotes
        a = AutorisationNotes.objects.create(session=self.session, date_debut=timezone.localdate(),
                                             date_fin=timezone.localdate() + datetime.timedelta(days=3))
        a.programmes.set([self.gc])                                           # autre programme : toujours fermé
        a.licences.set([self.licence])
        self.assertContains(self.client.get(url), 'disabled')
        a.programmes.add(self.info)
        r = self.client.get(url)
        self.assertNotContains(r, 'disabled')
        self.assertContains(r, "Autorisation de la scolarité jusqu'au")
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            self.client.post(url, {**modif_jury, 'justificatif': SimpleUploadedFile('pv.pdf', b'%PDF-1.4 pv')})
        h = NoteHistorique.objects.filter(apres_deliberation=True).get()
        self.assertEqual((h.motif, h.apres['examen']), ('PV du jury', 10))
        # La scolarité modifie un semestre délibéré sans autorisation ; elle voit l'historique de chaque note
        a.delete()
        self.connecter('scol')
        r = self.client.get(url)
        self.assertNotContains(r, 'disabled')
        self.assertContains(r, reverse('note_historique', args=[n0.pk]))

    def test_admin_niveaux_des_promotions(self):
        from django.contrib.auth.models import User
        User.objects.create_superuser('admin', password='x')
        self.client.login(username='admin', password='x')
        r = self.client.get(reverse('admin:pfe_promotion_licence_session_changelist'))
        self.assertContains(r, 'P18 · Licence 2 · 2024-2025')
        self.assertEqual(self.client.get(reverse('admin:pfe_promotion_licence_session_add')).status_code, 200)
        # Ajout direct : promotion, licence, session (un doublon est refusé)
        donnees = {'promotion': self.p20.pk, 'licence': self.l2.pk, 'session': self.s2425.pk}
        self.client.post(reverse('admin:pfe_promotion_licence_session_add'), donnees)
        self.assertTrue(Promotion_Licence_Session.objects.filter(promotion=self.p20, licence=self.l2).exists())
        r = self.client.post(reverse('admin:pfe_promotion_licence_session_add'), donnees)
        self.assertContains(r, 'existe déjà')
        # Depuis la promotion : ses niveaux par session, modifiables sur la même page
        r = self.client.get(reverse('admin:pfe_promotion_change', args=[self.p18.pk]))
        self.assertContains(r, 'Niveaux par session')

    def test_releves_delivres_nombre_affiche_regle_dans_l_admin(self):
        from django.contrib.auth.models import User
        from .models import ReglageAffichage, ReleveNote
        e = Etudiant.objects.get(matricule='M0')
        rel = [ReleveNote.objects.create(type='E', etudiant=e, filiere=self.info) for _ in range(3)]
        self.connecter('scol')
        # Sans réglage : 50 par défaut, tout est affiché
        r = self.client.get(reverse('releves'))
        self.assertEqual(len(r.context['page']), 3)
        # Réglage à 2 dans l'admin : les 2 derniers seulement, pour tout le monde
        User.objects.create_superuser('admin', password='x')
        self.client.login(username='admin', password='x')
        url_admin = reverse('admin:pfe_reglageaffichage_add')
        self.client.post(url_admin, {'nb_releves': '2'})
        self.assertEqual(ReglageAffichage.actuel().nb_releves, 2)
        self.assertEqual(self.client.get(url_admin).status_code, 403)              # une seule ligne
        reglage = ReglageAffichage.objects.get()
        self.assertEqual(self.client.get(reverse('admin:pfe_reglageaffichage_delete', args=[reglage.pk])).status_code,
                         403)
        self.connecter('scol')
        r = self.client.get(reverse('releves'))
        self.assertEqual([x.pk for x in r.context['page']], [rel[2].pk, rel[1].pk])
        self.assertNotContains(r, 'sur 3')
        # La recherche trouve aussi celui qui n'est pas affiché
        r = self.client.get(reverse('releves'), {'r': rel[0].num_ref})
        self.assertEqual([x.pk for x in r.context['page']], [rel[0].pk])
        # Un relevé délivré après le réglage s'ajoute : 2 + 1 = 3 (le plus ancien reste masqué)
        nouveau = ReleveNote.objects.create(type='E', etudiant=e, filiere=self.gc)
        r = self.client.get(reverse('releves'))
        self.assertEqual([x.pk for x in r.context['page']], [nouveau.pk, rel[2].pk, rel[1].pk])
        self.assertNotContains(r, '3 relevés')                           # nombre masqué pour l'instant
        # Réenregistrer le même nombre ne change rien ; un nouveau nombre fait repartir le décompte
        reglage.save()
        self.assertEqual(len(self.client.get(reverse('releves')).context['page']), 3)
        reglage.nb_releves = 1
        reglage.save()
        self.assertEqual([x.pk for x in self.client.get(reverse('releves')).context['page']], [nouveau.pk])
        # Hors de l'espace admin : la scolarité n'a pas accès au réglage
        self.assertNotEqual(self.client.get(reverse('admin:pfe_reglageaffichage_change', args=[reglage.pk])).status_code,
                            200)

    def test_releves_et_attestations_25_par_page(self):
        from .models import Attestation, ReleveNote
        e = Etudiant.objects.get(matricule='M0')
        rel = [ReleveNote.objects.create(type='E', etudiant=e, filiere=self.info) for _ in range(35)]
        att = [Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=e, licence=self.licence,
                                          filiere=self.info, session=self.session) for _ in range(35)]
        self.connecter('scol')
        # Relevés : les 35 (réglage par défaut : 50) sur deux pages, la recherche aussi
        r = self.client.get(reverse('releves'))
        self.assertEqual((len(r.context['page']), r.context['page'].paginator.num_pages), (25, 2))
        self.assertContains(r, '1 / 2')
        r = self.client.get(reverse('releves'), {'page': 2})
        self.assertEqual([x.pk for x in r.context['page']], [x.pk for x in reversed(rel[:10])])
        self.assertEqual(len(self.client.get(reverse('releves'), {'r': 'SS', 'page': 2}).context['page']), 10)
        # Étudiant ouvert : il reste ouvert en changeant de page
        self.assertContains(self.client.get(reverse('releves'), {'etudiant': e.pk}), f'?etudiant={e.pk}&r=&session=&page=2')
        # Attestations : même chose
        url = reverse('attestations_type', args=['inscription'])
        r = self.client.get(url)
        self.assertEqual((len(r.context['page']), r.context['page'].paginator.num_pages), (25, 2))
        self.assertEqual(len(self.client.get(url, {'page': 2}).context['page']), 10)
        self.assertEqual({x.pk for x in self.client.get(url, {'page': 2}).context['page']}, {x.pk for x in att[:10]})

    def test_releves_et_attestations_par_session(self):
        from .models import Attestation, ReleveNote
        e = Etudiant.objects.get(matricule='M0')
        annuel = ReleveNote.objects.create(type='A', etudiant=e, filiere=self.info, session=self.s2425,
                                           licence=self.licence)
        ReleveNote.objects.create(type='A', etudiant=e, filiere=self.info, session=self.session, licence=self.licence)
        ReleveNote.objects.create(type='E', etudiant=e, filiere=self.info)               # extrait : sans session
        ancienne = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=e, licence=self.licence,
                                              filiere=self.info, session=self.s2425)
        Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=e, licence=self.licence,
                                   filiere=self.info, session=self.session)
        fin = Attestation.objects.create(type=Attestation.FIN_ETUDES, etudiant=e, licence=self.licence,
                                         filiere=self.info, session_actuelle=self.s2425)
        self.connecter('scol')
        r = self.client.get(reverse('releves'))
        self.assertEqual(len(r.context['page']), 3)
        self.assertContains(r, f'<option value="{self.s2425.pk}">')
        r = self.client.get(reverse('releves'), {'session': self.s2425.pk})
        self.assertEqual([x.pk for x in r.context['page']], [annuel.pk])
        self.assertContains(r, f'<option value="{self.s2425.pk}" selected>')
        self.assertEqual(len(self.client.get(reverse('releves'), {'session': self.s2425.pk, 'r': 'SOW'})
                             .context['page']), 0)
        url = reverse('attestations_type', args=['inscription'])
        self.assertEqual(len(self.client.get(url).context['page']), 2)
        self.assertEqual([x.pk for x in self.client.get(url, {'session': self.s2425.pk}).context['page']],
                         [ancienne.pk])
        # Sans session (fin d'études) : celle où elle a été délivrée
        r = self.client.get(reverse('attestations_type', args=['fin-etudes']), {'session': self.s2425.pk})
        self.assertEqual([x.pk for x in r.context['page']], [fin.pk])

    def test_super_utilisateur_modifie_les_notes_sans_justificatif(self):
        self._prive()
        from django.contrib.auth.models import User
        from .forms import ImportNotesForm
        from .models import Note, NoteHistorique
        from .notes import MOTIF_SUPER_UTILISATEUR
        from .roles import Profil, SCOLARITE
        s1, algo, _ = self._preparer_notes()
        e0 = Etudiant.objects.get(matricule='M0')
        Note.objects.create(etudiant=e0, matiere=algo, examen=6)
        url = reverse('notes_saisie', args=[algo.pk])
        # Scolarité : motif et PDF toujours obligatoires
        self.connecter('scol')
        self.assertContains(self.client.post(url, {f'examen_{e0.pk}': '8'}), 'indiquez le motif')
        # Super utilisateur : ni motif ni PDF, modification tracée avec la mention
        User.objects.create_superuser('admin', password='x')
        self.client.login(username='admin', password='x')
        self.assertContains(self.client.get(url), 'sont <strong>facultatifs</strong> pour vous')
        self.assertRedirects(self.client.post(url, {f'examen_{e0.pk}': '8'}), url)
        h = NoteHistorique.objects.get()
        self.assertEqual((h.avant['examen'], h.apres['examen'], h.motif, h.justificatif.name),
                         (6, 8, MOTIF_SUPER_UTILISATEUR, ''))
        # Un fichier joint doit quand même être un vrai PDF
        r = self.client.post(url, {f'examen_{e0.pk}': '9', 'justificatif': SimpleUploadedFile('pv.txt', b'texte')})
        self.assertContains(r, 'doit être un fichier PDF')
        # Import : PDF de l'enseignant facultatif pour lui seul, même pour modifier une note enregistrée
        from .import_notes import importer_notes
        self.assertFalse(ImportNotesForm(profil=Profil(SCOLARITE, superuser=True)).fields['pdf_enseignant'].required)
        modif = fichier_xlsx([['matricule', 'matiere', 'session', 'controle', 'tp', 'examen', 'moyenne', 'rattrapage'],
                              ['M0', 'Algorithmique', '2025-2026', None, None, 7, None, None]])
        r = importer_notes(modif, Profil(SCOLARITE, superuser=True), User.objects.get(username='admin'))
        self.assertEqual((r.mises_a_jour, r.erreurs), (1, []))
        self.assertEqual(Note.objects.get(etudiant=e0, matiere=algo).examen, 7)

    def test_saisie_cascade_et_un_seul_etudiant(self):
        from urllib.parse import quote
        from .models import Note
        s1, algo, anglais = self._preparer_notes()
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        self.connecter('info')
        # Cascade : licence proposée une fois le programme choisi, matières une fois le semestre choisi
        base = reverse('notes_matieres')
        r = self.client.get(base, {'session': self.session.pk, 'programme': self.info.pk})
        self.assertEqual([l.pk for l in r.context['c_licences']], [self.licence.pk])
        self.assertEqual(r.context['c_matieres'], [])
        r = self.client.get(base, {'session': self.session.pk, 'programme': self.info.pk, 'licence': self.licence.pk,
                                   'semestre': s1.pk})
        self.assertEqual([m.nom for m in r.context['c_matieres']], ['Algorithmique', 'Anglais'])
        self.assertContains(r, f'data-url="{reverse("notes_saisie", args=[algo.pk])}"')
        # Programme d'un autre service ou licence sans matière : choix vidés
        r = self.client.get(base, {'programme': self.gc.pk, 'licence': self.l2.pk})
        self.assertEqual((r.context['cascade']['programme'], r.context['cascade']['licence']), (self.info.pk, None))
        # Sans JavaScript : la matière choisie ouvre la saisie (seulement une matière visible)
        self.assertRedirects(self.client.get(base, {'matiere': algo.pk}), reverse('notes_saisie', args=[algo.pk]))
        gc = self._matiere('Topographie', self.gc, s1)
        self.assertEqual(self.client.get(base, {'matiere': gc.pk}).status_code, 200)
        # La grille montre la cascade préremplie
        r = self.client.get(reverse('notes_saisie', args=[algo.pk]))
        self.assertEqual(r.context['cascade']['matiere'], algo.pk)
        self.assertContains(r, 'id="cascade-matiere"')

        # Crayon de la liste des notes : seulement cet étudiant, puis retour à la liste
        Note.objects.create(etudiant=e0, matiere=algo, examen=6)
        Note.objects.create(etudiant=e1, matiere=algo, examen=7)
        liste = reverse('notes_liste') + '?session=' + str(self.session.pk) + '&page=1'
        r = self.client.get(liste)
        lien = f'{reverse("notes_saisie", args=[algo.pk])}?etudiant={e0.pk}&amp;retour={quote(liste, safe="")}'
        self.assertContains(r, lien)
        url = f'{reverse("notes_saisie", args=[algo.pk])}?etudiant={e0.pk}&retour={quote(liste, safe="")}'
        r = self.client.get(url)
        self.assertEqual([l['etudiant'].pk for l in r.context['lignes']], [e0.pk])
        self.assertContains(r, 'Modification de la note de')
        self.assertNotContains(r, f'examen_{e1.pk}')
        # Saisie d'une nouvelle note (Anglais, pas de justificatif) : retour à la liste
        r = self.client.post(f'{reverse("notes_saisie", args=[anglais.pk])}?etudiant={e1.pk}&retour={quote(liste, safe="")}',
                             {f'examen_{e1.pk}': '8', f'examen_{e0.pk}': '2'})
        self.assertRedirects(r, liste, fetch_redirect_response=False)
        self.assertEqual(list(Note.objects.filter(matiere=anglais).values_list('etudiant_id', flat=True)), [e1.pk])
        # Adresse de retour extérieure ignorée : on reste sur la saisie
        r = self.client.post(f'{reverse("notes_saisie", args=[anglais.pk])}?etudiant={e1.pk}&retour=https://pirate.example/',
                             {f'examen_{e1.pk}': '8'})
        self.assertRedirects(r, f'{reverse("notes_saisie", args=[anglais.pk])}?etudiant={e1.pk}&retour=https://pirate.example/',
                             fetch_redirect_response=False)

    def test_notes_annee_ecoulee_reservees_aux_chefs(self):
        from .models import Matiere, Note, Personnel
        s1, _ = self._semestres()
        e0 = Etudiant.objects.get(matricule='M0')
        Inscription.objects.create(etudiant=e0, session=self.s2425, licence=self.l2, filiere=self.info)
        ancienne = Matiere.objects.create(nom='Réseaux', filiere=self.info, semestre=s1, licence=self.l2,
                                          session=self.s2425, credit=6)
        Note.objects.create(etudiant=e0, matiere=ancienne, moyenne=6, moyenne_deposee=True)
        url = reverse('notes_saisie', args=[ancienne.pk])
        post = {f'moyenne_{e0.pk}': '9', 'motif': 'x', 'justificatif': SimpleUploadedFile('pv.pdf', b'%PDF-1.4 x')}
        # Ni le chef de programme ni un agent de la scolarité (non chefs) ne la modifient
        for login in ('info', 'scol'):
            self.connecter(login)
            r = self.client.get(url)
            self.assertContains(r, 'Année écoulée')
            self.assertContains(r, 'disabled')
            self.assertEqual(self.client.post(url, post).status_code, 403)
        # Chef de programme coché « Chef » mais Informatique n'est pas un département : toujours refusé
        Personnel.objects.filter(utilisateur__username='info').update(chef=True)
        self.connecter('info')
        self.assertEqual(self.client.post(url, post).status_code, 403)
        # Même chef de département : un programme ne rouvre une année écoulée que sur autorisation
        Service.objects.filter(pk=self.info.pk).update(departement=self.info)
        self.assertContains(self.client.get(url), 'disabled')
        import datetime
        from django.utils import timezone
        from .models import AutorisationNotes
        a = AutorisationNotes.objects.create(session=self.s2425, date_debut=timezone.localdate(),
                                             date_fin=timezone.localdate() + datetime.timedelta(days=1))
        a.programmes.set([self.info])
        a.licences.set([self.l2])
        self.assertNotContains(self.client.get(url), 'disabled')
        a.delete()
        # Chef de la scolarité : peut modifier
        Personnel.objects.filter(utilisateur__username='scol').update(chef=True)
        self.connecter('scol')
        self.assertNotContains(self.client.get(url), 'disabled')

    def test_pieces_du_dossier(self):
        """Scan (photos) ou PDF → un PDF compressé dans le stockage privé ; scolarité seulement."""
        import shutil, tempfile
        from django.test import override_settings
        from PIL import Image
        from .models import PieceDossier
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        e0 = Etudiant.objects.get(matricule='M0')
        insc = Inscription.objects.get(etudiant=e0)
        url = reverse('piece_ajouter', args=[e0.pk])

        def photo(nom='page.jpg', taille=(2400, 3200)):
            b = io.BytesIO()
            Image.new('RGB', taille, (240, 240, 235)).save(b, 'JPEG', quality=95)
            return SimpleUploadedFile(nom, b.getvalue(), 'image/jpeg')

        self.connecter('info')                                         # chef de programme : pas d'accès
        self.assertEqual(self.client.post(url, {'type': 'acte_naissance'}).status_code, 403)
        self.assertNotContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk])), 'Dossier de l')
        self.connecter('scol')
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            # Deux photos de pages → un PDF de 2 pages, petit
            r = self.client.post(url, {'type': 'acte_naissance', 'pages': [photo('p1.jpg'), photo('p2.jpg')]}, follow=True)
            self.assertContains(r, 'Acte de naissance ajouté au dossier (2 pages')
            p = PieceDossier.objects.get()
            self.assertEqual((p.pages, p.par_etudiant, p.utilisateur.username), (2, False, 'scol'))
            chemin = pathlib_path(dossier) / 'prive' / p.fichier.name
            self.assertTrue(chemin.read_bytes().startswith(b'%PDF-'))
            self.assertLess(p.taille, 300 * 1024)
            # Un nouveau dépôt du même type remplace l'ancien (fichier supprimé)
            self.client.post(url, {'type': 'acte_naissance', 'pages': [SimpleUploadedFile('acte.pdf', b'%PDF-1.4 acte')]})
            self.assertEqual(PieceDossier.objects.count(), 1)
            self.assertFalse(chemin.exists())
            # Refusés : PDF trop lourd, PDF + photo, fichier qui n'est pas une image
            r = self.client.post(url, {'type': 'diplome_bac', 'pages': [SimpleUploadedFile('x.pdf', b'%PDF-' + b'0' * (3 * 1024 * 1024))]}, follow=True)
            self.assertContains(r, 'PDF trop lourd')
            r = self.client.post(url, {'type': 'diplome_bac', 'pages': [SimpleUploadedFile('x.pdf', b'%PDF-1.4'), photo()]}, follow=True)
            self.assertContains(r, "s&#x27;envoie seul")
            r = self.client.post(url, {'type': 'diplome_bac', 'pages': [SimpleUploadedFile('x.txt', b'texte')]}, follow=True)
            self.assertContains(r, 'seuls les PDF et les images')
            # Consultation (scolarité) et suppression
            p = PieceDossier.objects.get()
            self.assertContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk])), 'Acte de naissance')
            r = self.client.get(reverse('piece_voir', args=[p.pk]))
            self.assertEqual((r['Content-Type'], b''.join(r.streaming_content)), ('application/pdf', b'%PDF-1.4 acte'))
            self.connecter('info')
            self.assertEqual(self.client.get(reverse('piece_voir', args=[p.pk])).status_code, 403)
            self.connecter('scol')
            self.client.post(reverse('piece_supprimer', args=[p.pk]))
            self.assertFalse(PieceDossier.objects.exists())

    def _prive(self):
        """Stockage privé temporaire : un import réel garde le fichier importé et le PDF de l'enseignant."""
        import shutil, tempfile
        from django.test import override_settings
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        reglages = override_settings(BASE_DIR=pathlib_path(dossier))
        reglages.enable()
        self.addCleanup(reglages.disable)
        return dossier

    def _espace(self):
        """Espace étudiant : cache local (essais limités) et dossier privé temporaires."""
        import shutil, tempfile
        from django.core.cache import cache
        from django.test import override_settings
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        reglages = override_settings(BASE_DIR=pathlib_path(dossier), CACHES={
            'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
        reglages.enable()
        self.addCleanup(reglages.disable)
        cache.clear()
        return dossier

    def test_semestres_de_meme_nom_dans_plusieurs_niveaux(self):
        from django.contrib.auth.models import User
        from django.db import IntegrityError, transaction
        from .import_matieres import importer_matieres
        from .models import Matiere, Semestre
        from .roles import get_profil
        m1 = Licence.objects.create(nom='MASTER 1')
        s1_l1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        s1_m1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=m1)          # même nom, autre niveau
        with self.assertRaises(IntegrityError), transaction.atomic():
            Semestre.objects.create(nom='SEMESTRE 1', licence=m1)                         # doublon dans le niveau
        # Administration : ajout du même nom pour un autre niveau
        User.objects.create_superuser('admin', password='x')
        self.client.login(username='admin', password='x')
        m2 = Licence.objects.create(nom='MASTER 2')
        self.client.post(reverse('admin:pfe_semestre_add'), {'nom': 'SEMESTRE 1', 'abrege': 'S1', 'licence': m2.pk})
        self.assertEqual(Semestre.objects.filter(nom='SEMESTRE 1').count(), 3)
        r = self.client.post(reverse('admin:pfe_semestre_add'), {'nom': 'SEMESTRE 1', 'abrege': 'S1', 'licence': m2.pk})
        self.assertContains(r, 'existe déjà')
        # Import des matières : le semestre est cherché dans le niveau de la ligne
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('matieres_liste')).wsgi_request)
        entetes = ['nom', 'programme', 'licence', 'semestre', 'session', 'credit', 'cycle']
        r = importer_matieres(fichier_xlsx([entetes, ['Thermique', 'Informatique', 'MASTER 1', 'SEMESTRE 1',
                                                      self.session.annee, 4, 'Master'],
                                            ['Algèbre', 'Informatique', 'Licence 1', 'S1', self.session.annee, 4,
                                             'Licence']]),
                              scol)
        self.assertEqual(r.erreurs, [])
        self.assertEqual(Matiere.objects.get(nom='Thermique').semestre, s1_m1)
        self.assertEqual(Matiere.objects.get(nom='Algèbre').semestre, s1_l1)
        Licence.objects.create(nom='MASTER 3')
        r = importer_matieres(fichier_xlsx([entetes, ['Projet', 'Informatique', 'MASTER 3', 'SEMESTRE 1',
                                                      self.session.annee, 4, 'Master']]), scol, simulation=True)
        self.assertIn("créez-le pour MASTER 3", r.erreurs[0][1])

    def test_impression_groupee_des_attestations_d_inscription(self):
        """Premières années d'un programme : écartés (autre programme, redoublant, préinscrit) avec leur motif ;
        une attestation déjà délivrée garde son numéro ; un seul PDF (ou un ZIP pour tous les programmes)."""
        import zipfile
        from .models import Attestation
        url = reverse('attestations_groupees')
        m0, m1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        # M1 a aussi été inscrit en Génie civil : ce n'est pas sa première inscription
        Inscription.objects.create(etudiant=m1, session=self.s2425, licence=self.licence, filiere=self.gc)
        red = Etudiant.objects.create(matricule='R1', prenom='Red', nom='OUBLANT', email='r1@t.local')
        Inscription.objects.create(etudiant=red, session=self.session, licence=self.licence, filiere=self.info,
                                   redouble=True)
        pre = Etudiant.objects.create(matricule='P1', prenom='Pre', nom='INSCRIT', email='p1@t.local', preinscrit=True)
        Inscription.objects.create(etudiant=pre, session=self.session, licence=self.licence, filiere=self.info)
        deja = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=m0, licence=self.licence,
                                          session=self.session, filiere=self.info)
        # Réservé à ceux qui gèrent les attestations
        self.connecter('dep')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('attestations_type', args=['inscription'])), url)
        params = {'session': self.session.pk, 'programme': self.info.pk}
        r = self.client.get(url, params)
        g = r.context['groupes'][0]
        self.assertEqual([i.etudiant.matricule for i in g.retenus], ['M0'])
        self.assertEqual(dict((i.etudiant.matricule, m) for i, m in g.ecartes),
                         {'M1': 'Inscrit aussi en Génie civil', 'R1': 'Redoublant',
                          'P1': 'Préinscrit (inscription pas encore faite)'})
        # Redoublants inclus sur demande ; délivrer : une seule nouvelle, M0 garde son numéro
        params['redoublants'] = '1'
        r = self.client.post(url, {**params, 'action': 'delivrer'})
        self.assertRedirects(r, f"{url}?session={self.session.pk}&programme={self.info.pk}&redoublants=1&pret=1",
                             fetch_redirect_response=False)
        self.assertEqual(Attestation.objects.filter(type=Attestation.INSCRIPTION).count(), 2)
        self.assertEqual(Attestation.objects.get(etudiant=m0).num_ref, deja.num_ref)
        self.client.post(url, {**params, 'action': 'delivrer'})                 # jamais de doublon
        self.assertEqual(Attestation.objects.filter(type=Attestation.INSCRIPTION).count(), 2)
        r = self.client.get(url, {**params, 'pdf': '1'})
        self.assertEqual(r['Content-Type'], 'application/pdf')
        self.assertEqual(r.content.count(b'/Type /Page') - r.content.count(b'/Type /Pages'), 2)   # une page chacun
        # Tous les programmes : un PDF par programme dans un ZIP
        self.client.post(url, {'session': self.session.pk, 'programme': 'tous', 'action': 'delivrer'})
        r = self.client.get(url, {'session': self.session.pk, 'programme': 'tous', 'pdf': '1'})
        noms = zipfile.ZipFile(io.BytesIO(r.content)).namelist()
        self.assertEqual(len(noms), 2)
        self.assertTrue(all(n.endswith('.pdf') for n in noms))
        # Master : la Licence faite dans un autre programme ne l'écarte pas ; un autre Master, si
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        autre_master = Service.objects.create(nom='MASTER EN GENIE CIVIL', code='M04', programme=True, cycle='Master')
        m1_niv = Licence.objects.create(nom='M1')
        for mat, deux_masters in (('MA', False), ('MB', True)):
            e = Etudiant.objects.create(matricule=mat, prenom='Ma', nom=f'STER{mat}', email=f'{mat}@t.local')
            Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l3, filiere=self.info,
                                       cycle='Licence')
            Inscription.objects.create(etudiant=e, session=self.session, licence=m1_niv, filiere=master, cycle='Master')
            if deux_masters:
                Inscription.objects.create(etudiant=e, session=self.s2425, licence=m1_niv, filiere=autre_master,
                                           cycle='Master')
        g = self.client.get(url, {'session': self.session.pk, 'programme': master.pk}).context['groupes'][0]
        self.assertEqual([i.etudiant.matricule for i in g.retenus], ['MA'])
        self.assertEqual([m for _, m in g.ecartes], ['Inscrit aussi en MASTER EN GENIE CIVIL'])

    def test_attestations_annee_du_master(self):
        from .attestations import contenu_inscription, contenu_niveau, infos_publiques
        from .models import Attestation, Semestre
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1, m2 = Licence.objects.create(nom='M1'), Licence.objects.create(nom='M2')
        e = Etudiant.objects.get(matricule='M0')

        def textes(licence):
            a = Attestation(etudiant=e, licence=licence, filiere=master, session=self.session, num_ref='ESSAI')
            return (' '.join(str(x) for x in contenu_inscription(a)[1]),
                    ' '.join(str(x) for x in contenu_niveau(a)[1]), dict(infos_publiques(a))['Niveau'])
        inscription, niveau, qr = textes(m1)
        self.assertIn('a été inscrit·e en <b>première année du Master (M1)</b> du Programme', inscription)
        self.assertIn('pratiques de la <b>première année du Master (M1)</b> au compte', niveau)
        self.assertEqual(qr, 'première année du Master (M1)')
        # Master : l'année seule, même quand le niveau a ses semestres
        Semestre.objects.create(nom='SEMESTRE 3', abrege='S3', licence=m2)
        Semestre.objects.create(nom='SEMESTRE 4', abrege='S4', licence=m2)
        inscription, niveau, qr = textes(m2)
        self.assertIn('a été inscrit·e en <b>deuxième année du Master (M2)</b> du Programme', inscription)
        self.assertIn('pratiques de la <b>deuxième année du Master (M2)</b> au compte', niveau)
        self.assertEqual(qr, 'deuxième année du Master (M2)')
        for texte in (inscription, niveau, qr):
            self.assertNotIn('Semestre', texte)
        # Les autres étudiants : les semestres restent
        Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        Semestre.objects.create(nom='SEMESTRE 2', abrege='S2', licence=self.licence)
        a = Attestation(etudiant=e, licence=self.licence, filiere=self.info, session=self.session, num_ref='ESSAI')
        self.assertIn('aux <b>Semestres S1 et S2</b> (Licence 1)', contenu_inscription(a)[1][0])
        self.assertIn('des Semestres <b>S1 et S2</b> (Licence 1)', contenu_niveau(a)[1][0])
        self.assertEqual(dict(infos_publiques(a))['Niveau'], 'Semestres S1 et S2 (Licence 1)')
        # Semestres dans l'ordre : S9 avant S10
        l5 = Licence.objects.create(nom='LICENCE 5')
        Semestre.objects.create(nom='SEMESTRE 9', abrege='S9', licence=l5)
        Semestre.objects.create(nom='SEMESTRE 10', abrege='S10', licence=l5)
        a.licence = l5
        self.assertIn('aux <b>Semestres S9 et S10</b> (LICENCE 5)', contenu_inscription(a)[1][0])

    def test_entete_service_des_etudes_avancees_en_master(self):
        from unittest import mock
        from django.utils import timezone
        from reportlab.pdfgen.canvas import Canvas
        from . import attestation_soutenance
        from .attestations import pdf_attestation
        from .models import Attestation
        from .signataires import SERVICE_ETUDES_AVANCEES, signataire_attestation, signataire_inscription
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1 = Licence.objects.create(nom='M1')
        e = Etudiant.objects.get(matricule='M0')
        p = Personnel.objects.get(utilisateur__username='info')
        Personnel.objects.filter(pk=p.pk).update(chef=True, civilite='Dr', prenom='Awa', nom='Bah', fonc='Directeur')
        p.service.add(master)

        def attestation(type_, filiere=master, licence=m1, cycle=None):
            return Attestation(type=type_, etudiant=e, licence=licence, filiere=filiere, session=self.session,
                               cycle=cycle, num_ref='ESSAI', date_delivrance=timezone.localdate())

        def textes_dessines(produire):
            vus = []
            original = Canvas.drawCentredString

            def espion(c, x, y, texte, *a, **k):
                vus.append(str(texte))
                return original(c, x, y, texte, *a, **k)
            with mock.patch.object(Canvas, 'drawCentredString', espion):
                produire()
            return vus
        # Toutes les attestations imprimées : le service, plus le programme
        for type_ in (Attestation.ORIENTATION, Attestation.INSCRIPTION, Attestation.NIVEAU, Attestation.FIN_ETUDES):
            a = attestation(type_, cycle='Master' if type_ == Attestation.FIN_ETUDES else None)
            self.assertEqual(signataire_attestation(a).service, SERVICE_ETUDES_AVANCEES)
            textes = textes_dessines(lambda: pdf_attestation(a))
            self.assertIn(SERVICE_ETUDES_AVANCEES, textes)
            self.assertNotIn('MASTER EN ENERGIE', textes)
        self.assertEqual(signataire_attestation(attestation(Attestation.INSCRIPTION)).nom, 'Dr Awa BAH')
        # Soutenance : le bandeau de gauche
        ecrits = []
        with mock.patch.object(attestation_soutenance, '_ecrit_espace', lambda c, x, y, texte, *a, **k: ecrits.append(texte)):
            attestation_soutenance._bandeau(Canvas(io.BytesIO()), attestation(Attestation.SOUTENANCE, cycle='Master'), None,
                                            'Helvetica', 'Helvetica-Bold')
        self.assertIn(SERVICE_ETUDES_AVANCEES, ecrits)
        # Master sans chef enregistré : la scolarité signe, l'en-tête reste celui du Master
        self.assertEqual(signataire_attestation(attestation(Attestation.INSCRIPTION, filiere=None)).service,
                         SERVICE_ETUDES_AVANCEES)
        # Autres étudiants : la scolarité ; relevés et fiche d'inscription du Master : inchangés
        autre = attestation(Attestation.INSCRIPTION, filiere=self.info, licence=self.licence)
        self.assertEqual(signataire_attestation(autre).service, 'SERVICE SCOLARITÉ')
        ecrits.clear()
        with mock.patch.object(attestation_soutenance, '_ecrit_espace', lambda c, x, y, texte, *a, **k: ecrits.append(texte)):
            attestation_soutenance._bandeau(Canvas(io.BytesIO()), autre, None, 'Helvetica', 'Helvetica-Bold')
        self.assertIn('SERVICE DE LA SCOLARITÉ', ecrits)
        insc = Inscription.objects.create(etudiant=e, session=self.s2425, licence=m1, filiere=master, cycle='Master')
        self.assertEqual(signataire_inscription(insc).service, 'MASTER EN ENERGIE')

    def test_reference_sea_pour_le_master(self):
        from django.utils import timezone
        from .models import Attestation, Matiere, Note, ReleveNote, Semestre
        annee = str(timezone.localdate().year)[-2:]
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1 = Licence.objects.create(nom='M1')
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=m1)
        e = Etudiant.objects.get(matricule='M0')
        insc = Inscription.objects.create(etudiant=e, session=self.s2425, licence=m1, filiere=master, cycle='Master')
        self.connecter('scol')

        # Numérotation continue : seul le suffixe change (numéros attribués par les écrans)
        url = reverse('attestations_type', args=['inscription'])
        self.assertContains(self.client.get(url), 'SEA pour le Master')
        self.client.post(url, {'matricule': 'M0', 'licence': m1.pk})
        self.assertEqual(Attestation.objects.get().num_ref, f'0001/IST/SEA/{annee}')
        from .models import Matiere, Note
        energie = Matiere.objects.create(nom='Énergie', filiere=master, semestre=s1, licence=m1, session=self.s2425,
                                         credit=6)
        n = Note.objects.create(etudiant=e, matiere=energie, moyenne=8, moyenne_deposee=True)
        n.calculer()
        n.save()
        self.client.post(reverse('attestations_type', args=['niveau']), {'matricule': 'M0', 'licence': m1.pk})
        self.assertEqual(Attestation.objects.get(type=Attestation.NIVEAU).num_ref, f'0002/IST/SEA/{annee}')
        self.client.post(url, {'matricule': 'M1', 'licence': self.licence.pk})
        self.assertEqual(Attestation.objects.get(etudiant__matricule='M1').num_ref, f'0003/IST/SS/{annee}')
        self.assertEqual(Attestation.prochaine_reference(Attestation.INSCRIPTION, master=True),
                         f'0004/IST/SEA/{annee}')
        # L'orientation reste en DG, comme pour tous
        self.assertEqual(Attestation.prochaine_reference(Attestation.ORIENTATION, master=True),
                         f'0004/IST/DG/{annee}')
        self.assertNotContains(self.client.get(reverse('attestations_type', args=['orientation'])),
                               'SEA pour le Master')

        # Relevés : semestre et extrait du Master en SEA, même compteur unique que les attestations (0004 après 0003)
        self.assertContains(self.client.get(reverse('releves')), 'SEA pour le Master')
        matiere = Matiere.objects.create(nom='Thermique', filiere=master, semestre=s1, licence=m1, session=self.s2425,
                                         credit=6)
        Note.objects.create(etudiant=e, matiere=matiere, moyenne=7, moyenne_deposee=True)
        self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': insc.pk, 'semestre': s1.pk})
        self.assertEqual(ReleveNote.objects.get().num_ref, f'0004/IST/SEA/{annee}')
        extrait = ReleveNote.objects.create(type='E', etudiant=e, filiere=master)
        self.assertEqual(extrait.num_ref, f'0005/IST/SEA/{annee}')
        autre = ReleveNote.objects.create(type='E', etudiant=e, filiere=self.info)
        self.assertEqual(autre.num_ref, f'0006/IST/SS/{annee}')

        # Directeur de Master : tout est annoncé en SEA
        u = User.objects.create_user('directeur', password='x')
        p = Personnel.objects.create(utilisateur=u, prenom='Awa', nom='Bah', telephone='901', email='dir@t.local',
                                     fonc='Directeur du Master', chef=True)
        p.service.add(master)
        self.connecter('directeur')
        self.assertContains(self.client.get(url), f'0007/IST/SEA/{annee}')
        r = self.client.get(reverse('releves'))
        self.assertContains(r, f'0007/IST/SEA/{annee}')
        self.assertNotContains(r, 'SEA pour le Master')

    def test_attestations_programme_et_non_departement(self):
        from .attestations import contenu_fin_etudes, contenu_inscription, contenu_niveau, infos_publiques
        from .models import Attestation
        # Description = nom du département (cas réel : MECATRONIQUE → « Conception et Fabrication Mécanique »)
        meca = Service.objects.create(nom='MECATRONIQUE', code='MEC', programme=True,
                                      description='Conception et Fabrication Mécanique')
        e = Etudiant.objects.get(matricule='M0')
        for type_, contenu in ((Attestation.INSCRIPTION, contenu_inscription), (Attestation.NIVEAU, contenu_niveau),
                               (Attestation.FIN_ETUDES, contenu_fin_etudes)):
            a = Attestation(type=type_, etudiant=e, licence=self.licence, filiere=meca, session=self.session,
                            cycle='Licence', num_ref='ESSAI')
            texte = ' '.join(str(x) for x in contenu(a)[1])
            self.assertIn('<b>MECATRONIQUE</b>', texte)
            self.assertNotIn('Conception', texte)
            self.assertNotIn('Département', texte)
            self.assertIn(('Programme', 'MECATRONIQUE'), infos_publiques(a))

    def test_attestations_directeur_de_master(self):
        from .models import Attestation
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1 = Licence.objects.create(nom='MASTER 1')
        # Directeur du Master : chef rattaché au programme de Master
        u = User.objects.create_user('directeur', password='x')
        p = Personnel.objects.create(utilisateur=u, prenom='Awa', nom='Bah', telephone='901', email='dir@t.local',
                                     fonc='Directeur du Master', chef=True)
        p.service.add(master)
        etu = Etudiant.objects.create(matricule='MM1', prenom='Ali', nom='SOW', email='mm1@t.local')
        Inscription.objects.create(etudiant=etu, session=self.session, licence=m1, filiere=master, cycle='Master')
        url = reverse('attestations_type', args=['inscription'])
        # Chef de département (programme qui est son propre département) : toujours refusé
        Service.objects.filter(pk=self.info.pk).update(departement=self.info)
        Personnel.objects.filter(utilisateur__username='info').update(chef=True)
        self.connecter('info')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), 'bi-file-earmark-text')
        # Scolarité : une attestation d'un étudiant de Licence
        self.connecter('scol')
        self.client.post(url, {'matricule': 'M0', 'licence': self.licence.pk})
        autre = Attestation.objects.get(etudiant__matricule='M0')
        # Directeur : le menu, ses étudiants seulement
        self.client.login(username='directeur', password='x')
        self.assertContains(self.client.get(reverse('tableau_de_bord')), 'bi-file-earmark-text')
        r = self.client.get(url, {'etudiant': 'SOW'})
        self.assertEqual([c.etudiant.matricule for c in r.context['candidats']], ['MM1'])
        self.assertEqual(self.client.get(url, {'etudiant': 'N0'}).context['candidats'], [])
        r = self.client.post(url, {'matricule': 'M1', 'licence': self.licence.pk})
        self.assertContains(r, "pas inscrit dans un Master que vous dirigez")
        self.assertFalse(Attestation.objects.filter(etudiant__matricule='M1').exists())
        r = self.client.post(url, {'matricule': 'MM1', 'licence': m1.pk})
        a = Attestation.objects.get(etudiant=etu)
        self.assertEqual(a.filiere, master)
        r = self.client.get(url)
        self.assertEqual([x.pk for x in r.context['page']], [a.pk])                   # pas celle de la scolarité
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[a.pk]))['Content-Type'], 'application/pdf')
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[autre.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('attestation_supprimer', args=[autre.pk])).status_code, 404)
        self.assertEqual(self.client.get(url, {'modifier': autre.pk}).status_code, 404)
        self.assertEqual(self.client.get(reverse('releves')).status_code, 200)      # relevés de ses étudiants
        self.client.post(reverse('attestation_supprimer', args=[a.pk]))
        self.assertFalse(Attestation.objects.filter(pk=a.pk).exists())

    def test_directeur_de_master_gere_ses_etudiants(self):
        from .models import DemandeEtudiant, PieceDossier, ReleveNote
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1 = Licence.objects.create(nom='MASTER 1')
        u = User.objects.create_user('directeur', password='x')
        p = Personnel.objects.create(utilisateur=u, prenom='Awa', nom='Bah', telephone='901', email='dir@t.local',
                                     fonc='Directeur du Master', chef=True)
        p.service.add(master)
        etu = Etudiant.objects.create(matricule='MM1', prenom='Ali', nom='SOW', email='mm1@t.local')
        insc = Inscription.objects.create(etudiant=etu, session=self.session, licence=m1, filiere=master,
                                          cycle='Master')
        autre = Inscription.objects.get(etudiant__matricule='M0')               # Licence, programme Informatique
        self.client.login(username='directeur', password='x')
        # Fiche, fiche PDF, modification : ses étudiants seulement ; handicap et « Préinscrit » réservés
        r = self.client.get(reverse('etudiant_fiche', args=[insc.pk]))
        self.assertContains(r, reverse('inscription_modifier', args=[insc.pk]))
        self.assertNotContains(r, reverse('inscription_supprimer', args=[insc.pk]))
        self.assertEqual(self.client.get(reverse('etudiant_fiche', args=[autre.pk])).status_code, 404)
        # La fiche d'inscription (PDF) ne s'imprime qu'à la scolarité : ni bouton ni accès pour le directeur
        self.assertNotContains(r, reverse('inscription_fiche_pdf', args=[insc.pk]))
        self.assertEqual(self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('inscription_fiche_pdf', args=[autre.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('inscription_modifier', args=[autre.pk])).status_code, 404)
        r = self.client.get(reverse('inscription_modifier', args=[insc.pk]))
        self.assertNotContains(r, 'Situation de handicap')
        self.assertTrue(r.context['form_etu'].fields['preinscrit'].disabled)
        self.assertEqual(list(r.context['form_insc'].fields['filiere'].queryset), [master])
        donnees = {'etu-prenom': 'Ali', 'etu-nom': 'SOW', 'etu-sexe': 'M', 'etu-email': 'mm1@t.local',
                   'etu-adresse': 'Petel', 'etu-preinscrit': 'on', 'insc-session': self.session.pk,
                   'insc-licence': m1.pk, 'insc-filiere': master.pk, 'insc-cycle': 'Master'}
        self.assertEqual(self.client.post(reverse('inscription_modifier', args=[insc.pk]), donnees).status_code, 302)
        etu.refresh_from_db()
        self.assertEqual((etu.adresse, etu.preinscrit), ('Petel', False))           # « Préinscrit » ignoré
        r = self.client.post(reverse('inscription_modifier', args=[insc.pk]), {**donnees, 'insc-filiere': self.info.pk})
        self.assertEqual(r.status_code, 200)                                        # autre programme : refusé
        insc.refresh_from_db()
        self.assertEqual(insc.filiere, master)
        # Nouvelle inscription : dans son Master, et préinscrite (la scolarité validera)
        r = self.client.post(reverse('inscription_creer'), {
            'etu-prenom': 'Fanta', 'etu-nom': 'KABA', 'etu-sexe': 'F', 'etu-email': 'fanta@t.local',
            'insc-session': self.session.pk, 'insc-licence': m1.pk, 'insc-filiere': master.pk})
        nouvelle = Inscription.objects.get(etudiant__email='fanta@t.local')
        self.assertRedirects(r, reverse('etudiant_fiche', args=[nouvelle.pk]))
        self.assertEqual((nouvelle.filiere, nouvelle.etudiant.preinscrit), (master, True))
        # Réservé à la scolarité : valider, supprimer, importer, délibérer
        self.assertEqual(self.client.post(reverse('valider_preinscriptions'), {'ids': [nouvelle.pk]}).status_code, 403)
        self.assertEqual(self.client.post(reverse('inscription_supprimer', args=[insc.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('importer')).status_code, 403)
        # Pièces du dossier (dossier privé temporaire)
        self._espace()
        r = self.client.post(reverse('piece_ajouter', args=[etu.pk]), {
            'type': PieceDossier.ACTE_NAISSANCE, 'pages': SimpleUploadedFile('a.pdf', b'%PDF-1.4 acte')})
        self.assertEqual(PieceDossier.objects.filter(etudiant=etu).count(), 1)
        self.client.post(reverse('piece_ajouter', args=[autre.etudiant_id]), {
            'type': PieceDossier.ACTE_NAISSANCE, 'pages': SimpleUploadedFile('a.pdf', b'%PDF-1.4 acte')})
        self.assertFalse(PieceDossier.objects.filter(etudiant=autre.etudiant).exists())
        # Relevés : ses étudiants seulement
        self.assertEqual(self.client.get(reverse('releves'), {'etudiant': etu.pk}).status_code, 200)
        self.assertEqual(self.client.get(reverse('releves'), {'etudiant': autre.etudiant_id}).status_code, 404)
        self.assertEqual(self.client.post(reverse('releve_creer'), {
            'type': 'E', 'etudiant': autre.etudiant_id, 'programme': self.info.pk}).status_code, 404)
        r = self.client.get(reverse('releves'), {'q': 'N0'})
        self.assertEqual(r.context['candidats'], [])
        rel_autre = ReleveNote.objects.create(type='E', etudiant=autre.etudiant, filiere=self.info)
        self.assertEqual(self.client.get(reverse('releve_pdf', args=[rel_autre.pk])).status_code, 404)
        # Demandes en ligne : celles de son Master, en lecture ; décider reste à la scolarité
        d_master = DemandeEtudiant.objects.create(etudiant=nouvelle.etudiant, session=self.session,
                                                  type=DemandeEtudiant.INSCRIPTION)          # préinscrite en Master
        Etudiant.objects.filter(pk=autre.etudiant_id).update(preinscrit=True)
        d_autre = DemandeEtudiant.objects.create(etudiant=autre.etudiant, session=self.session,
                                                 type=DemandeEtudiant.INSCRIPTION)
        r = self.client.get(reverse('demandes_liste'), {'type': 'inscription'})
        self.assertEqual([d.pk for d in r.context['demandes']], [d_master.pk])
        self.assertNotContains(r, 'name="ouverture"')
        r = self.client.get(reverse('demande_detail', args=[d_master.pk]))
        self.assertContains(r, 'seule la scolarité')
        self.assertNotContains(r, 'value="valider"')
        self.assertEqual(self.client.post(reverse('demande_detail', args=[d_master.pk]),
                                          {'action': 'valider'}).status_code, 403)
        self.assertEqual(self.client.get(reverse('demande_detail', args=[d_autre.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('demandes_liste'),
                                          {'ouverture': 'inscriptions_ouvertes', 'valeur': '1'}).status_code, 403)
        # Chef de programme hors Master : toujours rien de tout cela
        self.connecter('info')
        for url in (reverse('releves'), reverse('demandes_liste'), reverse('inscription_creer')):
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_commande_demo_master(self):
        import re
        from io import StringIO
        from django.contrib.auth import authenticate
        from django.core.management import call_command
        # Doublons d'une ancienne version : MASTER 1 (inutilisé) est retiré, MASTER 2 (utilisé) est gardé
        Licence.objects.create(nom='MASTER 1')
        m2_utilise = Licence.objects.create(nom='MASTER 2')
        Licence.objects.create(nom='M1')
        Licence.objects.create(nom='M2')
        Inscription.objects.create(etudiant=Etudiant.objects.get(matricule='M1'), session=self.s2425,
                                   licence=m2_utilise, filiere=self.info)
        sortie = StringIO()
        call_command('gped_demo_master', '--email-etudiant', 'Essai.Master@Exemple.com', stdout=sortie)
        mdp = re.search(r'notez-le\) : (\S+)', sortie.getvalue()).group(1)
        self.assertIsNotNone(authenticate(username='demo.master', password=mdp))
        self.assertFalse(Licence.objects.filter(nom='MASTER 1').exists())
        self.assertTrue(Licence.objects.filter(nom='MASTER 2').exists())
        self.assertIn("« MASTER 2 » gardé", sortie.getvalue())
        programme = Service.objects.get(nom='MASTER EN ENERGIE')
        self.assertEqual((programme.programme, programme.cycle), (True, 'Master'))
        perso = Personnel.objects.get(utilisateur__username='demo.master')
        self.assertEqual((perso.chef, perso.nom_signature, list(perso.service.all())),
                         (True, 'Dr Démo MASTER ÉNERGIE', [programme]))
        insc = Inscription.objects.get(etudiant__matricule='26M03DEMO01')
        self.assertEqual((insc.etudiant.email, insc.licence.nom, insc.cycle, insc.etudiant.preinscrit),
                         ('essai.master@exemple.com', 'M1', 'Master', True))
        # Relancée : rien n'est dupliqué, le mot de passe ne change pas
        sortie = StringIO()
        call_command('gped_demo_master', stdout=sortie)
        self.assertIn('Mot de passe inchangé', sortie.getvalue())
        self.assertIsNotNone(authenticate(username='demo.master', password=mdp))
        self.assertEqual(Etudiant.objects.filter(matricule='26M03DEMO01').count(), 1)
        # Suppression : le compte et l'étudiante partent, le programme reste
        call_command('gped_demo_master', '--supprimer', stdout=StringIO())
        self.assertFalse(User.objects.filter(username='demo.master').exists())
        self.assertFalse(Etudiant.objects.filter(matricule='26M03DEMO01').exists())
        self.assertTrue(Service.objects.filter(nom='MASTER EN ENERGIE').exists())

    def test_espace_page_d_accueil(self):
        from django.conf import settings
        from .models import PieceDossier
        accueil = reverse('espace_accueil')
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True, reinscriptions_ouvertes=False)
        r = self.client.get(accueil)
        self.assertIn("default-src 'self'", r['Content-Security-Policy'])
        # Chaque démarche expliquée, sans formulaire ; un bouton mène à sa page d'identification
        self.assertNotContains(r, '<form')
        for attendu in (reverse('espace_inscription'), reverse('espace_master'), 'numéro de PV du bac', 'matricule',
                        'Demande manuscrite', 'Relevé de notes de la dernière année',
                        '4 semestres', 'Fermée pour le moment'):
            self.assertContains(r, attendu)
        self.assertNotContains(r, reverse('espace_reinscription'))                  # réinscriptions fermées
        # Pas de frais ni de reçu : c'est une demande en ligne
        for absent in ('GNF', 'frais', 'Frais', 'reçu de', 'Reçu', 'paiement'):
            self.assertNotContains(r, absent)
        self.assertNotIn('recu', ' '.join(code for code, _ in PieceDossier.TYPES))
        # Contacts : le chef de la scolarité et celui du SEA ; le compte de démonstration n'apparaît jamais
        self.assertContains(r, 'Adressez-vous au Service de la Scolarité · Master')
        Personnel.objects.filter(utilisateur__username='scol').update(
            chef=True, civilite='M.', prenom='Awa', nom='Conde', fonc='Le Chef Service de la Scolarité',
            email='chef.scol@ist.gn', telephone='628620724')
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        demo = Personnel.objects.create(utilisateur=User.objects.create_user('demo.master', password='x'), prenom='Démo',
                                        nom='MASTER', telephone='600000099', email='demo@t.local', fonc='Démo', chef=True)
        demo.service.add(master)
        r = self.client.get(accueil)
        for attendu in ('M. Awa CONDE', 'mailto:chef.scol@ist.gn', 'href="tel:+224628620724"', '+224 628 62 07 24'):
            self.assertContains(r, attendu)
        self.assertNotContains(r, 'demo@t.local')
        chef = Personnel.objects.get(utilisateur__username='info')
        Personnel.objects.filter(pk=chef.pk).update(chef=True, civilite='Dr', prenom='Ali', nom='Sow',
                                                    fonc='Le Directeur du SEA', email='dir.sea@ist.gn',
                                                    telephone='622288295 / 621185196')
        chef.service.add(master)
        r = self.client.get(accueil)
        for attendu in ('Dr Ali SOW', 'Le Directeur du SEA · Master', 'mailto:dir.sea@ist.gn', 'href="tel:+224622288295"',
                        'href="tel:+224621185196"'):
            self.assertContains(r, attendu)
        self.assertNotContains(r, 'Adressez-vous au Service de la Scolarité · Master')
        # Pages d'identification ; anciens liens redirigés
        self.assertContains(self.client.get(reverse('espace_inscription')), 'i-pvbac')
        self.assertContains(self.client.get(reverse('espace_reinscription')), 'sont fermées')
        self.assertRedirects(self.client.get(accueil + '?onglet=reinscription'), reverse('espace_reinscription'))
        for page in ('inscription', 'reinscription', 'master'):
            self.assertTrue((settings.BASE_DIR / f'pfe/static/pfe/img/espace/{page}.jpg').exists())

    def test_espace_master_lien_par_email(self):
        import re
        from django.core import mail
        from .models import DemandeEtudiant, PieceDossier
        from .views_espace import PIECES_MASTER
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True, reinscriptions_ouvertes=True)
        m1, m2 = Licence.objects.create(nom='MASTER 1'), Licence.objects.create(nom='MASTER 2')
        pm1, pm0 = Promotion.objects.create(nom='PM1'), Promotion.objects.create(nom='PM0')
        for promo, lic, ses in [(pm1, m1, self.session), (pm0, m1, self.s2425), (pm0, m2, self.session)]:
            Promotion_Licence_Session.objects.create(promotion=promo, licence=lic, session=ses)
        # Préinscrit en Master (inscription) et ancien étudiant de Master (réinscription)
        awa = Etudiant.objects.create(matricule='MA1', prenom='Awa', nom='BAH', email='awa.master@exemple.com',
                                      ine='INEMA1', pvbac='111', preinscrit=True)
        Inscription.objects.create(etudiant=awa, session=self.session, licence=m1, filiere=self.info, promotion=pm1,
                                   cycle='Master')
        ali = Etudiant.objects.create(matricule='MA2', prenom='Ali', nom='SOW', email='ali.master@exemple.com',
                                      ine='INEMA2')
        Inscription.objects.create(etudiant=ali, session=self.s2425, licence=m1, filiere=self.info, promotion=pm0,
                                   cycle='Master')

        def lien(adresse):
            mail.outbox.clear()
            r = self.client.post(reverse('espace_accueil'), {'mode': 'master', 'm-email': adresse}, follow=True)
            self.assertContains(r, 'Si cette adresse est celle')                   # même réponse dans tous les cas
            return mail.outbox
        # Adresse directe : la page de la démarche Master ; les anciens liens y mènent
        self.assertContains(self.client.get(reverse('espace_master')), 'Recevoir mon lien')
        self.assertRedirects(self.client.get(reverse('espace_accueil') + '?onglet=master'), reverse('espace_master'))
        # Adresse inconnue : rien n'est envoyé ; un Master ne passe pas par l'INE
        self.assertEqual(lien('personne@exemple.com'), [])
        r = self.client.post(reverse('espace_accueil'), {'mode': 'inscription', 'i-ine': 'INEMA1', 'i-pvbac': '111'})
        self.assertContains(r, 'utilisez la démarche « Master »')
        # Adresse connue mais pas en Master : la raison part par e-mail, sans lien
        envoyes = lien('e0@t.local')
        self.assertEqual(len(envoyes), 1)
        self.assertIn("pas étudiant(e) en Master", envoyes[0].body)
        self.assertNotIn('/etudiant/lien/', envoyes[0].body)
        # Inscription en Master : lien personnel ; l'ouvrir (GET) ne le consomme pas
        envoyes = lien('AWA.master@exemple.com')
        self.assertEqual(envoyes[0].to, ['awa.master@exemple.com'])
        url = re.search(r'https?://[^/\s]+(/etudiant/lien/[^/\s]+/)', envoyes[0].body).group(1)
        self.assertContains(self.client.get(url), 'Ouvrir mon dossier')
        self.assertContains(self.client.get(url), 'Ouvrir mon dossier')
        self.assertRedirects(self.client.post(url), reverse('espace_dossier'))
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Inscription en Master')
        self.assertContains(r, 'value="awa.master@exemple.com"')                  # adresse déjà remplie
        self.assertContains(r, 'Diplôme de licence')
        self.assertContains(r, 'Lettre de recommandation 2')
        self.assertContains(r, 'Le canevas est à retirer au Service des Études Avancées')
        self.assertContains(r, 'toutes obligatoires')
        # Une seule fois : le lien a servi
        self.assertRedirects(self.client.post(url), reverse('espace_master'), fetch_redirect_response=False)
        # Inscription : toutes les pièces de l'appel à candidature sont obligatoires, avec leurs précisions
        base = {'telephone': '622 11 22 33', 'email': 'awa.master@exemple.com', 'adresse': 'Petel/Mamou',
                'tuteur': 'Mariam CAMARA', 'contact_de_tuteur': '628 99 88 77', **signer()}
        r = self.client.post(reverse('espace_dossier'), {**base, 'photo': photo_jpeg()})
        self.assertContains(r, 'Obligatoire : scannez ou envoyez cette pièce.', count=12)
        pieces = {f'piece_{t}': SimpleUploadedFile(f'{t}.pdf', b'%PDF-1.4 x')
                  for t in PIECES_MASTER[DemandeEtudiant.INSCRIPTION]}
        r = self.client.post(reverse('espace_dossier'), {**base, 'photo': photo_jpeg(), **pieces})
        self.assertRedirects(r, reverse('espace_confirmation'))
        self.assertEqual(awa.pieces.filter(type=PieceDossier.RECOMMANDATION_2).count(), 1)
        d = DemandeEtudiant.objects.get(etudiant=awa)
        self.assertEqual((d.type, d.statut), (DemandeEtudiant.INSCRIPTION, DemandeEtudiant.EN_ATTENTE))
        self.client.post(reverse('espace_quitter'))
        # Réinscription en Master : pièces de base déjà dans le dossier → pas redemandées, et rien de plus
        for t in (PieceDossier.ACTE_NAISSANCE, PieceDossier.DIPLOME_BAC, PieceDossier.RELEVE_BAC):
            PieceDossier.objects.create(etudiant=ali, type=t, fichier=f'pieces/{t}.pdf', taille=10)
        url = re.search(r'(/etudiant/lien/[^/\s]+/)', lien('ali.master@exemple.com')[0].body).group(1)
        self.assertRedirects(self.client.post(url), reverse('espace_dossier'))
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Réinscription en Master')
        self.assertContains(r, f'<option value="{m2.pk}" selected')                 # niveau prévu : MASTER 2
        self.assertNotContains(r, 'Lettre de motivation')
        reinscription = {**base, 'email': 'ali.master@exemple.com', 'licence': m2.pk, 'boursier': 'boursier',
                         'type_formation': 'initiale'}
        r = self.client.post(reverse('espace_dossier'), {**reinscription, 'photo': photo_jpeg()})
        self.assertContains(r, 'Obligatoire : scannez ou envoyez cette pièce.', count=1)     # le diplôme de licence
        r = self.client.post(reverse('espace_dossier'), {
            **reinscription, 'photo': photo_jpeg(), 'piece_diplome_licence': SimpleUploadedFile('l.pdf', b'%PDF-1.4 l')})
        self.assertRedirects(r, reverse('espace_confirmation'))                   # relevé facultatif
        d = DemandeEtudiant.objects.get(etudiant=ali)
        self.assertEqual((d.type, d.licence, d.derniere_inscription.licence), (DemandeEtudiant.REINSCRIPTION, m2, m1))

    def test_espace_etudiant_inscription_en_ligne(self):
        from .models import DemandeEtudiant, PieceDossier
        self._espace()
        p = Etudiant.objects.create(matricule='2601000135', prenom='Awa', nom='BAH', email='awa@etudiant.gped',
                                    ine='INEP1', pvbac='123 456', preinscrit=True, telephone='600',
                                    boursier='boursier', type_formation='initiale')
        insc = Inscription.objects.create(etudiant=p, session=self.session, licence=self.licence, filiere=self.info,
                                          promotion=self.p20)
        accueil = reverse('espace_accueil')
        identifiants = {'mode': 'inscription', 'i-ine': 'inep1', 'i-pvbac': '123456'}
        # Fermé par défaut
        r = self.client.post(accueil, identifiants)
        self.assertContains(r, 'inscriptions en ligne</strong> sont fermées')
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True)
        # Mauvais PV : refus sans dire quel champ est faux
        r = self.client.post(accueil, {**identifiants, 'i-pvbac': '999'})
        self.assertContains(r, 'Aucun dossier ne correspond')
        # Bon couple (espaces et casse ignorés) → dossier
        r = self.client.post(accueil, identifiants)
        self.assertRedirects(r, reverse('espace_dossier'))
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Awa BAH')
        self.assertContains(r, 'class="bloc-photo')                             # même bloc photo que la scolarité
        self.assertContains(r, '<div class="lib">Département</div>')               # département et programme
        self.assertContains(r, '<div class="lib">Programme</div>')
        self.assertContains(r, 'Prendre ou charger une photo')
        self.assertNotContains(r, 'name="licence"')                       # pas de choix de niveau à l'inscription
        # Envoi : coordonnées + acte de naissance (PDF) → demande en attente, fiche inchangée
        # Contacts : vides au départ (même si la fiche en a), sans ville, adresse « Quartier/Mamou »
        r = self.client.get(reverse('espace_dossier'))
        self.assertNotContains(r, 'value="600"')                                   # téléphone de la fiche non repris
        self.assertNotContains(r, 'name="ville"')
        self.assertContains(r, 'placeholder="Quartier/Mamou"')
        # Tous obligatoires ; numéros d'au moins 8 chiffres ; contact du tuteur différent du sien
        r = self.client.post(reverse('espace_dossier'), {'telephone': '622 11 22 33'})
        self.assertContains(r, 'Ce champ est obligatoire', count=4)                # e-mail, adresse, tuteur, contact
        r = self.client.post(reverse('espace_dossier'), {
            'telephone': '6221', 'email': 'awa.bah@exemple.com', 'adresse': 'Petel/Mamou', 'tuteur': 'Mariam CAMARA',
            'contact_de_tuteur': '+224 622 11 22 33'})
        self.assertContains(r, 'Numéro incomplet')
        r = self.client.post(reverse('espace_dossier'), {
            'telephone': '622 11 22 33', 'email': 'awa.bah@exemple.com', 'adresse': 'Petel/Mamou',
            'tuteur': 'Mariam CAMARA', 'contact_de_tuteur': '+224 622 11 22 33'})
        self.assertContains(r, 'différent de votre propre numéro')
        complet = {'telephone': '622 11 22 33', 'email': 'awa.bah@exemple.com', 'adresse': '  Petel /Mamou ',
                   'tuteur': 'Mariam CAMARA', 'contact_de_tuteur': '628 99 88 77', **signer()}
        # Photo obligatoire (l'étudiant n'en a pas encore) : refusé sans photo
        r = self.client.post(reverse('espace_dossier'), complet)
        self.assertContains(r, 'elle est obligatoire')
        self.assertFalse(DemandeEtudiant.objects.exists())
        # Toutes les pièces sont obligatoires : il manque le diplôme et le relevé du bac
        r = self.client.post(reverse('espace_dossier'), {
            **complet, 'photo': photo_jpeg(), 'piece_acte_naissance': SimpleUploadedFile('acte.pdf', b'%PDF-1.4 acte')})
        self.assertContains(r, 'Obligatoire : scannez ou envoyez cette pièce.', count=2)
        self.assertFalse(DemandeEtudiant.objects.exists())
        r = self.client.post(reverse('espace_dossier'), {
            **complet, 'photo': photo_jpeg(), 'piece_acte_naissance': SimpleUploadedFile('acte.pdf', b'%PDF-1.4 acte'),
            'piece_diplome_bac': SimpleUploadedFile('diplome.pdf', b'%PDF-1.4 diplome'),
            'piece_releve_bac': SimpleUploadedFile('releve_bac.pdf', b'%PDF-1.4 releve')})
        self.assertRedirects(r, reverse('espace_confirmation'))
        # Retour sur la demande : l'étudiant retrouve ce qu'il a saisi
        self.assertContains(self.client.get(reverse('espace_dossier')), 'value="628 99 88 77"')
        d = DemandeEtudiant.objects.get()
        self.assertEqual((d.type, d.statut, d.contacts['telephone']), ('inscription', 'en_attente', '622 11 22 33'))
        self.assertEqual((d.boursier, d.type_formation), ('boursier', 'initiale'))      # cochés par défaut
        p.refresh_from_db()
        self.assertEqual((p.telephone, p.preinscrit), ('600', True))      # rien d'appliqué avant validation
        self.assertTrue(PieceDossier.objects.get(etudiant=p, type='acte_naissance').par_etudiant)
        # Photo : l'étudiant (sans compte) voit celle qu'il a envoyée, en attente de validation
        from PIL import Image
        img = io.BytesIO()
        Image.new('RGB', (900, 1200), (180, 150, 120)).save(img, 'JPEG')
        self.client.post(reverse('espace_dossier'), {'telephone': '622 11 22 33', 'email': 'awa.bah@exemple.com',
                                                     'adresse': 'Petel/Mamou', 'tuteur': 'Mariam CAMARA',
                                                     'contact_de_tuteur': '628 99 88 77', **signer(),
                                                     'photo': SimpleUploadedFile('moi.jpg', img.getvalue(), 'image/jpeg')})
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, reverse('espace_photo'))
        self.assertContains(r, 'en attente de validation par la scolarité')
        r = self.client.get(reverse('espace_photo'))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'image/jpeg'))
        self.assertTrue(b''.join(r.streaming_content).startswith(bytes([0xFF, 0xD8])))   # JPEG compressé
        # Hors de l'espace (autre navigateur) : photo inaccessible
        from django.test import Client
        self.assertEqual(Client().get(reverse('espace_photo')).status_code, 404)
        # « Inscrire » (page Préinscription) applique la demande
        self.connecter('scol')
        self.client.post(reverse('valider_preinscriptions'), {'ids': [insc.pk]})
        p.refresh_from_db()
        d.refresh_from_db()
        self.assertEqual((p.telephone, p.email, p.tuteur, p.preinscrit, d.statut),
                         ('622 11 22 33', 'awa.bah@exemple.com', 'Mariam CAMARA', False, 'validee'))
        # Inscription en ligne validée : la case « Préinscrit » reste modifiable (la validation est signalée)
        from django.forms.models import model_to_dict
        from .forms import EtudiantForm
        donnees = {k: v for k, v in model_to_dict(p, exclude=['photo', 'utilisateur']).items() if v not in (None, False)}
        f = EtudiantForm({**donnees, 'preinscrit': 'on'}, instance=p)
        self.assertFalse(f.fields['preinscrit'].disabled)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertTrue(f.cleaned_data['preinscrit'])
        self.assertContains(self.client.get(reverse('inscription_modifier', args=[insc.pk])), 'Inscription en ligne validée le')

    def test_espace_etudiant_essais_limites_et_expiration(self):
        import time
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True)
        accueil = reverse('espace_accueil')
        for _ in range(5):
            self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'X', 'i-pvbac': 'Y'})
        r = self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'X', 'i-pvbac': 'Y'})
        self.assertContains(r, "Trop d&#x27;essais")
        # Sans identification (ou accès expiré) : retour à l'accueil
        self.assertRedirects(self.client.get(reverse('espace_dossier')), accueil)
        s = self.client.session
        s['espace_etudiant'] = {'etudiant': 1, 'type': 'inscription', 'inscription': 1, 'expire': time.time() - 1}
        s.save()
        self.assertRedirects(self.client.get(reverse('espace_dossier')), accueil)

    def test_espace_etudiant_reinscription_et_validation(self):
        from .models import DemandeEtudiant, Matiere, Note
        self._espace()
        s1, _ = self._semestres()
        Session.objects.filter(pk=self.session.pk).update(reinscriptions_ouvertes=True)
        e = Etudiant.objects.create(matricule='R1', prenom='Ali', nom='SOW', email='ali@t.local', ine='INER1',
                                    telephone='611')
        derniere = Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                              promotion=self.p18, cycle='Licence')
        algo = Matiere.objects.create(nom='Algorithmique', filiere=self.info, semestre=s1, licence=self.l2,
                                      session=self.s2425, credit=6)
        Note.objects.create(etudiant=e, matiere=algo, moyenne=3.5, moyenne_deposee=True)
        # Préinscrit ou mauvais matricule : refusé
        r = self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'INER1', 'r-matricule': 'R2'})
        self.assertContains(r, 'Aucun dossier ne correspond')
        r = self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'iner1', 'r-matricule': 'r1'})
        self.assertRedirects(r, reverse('espace_dossier'))
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Dernier niveau')
        self.assertContains(r, f'<option value="{self.l3.pk}" selected>')        # niveau prévu pour P18
        self.assertNotContains(r, f'<option value="{self.l2.pk}"')                # pas d'autre niveau
        self.assertContains(r, 'value="boursier" class="btn-check" id="id_boursier_0" required checked')   # par défaut
        self.assertContains(r, 'value="initiale" class="btn-check" id="id_type_formation_0" required checked')
        # Relevé de notes de la dernière année : obligatoire pour une réinscription
        sans_releve = {'telephone': '622 00 00 01', 'email': 'ali.sow@exemple.com', 'adresse': 'Horé Fello/Mamou',
                       'tuteur': 'Mamadou SOW', 'contact_de_tuteur': '664 00 00 02', 'licence': self.l3.pk,
                       'boursier': 'payante', 'type_formation': 'continue', 'photo': photo_jpeg(), **signer()}
        r = self.client.post(reverse('espace_dossier'), sans_releve)
        self.assertContains(r, 'Obligatoire : scannez ou envoyez cette pièce.')
        self.assertFalse(DemandeEtudiant.objects.filter(type='reinscription').exists())
        r = self.client.post(reverse('espace_dossier'), {
            'telephone': '622 00 00 01', 'email': 'ali.sow@exemple.com', 'adresse': 'Horé Fello/Mamou',
            'tuteur': 'Mamadou SOW', 'contact_de_tuteur': '664 00 00 02', 'licence': self.l3.pk,
            'boursier': 'payante', 'type_formation': 'continue', **signer(),
            'photo': photo_jpeg(), 'piece_releve_notes': SimpleUploadedFile('releve.pdf', b'%PDF-1.4 releve')})
        self.assertRedirects(r, reverse('espace_confirmation'))
        d = DemandeEtudiant.objects.get(type='reinscription')
        self.assertEqual((d.licence, d.derniere_inscription, d.boursier), (self.l3, derniere, 'payante'))
        self.assertFalse(Inscription.objects.filter(etudiant=e, session=self.session).exists())
        # Scolarité : liste, fiche avec les notes empilées (note < 5 en rouge), refus sans motif impossible
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('demandes_liste')).status_code, 403)
        self.connecter('scol')
        r = self.client.get(reverse('demandes_liste'))
        self.assertContains(r, 'SOW')
        self.assertContains(r, '<span class="ini">AS</span>')                   # initiales, pas de photo
        self.assertNotContains(r, 'class="photo-demande"')
        r = self.client.get(reverse('demande_detail', args=[d.pk]))
        self.assertContains(r, 'class="photos-demande"')                         # photo de l'étudiant
        self.assertContains(r, 'Algorithmique')
        self.assertContains(r, 'class="note-rouge"')
        self.assertContains(r, '622 00 00 01')
        self.assertContains(r, 'value="payante" checked')                      # choix de l'étudiant, coché
        r = self.client.post(reverse('demande_detail', args=[d.pk]), {'action': 'refuser'}, follow=True)
        self.assertContains(r, 'Indiquez le motif')
        # Fiche de réinscription imprimable avant la validation : niveau prévu, données de la demande, rien d'enregistré
        from .views_demandes import inscription_de_la_fiche
        self.assertContains(self.client.get(reverse('demandes_liste')), reverse('demande_fiche_pdf', args=[d.pk]))
        r = self.client.get(reverse('demande_fiche_pdf', args=[d.pk]))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        self.assertIn('fiche_reinscription_R1', r['Content-Disposition'])
        apercu, photo = inscription_de_la_fiche(DemandeEtudiant.objects.get(pk=d.pk))
        self.assertEqual((apercu.pk, apercu.licence, apercu.promotion, apercu.etudiant.telephone, apercu.etudiant.boursier),
                         (None, self.l3, self.p18, '622 00 00 01', 'payante'))
        self.assertTrue(photo)                                                    # photo proposée, en attente
        self.assertFalse(Inscription.objects.filter(etudiant=e, session=self.session).exists())
        self.assertNotEqual(Etudiant.objects.get(pk=e.pk).telephone, '622 00 00 01')
        # Validation : la scolarité change la formation ; inscription créée, coordonnées et choix appliqués
        # Décision préremplie : niveau prévu pour P18 (Licence 3), sa promotion, son programme et son cycle
        r = self.client.get(reverse('demande_detail', args=[d.pk]))
        for attendu in (f'<option value="{self.l3.pk}" selected>', f'<option value="{self.p18.pk}" selected>',
                        f'<option value="{self.info.pk}" selected>', '<option value="Licence" selected>'):
            self.assertContains(r, attendu)
        self.assertContains(r, 'id="promotions-prevues"')                         # niveau → promotion prévue
        # Choix incomplet : refusé, rien n'est créé
        r = self.client.post(reverse('demande_detail', args=[d.pk]), {'action': 'valider', 'licence': self.l3.pk},
                             follow=True)
        self.assertContains(r, 'Choisissez le niveau, la promotion et le programme')
        self.assertFalse(Inscription.objects.filter(etudiant=e, session=self.session).exists())
        self.client.post(reverse('demande_detail', args=[d.pk]), {
            'action': 'valider', 'boursier': 'payante', 'type_formation': 'initiale', 'licence': self.l3.pk,
            'promotion': self.p18.pk, 'filiere': self.info.pk, 'cycle': 'Licence'})
        insc = Inscription.objects.get(etudiant=e, session=self.session)
        self.assertEqual((insc.licence, insc.filiere, insc.promotion, insc.cycle, insc.redouble),
                         (self.l3, self.info, self.p18, 'Licence', False))
        e.refresh_from_db()
        self.assertEqual((e.telephone, e.boursier, e.type_formation), ('622 00 00 01', 'payante', 'initiale'))
        # Validée : la fiche est celle de l'inscription créée ; refusée : pas de fiche
        self.assertEqual(inscription_de_la_fiche(DemandeEtudiant.objects.get(pk=d.pk))[0], insc)
        self.assertEqual(self.client.get(reverse('demande_fiche_pdf', args=[d.pk])).status_code, 200)
        DemandeEtudiant.objects.filter(pk=d.pk).update(statut=DemandeEtudiant.REFUSEE)
        self.assertRedirects(self.client.get(reverse('demande_fiche_pdf', args=[d.pk])),
                             reverse('demande_detail', args=[d.pk]))
        # Déjà inscrit pour la session : l'espace le dit
        self.client.logout()
        r = self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'INER1', 'r-matricule': 'R1'})
        self.assertContains(r, 'déjà inscrit(e)')

    def test_demande_validee_meme_si_la_photo_proposee_a_disparu(self):
        # Fichier de la photo perdu sur le serveur : la validation se fait quand même (plus d'erreur 500)
        from .models import DemandeEtudiant
        self._espace()
        e = Etudiant.objects.create(matricule='R9', prenom='Ali', nom='BAH', email='bah@t.local')
        derniere = Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                              promotion=self.p18, cycle='Licence')
        d = DemandeEtudiant.objects.create(etudiant=e, session=self.session, type='reinscription', licence=self.l3,
                                           derniere_inscription=derniere, photo='demandes/photos/2026/disparue.jpg',
                                           signature='demandes/signatures/2026/disparue.png')
        self.connecter('scol')
        self.assertEqual(self.client.get(reverse('demande_photo', args=[d.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse('demande_signature', args=[d.pk])).status_code, 404)
        r = self.client.post(reverse('demande_detail', args=[d.pk]), {
            'action': 'valider', 'boursier': 'boursier', 'type_formation': 'initiale', 'licence': self.l3.pk,
            'promotion': self.p18.pk, 'filiere': self.info.pk, 'cycle': 'Licence'}, follow=True)
        self.assertContains(r, 'Réinscription validée')
        self.assertContains(r, 'La nouvelle photo proposée est introuvable')
        d.refresh_from_db()
        self.assertEqual((d.statut, d.photo.name), (DemandeEtudiant.VALIDEE, ''))
        self.assertTrue(Inscription.objects.filter(etudiant=e, session=self.session, licence=self.l3).exists())

    def test_attestation_inscription_seulement_apres_demande_validee(self):
        # Session des demandes en ligne : pas d'attestation d'inscription tant que la scolarité n'a pas validé la
        # demande de l'étudiant ; les sessions d'avant (inscriptions au guichet) ne sont pas concernées
        from .attestations_groupees import groupes
        from .models import Attestation, DemandeEtudiant
        scol = User.objects.get(username='scol')
        e = Etudiant.objects.get(matricule='M0')
        autre = Etudiant.objects.create(matricule='R8', prenom='Kadi', nom='SOW', email='sow@t.local')
        DemandeEtudiant.objects.create(etudiant=autre, session=self.session, type='reinscription', licence=self.licence)
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info)
        self.connecter('scol')
        url = reverse('attestations_type', args=['inscription'])

        def demander():
            return self.client.post(url, {'matricule': 'M0', 'licence': self.licence.pk, 'session': self.session.pk})
        self.assertContains(demander(), 'aucune demande en ligne déposée pour 2025-2026')
        d = DemandeEtudiant.objects.create(etudiant=e, session=self.session, type='reinscription', licence=self.licence)
        self.assertContains(demander(), 'n&#x27;est pas encore validée')
        # Classée toute seule (inscription faite ailleurs) : ne compte pas
        DemandeEtudiant.objects.filter(pk=d.pk).update(statut=DemandeEtudiant.VALIDEE)
        self.assertContains(demander(), 'faite hors des demandes en ligne')
        self.assertEqual([m for g in groupes(self.session, [self.info.pk], True) for i, m in g.ecartes
                          if i.etudiant_id == e.pk], ['Demande en ligne non validée par la scolarité'])
        self.assertFalse(Attestation.objects.filter(type=Attestation.INSCRIPTION, etudiant=e).exists())
        # Validée par la scolarité : l'attestation est délivrée
        DemandeEtudiant.objects.filter(pk=d.pk).update(traitee_par=scol)
        demander()
        self.assertTrue(Attestation.objects.filter(type=Attestation.INSCRIPTION, etudiant=e,
                                                   session=self.session).exists())
        # Session d'avant les demandes en ligne : rien à vérifier
        self.client.post(url, {'matricule': 'M0', 'licence': self.l2.pk, 'session': self.s2425.pk})
        self.assertTrue(Attestation.objects.filter(type=Attestation.INSCRIPTION, etudiant=e,
                                                   session=self.s2425).exists())

    def test_commande_redoublants_tronc_commun(self):
        # 18 crédits ou moins au Tronc commun : l'inscription en 2ème Année revient en 1ère Année, « Redoublant » ;
        # rien d'autre n'est touché (autre programme, pas inscrit, déjà au même niveau, 2ème Année avec des notes)
        from io import StringIO
        from django.core.management import call_command
        from .models import Matiere, Note, Semestre
        tc = Service.objects.create(nom='TRONC COMMUN', code='TC', programme=True)
        sem = Semestre.objects.create(nom='SEMESTRE 1', licence=self.licence)
        m12, m18, m6 = (Matiere.objects.create(nom=f'M{c}', filiere=tc, semestre=sem, licence=self.licence,
                                               session=self.s2425, credit=c) for c in (12, 18, 6))
        sem2 = Semestre.objects.create(nom='SEMESTRE 3', licence=self.l2)
        m2 = Matiere.objects.create(nom='Suite', filiere=tc, semestre=sem2, licence=self.l2, session=self.session,
                                    credit=6)
        e, suivante = {}, {}
        # A : 30 crédits ; B, C, D, F, G : 18 crédits
        for mat, notes, ou in (('A', (8, 8, 2), (tc, self.l2)), ('B', (2, 8, 2), (tc, self.l2)),
                               ('C', (2, 8, 2), (tc, self.licence)), ('D', (2, 8, 2), (self.info, self.l2)),
                               ('F', (2, 8, 2), None), ('G', (2, 8, 2), (tc, self.l2))):
            e[mat] = Etudiant.objects.create(matricule=mat, prenom='Test', nom=mat, email=f'{mat.lower()}@t.local')
            Inscription.objects.create(etudiant=e[mat], session=self.s2425, licence=self.licence, filiere=tc,
                                       promotion=self.p20, cycle='Tronc commun')
            for m, n in zip((m12, m18, m6), notes):
                Note.objects.create(etudiant=e[mat], matiere=m, moyenne=n, moyenne_deposee=True)
            if ou:
                suivante[mat] = Inscription.objects.create(etudiant=e[mat], session=self.session, licence=ou[1],
                                                           filiere=ou[0], promotion=self.p20, cycle='Licence')
        Note.objects.create(etudiant=e['G'], matiere=m2, moyenne=7, moyenne_deposee=True)
        avant = {k: (i.filiere_id, i.licence_id, i.redouble) for k, i in suivante.items()}
        sortie = StringIO()
        call_command('gped_redoublants_tronc_commun', '--session', '2024-2025', '--simuler', stdout=sortie)
        self.assertIn('5 étudiant(s)', sortie.getvalue())
        self.assertIn('B Test B · 18 crédits · TRONC COMMUN Licence 2', sortie.getvalue())
        self.assertEqual(Inscription.objects.get(pk=suivante['B'].pk).licence, self.l2)     # simulation : rien
        call_command('gped_redoublants_tronc_commun', '--session', '2024-2025', stdout=StringIO())
        b = Inscription.objects.get(pk=suivante['B'].pk)
        self.assertEqual((b.filiere, b.licence, b.promotion, b.cycle, b.redouble),
                         (tc, self.licence, self.p20, 'Tronc commun', True))
        for k in ('A', 'C', 'D', 'G'):
            i = Inscription.objects.get(pk=suivante[k].pk)
            self.assertEqual((i.filiere_id, i.licence_id, i.redouble), avant[k], k)
        self.assertFalse(Inscription.objects.filter(etudiant=e['F'], session=self.session).exists())

    def test_demandes_reglees_ailleurs_quittent_la_liste(self):
        from .models import DemandeEtudiant
        self._espace()
        p = Etudiant.objects.create(matricule='P7', prenom='Awa', nom='KABA', email='kaba@t.local', preinscrit=True)
        Inscription.objects.create(etudiant=p, session=self.session, licence=self.licence, filiere=self.info)
        r1 = Etudiant.objects.create(matricule='R7', prenom='Ali', nom='DIALLO', email='diallo@t.local')
        Inscription.objects.create(etudiant=r1, session=self.s2425, licence=self.licence, filiere=self.info)
        d_insc = DemandeEtudiant.objects.create(etudiant=p, session=self.session, type='inscription',
                                                contacts={'telephone': '600'})
        d_reinsc = DemandeEtudiant.objects.create(etudiant=r1, session=self.session, type='reinscription',
                                                  licence=self.l2)
        self.connecter('scol')
        url = reverse('demandes_liste')
        self.assertContains(self.client.get(url, {'type': 'inscription'}), 'KABA')
        self.assertEqual(self.client.get(url).context['nb_demandes'], 2)
        # Réglées autrement : la case « Préinscrit » décochée, l'inscription de la session saisie à la main
        Etudiant.objects.filter(pk=p.pk).update(preinscrit=False)
        Inscription.objects.create(etudiant=r1, session=self.session, licence=self.l2, filiere=self.info)
        r = self.client.get(url, {'type': 'inscription'})
        self.assertNotContains(r, 'KABA')
        self.assertEqual(r.context['nb_demandes'], 0)
        self.assertNotContains(self.client.get(url, {'type': 'reinscription'}), 'DIALLO')
        for d in (d_insc, d_reinsc):
            d.refresh_from_db()
            self.assertEqual((d.statut, d.traitee_par), ('validee', None))
        p.refresh_from_db()
        self.assertNotEqual(p.telephone, '600')                                   # changements non appliqués
        self.assertContains(self.client.get(url, {'type': 'inscription', 'statut': 'validee'}), 'validée ailleurs')
        self.assertContains(self.client.get(reverse('demande_detail', args=[d_insc.pk])), 'hors des demandes en ligne')

    def test_conge_academique(self):
        from .models import Attestation, CongeAcademique, Matiere, Note, Resultat, stockage_prive
        from .notes import recalculer
        from .views_notes import inscrits_de
        from . import espace_etudiant as espace
        dossier = self._espace()
        Session.objects.filter(pk=self.session.pk).update(reinscriptions_ouvertes=True)
        s3, _ = self._semestres()
        e = Etudiant.objects.create(matricule='CONGE1', prenom='Awa', nom='KABA', email='awa@t.local', ine='INEC1',
                                    telephone='612')
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                   promotion=self.p18, cycle='Licence')
        annee = Inscription.objects.create(etudiant=e, session=self.session, licence=self.licence, filiere=self.info,
                                           promotion=self.p18, cycle='Licence')
        algo = Matiere.objects.create(nom='Algo', filiere=self.info, semestre=s3, licence=self.licence,
                                      session=self.session, credit=6)
        Note.objects.create(etudiant=e, matiere=algo, moyenne=7, moyenne_deposee=True)
        recalculer([e.pk])
        self.assertTrue(Resultat.objects.filter(etudiant=e, session=self.session).exists())
        url = reverse('conge_enregistrer', args=[annee.pk])
        demande = {'motif': 'Raisons de santé', 'date_debut': '2026-01-10'}
        justificatif = lambda: SimpleUploadedFile('conge.pdf', b'%PDF-1.4 justificatif')  # noqa: E731

        # Droits : ni la scolarité (non chef), ni un chef de programme ; le chef de la scolarité oui
        for login in ('scol', 'info'):
            self.connecter(login)
            self.assertEqual(self.client.post(url, {**demande, 'justificatif': justificatif()}).status_code, 403)
        self.assertNotContains(self.client.get(reverse('etudiant_fiche', args=[annee.pk])), 'Mettre en congé académique')
        Personnel.objects.filter(utilisateur__username='scol').update(chef=True)
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('etudiant_fiche', args=[annee.pk])), 'Mettre en congé académique')
        self.client.post(url, demande)                                       # justificatif obligatoire
        self.assertFalse(CongeAcademique.objects.exists())
        self.client.post(url, {**demande, 'justificatif': justificatif()})
        conge = CongeAcademique.objects.get(inscription=annee)
        self.assertTrue(conge.en_cours)
        self.assertTrue(stockage_prive().exists(conge.justificatif.name))
        self.assertIn('prive', stockage_prive().path(conge.justificatif.name))
        self.assertEqual(self.client.get(reverse('conge_justificatif', args=[conge.pk]))['Content-Type'],
                         'application/pdf')
        self.assertContains(self.client.get(reverse('etudiant_fiche', args=[annee.pk])), 'En congé académique')
        self.assertContains(self.client.get(reverse('conges_liste')), 'KABA')

        # Année suspendue : hors de la liste, des grilles de notes et des résultats
        self.assertNotIn('CONGE1', str(self.donnees(session=self.session.pk)['lignes']))
        self.assertNotIn(annee, list(inscrits_de(algo)))
        self.assertFalse(Resultat.objects.filter(etudiant=e, session=self.session).exists())
        # Attestation et relevé restent possibles
        self.client.post(reverse('attestations_type', args=['inscription']), {'matricule': 'CONGE1', 'licence': self.licence.pk})
        self.assertTrue(Attestation.objects.filter(etudiant=e).exists())
        self.assertEqual(self.client.get(reverse('releves'), {'etudiant': e.pk}).status_code, 200)

        # Congé en cours : aucune inscription (scolarité, en ligne)
        r = self.client.get(reverse('inscription_creer'), {'etudiant': e.pk})
        self.assertRedirects(r, f"{reverse('etudiant_fiche', args=[annee.pk])}#conge", fetch_redirect_response=False)
        with self.assertRaises(espace.Refus):
            espace.identifier_reinscription('INEC1', 'CONGE1', self.session)

        # Levée : il peut se réinscrire, au même niveau, sans être redoublant ; l'année reste suspendue
        self.client.post(reverse('conge_lever', args=[conge.pk]))
        conge.refresh_from_db()
        self.assertFalse(conge.en_cours)
        suivante = Session.objects.create(annee='2026-2027')
        self.assertEqual(espace.niveaux_prevus(annee, suivante), [self.licence])
        self.assertEqual(self.client.get(reverse('inscription_creer'), {'etudiant': e.pk}).status_code, 200)
        self.assertNotIn('CONGE1', str(self.donnees(session=self.session.pk)['lignes']))

        # Annulation (saisi par erreur) : supprimé avec son fichier, l'année redevient normale
        nom = conge.justificatif.name
        self.client.post(reverse('conge_annuler', args=[conge.pk]))
        self.assertFalse(CongeAcademique.objects.exists())
        self.assertFalse(stockage_prive().exists(nom))
        self.assertIn('CONGE1', str(self.donnees(session=self.session.pk)['lignes']))
        self.assertTrue(Resultat.objects.filter(etudiant=e, session=self.session).exists())
        # Chef de département : pas d'accès à la liste des congés
        self.connecter('dep')
        self.assertEqual(self.client.get(reverse('conges_liste')).status_code, 403)
        self.assertTrue(dossier)

    def test_inscription_supprimee_la_demande_en_ligne_est_rouverte(self):
        from django.utils import timezone
        from .models import DemandeEtudiant
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(reinscriptions_ouvertes=True)
        e = Etudiant.objects.create(matricule='R9', prenom='Ali', nom='SOW', email='ali@t.local', ine='INER9',
                                    telephone='611')
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                   promotion=self.p18, cycle='Licence')
        nouvelle = Inscription.objects.create(etudiant=e, session=self.session, licence=self.l3, filiere=self.info,
                                              promotion=self.p18, cycle='Licence')
        d = DemandeEtudiant.objects.create(etudiant=e, session=self.session, type=DemandeEtudiant.REINSCRIPTION,
                                           statut=DemandeEtudiant.VALIDEE, licence=self.l3, traitee_le=timezone.now())
        # La scolarité supprime l'inscription de l'année : la demande repasse en attente
        self.connecter('scol')
        self.client.post(reverse('inscription_supprimer', args=[nouvelle.pk]))
        d.refresh_from_db()
        self.assertEqual((d.statut, d.traitee_le), (DemandeEtudiant.EN_ATTENTE, None))
        # L'étudiant peut refaire sa demande en ligne
        self.client.logout()
        r = self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'INER9', 'r-matricule': 'R9'})
        self.assertRedirects(r, reverse('espace_dossier'))
        r = self.client.get(reverse('espace_dossier'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Certification et signature')                 # le formulaire, pas « déjà validée »
        # Supprimée sans passer par Django (validée sans inscription) : rouverte quand l'étudiant revient
        DemandeEtudiant.objects.filter(pk=d.pk).update(statut=DemandeEtudiant.VALIDEE)
        self.assertEqual(self.client.get(reverse('espace_dossier')).status_code, 200)
        self.assertEqual(DemandeEtudiant.objects.get(pk=d.pk).statut, DemandeEtudiant.EN_ATTENTE)
        # Une autre inscription de la session reste : la demande validée ne bouge pas
        Inscription.objects.create(etudiant=e, session=self.session, licence=self.l3, filiere=self.gc,
                                   promotion=self.p18, cycle='Licence')
        DemandeEtudiant.objects.filter(pk=d.pk).update(statut=DemandeEtudiant.VALIDEE)
        Inscription.objects.filter(etudiant=e, session=self.s2425).delete()
        self.assertEqual(DemandeEtudiant.objects.get(pk=d.pk).statut, DemandeEtudiant.VALIDEE)

    def test_espace_tronc_commun_releve_facultatif(self):
        from .models import DemandeEtudiant
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(reinscriptions_ouvertes=True)
        dossier = {'telephone': '622 00 00 01', 'email': 'ali.sow@exemple.com', 'adresse': 'Horé Fello/Mamou',
                   'tuteur': 'Mamadou SOW', 'contact_de_tuteur': '664 00 00 02', 'licence': self.l3.pk,
                   'boursier': 'boursier', 'type_formation': 'initiale', **signer()}
        for matricule, cycle in (('T1', 'Licence'), ('T2', 'Tronc commun')):
            e = Etudiant.objects.create(matricule=matricule, prenom='Ali', nom='SOW', ine=f'INE{matricule}',
                                        email=f'{matricule}@t.local', telephone='611')
            Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                       promotion=self.p18, cycle=cycle)
        # Licence : relevé obligatoire
        self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'INET1', 'r-matricule': 'T1'})
        r = self.client.post(reverse('espace_dossier'), {**dossier, 'photo': photo_jpeg()})
        self.assertContains(r, 'Obligatoire : scannez ou envoyez cette pièce.')
        # Tronc commun (admis ou redoublant, sans regarder les notes) : relevé facultatif
        self.client.post(reverse('espace_accueil'), {'mode': 'reinscription', 'r-ine': 'INET2', 'r-matricule': 'T2'})
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Facultatif pour les étudiants du Tronc commun')
        self.assertContains(r, '(facultatives)')
        r = self.client.post(reverse('espace_dossier'), {**dossier, 'photo': photo_jpeg()})
        self.assertRedirects(r, reverse('espace_confirmation'))
        self.assertTrue(DemandeEtudiant.objects.filter(etudiant__matricule='T2', type='reinscription').exists())

    def test_espace_etudiant_promotions_prevues_seulement(self):
        """Seules les promotions prévues pour la session (Promotion_Licence_Session) passent en ligne."""
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True, reinscriptions_ouvertes=True)
        accueil = reverse('espace_accueil')
        # Préinscrit sans promotion, puis dans une promotion non prévue à ce niveau : scolarité
        p = Etudiant.objects.create(matricule='Q1', prenom='Ina', nom='SY', email='sy@t.local', ine='INEQ1',
                                    pvbac='111', preinscrit=True)
        insc = Inscription.objects.create(etudiant=p, session=self.session, licence=self.licence, filiere=self.info)
        hors = 'présentez-vous au Service de la Scolarité'
        self.assertContains(self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INEQ1', 'i-pvbac': '111'}), hors)
        Inscription.objects.filter(pk=insc.pk).update(promotion=self.p18)          # P18 n'est pas en Licence 1
        self.assertContains(self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INEQ1', 'i-pvbac': '111'}), hors)
        Inscription.objects.filter(pk=insc.pk).update(promotion=self.p20)          # P20 : Licence 1 en 2025-2026
        self.assertRedirects(self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INEQ1', 'i-pvbac': '111'}),
                             reverse('espace_dossier'))
        # Ancien étudiant d'une promotion sans niveau prévu (P21) : scolarité
        self.client.post(reverse('espace_quitter'))
        a = Etudiant.objects.create(matricule='Q2', prenom='Bah', nom='LY', email='ly@t.local', ine='INEQ2')
        Inscription.objects.create(etudiant=a, session=self.s2425, licence=self.licence, filiere=self.info,
                                   promotion=Promotion.objects.get(nom='P21'))
        self.assertContains(self.client.post(accueil, {'mode': 'reinscription', 'r-ine': 'INEQ2', 'r-matricule': 'Q2'}),
                            hors)

    def test_espace_etudiant_securite(self):
        """En-têtes stricts, essais limités par INE (même en changeant d'adresse), envois trop lourds refusés."""
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True)
        accueil = reverse('espace_accueil')
        r = self.client.get(accueil)
        self.assertIn("frame-ancestors 'none'", r['Content-Security-Policy'])
        self.assertIn("script-src 'self';", r['Content-Security-Policy'])
        self.assertEqual((r['X-Frame-Options'], r['X-Content-Type-Options']), ('DENY', 'nosniff'))
        self.assertIn('no-cache', r['Cache-Control'])
        self.assertNotIn('<script>', r.content.decode())                        # aucun script en ligne
        # Deviner le PV d'un INE en changeant d'adresse IP (ou de X-Forwarded-For) : bloqué au 5e échec
        p = Etudiant.objects.create(matricule='S1', prenom='Ina', nom='SY', email='sy@t.local', ine='INES1',
                                    pvbac='424242', preinscrit=True)
        Inscription.objects.create(etudiant=p, session=self.session, licence=self.licence, filiere=self.info,
                                   promotion=self.p20)
        for i in range(5):
            self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INES1', 'i-pvbac': str(100000 + i)},
                             REMOTE_ADDR=f'10.0.0.{i}', HTTP_X_FORWARDED_FOR=f'1.2.3.{i}')
        r = self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INES1', 'i-pvbac': '424242'},
                             REMOTE_ADDR='10.0.0.99')
        self.assertContains(r, "Trop d&#x27;essais")                            # même avec le bon PV
        # Un autre INE, depuis une autre adresse, n'est pas bloqué
        q = Etudiant.objects.create(matricule='S2', prenom='Ali', nom='BA', email='ba@t.local', ine='INES2',
                                    pvbac='777', preinscrit=True)
        Inscription.objects.create(etudiant=q, session=self.session, licence=self.licence, filiere=self.info,
                                   promotion=self.p20)
        r = self.client.post(accueil, {'mode': 'inscription', 'i-ine': 'INES2', 'i-pvbac': '777'}, REMOTE_ADDR='10.0.1.1')
        self.assertRedirects(r, reverse('espace_dossier'))
        # Envoi trop lourd : refusé avant tout traitement
        r = self.client.post(reverse('espace_dossier'), {'telephone': '6'}, CONTENT_LENGTH=str(50 * 1024 * 1024))
        self.assertRedirects(r, reverse('espace_dossier'), fetch_redirect_response=False)
        self.assertEqual(self.client.get(reverse('espace_dossier'))['Content-Security-Policy'][:19], "default-src 'self';")
        # Photo d'un autre étudiant : inaccessible (seulement celle de l'étudiant identifié, sinon 404)
        self.assertEqual(self.client.get(reverse('espace_photo')).status_code, 404)

    def test_reinscrire_un_etudiant_prerempli_avec_ses_notes(self):
        """Page « Réinscrire un étudiant » : inscription de la session préremplie et toutes ses notes."""
        from .models import Matiere, Note
        s1, _ = self._semestres()
        e = Etudiant.objects.create(matricule='R9', prenom='Ali', nom='SOW', email='sow9@t.local')
        Inscription.objects.create(etudiant=e, session=self.s2425, licence=self.l2, filiere=self.info,
                                   promotion=self.p18, cycle='Licence')
        m = Matiere.objects.create(nom='Réseaux', filiere=self.info, semestre=s1, licence=self.l2, session=self.s2425,
                                   credit=6)
        Note.objects.create(etudiant=e, matiere=m, moyenne=4, moyenne_deposee=True)
        self.connecter('scol')
        r = self.client.get(reverse('inscription_creer'), {'etudiant': e.pk})
        for attendu in (f'<option value="{self.session.pk}" selected>', f'<option value="{self.l3.pk}" selected>',
                        f'<option value="{self.p18.pk}" selected>', f'<option value="{self.info.pk}" selected>',
                        '<option value="Licence" selected>', 'Inscription préremplie', 'Réseaux', 'class="note-rouge"',
                        'id="promotions-prevues"'):
            self.assertContains(r, attendu)
        self.assertNotContains(r, 'id="id_insc-redouble" checked')
        # Déjà inscrit pour la session : signalé, rien de prérempli
        Inscription.objects.create(etudiant=e, session=self.session, licence=self.l3, filiere=self.info)
        r = self.client.get(reverse('inscription_creer'), {'etudiant': e.pk})
        self.assertContains(r, 'Déjà inscrit(e) pour')
        # Nouvel étudiant : pas de notes ni de préremplissage
        r = self.client.get(reverse('inscription_creer'))
        self.assertNotContains(r, 'Notes de l')

    def test_import_notes_inscrit_automatiquement(self):
        """Notes d'une session où l'étudiant n'est pas inscrit : la scolarité l'y inscrit automatiquement."""
        self._prive()
        from .import_notes import importer_notes
        from .models import Matiere, Note
        from .roles import get_profil
        s1, _ = self._semestres()
        topo = Matiere.objects.create(nom='Topographie', filiere=self.gc, semestre=s1, licence=self.l2,
                                      session=self.s2425, credit=6)
        for prog in (self.info, self.gc):                                      # « Anglais » existe deux fois
            Matiere.objects.create(nom='Anglais', filiere=prog, semestre=s1, licence=self.l2, session=self.s2425,
                                   credit=2)
        Matiere.objects.create(nom='Chimie', filiere=self.gc, semestre=s1, licence=self.l3, session=self.s2425,
                               credit=2)
        entetes = ['matricule', 'matiere', 'session', 'programme', 'moyenne']
        fichier = lambda *l: fichier_xlsx([entetes, *l])           # noqa: E731
        lignes = [['M1', 'Topographie', '2024-2025', '', 6],           # 2 inscrit en Génie civil L2 (unique)
                  ['M1', 'Anglais', '2024-2025', 'Génie civil', 7],    # 3 levé par la colonne programme
                  ['M0', 'Anglais', '2024-2025', '', 5],               # 4 ambigu (deux programmes)
                  ['M2', 'Topographie', '2024-2025', '', 6],           # 5 M2 : deux licences (L2 et L3)…
                  ['M2', 'Chimie', '2024-2025', '', 6]]                # 6 … → pas d'inscription
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        r = importer_notes(fichier(*lignes), scol, simulation=True)
        self.assertEqual([(l[1], l[4], l[5], l[6]) for l in r.inscriptions_creees], [('M1', self.l2, self.gc, self.p18)])
        self.assertFalse(Inscription.objects.filter(session=self.s2425).exists())   # simulation : rien de créé
        self.assertIn('plusieurs programmes ou licences', dict(r.erreurs)[4])
        self.assertIn('plusieurs programmes ou licences', dict(r.erreurs)[5])
        r = importer_notes(fichier(*lignes), scol)
        insc = Inscription.objects.get(etudiant__matricule='M1', session=self.s2425)
        self.assertEqual((insc.licence, insc.filiere, insc.promotion, insc.redouble), (self.l2, self.gc, self.p18, False))
        self.assertEqual(Note.objects.get(etudiant__matricule='M1', matiere=topo).moyenne_finale, 6)
        self.assertEqual(r.creees, 2)
        self.assertFalse(Inscription.objects.filter(etudiant__matricule__in=['M0', 'M2'], session=self.s2425).exists())
        # Préinscrit : jamais inscrit automatiquement
        Etudiant.objects.filter(matricule='M0').update(preinscrit=True)
        r = importer_notes(fichier(['M0', 'Anglais', '2024-2025', 'Informatique', 5]), scol)
        self.assertIn('préinscrit', r.erreurs[0][1])
        # Chef de programme : pas d'inscription automatique
        Etudiant.objects.filter(matricule='M0').update(preinscrit=False)
        self.connecter('info')
        info = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        r = importer_notes(fichier(['M0', 'Anglais', '2024-2025', 'Informatique', 5]), info,
                           pdf_enseignant=SimpleUploadedFile('f.pdf', b'%PDF-1.4 f'), simulation=True)
        self.assertIn("faites inscrire l'étudiant par la scolarité", r.erreurs[0][1])
        self.assertEqual(r.inscriptions_creees, [])

    def test_espace_etudiant_signature_obligatoire(self):
        from .models import DemandeEtudiant
        self._espace()
        Session.objects.filter(pk=self.session.pk).update(inscriptions_ouvertes=True)
        p = Etudiant.objects.create(matricule='SG1', prenom='Awa', nom='BAH', email='sg1@etudiant.gped', ine='INESG1',
                                    pvbac='321', preinscrit=True)
        insc = Inscription.objects.create(etudiant=p, session=self.session, licence=self.licence, filiere=self.info,
                                          promotion=self.p20)
        self.client.post(reverse('espace_accueil'), {'mode': 'inscription', 'i-ine': 'INESG1', 'i-pvbac': '321'})
        # Programme : son vrai nom, jamais la description (qui porte souvent le nom du département)
        Service.objects.filter(pk=self.info.pk).update(description='Génie Informatique', departement=self.dep)
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, '<div class="lib">Programme</div><div class="val">Informatique</div>', html=False)
        self.assertNotContains(r, 'Génie Informatique')
        self.assertContains(r, 'Certification et signature')
        self.assertContains(r, 'class="toile-signature"')
        base = {'telephone': '622 11 22 33', 'email': 'awa.sg@exemple.com', 'adresse': 'Petel/Mamou',
                'tuteur': 'Mariam CAMARA', 'contact_de_tuteur': '628 99 88 77'}
        pieces = lambda: {'photo': photo_jpeg(), 'piece_acte_naissance': SimpleUploadedFile('a.pdf', b'%PDF-1.4 a'),   # noqa: E731
                          'piece_diplome_bac': SimpleUploadedFile('d.pdf', b'%PDF-1.4 d'),
                          'piece_releve_bac': SimpleUploadedFile('r.pdf', b'%PDF-1.4 r')}
        # Sans certification ni signature, puis signature vide ou falsifiée : refusé
        r = self.client.post(reverse('espace_dossier'), {**base, **pieces()})
        self.assertContains(r, 'Cochez la case pour certifier')
        self.assertContains(r, 'Signez dans le cadre')
        r = self.client.post(reverse('espace_dossier'), {**base, **pieces(), **signer(vide=True)})
        self.assertContains(r, 'Signature trop courte ou vide')
        r = self.client.post(reverse('espace_dossier'), {**base, **pieces(), 'certifie': 'on',
                                                         'signature': 'data:image/png;base64,PHN2Zz4='})
        self.assertContains(r, 'Signature illisible')
        self.assertFalse(DemandeEtudiant.objects.exists())
        # Signée : enregistrée (image, date, appareil, empreinte)
        r = self.client.post(reverse('espace_dossier'), {**base, **pieces(), **signer()}, HTTP_USER_AGENT='Téléphone essai')
        self.assertRedirects(r, reverse('espace_confirmation'))
        d = DemandeEtudiant.objects.get()
        self.assertTrue(d.signature.name.startswith('demandes/signatures/'))
        self.assertEqual((d.signature_appareil, len(d.empreinte)), ('Téléphone essai', 64))
        self.assertIsNotNone(d.signee_le)
        # Retour sur la page : informations modifiables, récapitulatif, signature enregistrée affichée
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'value="628 99 88 77"')
        self.assertContains(r, 'class="recap-demande')
        self.assertContains(r, 'Signature enregistrée le')
        self.assertEqual(self.client.get(reverse('espace_signature'))['Content-Type'], 'image/png')
        # Demande envoyée avant la signature : « Signature : à ajouter », puis signée en la renvoyant
        DemandeEtudiant.objects.update(signature='', signee_le=None)
        r = self.client.get(reverse('espace_dossier'))
        self.assertContains(r, 'Signature : à ajouter')
        self.assertContains(r, "pas encore signée")
        r = self.client.post(reverse('espace_dossier'), {**base, 'tuteur': 'Mamadou BAH', **signer()},
                             HTTP_USER_AGENT='Téléphone essai')
        self.assertRedirects(r, reverse('espace_confirmation'))           # photo et pièces déjà fournies
        d.refresh_from_db()
        self.assertTrue(d.signature)
        self.assertEqual(d.contacts['tuteur'], 'Mamadou BAH')
        # Scolarité : signature visible sur la demande ; fiche d'inscription PDF avec la signature
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('demande_detail', args=[d.pk])), 'Signée le')
        # Fiche d'inscription imprimable directement, avant la validation (préinscription de la session)
        r = self.client.get(reverse('demande_fiche_pdf', args=[d.pk]))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        self.assertIn('fiche_inscription_SG1', r['Content-Disposition'])
        self.assertGreaterEqual(r.content.count(b'/Subtype /Image'), 2)              # photo et signature
        r = self.client.get(reverse('demande_signature', args=[d.pk]))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'image/png'))
        self.client.post(reverse('valider_preinscriptions'), {'ids': [insc.pk]})
        from . import fiche_inscription
        dessins = []
        original = fiche_inscription._signature_etudiant
        fiche_inscription._signature_etudiant = lambda c, i, x, y: (dessins.append(i.pk), original(c, i, x, y))
        try:
            r = self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk]))
        finally:
            fiche_inscription._signature_etudiant = original
        self.assertEqual((r.status_code, dessins), (200, [insc.pk]))
        self.assertGreaterEqual(r.content.count(b'/Subtype /Image'), 1)

    def test_signataire_chef_scolarite_ou_chef_du_programme_en_master(self):
        from django.conf import settings
        from .models import ReleveNote
        from .pdf_releves import pdf_releve
        from .releves import contenu
        from .signataires import signataire, signataire_inscription
        # Aucun chef enregistré : le réglage actuel
        self.assertEqual(signataire().nom, settings.GPED_ATTESTATION['signataire'])
        # Chef de la scolarité : civilité, prénom, NOM ; sa fonction ; ses coordonnées dans l'en-tête
        Personnel.objects.filter(utilisateur__username='scol').update(
            chef=True, civilite='M.', prenom='Lanciné 2', nom='Conde', fonc='Le Chef Service de la Scolarité',
            email='scol@ist.gn', telephone='+224 600')
        s = signataire()
        self.assertEqual((s.nom, s.fonction, s.service, s.email, s.telephone, s.scolarite),
                         ('M. Lanciné 2 CONDE', 'Le Chef Service de la Scolarité', 'SERVICE SCOLARITÉ', 'scol@ist.gn',
                          '+224 600', True))
        # Master : le chef du programme (son programme dans l'en-tête, pas d'image de cachet de la scolarité)
        Personnel.objects.filter(utilisateur__username='info').update(
            chef=True, civilite='Dr', prenom='Awa', nom='Bah', fonc='Chef du programme', email='master@ist.gn',
            telephone='+224 611')
        insc = Inscription.objects.get(etudiant__matricule='M0')
        self.assertEqual(signataire_inscription(insc).nom, 'M. Lanciné 2 CONDE')             # Licence
        Inscription.objects.filter(pk=insc.pk).update(cycle='Master')
        insc.refresh_from_db()
        m = signataire_inscription(insc)
        self.assertEqual((m.nom, m.fonction, m.service, m.email, m.scolarite),
                         ('Dr Awa BAH', 'Chef du programme', 'INFORMATIQUE', 'master@ist.gn', False))
        self.assertEqual(signataire(self.gc, cycle='Master').nom, 'M. Lanciné 2 CONDE')       # pas de chef : scolarité
        self.assertEqual(signataire(self.info, licence=Licence(nom='MASTER 1')).nom, 'Dr Awa BAH')
        # Documents : fiche d'inscription et relevé de l'étudiant en Master (textes dessinés dans le PDF)
        from unittest import mock
        from reportlab.pdfgen.canvas import Canvas

        def textes_dessines(produire):
            vus = []
            originaux = {n: getattr(Canvas, n) for n in ('drawString', 'drawCentredString', 'drawRightString')}

            def espion(nom):
                return lambda c, x, y, texte, *a, **k: (vus.append(str(texte)), originaux[nom](c, x, y, texte, *a, **k))[1]
            with mock.patch.multiple(Canvas, **{n: espion(n) for n in originaux}):
                produire()
            return ' | '.join(vus)
        self.connecter('scol')
        textes = textes_dessines(lambda: self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk])))
        for attendu in ('Dr Awa BAH', 'Email : master@ist.gn', 'Tél : +224 611', 'INFORMATIQUE', 'CHEF DU PROGRAMME'):
            self.assertIn(attendu, textes)
        self.assertNotIn('CONDE', textes)
        import datetime
        releve = ReleveNote(type='E', etudiant=insc.etudiant, filiere=self.info, num_ref='ESSAI',
                            date_delivrance=datetime.date.today())
        textes = textes_dessines(lambda: pdf_releve(releve, contenu(releve), cachet_signature=True))
        self.assertIn('Dr Awa BAH', textes)
        # Licence : signée par le chef de la scolarité, ses coordonnées dans l'en-tête
        Inscription.objects.filter(pk=insc.pk).update(cycle='Licence')
        textes = textes_dessines(lambda: self.client.get(reverse('inscription_fiche_pdf', args=[insc.pk])))
        for attendu in ('M. Lanciné 2 CONDE', 'LE CHEF SERVICE DE LA SCOLARITÉ', 'SERVICE SCOLARITÉ', 'scol@ist.gn'):
            self.assertIn(attendu, textes)

    def test_personnel_un_chef_par_service(self):
        from .forms import PersonnelForm
        from .roles import _calculer_profil
        from .signataires import signataire_du_profil
        admin = User.objects.create_superuser('admin_chef', 'a@t.local', 'x')
        donnees = {'civilite': 'Mme', 'prenom': 'Awa', 'nom': 'Bah', 'fonc': 'Directrice des études',
                   'email': 'awa@t.local', 'telephone': '999', 'service': [self.dep.pk], 'chef': 'on'}
        # Chaque service peut avoir un chef : mêmes droits que ses agents, son nom signe les documents du service
        f = PersonnelForm(donnees, editeur=admin)
        self.assertTrue(f.is_valid(), f.errors)
        chef = f.save()
        agent = Personnel.objects.get(utilisateur__username='dep')
        self.assertEqual(_calculer_profil(chef.utilisateur).role, _calculer_profil(agent.utilisateur).role)
        s = signataire_du_profil(_calculer_profil(agent.utilisateur))       # l'agent imprime : signé par la cheffe
        self.assertEqual((s.nom, s.fonction), ('Mme Awa BAH', 'Directrice des études'))
        # Un seul chef par service
        f = PersonnelForm({**donnees, 'prenom': 'Binta', 'email': 'binta@t.local', 'telephone': '998'}, editeur=admin)
        self.assertFalse(f.is_valid())
        self.assertIn('déjà un chef', f.errors['chef'][0])
        self.assertIn('Awa BAH', f.errors['chef'][0])
        f = PersonnelForm({**donnees, 'telephone': '999'}, instance=chef, editeur=admin)   # se ré-enregistrer : permis
        self.assertTrue(f.is_valid(), f.errors)
        # Seul un super utilisateur désigne un chef
        f = PersonnelForm({**donnees, 'email': 'c@t.local', 'telephone': '997', 'service': [self.gc.pk]},
                          editeur=User.objects.get(username='scol'))
        self.assertFalse(f.is_valid())
        self.assertTrue(PersonnelForm({**donnees, 'email': 'd@t.local', 'telephone': '996', 'service': [self.gc.pk]},
                                      editeur=admin).is_valid())   # programme
        self.assertTrue(PersonnelForm({**donnees, 'email': 'f@t.local', 'telephone': '994', 'service': [self.scol.pk]},
                                      editeur=admin).is_valid())
        f = PersonnelForm({**donnees, 'email': 'e@t.local', 'telephone': '995', 'service': [self.gc.pk]},
                          editeur=admin)
        self.assertTrue(f.is_valid(), f.errors)
        self.assertEqual(f.save().nom_signature, 'Mme Awa BAH')

    def test_import_des_notes(self):
        self._prive()
        from .import_matieres import ImportRefuse
        from .import_notes import importer_notes
        from .models import Deliberation, Note, NoteHistorique
        from .roles import get_profil
        s1, algo, anglais = self._preparer_notes()
        entetes = ['matricule', 'matiere', 'session', 'controle', 'tp', 'examen', 'moyenne', 'rattrapage']
        fichier = lambda *l: fichier_xlsx([entetes, *l])           # noqa: E731
        lignes = [
            ['M0', 'Algorithmique', '2025 - 2026', 6, 7, 8, None, None],          # 2 → 7,15
            ['M1', 'alg1', '2025-2026', None, None, None, '6,75', None],          # 3 code, moyenne déposée
            ['M0', 'ALGORITHMIQUE', '2025-2026', 9, 9, 9, None, None],            # 4 doublon
            ['M9', 'Algorithmique', '2025-2026', None, None, None, 5, None],      # 5 matricule inconnu
            ['M1', 'Inconnue', '2025-2026', None, None, None, 5, None],           # 6 matière introuvable
            ['M0', 'Algorithmique', '2024-2025', None, None, None, 5, None],      # 7 pas inscrit
            ['M0', 'Anglais', '2025-2026', None, None, 'ABS', None, None],        # 8 absent = 0
            ['M1', 'Anglais', '2025-2026', 12, None, None, None, None],           # 9 hors barème
            ['M2', 'Algorithmique', '2025-2026', None, None, None, 5, None],      # 10 autre programme
        ]
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        r = importer_notes(fichier(*lignes), scol, simulation=True)
        self.assertEqual((r.lignes, r.creees, r.nb_doublons), (9, 3, 1))
        self.assertEqual([n for n, _ in r.erreurs], [5, 6, 7, 9, 10])
        self.assertFalse(Note.objects.exists())                                   # simulation
        r = importer_notes(fichier(*lignes), scol)
        self.assertEqual(Note.objects.get(etudiant__matricule='M0', matiere=algo).moyenne_finale, 7.15)
        self.assertEqual(Note.objects.get(etudiant__matricule='M1', matiere=algo).moyenne_finale, 6.75)
        self.assertEqual(Note.objects.get(etudiant__matricule='M0', matiere=anglais).moyenne_finale, 0)
        # Réimport : inchangé ; puis mise à jour : refusée sans le PDF de l'enseignant, tracée avec
        import shutil, tempfile
        from django.test import override_settings
        from .models import ImportNotes
        dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, dossier, True)
        pdf = lambda: SimpleUploadedFile('fiche_algo.pdf', b'%PDF-1.4 fiche')   # noqa: E731
        r = importer_notes(fichier(*lignes[:3]), scol)
        self.assertEqual((r.creees, r.mises_a_jour, r.inchangees), (0, 0, 2))
        modif = fichier(['M1', 'Algorithmique', '2025-2026', None, None, None, 5, None])
        r = importer_notes(modif, scol)
        self.assertEqual(r.mises_a_jour, 0)
        self.assertIn("joignez le PDF de l'enseignant", r.erreurs[0][1])
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            r = importer_notes(fichier(['M1', 'Algorithmique', '2025-2026', None, None, None, 5, None]), scol,
                               pdf_enseignant=pdf())
        self.assertEqual((r.mises_a_jour, NoteHistorique.objects.count()), (1, 1))
        self.assertEqual(ImportNotes.objects.count(), 2)                     # chaque import réel est journalisé
        journal = ImportNotes.objects.filter(modifiees=1).get()
        self.assertEqual((journal.modifiees, NoteHistorique.objects.get().justificatif.name), (1, journal.pdf_enseignant.name))
        self.assertTrue((pathlib_path(dossier) / 'prive' / journal.pdf_enseignant.name).exists())
        # Moyenne remplie et contrôle / TP / examen tous à 0 : ces 0 sont vides ; un seul 0 avec d'autres notes reste
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            importer_notes(fichier(['M0', 'Anglais', '2025-2026', 0, 0, 0, '6,5', None],
                                   ['M1', 'Anglais', '2025-2026', 0, 0, 8, None, None]), scol, pdf_enseignant=pdf())
        a0 = Note.objects.get(etudiant__matricule='M0', matiere=anglais)
        self.assertEqual((a0.controle, a0.tp, a0.examen, a0.moyenne_finale), (None, None, None, 6.5))
        a1 = Note.objects.get(etudiant__matricule='M1', matiere=anglais)
        self.assertEqual((a1.controle, a1.tp, a1.examen, a1.moyenne_finale), (0, 0, 8, 3.2))   # sans moyenne : gardés

        # Chef de programme : le PDF de l'enseignant est obligatoire (formulaire et import)
        self.connecter('info')
        info = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        with self.assertRaisesMessage(ValueError, "PDF de l'enseignant"):
            importer_notes(fichier(['M0', 'Anglais', '2025-2026', None, None, None, 8, None]), info)
        r = self.client.post(reverse('notes_importer'), {'fichier': SimpleUploadedFile('n.csv', b'matricule;matiere;session;moyenne\n')})
        self.assertContains(r, 'Ce champ est obligatoire')
        # Une ligne d'un autre programme → tout est refusé
        self._matiere('Topographie', self.gc, s1)
        with self.assertRaisesMessage(ImportRefuse, 'ligne 3'):
            importer_notes(fichier(['M0', 'Anglais', '2025-2026', None, None, None, 8, None],
                                   ['M2', 'Topographie', '2025-2026', None, None, None, 6, None]), info,
                           pdf_enseignant=pdf())
        self.assertEqual(Note.objects.get(etudiant__matricule='M0', matiere=anglais).moyenne_finale, 6.5)  # inchangée
        # Semestre délibéré : fermé au programme, sauf pendant une autorisation du chef de la scolarité
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=s1)
        ligne_deliberee = ['M0', 'Anglais', '2025-2026', None, None, None, 8, None]
        r = importer_notes(fichier(ligne_deliberee), info, User.objects.get(username='info'), pdf_enseignant=pdf())
        self.assertEqual(r.mises_a_jour, 0)
        self.assertIn('sans autorisation de la scolarité', r.erreurs[0][1])
        import datetime
        from django.utils import timezone
        from .models import AutorisationNotes
        aujourd_hui = timezone.localdate()
        passee = AutorisationNotes.objects.create(session=self.session, date_debut=aujourd_hui - datetime.timedelta(10),
                                                  date_fin=aujourd_hui - datetime.timedelta(1))
        passee.programmes.set([self.info])
        passee.licences.set([anglais.licence])
        r = importer_notes(fichier(ligne_deliberee), info, User.objects.get(username='info'), pdf_enseignant=pdf())
        self.assertEqual(r.mises_a_jour, 0)                                   # autorisation terminée
        passee.date_fin = aujourd_hui
        passee.save()
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            r = importer_notes(fichier(ligne_deliberee), info, User.objects.get(username='info'),
                               pdf_enseignant=pdf())
        self.assertEqual((r.mises_a_jour, r.erreurs), (1, []))
        h = NoteHistorique.objects.filter(import_notes__utilisateur__username='info').get()
        self.assertTrue(h.apres_deliberation)
        # Le fichier importé est gardé (stockage privé), avec le programme de la personne qui importe
        imp = h.import_notes
        self.assertTrue((pathlib_path(dossier) / 'prive' / imp.fichier_importe.name).exists())
        self.assertEqual(list(imp.services.all()), [self.info])
        # Journal : le chef de programme voit le PDF et le fichier de son import
        imp = ImportNotes.objects.filter(utilisateur__username='info').get()
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            self.assertEqual(self.client.get(reverse('notes_import_pdf', args=[imp.pk]))['Content-Type'], 'application/pdf')
            r = self.client.get(reverse('notes_import_excel', args=[imp.pk]))
            self.assertEqual(r.status_code, 200)
            self.assertIn('attachment', r['Content-Disposition'])
        self.assertContains(self.client.get(reverse('notes_importer')), 'Derniers imports')

        # Année écoulée : notes manquantes créées ; note déjà enregistrée modifiée seulement par un chef
        from .models import Matiere
        e0 = Etudiant.objects.get(matricule='M0')
        Inscription.objects.create(etudiant=e0, session=self.s2425, licence=self.l2, filiere=self.info)
        reseaux = Matiere.objects.create(nom='Réseaux', filiere=self.info, semestre=s1, licence=self.l2,
                                         session=self.s2425, credit=6)
        ligne = ['M0', 'Réseaux', '2024-2025', None, None, None, 6, None]
        r = importer_notes(fichier(ligne), scol)
        self.assertEqual(r.creees, 1)
        with override_settings(BASE_DIR=pathlib_path(dossier)):
            r = importer_notes(fichier(ligne[:6] + [7, None]), scol, pdf_enseignant=pdf())
        self.assertIn('année écoulée', r.erreurs[0][1])
        self.assertEqual(Note.objects.get(etudiant=e0, matiere=reseaux).moyenne_finale, 6)
        self.assertEqual(self.client.get(reverse('notes_modele')).status_code, 200)

    def test_direction_des_etudes_et_suivi_des_notes(self):
        import datetime
        from django.core.files.base import ContentFile
        from django.utils import timezone
        from .models import AutorisationNotes, CongeAcademique, ImportNotes, Note, NoteHistorique, stockage_prive
        self._prive()
        s1, algo, _ = self._preparer_notes()
        dge = Service.objects.create(nom='DIRECTION GENERALE DES ETUDES', code='0000')    # sans accents ni casse
        u = User.objects.create_user('dge', password='x')
        Personnel.objects.create(utilisateur=u, prenom='d', nom='G', telephone='99', email='dge@t.local',
                                 fonc='Directeur').service.add(dge)
        e0 = Etudiant.objects.get(matricule='M0')
        note = Note.objects.create(etudiant=e0, matiere=algo, moyenne=8, moyenne_deposee=True)
        imp = ImportNotes.objects.create(
            fichier='notes_algo.xlsx', programmes='Informatique',
            fichier_importe=stockage_prive().save('imports_notes/2026/notes_algo.xlsx', ContentFile(b'PK excel')),
            pdf_enseignant=stockage_prive().save('justificatifs/imports_notes/2026/fiche.pdf', ContentFile(b'%PDF-1.4')))
        imp.services.set([self.info])
        h = NoteHistorique.objects.create(note=note, utilisateur=User.objects.get(username='info'),
                                          avant={'moyenne': 7}, apres={'moyenne': 8}, motif='Erreur de report',
                                          import_notes=imp, justificatif=imp.pdf_enseignant.name)
        conge = CongeAcademique.objects.create(
            inscription=Inscription.objects.get(etudiant__matricule='M2'), motif='Santé',
            date_debut=timezone.localdate(),
            justificatif=stockage_prive().save('conges/2026/M2_conge.pdf', ContentFile(b'%PDF-1.4 conge')))

        # Direction Générale des Études : consulte tout, ne modifie rien
        self.connecter('dge')
        self.assertEqual(self.donnees()['total'], 2)                         # M2 en congé : hors de la liste
        self.assertEqual(self.client.get(reverse('statistiques')).status_code, 200)
        r = self.client.get(reverse('notes_liste'))
        self.assertContains(r, 'N0')
        self.assertContains(r, reverse('note_historique', args=[note.pk]))
        self.assertNotContains(r, 'href="/notes/"')                           # pas de saisie
        self.assertNotContains(r, reverse('notes_saisie', args=[algo.pk]))
        self.assertEqual(self.client.get(reverse('notes_resultats'), {
            'session': self.session.pk, 'programme': self.info.pk, 'semestre': s1.pk}).status_code, 200)
        for url in (reverse('notes_saisie', args=[algo.pk]), reverse('notes_importer'), reverse('notes_matieres')):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.get(reverse('notes_autorisations')).status_code, 403)      # scolarité seulement
        self.assertEqual(self.client.post(reverse('notes_deliberer'), {
            'session': self.session.pk, 'programme': self.info.pk, 'semestre': s1.pk}).status_code, 403)
        self.assertContains(self.client.get(reverse('notes_historique')), 'Erreur de report')
        r = self.client.get(reverse('note_historique', args=[note.pk]))
        self.assertContains(r, 'Erreur de report')
        self.assertContains(r, reverse('notes_import_excel', args=[imp.pk]))
        self.assertEqual(self.client.get(reverse('notes_historique_justificatif', args=[h.pk]))['Content-Type'],
                         'application/pdf')
        r = self.client.get(reverse('notes_imports'))
        self.assertContains(r, 'notes_algo.xlsx')
        self.assertContains(r, 'Informatique')
        r = self.client.get(reverse('notes_import_excel', args=[imp.pk]))
        self.assertEqual((r.status_code, b''.join(r.streaming_content)), (200, b'PK excel'))
        self.assertIn('attachment', r['Content-Disposition'])
        r = self.client.get(reverse('conges_liste'))
        self.assertContains(r, ' N2</a>')
        self.assertContains(r, reverse('conge_justificatif', args=[conge.pk]))       # justificatif : consultable
        self.assertNotContains(r, reverse('conge_lever', args=[conge.pk]))
        r = self.client.get(reverse('conge_justificatif', args=[conge.pk]))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        r = self.client.get(reverse('etudiant_fiche', args=[conge.inscription_id]))
        self.assertContains(r, reverse('conge_justificatif', args=[conge.pk]))
        self.assertNotContains(r, reverse('conge_lever', args=[conge.pk]))
        self.assertEqual(self.client.post(reverse('conge_lever', args=[conge.pk])).status_code, 403)
        # Autre direction (même rôle « département ») : ni notes, ni historique, ni congés
        self.connecter('dep')
        for url in (reverse('notes_liste'), reverse('notes_historique'), reverse('notes_imports'),
                    reverse('conges_liste'), reverse('note_historique', args=[note.pk])):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        self.assertEqual(self.client.get(reverse('notes_import_excel', args=[imp.pk])).status_code, 404)
        # Chef de programme : ni historique ni page des fichiers importés
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('notes_historique')).status_code, 403)
        self.assertEqual(self.client.get(reverse('notes_imports')).status_code, 403)

        # Autorisations : la scolarité consulte, seul le chef (ou l'admin) accorde et clôt
        self.connecter('scol')
        r = self.client.get(reverse('notes_autorisations'))
        self.assertNotContains(r, "Accorder l'autorisation")
        demande = {'programmes': [self.info.pk, self.gc.pk], 'licences': [self.licence.pk], 'session': self.session.pk,
                   'date_debut': timezone.localdate().isoformat(),
                   'date_fin': (timezone.localdate() + datetime.timedelta(days=5)).isoformat(), 'motif': 'Réclamations'}
        self.assertEqual(self.client.post(reverse('notes_autorisation_creer'), demande).status_code, 403)
        User.objects.create_superuser('chef', password='x')
        self.client.login(username='chef', password='x')
        self.assertContains(self.client.get(reverse('notes_autorisations')), "Accorder l'autorisation")
        self.client.post(reverse('notes_autorisation_creer'), {**demande, 'date_fin': '2000-01-01'})
        self.assertFalse(AutorisationNotes.objects.exists())                  # fin avant le début : refusée
        self.client.post(reverse('notes_autorisation_creer'), demande)
        a = AutorisationNotes.objects.get()
        self.assertEqual((set(a.programmes.all()), a.etat), ({self.info, self.gc}, 'en_cours'))
        self.client.post(reverse('notes_autorisation_clore', args=[a.pk]))
        self.assertFalse(AutorisationNotes.objects.exists())                  # commencée aujourd'hui : supprimée

    def test_notes_triees_par_promotion(self):
        """La promotion d'une note est celle de l'inscription (session, programme, niveau de la matière)."""
        import io
        import openpyxl
        from .models import Note, NoteHistorique
        s1, algo, _ = self._preparer_notes()
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        Inscription.objects.filter(etudiant=e0, session=self.session).update(promotion=self.p18)
        Inscription.objects.filter(etudiant=e1, session=self.session).update(promotion=self.p20)
        n0 = Note.objects.create(etudiant=e0, matiere=algo, moyenne=8, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=algo, moyenne=4, moyenne_deposee=True)
        NoteHistorique.objects.create(note=n0, avant={'moyenne': 7}, apres={'moyenne': 8}, motif='Report')
        self.connecter('scol')
        r = self.client.get(reverse('notes_liste'), {'promotion': self.p18.pk})
        self.assertContains(r, '>N0</b>')
        self.assertNotContains(r, '>N1</b>')
        self.assertContains(r, 'id="f-promotion"')
        r = self.client.get(reverse('notes_liste'), {'tri': 'promotion', 'ordre': 'desc'})
        self.assertLess(r.content.index(b'>N1</b>'), r.content.index(b'>N0</b>'))     # P20 avant P18
        ws = openpyxl.load_workbook(io.BytesIO(self.client.get(reverse('notes_liste'), {
            'promotion': self.p20.pk, 'export': 'xlsx'}).content)).active
        lignes = list(ws.values)
        self.assertEqual((len(lignes), lignes[1][lignes[0].index('Promotion')]), (2, 'P20'))
        params = {'session': self.session.pk, 'programme': self.info.pk, 'semestre': s1.pk}
        r = self.client.get(reverse('notes_resultats'), {**params, 'promotion': self.p20.pk})
        self.assertContains(r, '>N1</b>')
        self.assertNotContains(r, '>N0</b>')
        r = self.client.get(reverse('notes_saisie', args=[algo.pk]), {'promotion': self.p18.pk})
        self.assertContains(r, '>N0</b>')
        self.assertNotContains(r, '>N1</b>')
        self.assertContains(r, 'M0 · P18')
        self.assertContains(self.client.get(reverse('notes_historique'), {'promotion': self.p18.pk}), 'Report')
        self.assertNotContains(self.client.get(reverse('notes_historique'), {'promotion': self.p20.pk}), 'Report')

    def test_resultats_et_deliberation(self):
        from .models import Deliberation, Note
        s1, algo, _ = self._preparer_notes()
        Note.objects.create(etudiant=Etudiant.objects.get(matricule='M0'), matiere=algo, moyenne=8, moyenne_deposee=True)
        params = {'session': self.session.pk, 'programme': self.info.pk, 'semestre': s1.pk}
        self.connecter('info')
        r = self.client.get(reverse('notes_resultats'), params)
        self.assertContains(r, 'N0')
        self.assertNotContains(r, 'Délibérer le semestre')                      # réservé au chef de la scolarité
        self.assertEqual(self.client.post(reverse('notes_deliberer'), params).status_code, 403)
        self.connecter('scol')                                                  # agent de la scolarité : non
        r = self.client.get(reverse('notes_resultats'), params)
        self.assertNotContains(r, 'Délibérer le semestre')
        self.assertContains(r, 'faite par le <strong>chef de la scolarité</strong>')
        self.assertEqual(self.client.post(reverse('notes_deliberer'), params).status_code, 403)
        Personnel.objects.filter(utilisateur__username='scol').update(chef=True)  # chef de la scolarité : oui
        self.assertContains(self.client.get(reverse('notes_resultats'), params), 'Délibérer le semestre')
        self.client.post(reverse('notes_deliberer'), params)
        self.assertTrue(Deliberation.objects.filter(filiere=self.info, semestre=s1).exists())
        # Annuler : super utilisateur seulement
        self.assertEqual(self.client.post(reverse('notes_deliberer'), {**params, 'action': 'annuler'}).status_code, 403)
        User.objects.create_superuser('chef', password='x')
        self.client.login(username='chef', password='x')
        self.client.post(reverse('notes_deliberer'), {**params, 'action': 'annuler'})
        self.assertFalse(Deliberation.objects.exists())

    # ---------------------------------------------------------------- personnel et comptes

    def test_gestion_du_personnel_et_invitation(self):
        from django.core import mail
        liste, creer = reverse('personnel_liste'), reverse('personnel_creer')
        fiche = {'prenom': ' mariam ', 'nom': 'Camara', 'fonc': 'Cheffe de programme', 'email': 'Mariam@ist.gn',
                 'telephone': '+224 620  11 22 33', 'service': [self.info.pk], 'envoyer_invitation': 'on'}
        # Réservé aux super utilisateurs : ni les autres services, ni la scolarité (menu masqué)
        self.connecter('dep')
        self.assertEqual(self.client.get(liste).status_code, 403)
        self.connecter('scol')
        r = self.client.get(liste)
        self.assertContains(r, 'réservée aux super utilisateurs', status_code=403)           # page « Accès refusé »
        self.assertContains(r, 'Se connecter avec un autre compte', status_code=403)
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), 'href="/scolarite/personnel/"')
        User.objects.create_superuser('chef', password='x')
        self.client.login(username='chef', password='x')
        self.assertContains(self.client.get(reverse('tableau_de_bord')), 'href="/scolarite/personnel/"')
        self.assertContains(self.client.get(liste), 'Personnel')
        self.assertContains(self.client.post(creer, {**fiche, 'service': []}), 'Cochez au moins un service')
        self.assertContains(self.client.post(creer, {**fiche, 'email': 'scol@t.local'}), 'déjà utilisée')
        r = self.client.post(creer, fiche)
        self.assertRedirects(r, liste)
        p = Personnel.objects.get(email='mariam@ist.gn')
        u = p.utilisateur
        self.assertEqual((p.prenom, p.nom, p.telephone, u.username, u.is_active, u.has_usable_password()),
                         ('Mariam', 'CAMARA', '+224 620 11 22 33', 'mariam.camara', True, False))
        # E-mail d'invitation : identifiant, rôle, lien d'activation
        self.assertEqual(len(mail.outbox), 1)
        m = mail.outbox[0]
        self.assertEqual((m.to, m.subject), (['mariam@ist.gn'], 'Votre compte GePed a été créé'))
        self.assertIn('mariam.camara', m.body)
        self.assertIn('Directeur de programme', m.body)
        lien = re.search(r'https?://\S+/compte/activer/\S+/', m.body).group(0)
        # Activation : choix du mot de passe, connexion directe, droits du service
        self.client.logout()
        r = self.client.get(lien, follow=True)
        self.assertContains(r, 'Activer mon compte')
        r = self.client.post(r.redirect_chain[-1][0], {'new_password1': 'Mamou@2026!', 'new_password2': 'Mamou@2026!'},
                             follow=True)
        self.assertRedirects(r, reverse('tableau_de_bord'))
        self.assertContains(r, 'votre compte est activé')
        u.refresh_from_db()
        self.assertTrue(u.has_usable_password())
        self.assertEqual(self.client.get(reverse('matieres_liste')).status_code, 200)           # chef de programme
        self.assertEqual(self.client.get(liste).status_code, 403)
        self.assertContains(self.client.get(lien, follow=True), 'invalide')                     # lien utilisé
        # Connexion avec l'adresse e-mail
        self.client.logout()
        self.assertTrue(self.client.login(username='MARIAM@ist.gn', password='Mamou@2026!'))

        # Gestion du compte par le super utilisateur : lien de mot de passe, désactivation, réactivation
        self.client.login(username='chef', password='x')
        action = reverse('personnel_action', args=[p.pk])
        self.client.post(action, {'action': 'reinitialiser'})
        self.assertIn('/reinitialiser/', mail.outbox[-1].body)
        self.client.post(action, {'action': 'desactiver'})
        u.refresh_from_db()
        self.assertFalse(u.is_active)
        self.assertFalse(self.client.login(username='mariam.camara', password='Mamou@2026!'))
        self.client.login(username='chef', password='x')
        self.client.post(action, {'action': 'reactiver'})
        u.refresh_from_db()
        self.assertTrue(u.is_active)
        # La scolarité ne peut pas non plus agir sur un compte
        self.connecter('scol')
        self.assertEqual(self.client.post(action, {'action': 'desactiver'}).status_code, 403)
        # Le super utilisateur peut rattacher quelqu'un au Service Scolarité ; sans invitation : aucun e-mail
        self.client.login(username='chef', password='x')
        p_scol = Personnel.objects.get(utilisateur__username='scol')
        self.assertEqual(self.client.get(reverse('personnel_modifier', args=[p_scol.pk])).status_code, 200)
        r = self.client.post(creer, {**fiche, 'prenom': 'Awa', 'email': 'awa@ist.gn', 'telephone': '+224 621',
                                     'service': [self.scol.pk], 'envoyer_invitation': ''})
        awa = Personnel.objects.get(email='awa@ist.gn')
        self.assertEqual((awa.utilisateur.username, len(mail.outbox)), ('awa.camara', 2))   # sans e-mail
        # Personne ne désactive son propre compte (même un super utilisateur)
        chef = User.objects.get(username='chef')
        p_chef = Personnel.objects.create(utilisateur=chef, prenom='Chef', nom='T', telephone='77', email='chef@t.local',
                                          fonc='Admin')
        self.client.post(reverse('personnel_action', args=[p_chef.pk]), {'action': 'desactiver'})
        chef.refresh_from_db()
        self.assertTrue(chef.is_active)

    # ---------------------------------------------------------------- relevés de notes

    def test_releves_de_notes(self):
        from django.utils import timezone
        from .models import Deliberation, Matiere, Note, ReleveNote
        from .notes import lettre
        from .releves import _definitif, contenu
        s1, algo, anglais = self._preparer_notes()
        e0 = Etudiant.objects.get(matricule='M0')
        insc = Inscription.objects.get(etudiant=e0, session=self.session)
        Note.objects.create(etudiant=e0, matiere=algo, moyenne=7.33, moyenne_deposee=True)
        Note.objects.create(etudiant=e0, matiere=anglais, moyenne=5, moyenne_deposee=True)
        self.assertEqual([lettre(v) for v in (8, 7.99, 6, 5, 4.99)], ['A', 'B', 'C', 'D', 'E'])

        self.connecter('info')                                                    # réservé à la scolarité
        self.assertEqual(self.client.get(reverse('releves')).status_code, 403)
        self.connecter('scol')
        r = self.client.get(reverse('releves'), {'q': 'M0'})
        self.assertContains(r, 'Délivrer le relevé de SEMESTRE 1')
        creer = lambda **d: self.client.post(reverse('releve_creer'), d)          # noqa: E731
        r = creer(type='S', inscription=insc.pk, semestre=s1.pk)
        rel = ReleveNote.objects.get()
        self.assertRedirects(r, reverse('releve_pdf', args=[rel.pk]), fetch_redirect_response=False)
        annee = str(timezone.localdate().year)[-2:]
        self.assertEqual(rel.num_ref, f'0001/IST/SS/{annee}')
        creer(type='S', inscription=insc.pk, semestre=s1.pk)                      # même relevé : réimprimé
        self.assertEqual(ReleveNote.objects.count(), 1)
        creer(type='A', inscription=insc.pk)
        self.assertEqual(ReleveNote.objects.get(type='A').num_ref, f'0002/IST/SS/{annee}')

        # Moyenne pondérée par les crédits et TRONQUÉE : (7,33 × 6 + 5 × 4) / 10 = 6,398 → 6,39
        c = contenu(rel)
        self.assertEqual((c['moyenne'], c['mention'], c['definitif']), (6.39, 'Assez bien', False))
        self.assertEqual([(l['lettre'], l['observation']) for l in c['blocs'][0]['lignes']],
                         [('B', 'Validée'), ('D', 'Validée')])
        r = self.client.get(reverse('releve_pdf', args=[rel.pk]))
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))
        # Délibéré : plus « provisoire » ; une session antérieure est considérée comme délibérée
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=s1)
        self.assertTrue(contenu(rel)['definitif'])
        self.assertTrue(_definitif(self.info.pk, self.s2425, []))

        # Extrait : par programme (le Tronc commun a le sien) ; sans soutenance, générale = moyenne du cycle
        tc = Service.objects.create(nom='Tronc commun', code='TC', programme=True, cycle='Ingénieur')
        Inscription.objects.create(etudiant=e0, session=self.s2425, licence=self.licence, filiere=tc)
        m_tc = Matiere.objects.create(nom='Physique', filiere=tc, semestre=s1, licence=self.licence,
                                      session=self.s2425, credit=6)
        Note.objects.create(etudiant=e0, matiere=m_tc, moyenne=9, moyenne_deposee=True)
        creer(type='E', etudiant=e0.pk, programme=self.info.pk)
        extrait = ReleveNote.objects.get(type='E')
        c = contenu(extrait)
        self.assertEqual([l['matiere'] for b in c['blocs'] for l in b['lignes']], ['Algorithmique', 'Anglais'])
        self.assertEqual((c['moyenne_cycle'], c['moyenne'], c['soutenance']), (6.39, 6.39, None))
        c_tc = contenu(ReleveNote(type='E', etudiant=e0, filiere=tc))
        self.assertEqual([l['matiere'] for b in c_tc['blocs'] for l in b['lignes']], ['Physique'])
        self.assertTrue(c_tc['definitif'])                                         # 2024-2025 : session antérieure
        # Avec une soutenance DANS CE PROGRAMME : 6,39 × 0,87 + 9 × 0,13 = 6,7293 → 6,72 ; pas dans l'extrait du TC
        from .models import Soutenance
        Soutenance.objects.create(etudiant=e0, cycle='Licence', filiere=self.info, session=self.session,
                                  promotion=self.p18, note=9)
        c = contenu(extrait)
        self.assertEqual((c['moyenne_cycle'], c['soutenance'], c['moyenne'], c['mention']), (6.39, 9, 6.72, 'Assez bien'))
        self.assertIsNone(contenu(ReleveNote(type='E', etudiant=e0, filiere=tc))['soutenance'])

        # QR code : page publique de vérification
        r = self.client.get(reverse('verifier_document', args=[extrait.code_verification]))
        self.assertContains(r, 'Extrait du livret universitaire')
        self.assertContains(r, '6,72/10')                                         # moyenne générale, soutenance comprise
        # Cachet et signature : super utilisateur seulement
        normal = self.client.get(reverse('releve_pdf', args=[rel.pk]), {'signature': 1}).content
        User.objects.create_superuser('chef', password='x')
        self.client.login(username='chef', password='x')
        signe = self.client.get(reverse('releve_pdf', args=[rel.pk]), {'signature': 1})
        self.assertIn('_signe', signe['Content-Disposition'])
        self.assertGreater(len(signe.content), len(normal))
        # Suppression : le numéro n'est pas réutilisé
        self.client.post(reverse('releve_supprimer', args=[extrait.pk]))
        self.assertEqual(ReleveNote.prochaine_reference(), f'0004/IST/SS/{annee}')

        # Formulaire « Nouveau relevé » : enregistrement, reprise d'un relevé existant, erreurs
        page = reverse('releves')
        self.assertContains(self.client.post(page, {'matricule': 'M0', 'type': 'S', 'licence': self.licence.pk}),
                            'Choisissez le semestre')
        self.assertContains(self.client.post(page, {'matricule': 'M0', 'type': 'A', 'licence': self.l2.pk}),
                            "aucune inscription en Licence 2")
        self.assertContains(self.client.post(page, {'matricule': 'M0', 'type': 'E', 'programme': self.gc.pk}),
                            "aucune inscription en Génie civil")
        r = self.client.post(page, {'matricule': 'M0', 'type': 'E', 'programme': self.info.pk})
        nouveau = ReleveNote.objects.get(type='E', filiere=self.info)
        self.assertRedirects(r, f"{page}?etudiant={e0.pk}&imprimer={nouveau.pk}")
        self.assertEqual(nouveau.num_ref, f'0004/IST/SS/{annee}')
        r = self.client.post(page, {'matricule': 'm0', 'type': 'S', 'semestre': s1.pk}, follow=True)   # existant
        self.assertContains(r, 'déjà été délivré')
        self.assertContains(r, f'0001/IST/SS/{annee}')
        self.assertEqual(ReleveNote.objects.count(), 3)
        # Aucune note : pas de relevé (formulaire et bouton rapide)
        insc_m1 = Inscription.objects.get(etudiant__matricule='M1')
        self.assertContains(self.client.post(page, {'matricule': 'M1', 'type': 'A', 'licence': self.licence.pk}),
                            "aucune note")
        r = creer(type='A', inscription=insc_m1.pk)
        self.assertRedirects(r, f"{page}?etudiant={insc_m1.etudiant_id}", fetch_redirect_response=False)
        self.assertEqual(ReleveNote.objects.count(), 3)

    def test_tableau_de_bord_inscrits_et_preinscrits_a_part(self):
        Etudiant.objects.filter(matricule='M1').update(preinscrit=True)
        self.connecter('scol')
        r = self.client.get(reverse('tableau_de_bord'))
        inscrits, preinscrits = r.context['inscrits'], r.context['preinscrits']
        attendu = Inscription.objects.filter(session=self.session, etudiant__preinscrit=False).count()
        self.assertEqual((inscrits['total'], preinscrits['total']), (attendu, 1))
        self.assertContains(r, 'Préinscrits')
        self.assertContains(r, 'Programmes demandés')

    def test_exclusions_proposees_prononcees_et_reintegrees(self):
        """Dettes > 30 crédits (arrêté 877) : GePed propose, la scolarité exclut, seul le chef réintègre."""
        from .models import Deliberation, Exclusion, Note, Semestre
        from .exclusions import propositions
        Inscription.objects.filter(filiere=self.info).update(cycle='Tronc commun')       # arrêté 877 (2025-2026)
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        e0 = Etudiant.objects.get(matricule='M0')
        insc = Inscription.objects.get(etudiant=e0, session=self.session)
        for k in range(6):                                                  # 6 × 6 = 36 crédits de dettes
            Note.objects.create(etudiant=e0, matiere=self._matiere(f'Matière {k}', self.info, s1), moyenne=3,
                                moyenne_deposee=True)
        self.assertEqual(propositions(Inscription.objects.all()), [])      # pas délibéré : pas encore des dettes
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=s1)
        p = propositions(Inscription.objects.all())
        self.assertEqual([(x['inscription'].pk, x['credits'], x['seuil']) for x in p], [(insc.pk, 36, 30)])
        # Le programme voit la liste, sans pouvoir exclure
        self.connecter('info')
        r = self.client.get(reverse('exclusions_liste'))
        self.assertContains(r, e0.nom)
        self.assertNotContains(r, reverse('exclusion_enregistrer', args=[insc.pk]))
        self.assertEqual(self.client.post(reverse('exclusion_enregistrer', args=[insc.pk]),
                                          {'motif': 'dettes'}).status_code, 403)
        # Un agent de la scolarité exclut ; il ne peut pas réintégrer
        Personnel.objects.filter(utilisateur__username='scol').update(chef=False)
        self.connecter('scol')
        self.client.post(reverse('exclusion_enregistrer', args=[insc.pk]), {'motif': 'dettes'})
        x = Exclusion.objects.get()
        self.assertEqual((x.etudiant, x.filiere, x.credits_dettes, x.en_vigueur), (e0, self.info, 36, True))
        self.assertEqual(propositions(Inscription.objects.all()), [])      # déjà exclu : plus proposé
        r = self.client.get(reverse('etudiant_fiche', args=[insc.pk]))
        self.assertContains(r, 'puce-exclusion')
        self.assertNotContains(r, reverse('exclusion_reintegrer', args=[x.pk]))
        self.assertEqual(self.client.post(reverse('exclusion_reintegrer', args=[x.pk]),
                                          {'motif_reintegration': 'Recours'}).status_code, 403)
        # Une seconde exclusion du même programme est refusée ; « Autre motif » exige des précisions
        e1 = Inscription.objects.get(etudiant__matricule='M1', session=self.session)
        self.client.post(reverse('exclusion_enregistrer', args=[insc.pk]), {'motif': 'indiscipline'})
        self.client.post(reverse('exclusion_enregistrer', args=[e1.pk]), {'motif': 'autre'})
        self.assertEqual(Exclusion.objects.count(), 1)
        # Impression d'un document pédagogique : avertissement, puis « Imprimer quand même »
        from .models import ReleveNote
        url = reverse('inscription_fiche_pdf', args=[insc.pk])
        r = self.client.get(url)
        self.assertContains(r, 'Imprimer quand même')
        self.assertContains(r, f"{url}?forcer=1")
        r = self.client.get(url + '?forcer=1')
        self.assertEqual(r['Content-Type'], 'application/pdf')
        releve = ReleveNote.objects.create(type=ReleveNote.ANNUEL, etudiant=e0, filiere=self.info,
                                           session=self.session, licence=self.licence)
        self.assertContains(self.client.get(reverse('releve_pdf', args=[releve.pk])), 'Imprimer quand même')
        self.assertContains(self.client.get(reverse('releves') + f'?etudiant={e0.pk}'), 'du programme Informatique')
        # Attestation : l'exclusion est signalée AVANT l'enregistrement ; « Enregistrer quand même » l'enregistre
        from .models import Attestation
        url_att = reverse('attestations_type', args=['inscription'])
        r = self.client.post(url_att, {'matricule': 'M0', 'licence': self.licence.pk})
        self.assertContains(r, 'Enregistrer quand même')
        self.assertFalse(Attestation.objects.filter(etudiant=e0).exists())
        r = self.client.post(url_att, {'matricule': 'M0', 'licence': self.licence.pk, 'forcer': '1'})
        a = Attestation.objects.get(etudiant=e0)
        self.assertRedirects(r, f"{url_att}?imprimer={a.pk}&forcer=1", fetch_redirect_response=False)
        self.assertContains(self.client.get(f"{url_att}?imprimer={a.pk}&forcer=1"),
                            f"{reverse('attestation_pdf', args=[a.pk])}?forcer=1")
        self.assertContains(self.client.get(reverse('attestation_pdf', args=[a.pk])), 'Imprimer quand même')
        autre = Inscription.objects.get(etudiant__matricule='M2', session=self.session)       # pas exclu
        self.assertEqual(self.client.get(reverse('inscription_fiche_pdf', args=[autre.pk]))['Content-Type'],
                         'application/pdf')
        # Statistiques : exclus par programme, avec le taux
        r = self.client.get(reverse('statistiques'))
        ex = r.context['exclusions']
        self.assertEqual([(l.libelle, l.total) for l in ex['programmes'][0]], [(self.info.nom, 1)])
        self.assertEqual([(l.libelle, l.total) for l in ex['motifs'][0]], [(dict(Exclusion.MOTIFS)[x.motif], 1)])
        self.assertContains(r, 'Étudiants exclus par programme')
        self.assertNotContains(r, 'Origine scolaire')
        # Le chef de la scolarité réintègre, avec un motif
        Personnel.objects.filter(utilisateur__username='scol').update(chef=True)
        self.client.post(reverse('exclusion_reintegrer', args=[x.pk]), {'motif_reintegration': ''})
        x.refresh_from_db()
        self.assertTrue(x.en_vigueur)                                      # motif obligatoire
        self.client.post(reverse('exclusion_reintegrer', args=[x.pk]), {'motif_reintegration': 'Recours accepté'})
        x.refresh_from_db()
        self.assertEqual((x.en_vigueur, x.motif_reintegration), (False, 'Recours accepté'))
        self.assertNotContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk])), 'puce-exclusion')
        r = self.client.get(reverse('exclusions_liste') + '?imprimer=pdf')
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

    def test_mentions_du_master_et_des_soutenances_selon_le_cycle(self):
        """Master : mentions Excellent… comme le cycle ingénieur ; la soutenance suit le règlement de son cycle."""
        from .models import Note, Resultat, Soutenance
        from .notes import code_reglement, codes_soutenances, mention, recalculer
        self.assertEqual([code_reglement('Master', a) for a in ('2019-2020', '2026 - 2027')], ['master', 'master'])
        self.assertEqual([mention(v, 'master') for v in (8.2, 7, 6, 5, 4.9)],
                         ['Excellent', 'Remarquable', 'Satisfaisant', 'Acceptable', ''])
        # Note et résultats d'un étudiant de Master
        s1, _ = self._semestres()
        Inscription.objects.filter(filiere=self.info).update(cycle='Master')
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        m = self._matiere('Algorithmique', self.info, s1, credit=6)
        n = Note.objects.create(etudiant=e0, matiere=m, moyenne=8.2, moyenne_deposee=True)
        self.assertEqual((n.reglement, n.moyenne_finale, n.mention), ('master', 8.2, 'Excellent'))
        recalculer([e0.pk])
        self.assertTrue(Resultat.objects.filter(etudiant=e0, mention='Excellent').exists())
        # Soutenances : Master et Ingénieur (877) → Excellent ; Licence (règles générales) → Très bien
        sm = Soutenance.objects.create(etudiant=e0, cycle='Master', filiere=self.info, session=self.session,
                                       promotion=self.p18, note=8.2)
        si = Soutenance.objects.create(etudiant=e1, cycle='Ingénieur', filiere=self.info, session=self.session,
                                       promotion=self.p18, note=7.4)
        sl = Soutenance.objects.create(etudiant=e0, cycle='Licence', filiere=self.info, session=self.session,
                                       promotion=self.p18, note=8.2)
        self.assertEqual([(s.reglement, s.mention) for s in Soutenance.objects.filter(pk__in=[sm.pk, si.pk, sl.pk])
                          .order_by('pk')], [('master', 'Excellent'), ('877', 'Remarquable'), ('', 'Très bien')])
        self.assertEqual([s.mention for s in codes_soutenances(Soutenance.objects.order_by('pk'))],
                         ['Excellent', 'Remarquable', 'Très bien'])
        self.connecter('info')
        r = self.client.get(reverse('soutenances'))
        for texte in ('Excellent', 'Remarquable', 'Très bien'):
            self.assertContains(r, texte)

    def test_reglement_877_tronc_commun_et_ingenieur(self):
        """Arrêté 877 : Tronc commun et cycle Ingénieur depuis 2025-2026 ; les autres cycles ne changent pas."""
        from .import_notes import importer_notes
        from .models import Deliberation, Note, ReleveNote, Resultat, Semestre, Soutenance
        from .notes import (code_reglement, lettre, mention, moyenne_des_notes, note_retenue, observation,
                            recalculer)
        from .releves import contenu
        from .roles import get_profil
        # Règlement d'une inscription : cycle et session
        self.assertEqual([code_reglement(c, a) for c, a in [('Tronc commun', '2025-2026'), ('Ingénieur', '2026 - 2027'),
                                                             ('Tronc commun', '2024-2025'), ('Licence', '2025-2026'),
                                                             (None, '2026-2027')]],
                         ['877', '877', '', '', ''])
        # Matière : CC 40 % + CT 60 % (le TP entre dans le CC) ; règles générales : 25 / 35 / 40
        self.assertEqual(moyenne_des_notes(6, None, 4.5, '877'), 5.1)
        self.assertEqual(moyenne_des_notes(6, 8, 4.5, '877'), 5.5)           # CC = (6 + 8) / 2 = 7
        self.assertEqual(moyenne_des_notes(6, 8, 4.5), 6.1)
        self.assertEqual(moyenne_des_notes(None, None, 4.5, '877'), 4.5)
        # Rattrapage retenu s'il est meilleur, plafonné à 5 (règles générales : sans plafond)
        self.assertEqual(note_retenue(3.8, 7, '877'), (5, True))
        self.assertEqual(note_retenue(3.8, 7), (7, True))
        self.assertEqual(note_retenue(4, 3.5, '877'), (4, False))
        self.assertEqual(note_retenue(6, 7, '877'), (6, False))
        # Barème (art. 51) et mentions (art. 75)
        self.assertEqual([lettre(v, '877') for v in (9, 8.5, 8.49, 7.67, 7.34, 7, 6.67, 6.34, 6, 5.67, 5.34, 5, 4.99)],
                         ['A+', 'A', 'A-', 'B+', 'B', 'B-', 'C+', 'C', 'C-', 'D+', 'D', 'D-', 'E'])
        self.assertEqual([mention(v, '877') for v in (8, 7.5, 6, 5, 4.9)],
                         ['Excellent', 'Remarquable', 'Satisfaisant', 'Acceptable', ''])

        # Tronc commun 2025-2026 : M9 suit l'arrêté ; M8 (cycle Licence) garde les règles générales
        tc = Service.objects.create(nom='TRONC COMMUN', code='TC', programme=True, cycle='Ingénieur')
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        s2 = Semestre.objects.create(nom='SEMESTRE 2', abrege='S2', licence=self.licence)
        e9 = Etudiant.objects.create(matricule='M9', prenom='Awa', nom='N9', email='e9@t.local')
        insc = Inscription.objects.create(etudiant=e9, session=self.session, licence=self.licence, filiere=tc,
                                          cycle='Tronc commun', promotion=self.p20)
        analyse = self._matiere('Analyse', tc, s1, credit=6, code='MAT101')
        physique = self._matiere('Physique', tc, s1, credit=4)
        chimie = self._matiere('Chimie', tc, s1, credit=4)
        anglais = self._matiere('Anglais', tc, s2, credit=2)
        self.connecter('scol')
        url = reverse('notes_saisie', args=[analyse.pk])
        r = self.client.get(url)
        self.assertContains(r, 'CC 40 % + CT 60 %')
        self.assertContains(r, '>CC</th>', html=False)
        e8 = Etudiant.objects.create(matricule='M8', prenom='Ali', nom='N8', email='e8@t.local')
        Inscription.objects.create(etudiant=e8, session=self.session, licence=self.licence, filiere=tc, cycle='Licence')
        self.assertContains(self.client.get(url), "Arrêté 877 (règlement des études d&#x27;ingénierie)")
        # Filtre matricule : un seul étudiant affiché (et enregistré)
        r = self.client.get(url, {'matricule': 'm9'})
        self.assertContains(r, f'name="controle_{e9.pk}"')
        self.assertNotContains(r, f'name="controle_{e8.pk}"')
        self.assertContains(self.client.get(url, {'matricule': 'X404'}), 'avec le matricule « X404 »')
        vide = {f'{c}_{e}': '' for c in ('controle', 'tp', 'examen', 'moyenne', 'rattrapage') for e in (e8.pk, e9.pk)}
        self.client.post(url, {**vide, f'controle_{e9.pk}': '6', f'tp_{e9.pk}': '8', f'examen_{e9.pk}': '4,5',
                               f'controle_{e8.pk}': '6', f'tp_{e8.pk}': '8', f'examen_{e8.pk}': '4,5'})
        n9, n8 = Note.objects.get(etudiant=e9, matiere=analyse), Note.objects.get(etudiant=e8, matiere=analyse)
        self.assertEqual((n9.reglement, n9.moyenne_finale, n9.lettre, n9.mention), ('877', 5.5, 'D', 'Acceptable'))
        self.assertEqual((n8.reglement, n8.moyenne_finale, n8.lettre, n8.mention), ('', 6.1, 'C', 'Assez bien'))

        # Moyennes déposées (une seule note, comme les notes déjà enregistrées) et rattrapages
        Note.objects.create(etudiant=e9, matiere=physique, moyenne=3.8, moyenne_deposee=True, rattrapage=7)
        chimie_n = Note.objects.create(etudiant=e9, matiere=chimie, moyenne=3.2, moyenne_deposee=True)
        Note.objects.create(etudiant=e9, matiere=anglais, moyenne=8.6, moyenne_deposee=True)
        physique_n = Note.objects.get(etudiant=e9, matiere=physique)
        self.assertEqual((physique_n.reglement, physique_n.moyenne_finale, physique_n.par_session), ('877', 5, True))
        self.assertEqual(observation(physique_n), 'Validée au rattrapage')
        self.assertEqual(observation(chimie_n), 'À rattraper')                     # pas de rattrapage, pas délibéré
        chimie_n.rattrapage = 4.1
        chimie_n.save()
        self.assertEqual((chimie_n.moyenne_finale, observation(chimie_n)), (4.1, 'Non validée'))
        self.assertEqual(observation(chimie_n, definitif=True), 'Dette')
        self.assertEqual(observation(n8, definitif=True), 'Validée')

        # Moyenne générale cumulative du programme (CPC) pondérée par les crédits, sans soutenance ajoutée :
        # (5,5 × 6 + 5 × 4 + 4,1 × 4 + 8,6 × 2) / 16 = 5,4125 → 5,41
        Soutenance.objects.create(etudiant=e9, cycle='Ingénieur', filiere=tc, session=self.session,
                                  promotion=self.p20, note=9)
        recalculer([e9.pk])
        cycle = Resultat.objects.get(etudiant=e9, niveau=Resultat.CYCLE)
        self.assertEqual((cycle.moyenne, cycle.moyenne_generale, cycle.mention, cycle.credits_valides,
                          cycle.credits_total), (5.41, 5.41, 'Acceptable', 12, 16))
        sem2 = Resultat.objects.get(etudiant=e9, niveau=Resultat.SEMESTRE, semestre=s2)
        self.assertEqual((sem2.moyenne, sem2.mention), (8.6, 'Excellent'))

        # Relevé annuel : normale, rattrapage, note retenue, notation, état ; Dette une fois S1 délibéré
        Deliberation.objects.create(filiere=tc, session=self.session, semestre=s1)
        self.client.post(reverse('releve_creer'), {'type': 'A', 'inscription': insc.pk})
        rel = ReleveNote.objects.get(type='A', etudiant=e9)
        c = contenu(rel)
        self.assertTrue(c['blocs'][0]['detaille'])
        self.assertEqual([(l['matiere'], l['normale'], l['rattrapage'], l['note'], l['lettre'], l['observation'])
                          for l in c['blocs'][0]['lignes']],
                         [('Analyse', 5.5, None, 5.5, 'D', 'Validée'), ('Chimie', 3.2, 4.1, 4.1, 'E', 'Dette'),
                          ('Physique', 3.8, 7, 5, 'D-', 'Validée au rattrapage'),
                          ('Anglais', 8.6, None, 8.6, 'A', 'Validée')])
        self.assertEqual((c['moyenne'], c['mention']), (5.41, 'Acceptable'))     # l'année seulement, sans cumul
        self.assertNotIn('cumul', c)
        r = self.client.get(reverse('releve_pdf', args=[rel.pk]))
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))
        # Relevé du S1 : moyenne du semestre seulement, (33 + 20 + 16,4) / 14 = 4,957 → 4,95 ; pas de cumul
        self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': insc.pk, 'semestre': s1.pk})
        rel_s1 = ReleveNote.objects.get(type='S', etudiant=e9)
        c_s1 = contenu(rel_s1)
        self.assertEqual((c_s1['moyenne'], c_s1['blocs'][0]['credits_valides'], 'cumul' in c_s1), (4.95, 10, False))
        self.assertEqual(self.client.get(reverse('releve_pdf', args=[rel_s1.pk])).status_code, 200)
        # Extrait du livret : moyenne générale du CPC, soutenance non ajoutée
        self.client.post(reverse('releve_creer'), {'type': 'E', 'etudiant': e9.pk, 'programme': tc.pk})
        extrait = ReleveNote.objects.get(type='E', etudiant=e9)
        c = contenu(extrait)
        self.assertEqual((c['libelle_cycle'], c['moyenne'], c['soutenance'], c['mention']),
                         ('Moyenne générale du CPC', 5.41, None, 'Acceptable'))
        self.assertEqual(self.client.get(reverse('releve_pdf', args=[extrait.pk])).status_code, 200)
        # Relevé de M8 (règles générales) : présentation inchangée
        insc8 = Inscription.objects.get(etudiant=e8)
        self.client.post(reverse('releve_creer'), {'type': 'A', 'inscription': insc8.pk})
        c8 = contenu(ReleveNote.objects.get(type='A', etudiant=e8))
        self.assertEqual((c8['blocs'][0]['detaille'], c8['moyenne']), (False, 2.28))  # 6,1 × 6 / 16
        self.assertEqual(c8['blocs'][0]['lignes'][0]['lettre'], 'C')
        # Inscription supprimée après la délivrance : la page publique (QR) le dit, sans erreur 500
        rel8 = ReleveNote.objects.get(type='A', etudiant=e8)
        Inscription.objects.filter(etudiant=e8).delete()
        r = self.client.get(reverse('verifier_document', args=[rel8.code_verification]))
        self.assertContains(r, 'notes non disponibles')
        self.assertEqual(self.client.get(reverse('releve_pdf', args=[rel8.pk])).status_code, 404)
        Inscription.objects.create(etudiant=e8, session=self.session, licence=self.licence, filiere=tc, cycle='Licence')

        # Inscription corrigée (cycle) : les notes changent de règlement et sont recalculées
        Inscription.objects.filter(etudiant=e8).update(cycle='Tronc commun')
        recalculer([e8.pk])
        n8.refresh_from_db()
        self.assertEqual((n8.reglement, n8.moyenne_finale), ('877', 5.5))

        # Import : colonnes cc / ct ; le compte rendu indique le règlement appliqué ; modèle CC / CT
        self._prive()
        info_s2 = self._matiere('Informatique', tc, s2, credit=2)
        fichier = fichier_xlsx([['matricule', 'matiere', 'session', 'cc', 'ct'], ['M9', 'Informatique', '2025-2026', 6, 4.5]])
        scol = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        r = importer_notes(fichier, scol, User.objects.get(username='scol'))
        self.assertEqual((r.creees, r.erreurs, r.reglements),
                         (1, [], [("Arrêté 877 (règlement des études d'ingénierie)", 1)]))
        n = Note.objects.get(etudiant=e9, matiere=info_s2)
        self.assertEqual((n.controle, n.examen, n.moyenne_finale, n.reglement), (6, 4.5, 5.1, '877'))
        modele = openpyxl.load_workbook(io.BytesIO(self.client.get(reverse('notes_modele'), {'reglement': '877'}).content))
        self.assertEqual([c.value for c in modele.active[1]][4:7], ['cc', 'tp', 'ct'])
        # Fichier d'un enseignant : titre au-dessus, intitulés « CC (40 %) » / « CT (60 %) », colonnes d'information
        # (prénom, nom, téléphone) et signature sous le tableau : rien de bloquant
        physique = self._matiere('Optique', tc, s2, credit=2)
        fichier = fichier_xlsx([
            ['IST de Mamou · Fiche de notes'], ['Matière : Optique', None, None, 'Enseignant : M. Camara'], [],
            ['N°', 'Matricule', 'Prénom', 'Nom', 'Téléphone', 'Matière', 'Session', 'CC (40 %)', 'TP', 'CT (60 %)'],
            [1, 'M9', 'P', 'N9', '620000000', 'Optique', '2025-2026', 7, None, 5],
            [], [None, "Signature de l'enseignant", None, None, None, 'Visa du directeur']])
        r = importer_notes(fichier, scol, User.objects.get(username='scol'))
        self.assertEqual((r.lignes, r.creees, r.erreurs, r.colonnes_ignorees), (1, 1, [], []))
        n = Note.objects.get(etudiant=e9, matiere=physique)
        self.assertEqual((n.controle, n.examen, n.moyenne_finale), (7, 5, 5.8))       # 7 × 0,4 + 5 × 0,6

    # ---------------------------------------------------------------- statistiques

    def test_statistiques_des_inscriptions(self):
        import datetime
        Etudiant.objects.filter(matricule='M1').update(sexe='F', date_de_naissance=datetime.date(2005, 3, 1),
                                                       nationalite='GUINEENNE', option_de_bac='SCIENCES MATHEMATIQUES')
        Etudiant.objects.filter(matricule='M0').update(date_de_naissance=datetime.date(2202, 4, 28),   # incohérente
                                                       nationalite='Guinéenné')
        Inscription.objects.filter(etudiant__matricule='M2').update(redouble=True)
        Etudiant.objects.filter(matricule='M1').update(handicap=True, type_handicap='visuel')
        url = reverse('statistiques')
        self.connecter('sans_service')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.connecter('scol')
        r = self.client.get(url)
        niveaux, total = r.context['niveaux']
        self.assertEqual((total.h, total.f, total.total, total.pct_f), (2, 1, 3, 33.3))
        programmes = {l.libelle: (l.h, l.f) for l in r.context['programmes'][0]}
        self.assertEqual(programmes, {'Informatique': (1, 1), 'Génie civil': (1, 0)})
        self.assertEqual(r.context['feminisation'][0].libelle, 'Informatique')
        ages = r.context['ages']
        self.assertEqual((ages['renseignees'], ages['incoherentes'], ages['moyenne_f']), (1, 1, 20))     # 2025 - 2005
        self.assertEqual(r.context['exclusions']['nb'], 0)
        self.assertEqual(r.context['redoublants']['nb'], 1)
        evo = {l.libelle: l for l in r.context['evolution']}
        self.assertEqual((evo['2025-2026'].total, evo['2025-2026'].extra['nouveaux']), (3, 3))      # tous en Licence 1
        self.assertContains(r, 'Statistiques des inscriptions')
        # Handicap : par type, et part des inscrits du programme ; plus d'onglet « Niveau et programme »
        ha = r.context['handicap']
        self.assertEqual((ha['nb'], ha['taux']), (1, 33.3))
        self.assertEqual([(l.libelle, l.h, l.f) for l in ha['types'][0]], [('Visuel', 0, 1)])
        self.assertEqual({l.libelle: l.extra['taux'] for l in ha['programmes'][0]}, {'Informatique': 50.0})
        self.assertEqual(r.context['croise']['total'].total, 3)
        self.assertNotContains(r, 'Niveau et programme')
        # Fiche de l'étudiant : la situation de handicap n'est montrée qu'à la scolarité
        fiche = reverse('etudiant_fiche', args=[Inscription.objects.get(etudiant__matricule='M1').pk])
        self.assertContains(self.client.get(fiche), 'Visuel')
        # Chef de programme : ses programmes seulement
        self.connecter('info')
        self.assertEqual(self.client.get(url).context['niveaux'][1].total, 2)
        self.assertNotContains(self.client.get(fiche), 'Situation de handicap')
        # Export Excel : une feuille par statistique
        r = self.client.get(url, {'export': 'xlsx'})
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        self.assertIn('Par niveau', wb.sheetnames)
        self.assertIn('Soutenances', wb.sheetnames)
        self.assertIn('Handicap par type', wb.sheetnames)
        self.assertIn('Programme x niveau', wb.sheetnames)

    # ---------------------------------------------------------------- soutenances

    def _fiche(self, matricule, **extra):
        return {'matricule': matricule, 'filiere': self.info.pk, 'session': self.session.pk,
                'promotion': self.p18.pk, **extra}

    def test_soutenances(self):
        from .models import Note, Resultat, Soutenance, SoutenanceHistorique
        s1, algo, anglais = self._preparer_notes()
        e0 = Etudiant.objects.get(matricule='M0')
        Note.objects.create(etudiant=e0, matiere=algo, moyenne=7, moyenne_deposee=True)
        Note.objects.create(etudiant=e0, matiere=anglais, moyenne=7, moyenne_deposee=True)
        creer = reverse('soutenance_creer')
        self.connecter('dep')                                         # autre service : lecture seule
        self.assertEqual(self.client.get(reverse('soutenances')).status_code, 200)
        self.assertEqual(self.client.get(creer).status_code, 403)
        self.connecter('info')
        r = self.client.post(creer, self._fiche('M2', filiere=self.gc.pk, note='8'))
        self.assertContains(r, 'Sélectionnez un choix valide')       # Génie civil : pas son programme
        r = self.client.post(creer, self._fiche('M0', note='9'), follow=True)
        self.assertRedirects(r, reverse('soutenances'))
        self.assertContains(r, 'Ingénieur et Master')                 # cycle Licence : simple avertissement
        s = Soutenance.objects.get()
        self.assertEqual((s.cycle, s.filiere, s.session, s.promotion, s.note_finale, s.verrouillee),
                         ('Licence', self.info, self.session, self.p18, 9, False))
        c = Resultat.objects.get(etudiant=e0, niveau=Resultat.CYCLE)
        self.assertEqual((c.moyenne, c.soutenance, c.moyenne_generale), (7, 9, 7.26))      # 7×0,87 + 9×0,13
        self.assertContains(self.client.get(reverse('soutenances')), '7,26')
        self.assertContains(self.client.post(creer, self._fiche('M0', note='5')), 'déjà une soutenance')
        # Note de session : la meilleure est retenue, avec la mention « Session »
        modifier = reverse('soutenance_modifier', args=[s.pk])
        self.client.post(modifier, self._fiche('M0', note='4', note_session='6,5'))
        s.refresh_from_db()
        self.assertEqual((s.note, s.note_session, s.note_finale, s.par_session), (4, 6.5, 6.5, True))
        self.assertEqual(SoutenanceHistorique.objects.count(), 1)    # modification tracée

        # Verrouillée : le chef de programme ne la change plus ; la scolarité oui, avec un motif
        Soutenance.objects.filter(pk=s.pk).update(verrouillee=True)
        self.client.post(modifier, self._fiche('M0', note='10', note_session='6,5'))
        s.refresh_from_db()
        self.assertEqual(s.note, 4)
        self.assertEqual(self.client.post(reverse('soutenance_supprimer', args=[s.pk])).status_code, 403)
        self.connecter('scol')
        self.assertContains(self.client.post(modifier, self._fiche('M0', note='8', note_session='6,5')),
                            'indiquez le motif')
        self.client.post(modifier, self._fiche('M0', note='8', note_session='6,5', motif='PV du jury'))
        s.refresh_from_db()
        self.assertEqual((s.note_finale, s.par_session), (8, False))
        h = SoutenanceHistorique.objects.first()
        self.assertEqual((h.motif, h.note_verrouillee, h.avant['note'], h.apres['note']), ('PV du jury', True, 4, 8))
        self.client.post(reverse('soutenance_supprimer', args=[s.pk]))
        self.assertFalse(Soutenance.objects.exists())
        # Sans soutenance : la moyenne générale est la moyenne du cycle
        self.assertEqual(Resultat.objects.get(etudiant=e0, niveau=Resultat.CYCLE).moyenne_generale, 7)
        # Aide à la saisie : dernière inscription de l'étudiant
        d = self.client.get(reverse('soutenance_etudiant'), {'matricule': 'M1'}).json()
        self.assertEqual((d['trouve'], d['programme'], d['session']), (True, self.info.pk, self.session.pk))

    def test_departement_du_programme(self):
        """Champ `departement` du Service : département d'un programme, sinon le programme lui-même."""
        from .attestation_soutenance import _paragraphe
        from .attestations import _nom_departement, contenu_inscription
        from .fiche_inscription import pdf_fiche_inscription
        from .models import Attestation
        # Informatique : département ET programme ; Systèmes embarqués : programme du département Informatique
        Service.objects.filter(pk=self.info.pk).update(departement=self.info)
        se = Service.objects.create(nom='Systèmes embarqués', code='SE', programme=True, departement_id=self.info.pk)
        self.info.refresh_from_db()
        self.assertEqual((_nom_departement(self.info), _nom_departement(se), _nom_departement(self.gc)),
                         ('Informatique', 'Informatique', 'Génie Civil'))       # Génie civil : pas de département
        self.assertEqual([p.nom for p in self.info.programmes_rattaches.order_by('nom')],
                         ['Informatique', 'Systèmes embarqués'])
        # Fiche d'inscription : « Département : » = le département du programme
        insc = Inscription.objects.get(etudiant__matricule='M0')
        Inscription.objects.filter(pk=insc.pk).update(filiere=se)
        insc.refresh_from_db()
        from . import fiche_inscription
        lus = []
        original = fiche_inscription._champ
        fiche_inscription._champ = lambda c, x, y, libelle, valeur, fin: (lus.append((libelle, valeur)),
                                                                          original(c, x, y, libelle, valeur, fin))
        try:
            pdf_fiche_inscription(insc)
        finally:
            fiche_inscription._champ = original
        self.assertIn(('Département :', 'Informatique'), lus)
        self.assertIn(('PROGRAMME :', 'Systèmes embarqués'), lus)
        # Attestation de soutenance : département, puis le programme s'il est différent
        a = Attestation(type=Attestation.SOUTENANCE, etudiant=insc.etudiant, filiere=se, session=self.session)
        texte = _paragraphe(insc.etudiant, None, a)
        self.assertIn('du département <b>Informatique</b>, programme <b>Systèmes Embarqués</b>', texte)
        self.assertIn(f", INE <b>{insc.etudiant.ine or '—'}</b>, ", texte)                   # INE sur toutes les attestations
        a.filiere = self.info
        self.assertNotIn('programme <b>', _paragraphe(insc.etudiant, None, a))
        # Attestation d'inscription : le programme (son vrai nom), pas le département
        a = Attestation(type=Attestation.INSCRIPTION, etudiant=insc.etudiant, filiere=se, session=self.session,
                        licence=self.licence)
        self.assertIn('Programme <b>Systèmes embarqués</b>', contenu_inscription(a)[1][0])

    def test_attestation_de_soutenance(self):
        import datetime
        from .models import Attestation, ProjetSoutenance, Soutenance
        Service.objects.filter(pk=self.info.pk).update(cycle='Ingénieur')
        p = ProjetSoutenance.objects.create(intitule='Projet 1', theme='Réseau du campus', filiere=self.info,
                                            session=self.session, promotion=self.p18, cycle='Ingénieur',
                                            encadreur='Dr Barry', chef_departement='M. Sow', president_jury='Pr Diallo',
                                            date=datetime.date(2026, 7, 15))
        s = Soutenance.objects.create(etudiant=Etudiant.objects.get(matricule='M0'), cycle='Ingénieur',
                                      filiere=self.info, session=self.session, promotion=self.p18, projet=p, note=4)
        url = reverse('attestations_type', args=['soutenance'])
        self.connecter('info')                                                    # réservé à la scolarité
        self.assertEqual(self.client.get(url).status_code, 403)
        self.connecter('scol')
        self.assertContains(self.client.post(url, {'matricule': 'M1'}), "aucune soutenance")
        self.assertContains(self.client.post(url, {'matricule': 'M0'}), "pas validée")           # 4/10
        Soutenance.objects.filter(pk=s.pk).update(note=8.5, note_finale=8.5)
        r = self.client.post(url, {'matricule': 'M0'})
        a = Attestation.objects.get(type=Attestation.SOUTENANCE)
        self.assertRedirects(r, f"{url}?imprimer={a.pk}")
        self.assertEqual((a.cycle, a.filiere, a.session), ('Ingénieur', self.info, self.session))
        self.assertContains(self.client.post(url, {'matricule': 'M0'}), "déjà une attestation de soutenance")
        # PDF : thème, signataires du projet et du service de la scolarité
        r = self.client.get(reverse('attestation_pdf', args=[a.pk]))
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))
        import base64
        import zlib
        from .attestation_soutenance import pdf_soutenance

        def decoder(flux):                      # pages ReportLab : ASCII85 puis Flate
            try:
                return zlib.decompress(base64.a85decode(flux.strip().removesuffix(b'~>')))
            except Exception:
                return b''
        brut = pdf_soutenance(a, 'http://x/v/abc')
        texte = b''.join(decoder(m) for m in re.findall(rb'stream\r?\n(.*?)endstream', brut, re.S))
        for attendu in (b'Diallo', b'Barry', b'Sow', b'campus'):
            self.assertIn(attendu, texte)
        # Page publique de vérification
        r = self.client.get(reverse('verifier_document', args=[a.code_verification]))
        self.assertContains(r, 'Réseau du campus')
        self.assertContains(r, 'Excellent')                    # cycle Ingénieur (arrêté 877) : barème Excellent…
        # Bouton « Attestation » dans la liste des soutenances
        self.assertContains(self.client.get(reverse('soutenances')), 'Attestation de soutenance')

    def test_projets_notes_et_verrouillage(self):
        import datetime
        from .models import ProjetSoutenance, Soutenance
        self._semestres()
        self.connecter('info')
        donnees = {'intitule': 'Projet 1', 'theme': 'Réseau du campus', 'filiere': self.info.pk,
                   'session': self.session.pk, 'promotion': self.p18.pk, 'statut': 'programmee',
                   'encadreur': 'Dr Barry', 'chef_departement': 'M. Sow', 'president_jury': 'Pr Diallo',
                   'date': '2026-07-15', 'heure': '09:00', 'salle': 'Amphi A'}
        r = self.client.post(reverse('projet_creer'), {**donnees, 'ajouter': 'M0, M9'})
        self.assertContains(r, 'M9 : matricule inconnu')
        self.assertFalse(ProjetSoutenance.objects.exists())
        self.client.post(reverse('projet_creer'), {**donnees, 'ajouter': 'M0 M1'})
        p = ProjetSoutenance.objects.get()
        self.assertEqual(sorted(p.membres.values_list('etudiant__matricule', flat=True)), ['M0', 'M1'])
        self.assertEqual(p.cycle, 'Licence')                          # repris du programme
        # Même intitulé dans le même programme, session et promotion : refusé
        self.assertContains(self.client.post(reverse('projet_creer'), {**donnees, 'intitule': 'projet 1'}),
                            'existe déjà')

        # Grille des notes : enregistrer, puis verrouiller
        s0, s1 = (Soutenance.objects.get(etudiant__matricule=m) for m in ('M0', 'M1'))
        grille = (f"{reverse('soutenances_notes')}?session={self.session.pk}&programme={self.info.pk}"
                  f"&promotion={self.p18.pk}")
        r = self.client.get(grille)
        self.assertContains(r, 'Projet 1')
        self.assertContains(r, 'Même note pour tout le projet')
        self.assertContains(self.client.post(grille, {f'note_{s0.pk}': '11'}), 'note hors barème')
        self.client.post(grille, {f'note_{s0.pk}': '8', f'note_{s1.pk}': 'ABS', 'action': 'enregistrer'})
        s0.refresh_from_db(), s1.refresh_from_db()
        self.assertEqual((s0.note_finale, s1.note_finale, s0.verrouillee), (8, 0, False))
        self.client.post(grille, {f'note_{s0.pk}': '8', f'note_{s1.pk}': '0', 'action': 'verrouiller'})
        s0.refresh_from_db()
        self.assertTrue(s0.verrouillee)
        self.assertContains(self.client.get(grille), 'disabled')
        self.client.post(grille, {f'note_{s0.pk}': '2', 'action': 'enregistrer'})      # chef : ignoré
        s0.refresh_from_db()
        self.assertEqual(s0.note, 8)
        self.assertEqual(self.client.post(grille, {'action': 'deverrouiller'}).status_code, 403)
        self.connecter('scol')
        self.assertContains(self.client.post(grille, {f'note_{s0.pk}': '9', f'note_{s1.pk}': '0'}), 'indiquez le motif')
        self.client.post(grille, {f'note_{s0.pk}': '9', f'note_{s1.pk}': '0', 'motif': 'Erreur de report'})
        s0.refresh_from_db()
        self.assertEqual(s0.note, 9)

        # PV de soutenance (PDF) et calendrier : conflit de salle et de jury au même créneau
        self.connecter('info')
        r = self.client.get(reverse('projet_pv', args=[p.pk]))
        self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'))
        ProjetSoutenance.objects.create(intitule='Projet 2', filiere=self.info, session=self.session,
                                        promotion=self.p18, date=datetime.date(2026, 7, 15),
                                        heure=datetime.time(9, 0), salle='amphi a', president_jury='Pr  Diallo')
        r = self.client.get(reverse('soutenances_calendrier'), {'session': self.session.pk})
        self.assertContains(r, 'Salle Amphi A déjà prise')
        self.assertContains(r, 'Pr Diallo est aussi attendu')
        r = self.client.get(reverse('soutenances_calendrier'), {'session': self.session.pk, 'format': 'pdf'})
        self.assertEqual(r.content[:4], b'%PDF')
        # Retirer un membre : il garde sa soutenance notée (sans projet)
        self.client.post(reverse('projet_modifier', args=[p.pk]), {**donnees, 'retirer': [s1.pk]})
        s1.refresh_from_db()
        self.assertIsNone(s1.projet)
        self.client.post(reverse('projet_supprimer', args=[p.pk]))
        self.assertTrue(Soutenance.objects.filter(pk=s0.pk, projet__isnull=True).exists())

    def test_import_des_soutenances(self):
        from .import_matieres import ImportRefuse
        from .import_soutenances import importer_soutenances
        from .models import ProjetSoutenance, Soutenance
        from .roles import get_profil
        self._semestres()
        Service.objects.filter(pk=self.info.pk).update(cycle='Ingénieur')
        entetes = ['matricule', 'programme', 'session', 'promotion', 'note', 'note_session', 'projet', 'theme',
                   'encadreur', 'date', 'heure']
        fichier = lambda *l: fichier_xlsx([entetes, *l])           # noqa: E731
        lignes = [
            ['M0', 'Informatique', '2025 - 2026', 'P18', 8, None, 'Projet 1', 'Réseau du campus', 'Dr Barry',
             '15/07/2026', '9h'],                                                       # 2
            ['M1', 'INFO', '2025-2026', 'p 18', 'ABS', 6, 'projet 1'],                 # 3 même projet, session
            ['M0', 'Informatique', '2025-2026', 'P18', 5],                             # 4 doublon
            ['M9', 'Informatique', '2025-2026', 'P18', 5],                             # 5 matricule inconnu
            ['M1', 'Inconnu', '2025-2026', 'P18', 5],                                  # 6 programme inconnu
            ['M1', 'Informatique', '2025-2026', 'P99', 5],                             # 7 promotion inconnue
            ['M2', 'Génie civil', '2020-2021', 'P18', 7],                              # 8 session inconnue
            ['M2', 'Génie civil', '2025-2026', 'P18', 12],                             # 9 hors barème
            ['M2', 'Génie civil', '2025-2026', 'P18', None, None, None, 'Pont en arc'],  # 10 projet individuel
        ]
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('soutenances_importer')).wsgi_request)
        r = importer_soutenances(fichier(*lignes), scol, simulation=True)
        self.assertEqual((r.lignes, r.creees, r.nb_doublons, r.projets_crees), (9, 3, 1, 2))
        self.assertEqual([n for n, _ in r.erreurs], [5, 6, 7, 8, 9])
        self.assertTrue(any('Licence' in a for a in r.avertissements))            # Génie civil : cycle Licence
        self.assertFalse(Soutenance.objects.exists())                                # simulation
        importer_soutenances(fichier(*lignes), scol)
        p = ProjetSoutenance.objects.get(intitule='Projet 1')
        self.assertEqual((p.theme, p.encadreur, p.statut, p.heure.hour, p.membres.count()),
                         ('Réseau du campus', 'Dr Barry', 'soutenue', 9, 2))
        s0, s1 = (Soutenance.objects.get(etudiant__matricule=m) for m in ('M0', 'M1'))
        self.assertEqual((s0.cycle, s0.note_finale, s0.verrouillee), ('Ingénieur', 8, True))   # verrouillée
        self.assertEqual((s1.note_finale, s1.par_session), (6, True))
        s2 = Soutenance.objects.get(etudiant__matricule='M2')
        self.assertEqual((s2.projet.theme, s2.note_finale, s2.verrouillee), ('Pont en arc', None, False))

        # Réimport : la note verrouillée ne change pas, les informations du projet oui
        r = importer_soutenances(fichier(['M0', 'Informatique', '2025-2026', 'P18', 3, None, 'Projet 1', None,
                                          'Pr Camara']), scol)
        self.assertIn('verrouillée', r.avertissements[0])
        s0.refresh_from_db(), p.refresh_from_db()
        self.assertEqual((s0.note, p.encadreur, p.theme), (8, 'Pr Camara', 'Réseau du campus'))

        # Chef de programme : une ligne d'un autre programme → tout est refusé
        self.connecter('info')
        info = get_profil(self.client.get(reverse('soutenances_importer')).wsgi_request)
        with self.assertRaisesMessage(ImportRefuse, 'ligne 3'):
            importer_soutenances(fichier(['M1', 'Informatique', '2025-2026', 'P18', 9],
                                         ['M2', 'Génie civil', '2025-2026', 'P18', 9]), info)
        self.assertEqual(self.client.get(reverse('soutenances_modele')).status_code, 200)
        r = self.client.get(reverse('soutenances'), {'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)

    def test_liste_des_notes(self):
        from .models import Note
        s1, algo, anglais = self._preparer_notes()
        topo = self._matiere('Topographie', self.gc, s1)
        e0, e1, e2 = (Etudiant.objects.get(matricule=f'M{k}') for k in range(3))
        Note.objects.create(etudiant=e0, matiere=algo, moyenne=8, moyenne_deposee=True)
        Note.objects.create(etudiant=e1, matiere=algo, controle=2, examen=3)                  # 2,6 : non validée
        Note.objects.create(etudiant=e1, matiere=anglais, examen=4, rattrapage=6)            # 6 en session
        Note.objects.create(etudiant=e2, matiere=topo, moyenne=7, moyenne_deposee=True)
        url = reverse('notes_liste')
        matricules = lambda **p: [n.etudiant.matricule for n in self.client.get(url, p).context['page']]  # noqa: E731

        self.connecter('scol')
        self.assertEqual(sorted(matricules()), ['M0', 'M1', 'M1', 'M2'])
        self.assertEqual(matricules(statut='non_validee'), ['M1'])
        self.assertEqual(matricules(statut='session'), ['M1'])
        self.assertEqual(matricules(tri='finale', ordre='desc'), ['M0', 'M2', 'M1', 'M1'])
        self.assertEqual(matricules(q='topo'), ['M2'])
        r = self.client.get(url)
        self.assertContains(r, 'Session')
        self.assertContains(r, reverse('notes_saisie', args=[algo.pk]))

        # Chef de programme : uniquement ses programmes ; export Excel des notes filtrées
        self.connecter('info')
        self.assertEqual(sorted(matricules()), ['M0', 'M1', 'M1'])
        r = self.client.get(url, {'export': 'xlsx', 'statut': 'validee'})
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        lignes = list(ws.iter_rows(values_only=True))
        self.assertEqual(lignes[0][:4], ('Matricule', 'Prénom', 'Nom', 'Matière'))
        self.assertEqual(lignes[0][10], 'Promotion')
        self.assertEqual(sorted((l[0], l[3], l[17], l[19]) for l in lignes[1:]),
                         [('M0', 'Algorithmique', 8, 'non'), ('M1', 'Anglais', 6, 'oui')])
        self.connecter('dep')
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_fichier_xlsx_endommage_repare_automatiquement(self):
        self._prive()
        import zipfile
        from .import_matieres import importer_matieres
        from .import_notes import importer_notes
        from .models import Matiere, Note
        from .roles import get_profil
        s1, _ = self._semestres()
        # Fichier « produit par un autre logiciel » : \x02 dans un intitulé, attribut « biltinId » dans les styles
        propre = fichier_xlsx([['nom', 'programme', 'licence', 'semestre', 'session'],
                               ['Probabilité Statistique', 'Informatique', 'Licence 1', 'S1', '2025-2026']]).read()
        abime = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(propre)) as zin, zipfile.ZipFile(abime, 'w') as zout:
            for info in zin.infolist():
                brut = zin.read(info.filename)
                if info.filename == 'xl/sharedStrings.xml':
                    brut = brut.replace('Probabilité Statistique'.encode(), 'Probabilité\x02Statistique'.encode())
                if info.filename == 'xl/styles.xml':
                    brut = brut.replace(b'builtinId=', b'biltinId=')
                zout.writestr(info, brut)
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('matieres_importer')).wsgi_request)
        r = importer_matieres(SimpleUploadedFile('abime.xlsx', abime.getvalue()), scol)
        self.assertEqual((r.creees, r.nb_erreurs), (1, 0))
        self.assertGreaterEqual(r.reparations, 1)
        self.assertTrue(Matiere.objects.filter(nom='Probabilité Statistique').exists())
        # La page signale la réparation
        r = self.client.post(reverse('matieres_importer'), {'fichier': SimpleUploadedFile('abime.xlsx', abime.getvalue()),
                                                             'simulation': 'on'})
        self.assertContains(r, 'réparé automatiquement')
        # Fichier illisible : message clair, pas d'erreur serveur
        r = self.client.post(reverse('matieres_importer'), {'fichier': SimpleUploadedFile('faux.xlsx', b'pas un zip')})
        self.assertContains(r, 'endommagé et n&#x27;a pas pu être lu')

        # Notes : intitulé retrouvé sans tenir compte de la ponctuation (« _ » , « , »)
        Matiere.objects.filter(nom='Probabilité Statistique').update(nom='Probabilité_Statistique')
        r = importer_notes(fichier_xlsx([['matricule', 'matiere', 'session', 'moyenne'],
                                         ['M0', 'Probabilité Statistique', '2025-2026', 7]]), scol)
        self.assertEqual((r.creees, r.nb_erreurs), (1, 0))
        self.assertEqual(Note.objects.get(etudiant__matricule='M0').matiere.nom, 'Probabilité_Statistique')

    def test_chef_de_departement_et_directeur_de_programme(self):
        """
        Le chef de département gère tous les programmes de son département et valide leurs semestres ; le directeur
        de programme gère le sien, plus rien après la validation ; le personnel du département consulte.
        """
        import shutil, tempfile
        from pathlib import Path
        from django.test import override_settings
        from .import_notes import importer_notes
        from .models import Note, ValidationSemestre
        from .roles import CHEF_DEPARTEMENT, DEPARTEMENT, PROGRAMME, SERVICE, get_profil
        dossier = tempfile.mkdtemp()                       # justificatifs : stockage privé temporaire
        self.addCleanup(shutil.rmtree, dossier, True)
        reglage = override_settings(BASE_DIR=Path(dossier))
        reglage.enable()
        self.addCleanup(reglage.disable)
        s1, algo, _ = self._preparer_notes()
        e0 = Etudiant.objects.get(matricule='M0')
        # Département « Sciences » (service non-programme) : Informatique et Génie civil y sont rattachés
        sciences = Service.objects.create(nom='Sciences', code='SCI')
        Service.objects.filter(pk__in=[self.info.pk, self.gc.pk]).update(departement=sciences)
        autre = Service.objects.create(nom='Chimie', code='CHI', programme=True, cycle='Licence')
        e9 = Etudiant.objects.create(matricule='M9', prenom='P', nom='N9', email='e9@t.local')
        Inscription.objects.create(etudiant=e9, session=self.session, licence=self.licence, filiere=autre)

        def personnel(login, service, chef=False):
            p = Personnel.objects.create(utilisateur=User.objects.create_user(login, password='x'), prenom=login,
                                         nom='T', telephone=login, email=f'{login}@t.local', fonc='Agent', chef=chef)
            p.service.add(service)
        personnel('chef_sci', sciences, chef=True)
        personnel('secr_sci', sciences)
        self.connecter('chef_sci')
        profil = get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request)
        self.assertEqual((profil.role, profil.libelle, profil.structure), (CHEF_DEPARTEMENT, 'Chef de département',
                                                                           'Sciences'))
        self.assertEqual(set(profil.programme_ids), {self.info.pk, self.gc.pk})
        self.assertEqual(self.donnees()['total'], 3)                         # son département, pas la Chimie
        self.connecter('secr_sci')
        profil = get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request)
        self.assertEqual((profil.role, profil.gere_matieres, profil.lit_notes), (DEPARTEMENT, False, False))
        self.assertEqual(self.donnees()['total'], 3)
        self.connecter('dep')                                                # autre service : tout, en consultation
        self.assertEqual(get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request).role, SERVICE)
        self.assertEqual(self.donnees()['total'], 4)
        self.connecter('info')
        self.assertEqual(get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request).role, PROGRAMME)

        # Le chef saisit dans tous les programmes de son département (ici Génie civil)
        self.connecter('chef_sci')
        topo = self._matiere('Topographie', self.gc, s1)
        e2 = Etudiant.objects.get(matricule='M2')
        url_topo = reverse('notes_saisie', args=[topo.pk])
        self.assertRedirects(self.client.post(url_topo, {f'controle_{e2.pk}': '6', f'examen_{e2.pk}': '8'}), url_topo)
        self.assertEqual(Note.objects.get(etudiant=e2, matiere=topo).moyenne_finale, 7.2)

        # Le directeur saisit ; le chef valide le semestre ; le directeur ne modifie plus, le chef si
        url = reverse('notes_saisie', args=[algo.pk])
        self.connecter('info')
        self.client.post(url, {f'controle_{e0.pk}': '6', f'examen_{e0.pk}': '8'})
        resultats = f"{reverse('notes_resultats')}?session={self.session.pk}&programme={self.info.pk}&semestre={s1.pk}"
        r = self.client.get(resultats)
        self.assertContains(r, 'Pas encore validé')
        self.assertNotContains(r, 'Valider le semestre')
        valider = {'programme': self.info.pk, 'session': self.session.pk, 'semestre': s1.pk}
        self.assertEqual(self.client.post(reverse('notes_valider'), valider).status_code, 403)
        self.connecter('chef_sci')
        self.assertContains(self.client.get(resultats), 'Valider le semestre')
        self.assertRedirects(self.client.post(reverse('notes_valider'), valider), resultats)
        v = ValidationSemestre.objects.get()
        self.assertEqual((v.filiere, v.par.username), (self.info, 'chef_sci'))
        self.connecter('info')
        r = self.client.get(url)
        self.assertContains(r, 'Semestre validé par le chef de département')
        self.assertEqual(self.client.post(url, {f'controle_{e0.pk}': '9', f'examen_{e0.pk}': '9'}).status_code, 403)
        info = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        rapport = importer_notes(fichier_xlsx([['matricule', 'matiere', 'session', 'moyenne'],
                                               ['M0', 'Algorithmique', '2025-2026', 9]]), info, simulation=True,
                                 pdf_enseignant=SimpleUploadedFile('f.pdf', b'%PDF-1.4 f'))
        self.assertIn('validé par le chef de département', ' '.join(str(e) for e in rapport.erreurs))
        self.assertEqual(Note.objects.get(etudiant=e0, matiere=algo).moyenne_finale, 7.2)
        self.connecter('chef_sci')
        modif = {'motif': 'Erreur de report', 'justificatif': SimpleUploadedFile('j.pdf', b'%PDF-1.4 j')}
        self.assertRedirects(self.client.post(url, {f'controle_{e0.pk}': '7', f'examen_{e0.pk}': '8', **modif}), url)
        self.assertEqual(Note.objects.get(etudiant=e0, matiere=algo).moyenne_finale, 7.6)
        # La scolarité est avertie si elle délibère sans validation ; le chef annule sa validation
        r = self.client.get(reverse('notes_validations'))                      # page « Validation des semestres »
        self.assertContains(r, 'Validé le')
        self.assertEqual([(l['programme'], l['semestre'], l['etat']) for l in r.context['lignes']],
                         [(self.gc, s1, 'a_valider'), (self.info, s1, 'valide')])
        r = self.client.post(reverse('notes_valider'), {**valider, 'action': 'annuler', 'retour': 'validations'})
        self.assertRedirects(r, f"{reverse('notes_validations')}?session={self.session.pk}")
        self.client.post(reverse('notes_valider'), valider)
        self.connecter('info')                                                  # directeur : pas cette page
        self.assertEqual(self.client.get(reverse('notes_validations')).status_code, 403)
        self.connecter('chef_sci')                       # le chef présente au jury, mais pas de cadre « Délibération »
        r = self.client.get(resultats)
        self.assertContains(r, 'Présenter au jury')
        self.assertNotContains(r, 'Pas encore délibéré')
        self.connecter('scol')                                                  # scolarité : pas cette page
        self.assertEqual(self.client.get(reverse('notes_validations')).status_code, 403)
        self.assertNotContains(self.client.get(resultats), "n'a pas encore validé ce semestre")
        User.objects.create_superuser('admin_v', password='x')                 # super utilisateur : suivi
        self.connecter('admin_v')
        r = self.client.get(reverse('notes_validations'))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'name="retour"')
        self.connecter('chef_sci')
        self.client.post(reverse('notes_valider'), {**valider, 'action': 'annuler'})
        self.assertFalse(ValidationSemestre.objects.exists())
        self.connecter('scol')
        self.assertContains(self.client.get(resultats), "n'a pas encore validé ce semestre")
        self.connecter('info')
        modif['justificatif'] = SimpleUploadedFile('j.pdf', b'%PDF-1.4 j')
        self.assertRedirects(self.client.post(url, {f'controle_{e0.pk}': '8', f'examen_{e0.pk}': '8', **modif}), url)
        # Hors de son département : refusé
        chimie = self._matiere('Chimie générale', autre, s1)
        self.connecter('chef_sci')
        self.assertEqual(self.client.get(reverse('notes_saisie', args=[chimie.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('notes_valider'), {**valider, 'programme': autre.pk}).status_code,
                         403)

    def test_espace_de_deliberation(self):
        """Grille du jury : tout validé, pas tout, exactement N matières, répartition, recherche, export, droits."""
        from .models import Note
        s1, algo, anglais = self._preparer_notes()
        e0, e1 = Etudiant.objects.get(matricule='M0'), Etudiant.objects.get(matricule='M1')
        Etudiant.objects.filter(pk=e1.pk).update(ine='INE-777')
        Note.objects.create(etudiant=e0, matiere=algo, controle=6, examen=8)           # 7,2 : validée
        Note.objects.create(etudiant=e0, matiere=anglais, controle=6, examen=6)        # 6   : validée
        Note.objects.create(etudiant=e1, matiere=algo, controle=4, examen=4)           # 4   : non ; anglais sans note
        url = reverse('notes_deliberation')
        base = {'session': self.session.pk, 'programme': self.info.pk, 'licence': self.licence.pk, 'semestre': s1.pk}

        self.connecter('dep')                                     # autre service (hors DGE) : pas de notes
        self.assertEqual(self.client.get(url, base).status_code, 403)
        self.connecter('scol')                                    # scolarité : tous les programmes
        self.assertEqual(self.client.get(url, {**base, 'programme': self.gc.pk}).context['cascade']['programme'],
                         self.gc.pk)
        self.connecter('info')                 # directeur : présente au jury, sans le cadre « Délibération »
        r = self.client.get(reverse('notes_resultats'), base)
        self.assertContains(r, 'Présenter au jury')
        self.assertNotContains(r, 'Pas encore délibéré')
        r = self.client.get(url)
        self.assertContains(r, 'Choisissez la <strong>session</strong>')
        r = self.client.get(url, base)
        self.assertEqual((r.context['nb_etudiants'], r.context['nb_tout'], r.context['nb_pas_tout']), (2, 1, 1))
        self.assertEqual([(x['n'], x['effectif']) for x in r.context['repartition']], [(2, 1), (1, 0), (0, 1)])
        l0, l1 = r.context['lignes']
        self.assertEqual((l0['etudiant'], l0['nb_validees'], l0['credits_valides'], l0['moyenne']), (e0, 2, 10, 6.72))
        self.assertEqual((l1['etudiant'], l1['nb_validees'], l1['manquantes'], l1['moyenne']), (e1, 0, 1, 2.4))
        def etudiants(**params):
            return [l['etudiant'] for l in self.client.get(url, {**base, **params}).context['lignes']]
        self.assertEqual(etudiants(statut='tout'), [e0])
        self.assertEqual(etudiants(statut='pas_tout'), [e1])
        self.assertEqual(etudiants(statut='n', n=0), [e1])
        self.assertEqual(etudiants(statut='n', n=1), [])
        self.assertEqual(etudiants(q='INE-777'), [e1])
        self.assertEqual(etudiants(q='M0'), [e0])
        r = self.client.get(url, {**base, 'matiere': anglais.pk})                     # une seule matière
        self.assertEqual((r.context['nb_matieres'], r.context['nb_tout']), (1, 1))
        sans_semestre = {k: v for k, v in base.items() if k != 'semestre'}               # toute l'année
        self.assertEqual(self.client.get(url, sans_semestre).context['portee'], 'Année (Licence 1)')
        r = self.client.get(url, {**base, 'export': 'xlsx'})
        self.assertEqual(r['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        # Génie civil n'est pas dans le périmètre du directeur d'Informatique
        r = self.client.get(url, {**base, 'programme': self.gc.pk})
        self.assertNotEqual(r.context['cascade']['programme'], self.gc.pk)

    def test_fiche_enseignant_et_code_de_controle(self):
        """Fiche Excel de l'enseignant selon le règlement ; l'import est annulé si le fichier diffère de la fiche signée."""
        from .fiche_notes import code_fiche, total_ligne
        from .import_notes import importer_notes
        from .models import Note
        from .roles import get_profil
        self._prive()                                                    # fichiers importés : dossier temporaire
        s1, algo, _ = self._preparer_notes()
        url = reverse('notes_fiche_enseignant', args=[algo.pk])
        for login in ('dep', 'scol'):                                   # ni les autres services, ni la scolarité
            self.connecter(login)
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertNotContains(self.client.get(reverse('notes_saisie', args=[algo.pk])), 'Fiche enseignant',
                                   status_code=403 if login == 'dep' else 200)
        self.connecter('info')
        self.assertContains(self.client.get(reverse('notes_saisie', args=[algo.pk])), 'Fiche enseignant (Excel)')
        r = self.client.get(url)
        self.assertEqual(r['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
        wb = openpyxl.load_workbook(io.BytesIO(r.content))
        ws = wb.active
        # Pas de téléphone des étudiants sur la fiche de l'enseignant
        self.assertEqual([c.value for c in ws[10]][:12], ['N°', 'Matricule', 'Prénom', 'Nom', 'Matière', 'Session',
                                                          'Contrôle', 'TP', 'Examen', 'Moyenne', 'Rattrapage',
                                                          'Clé GePed'])
        self.assertEqual([ws.cell(row=11, column=k).value for k in (5, 6)], ['Algorithmique', '2025-2026'])
        self.assertTrue(ws.column_dimensions['L'].hidden)
        self.assertTrue(ws.protection.sheet)
        self.assertEqual([ws.cell(row=k, column=2).value for k in (11, 12)], ['M0', 'M1'])
        self.assertTrue(str(ws['D14'].value).startswith('=TEXT(MOD(SUM(L11:L12)'))       # code sous le tableau

        # L'enseignant remplit (contrôle, TP, examen, moyenne, rattrapage) : M0 6 / - / 8 ; M1 donne la moyenne 4,5
        # et un rattrapage de 7
        notes = {11: [6, None, 8, None, None], 12: ['ABS', None, None, 4.5, 7]}
        for ligne, valeurs in notes.items():
            for j, v in enumerate(valeurs):
                ws.cell(row=ligne, column=7 + j).value = v
        def fichier():
            flux = io.BytesIO()
            wb.save(flux)
            return SimpleUploadedFile('fiche.xlsx', flux.getvalue())
        attendu = code_fiche(total_ligne('M0', notes[11]) + total_ligne('M1', notes[12]))
        self.connecter('scol')
        scol = get_profil(self.client.get(reverse('notes_importer')).wsgi_request)
        with self.assertRaisesMessage(ValueError, 'saisissez le code de contrôle'):
            importer_notes(fichier(), scol, simulation=True)
        faux = str((int(attendu) + 1) % 999983).zfill(6)
        with self.assertRaisesMessage(ValueError, 'Import annulé'):
            importer_notes(fichier(), scol, simulation=True, code_fiche=faux)
        self.assertFalse(Note.objects.exists())
        r = importer_notes(fichier(), scol, User.objects.get(username='scol'), code_fiche=f'{attendu[:3]} {attendu[3:]}')
        self.assertEqual((r.creees, r.erreurs, r.code_fiche, r.colonnes_ignorees), (2, [], attendu, []))
        self.assertEqual(Note.objects.get(etudiant__matricule='M0', matiere=algo).moyenne_finale, 7.2)
        n1 = Note.objects.get(etudiant__matricule='M1', matiere=algo)
        self.assertEqual((n1.moyenne, n1.moyenne_deposee, n1.moyenne_finale, n1.par_session), (4.5, True, 7, True))
        # Une note changée dans le fichier après la signature : l'ancien code ne passe plus
        ws.cell(row=11, column=9).value = 9
        with self.assertRaisesMessage(ValueError, 'ne correspond pas à la fiche signée'):
            importer_notes(fichier(), scol, simulation=True, code_fiche=attendu)
        # Arrêté 877 (Tronc commun depuis 2025-2026) : colonnes CC / TP / CT
        Inscription.objects.update(cycle='Tronc commun')
        self.connecter('info')
        ws = openpyxl.load_workbook(io.BytesIO(self.client.get(url).content)).active
        self.assertEqual([c.value for c in ws[10]][6:11], ['CC', 'TP', 'CT', 'Moyenne', 'Rattrapage'])

    def test_reglement_879_licence_nouveaux_etudiants_seulement(self):
        """
        Arrêté 879 : nouveaux étudiants de Licence (première inscription en 2026-2027 ou après) : CC 40 % + CT 60 %,
        rattrapage plafonné à 5, 13 lettres, cumul au relevé. Les étudiants déjà inscrits avant gardent les anciennes
        règles et l'ancien relevé, même pour leurs notes de 2026-2027 (art. 89).
        """
        from .fiche_notes import fiche_notes_xlsx
        from .models import Matiere, Note, ReleveNote, Semestre
        from .notes import code_reglement, lettre, mention, recalculer
        from .releves import contenu
        self.assertEqual([code_reglement('Licence', '2026-2027'), code_reglement('Licence', '2026-2027', '2025-2026'),
                          code_reglement('Licence', '2025-2026'), code_reglement('Ingénieur', '2026-2027'),
                          code_reglement('DUT', '2025-2026')], ['879', '', '', '877', ''])
        self.assertEqual([lettre(v, '879') for v in (9, 8.49, 7, 5, 4.99)], ['A+', 'A-', 'B-', 'D-', 'E'])
        self.assertEqual([mention(v, '879') for v in (8, 7, 6, 5, 4.9)],
                         ['Très bien', 'Bien', 'Assez bien', 'Passable', ''])

        s2627 = Session.objects.create(annee='2026-2027')
        meca = Service.objects.create(nom='MECATRONIQUE', code='MECA', programme=True, cycle='Licence')
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        s2 = Semestre.objects.create(nom='SEMESTRE 2', abrege='S2', licence=self.licence)
        neuf = Etudiant.objects.create(matricule='N1', prenom='Nene', nom='NOUVEAU', email='n1@t.local')
        i_neuf = Inscription.objects.create(etudiant=neuf, session=s2627, licence=self.licence, filiere=meca,
                                            cycle='Licence', promotion=self.p20)
        ancien = Etudiant.objects.create(matricule='A1', prenom='Sékou', nom='ANCIEN', email='a1@t.local')
        Inscription.objects.create(etudiant=ancien, session=self.session, licence=self.licence, filiere=meca,
                                   cycle='Licence')                          # déjà inscrit en 2025-2026
        i_ancien = Inscription.objects.create(etudiant=ancien, session=s2627, licence=self.licence, filiere=meca,
                                              cycle='Licence')               # redouble en 2026-2027
        mecanique = Matiere.objects.create(nom='Mécanique', filiere=meca, semestre=s1, licence=self.licence,
                                           session=s2627, credit=6)
        electro = Matiere.objects.create(nom='Électronique', filiere=meca, semestre=s2, licence=self.licence,
                                         session=s2627, credit=4)

        # Saisie : les deux règlements dans la même matière, chaque ligne selon le sien
        self.connecter('scol')
        url = reverse('notes_saisie', args=[mecanique.pk])
        self.assertContains(self.client.get(url), 'Arrêté 879 (règlement des études de Licence)')
        vide = {f'{c}_{e}': '' for c in ('controle', 'tp', 'examen', 'moyenne', 'rattrapage')
                for e in (neuf.pk, ancien.pk)}
        self.client.post(url, {**vide, f'controle_{neuf.pk}': '6', f'tp_{neuf.pk}': '8', f'examen_{neuf.pk}': '4,5',
                               f'controle_{ancien.pk}': '6', f'tp_{ancien.pk}': '8', f'examen_{ancien.pk}': '4,5'})
        n_neuf, n_ancien = Note.objects.get(etudiant=neuf), Note.objects.get(etudiant=ancien)
        # Nouveau : CC = (6 + 8) / 2 = 7 ; 7 × 0,4 + 4,5 × 0,6 = 5,5. Ancien : 6 × 0,25 + 8 × 0,35 + 4,5 × 0,4 = 6,1
        self.assertEqual((n_neuf.reglement, n_neuf.moyenne_finale, n_neuf.lettre, n_neuf.mention),
                         ('879', 5.5, 'D', 'Passable'))
        self.assertEqual((n_ancien.reglement, n_ancien.moyenne_finale, n_ancien.lettre, n_ancien.mention),
                         ('', 6.1, 'C', 'Assez bien'))
        # Rattrapage : plafonné à 5 pour le nouveau, pas pour l'ancien
        r_neuf = Note.objects.create(etudiant=neuf, matiere=electro, moyenne=3, moyenne_deposee=True, rattrapage=8)
        r_ancien = Note.objects.create(etudiant=ancien, matiere=electro, moyenne=3, moyenne_deposee=True,
                                       rattrapage=8)
        self.assertEqual((r_neuf.moyenne_finale, r_ancien.moyenne_finale), (5, 8))
        recalculer([neuf.pk, ancien.pk])

        # Relevés : moyenne et crédits cumulés pour le nouveau (art. 51), relevé inchangé pour l'ancien
        for insc in (i_neuf, i_ancien):
            self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': insc.pk, 'semestre': s1.pk})
            self.client.post(reverse('releve_creer'), {'type': 'A', 'inscription': insc.pk})
        c_s1 = contenu(ReleveNote.objects.get(type='S', etudiant=neuf))
        self.assertEqual((c_s1['moyenne'], c_s1['cumul']['moyenne'], c_s1['cumul']['credits_valides'],
                          c_s1['cumul']['credits_total']), (5.5, 5.5, 6, 6))           # jusqu'au S1 seulement
        c_an = contenu(ReleveNote.objects.get(type='A', etudiant=neuf))
        # (5,5 × 6 + 5 × 4) / 10 = 5,3
        self.assertEqual((c_an['moyenne'], c_an['cumul']['moyenne'], c_an['cumul']['credits_valides']), (5.3, 5.3, 10))
        self.assertTrue(c_an['blocs'][0]['detaille'])                       # normale / rattrapage / retenue
        for type_ in ('S', 'A'):
            c = contenu(ReleveNote.objects.get(type=type_, etudiant=ancien))
            self.assertNotIn('cumul', c)
            self.assertFalse(c['blocs'][0]['detaille'])
        for rel in ReleveNote.objects.filter(etudiant__in=[neuf, ancien]):
            r = self.client.get(reverse('releve_pdf', args=[rel.pk]))
            self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

        # Fiche enseignant : CC / CT pour les nouveaux, Contrôle / Examen pour les anciens
        def entetes(inscriptions):
            ws = openpyxl.load_workbook(io.BytesIO(fiche_notes_xlsx(mecanique, inscriptions))).active
            return [c.value for c in ws[10]][6:9]
        self.assertEqual(entetes([i_neuf]), ['CC', 'TP', 'CT'])
        self.assertEqual(entetes([i_ancien]), ['Contrôle', 'TP', 'Examen'])

    def test_reglement_878_dut_nouveaux_etudiants_seulement(self):
        """Arrêté 878 : nouveaux étudiants de DUT (première inscription en 2026-2027 ou après), mêmes calculs que le 879."""
        from .models import Matiere, Note, ReleveNote, Semestre
        from .notes import code_reglement, lettre, mention, recalculer
        from .releves import contenu
        self.assertEqual([code_reglement('DUT', '2026-2027'), code_reglement('DUT', '2027-2028', '2025-2026'),
                          code_reglement('DUT', '2025-2026'), code_reglement('Licence', '2026-2027'),
                          code_reglement('Master', '2026-2027')], ['878', '', '', '879', 'master'])
        self.assertEqual([lettre(v, '878') for v in (9, 7.4, 5.2, 4.99)], ['A+', 'B', 'D-', 'E'])
        self.assertEqual(mention(7.44, '878'), 'Bien')                              # exemple de l'art. 56
        s2627 = Session.objects.create(annee='2026-2027')
        dut = Service.objects.create(nom='DUT EN SYSTEME PHOTOVOLTAIQUE', code='DUT', programme=True, cycle='DUT')
        s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=self.licence)
        neuf = Etudiant.objects.create(matricule='D1', prenom='Dian', nom='NOUVEAU', email='d1@t.local')
        i_neuf = Inscription.objects.create(etudiant=neuf, session=s2627, licence=self.licence, filiere=dut,
                                            cycle='DUT')
        ancien = Etudiant.objects.create(matricule='D0', prenom='Dian', nom='ANCIEN', email='d0@t.local')
        Inscription.objects.create(etudiant=ancien, session=self.session, licence=self.licence, filiere=dut,
                                   cycle='DUT')
        Inscription.objects.create(etudiant=ancien, session=s2627, licence=self.licence, filiere=dut, cycle='DUT')
        solaire = Matiere.objects.create(nom='Énergie solaire', filiere=dut, semestre=s1, licence=self.licence,
                                         session=s2627, credit=6)
        sae = Matiere.objects.create(nom='SAE 1 : dimensionnement', filiere=dut, semestre=s1, licence=self.licence,
                                     session=s2627, credit=4)
        # Exemple de l'art. 56 : NCC 7, NCT 7,5 → 7,3 ; rattrapage plafonné à 5
        n = Note.objects.create(etudiant=neuf, matiere=solaire, controle=7, examen=7.5)
        r = Note.objects.create(etudiant=neuf, matiere=sae, moyenne=3, moyenne_deposee=True, rattrapage=9)
        a = Note.objects.create(etudiant=ancien, matiere=solaire, controle=7, examen=7.5)
        self.assertEqual((n.reglement, n.moyenne_finale, n.lettre, r.moyenne_finale), ('878', 7.3, 'B-', 5))
        self.assertEqual((a.reglement, a.moyenne_finale), ('', 7.3))                  # 40 / 60 sans TP aussi
        recalculer([neuf.pk, ancien.pk])
        self.connecter('scol')
        self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': i_neuf.pk, 'semestre': s1.pk})
        c = contenu(ReleveNote.objects.get(type='S', etudiant=neuf))
        # (7,3 × 6 + 5 × 4) / 10 = 6,38
        self.assertEqual((c['moyenne'], c['cumul']['moyenne'], c['cumul']['credits_valides']), (6.38, 6.38, 10))
        self.assertEqual(self.client.get(reverse('notes_saisie', args=[solaire.pk])).status_code, 200)

    def test_impression_des_listes_d_etudiants(self):
        """PDF avec l'en-tête de l'IST : liste des étudiants, préinscrits, congés, soutenances, demandes en ligne."""
        from . import liste
        from django.http import QueryDict
        self.assertEqual(liste.filtres_choisis(QueryDict(
            f'session={self.session.pk}&programme={self.info.pk}&licence={self.licence.pk}&sexe=F&q=M0&page=2')),
            [('Session', '2025-2026'), ('Programme', 'Informatique'), ('Niveau', 'Licence 1'), ('Sexe', 'Filles'),
             ('Recherche', 'M0')])
        self.assertEqual(liste.filtres_choisis(QueryDict('')), [])
        from .roles import get_profil
        self.connecter('info')
        info = get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request)
        lignes = liste.lignes_impression(liste.filtrer(info, QueryDict(''))[0])
        self.assertEqual(sorted(l['matricule'] for l in lignes), ['M0', 'M1'])          # périmètre du directeur
        self.assertEqual(set(lignes[0]), {'matricule', 'ine', 'prenom', 'nom', 'telephone', 'niveau', 'promotion',
                                          'programme'})
        urls = [reverse('etudiants_export') + '?format=pdf', reverse('etudiants_export') + '?format=pdf&statut=preinscrit',
                reverse('soutenances') + '?imprimer=pdf']
        self.connecter('info')
        for url in urls:
            r = self.client.get(url)
            self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'), url)
            self.assertTrue(r['Content-Disposition'].startswith('inline'))
        self.assertEqual(self.client.get(reverse('conges_liste') + '?imprimer=pdf').status_code, 403)
        self.connecter('scol')
        for url in (reverse('conges_liste') + '?imprimer=pdf', reverse('demandes_liste') + '?imprimer=pdf'):
            r = self.client.get(url)
            self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'), url)
        self.assertContains(self.client.get(reverse('etudiants_liste')), 'data-export="pdf"')
        self.assertContains(self.client.get(reverse('conges_liste')), 'imprimer=pdf')

    def test_signataire_des_listes_imprimees(self):
        """Liste imprimée : signée par le chef du service, jamais par la personne qui imprime."""
        from .roles import get_profil
        from .signataires import signataire_du_profil
        sciences = Service.objects.create(nom='Sciences', code='SCI')
        Service.objects.filter(pk=self.info.pk).update(departement=sciences)
        chef = Personnel.objects.create(utilisateur=User.objects.create_user('chef_sci', password='x'), civilite='Mme',
                                        prenom='Awa', nom='Bah', telephone='77', email='chef@t.local',
                                        fonc='Chef du département Sciences', chef=True)
        chef.service.add(sciences)
        Personnel.objects.filter(utilisateur__username='scol').update(chef=True, fonc='Chef Service de la Scolarité')

        def signataire(login):
            self.connecter(login)
            return signataire_du_profil(get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request))
        for login in ('info', 'chef_sci'):                       # directeur de programme et chef de département
            s = signataire(login)
            self.assertEqual((s.nom, s.fonction, s.service), ('Mme Awa BAH', 'Chef du département Sciences',
                                                              'SCIENCES'))
        self.assertEqual(signataire('scol').fonction, 'Chef Service de la Scolarité')
        s = signataire('dep')                                     # service sans chef : fonction seule, espace pour signer
        self.assertEqual((s.nom, s.fonction), ('', 'Le Chef du service Département'))
        self.connecter('info')
        r = self.client.get(reverse('etudiants_export') + '?format=pdf')
        self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

    def test_impression_des_notes(self):
        """Liste des notes, notes d'une matière, résultats, grille du jury : PDF signé, et seulement pour qui lit les notes."""
        from .models import Note
        s1, algo, _ = self._preparer_notes()
        Note.objects.create(etudiant=Etudiant.objects.get(matricule='M0'), matiere=algo, controle=6, examen=8)
        base = f'session={self.session.pk}&programme={self.info.pk}'
        urls = [f"{reverse('notes_liste')}?{base}&imprimer=pdf",
                f"{reverse('notes_saisie', args=[algo.pk])}?imprimer=pdf",
                f"{reverse('notes_resultats')}?{base}&semestre={s1.pk}&imprimer=pdf",
                f"{reverse('notes_deliberation')}?{base}&licence={self.licence.pk}&semestre={s1.pk}&imprimer=pdf",
                f"{reverse('notes_deliberation')}?{base}&licence={self.licence.pk}&statut=n&n=0&imprimer=pdf"]
        self.connecter('info')
        for url in urls:
            r = self.client.get(url)
            self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'), url)
        self.assertContains(self.client.get(reverse('notes_saisie', args=[algo.pk])), 'imprimer=pdf')
        self.connecter('dep')                                     # autre service : pas d'accès aux notes
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403, url)

    def test_impression_des_statistiques_par_onglet(self):
        """Chaque onglet des statistiques s'imprime (PDF signé) ; le bouton suit l'onglet affiché."""
        from .pdf_statistiques import ONGLETS
        self.connecter('info')
        url = reverse('statistiques')
        r = self.client.get(url)
        self.assertContains(r, 'id="imprimer-onglet"')
        self.assertNotContains(r, 'window.print()')
        for onglet in list(ONGLETS) + ['inconnu']:
            r = self.client.get(url, {'session': self.session.pk, 'imprimer': 'pdf', 'onglet': onglet})
            self.assertEqual((r.status_code, r['Content-Type'], r.content[:4]), (200, 'application/pdf', b'%PDF'),
                             onglet)
            # « Diplômés » : réservé à la scolarité et à la Direction ; un chef de programme retombe sur le 1er onglet
            attendu = onglet if onglet in ONGLETS and onglet != 'diplomes' else 'croise'
            self.assertIn(f'statistiques_{attendu}', r['Content-Disposition'])

    def test_guides_d_utilisation(self):
        """Dépôt par le super utilisateur, guide du compte après la connexion, bandeau « Nouveautés » jusqu'à l'ouverture."""
        from .models import GuideUtilisation, LectureGuide
        self._prive()
        pdf = lambda nom: SimpleUploadedFile(nom, b'%PDF-1.4 guide')            # noqa: E731
        self.connecter('scol')
        self.assertEqual(self.client.get(reverse('guides_gestion')).status_code, 403)   # super utilisateur seulement
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), "Guide d'utilisation ·")   # rien déposé
        self.assertRedirects(self.client.get(reverse('guide_ouvrir')), reverse('tableau_de_bord'))
        User.objects.create_superuser('admin_g', password='x')
        self.connecter('admin_g')
        r = self.client.post(reverse('guides_gestion'), {'public': 'scolarite', 'fichier': SimpleUploadedFile('g.txt', b'x')})
        self.assertContains(r, 'doit être un fichier PDF')
        self.client.post(reverse('guides_gestion'), {'public': 'scolarite', 'fichier': pdf('g.pdf'),
                                                     'nouveautes': 'Impression des listes en PDF'})
        self.client.post(reverse('guides_gestion'), {'public': 'directeur', 'fichier': pdf('d.pdf')})
        self.assertEqual(GuideUtilisation.objects.count(), 2)
        # Scolarité : carte du tableau de bord, nouveautés, bandeau sur les autres pages jusqu'à l'ouverture
        self.connecter('scol')
        r = self.client.get(reverse('tableau_de_bord'))
        self.assertContains(r, "Guide d'utilisation · Scolarité")
        self.assertContains(r, 'Impression des listes en PDF')
        self.assertContains(self.client.get(reverse('etudiants_liste')), "Votre guide d'utilisation a été mis à jour")
        r = self.client.get(reverse('guide_ouvrir'))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        self.assertEqual(b''.join(r.streaming_content)[:4], b'%PDF')
        self.assertTrue(LectureGuide.objects.filter(utilisateur__username='scol').exists())
        self.assertNotContains(self.client.get(reverse('etudiants_liste')), "Votre guide d'utilisation a été mis à jour")
        # Nouvelle version : le bandeau revient
        self.connecter('admin_g')
        self.client.post(reverse('guides_gestion'), {'public': 'scolarite', 'fichier': pdf('g2.pdf'), 'nouveautes': 'V2'})
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('etudiants_liste')), 'V2')
        # Chaque compte voit SON guide ; un autre service sans guide n'a rien
        self.connecter('info')
        self.assertContains(self.client.get(reverse('tableau_de_bord')), "Guide d'utilisation · Directeur de programme")
        self.connecter('dep')
        self.assertRedirects(self.client.get(reverse('guide_ouvrir')), reverse('tableau_de_bord'))
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), reverse('guide_ouvrir'))
        # Guide de l'enseignant : dans l'espace enseignant (compte seulement enseignant, ou personnel qui enseigne)
        from .models import Enseignant, Seance
        u = User.objects.create_user('prof_g', password='x', email='prof_g@t.local')
        prof = Enseignant.objects.create(utilisateur=u, prenom='Awa', nom='PROF', email='prof_g@t.local',
                                         departement=self.info)
        info = User.objects.get(username='info')
        Enseignant.objects.create(utilisateur=info, prenom='Info', nom='T', email='info.ens@t.local',
                                  departement=self.info)
        self.connecter('admin_g')
        self.client.post(reverse('guides_gestion'), {'public': 'enseignant', 'fichier': pdf('e.pdf'),
                                                     'nouveautes': 'Premier guide enseignant'})
        self.client.force_login(u)
        r = self.client.get(reverse('espace_enseignant'))
        self.assertContains(r, "Guide d'utilisation · Enseignant")
        self.assertContains(r, 'Premier guide enseignant')
        r = self.client.get(reverse('guide_ouvrir'))
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))
        self.connecter('info')
        self.assertContains(self.client.get(reverse('tableau_de_bord')), "Guide d'utilisation · Directeur de programme")
        r = self.client.get(reverse('espace_enseignant'))
        self.assertContains(r, "Guide d'utilisation · Enseignant")
        self.assertContains(r, reverse('guide_ouvrir') + '?espace=enseignant')


    # ---------------------------------------------------------------- registre des références (compteur unique)

    def test_compteur_unique_attestations_releves_documents(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.utils import timezone
        from .models import Attestation, CompteurReleve, DocumentScolarite, ReleveNote
        an = timezone.localdate().year
        aa = str(an)[-2:]
        e0 = Etudiant.objects.get(matricule='M0')
        a1 = Attestation(type=Attestation.INSCRIPTION, etudiant=e0, licence=self.licence, filiere=self.info,
                         session=self.session)
        a1.save()
        self.assertEqual(a1.num_ref, f'0001/IST/SS/{aa}')
        # Ancien compteur des relevés plus avancé : la suite unique repart après lui
        CompteurReleve.objects.create(annee=an, dernier=10)
        self.assertEqual(ReleveNote.prochaine_reference(), f'0011/IST/SS/{aa}')

        self.connecter('dep')                                                     # réservé à la scolarité
        self.assertEqual(self.client.get(reverse('registre')).status_code, 403)
        self.connecter('scol')
        r = self.client.get(reverse('registre'))
        self.assertContains(r, f'0011/IST/SS/{aa}')                              # prochain numéro annoncé
        # Réserver un numéro pour un document administratif : même compteur que les attestations et les relevés
        r = self.client.post(reverse('registre'), {
            'mode': 'reserve', 'intitule': "Lettre d'authentification de diplômes", 'date_document': f'{an}-12-15',
            'suffixe': 'SS', 'destinataire': 'Ministère EXEMPLE', 'matricules': 'M0, M1'})
        doc = DocumentScolarite.objects.get()
        self.assertRedirects(r, reverse('registre_document', args=[doc.pk]), fetch_redirect_response=False)
        self.assertEqual((doc.num_ref, doc.mode), (f'0011/IST/SS/{aa}', 'reserve'))
        self.assertEqual(sorted(doc.etudiants.values_list('matricule', flat=True)), ['M0', 'M1'])
        a2 = Attestation(type=Attestation.NIVEAU, etudiant=e0, licence=self.licence, filiere=self.info,
                         session=self.session)
        a2.save()
        self.assertEqual(a2.num_ref, f'0012/IST/SS/{aa}')                        # l'attestation suit le document

        # Document déjà numéroté à la main : accepté une fois, refusé s'il est déjà pris (même par une attestation)
        existant = {'mode': 'existant', 'intitule': 'Note de service', 'date_document': f'{an}-11-02'}
        self.client.post(reverse('registre'), {**existant, 'reference': f'n° 50 / istm / ss / {aa}'})
        self.assertTrue(DocumentScolarite.objects.filter(num_ref=f'0050/ISTM/SS/{aa}', mode='existant').exists())
        for deja in (f'0050/ISTM/SS/{aa}', a1.num_ref):
            r = self.client.post(reverse('registre'), {**existant, 'reference': deja}, follow=True)
            self.assertContains(r, 'est déjà enregistré dans GePed')
        r = self.client.post(reverse('registre'), {**existant, 'reference': 'ABC'}, follow=True)
        self.assertContains(r, 'Numéro non reconnu')
        r = self.client.post(reverse('registre'), {**existant, 'reference': f'0060/ISTM/SS/{aa}', 'matricules': 'X9'},
                             follow=True)
        self.assertContains(r, 'Matricule inconnu : X9')
        self.assertEqual(DocumentScolarite.objects.count(), 2)
        self.assertEqual(Attestation.prochaine_reference(Attestation.INSCRIPTION), f'0051/IST/SS/{aa}')

        # Recherche par numéro dans tout le registre : « 11 », « 0012/aa », morceau ; par étudiant
        trouve = lambda **p: [x['num_ref'] for x in self.client.get(reverse('registre'), p).context['page']]  # noqa: E731
        self.assertEqual(trouve(numero='11'), [f'0011/IST/SS/{aa}'])
        self.assertEqual(trouve(numero=f'0012/{aa}'), [f'0012/IST/SS/{aa}'])
        self.assertEqual(trouve(numero='1', type='attestation'), [a1.num_ref])
        self.assertEqual(set(trouve(qui='M1')), {f'0011/IST/SS/{aa}'})
        self.assertEqual(len(trouve()), 4)
        r = self.client.get(reverse('registre'), {'export': 'xlsx'})
        self.assertEqual(r.status_code, 200)

        # Scan signé : un vrai PDF seulement, servi depuis le stockage privé
        url = reverse('registre_document', args=[doc.pk])
        r = self.client.post(url, {'action': 'scan', 'scan': SimpleUploadedFile('x.pdf', b'pas un pdf')}, follow=True)
        self.assertContains(r, 'doit être un fichier PDF')
        self.client.post(url, {'action': 'scan', 'scan': SimpleUploadedFile('lettre.pdf', b'%PDF-1.4 essai')})
        doc.refresh_from_db()
        try:
            r = self.client.get(reverse('registre_scan', args=[doc.pk]))
            self.assertEqual((r.status_code, b''.join(r.streaming_content)[:4]), (200, b'%PDF'))
        finally:
            doc.scan.delete(save=False)

        # Direction Générale : pas d'accès au registre (réservé à la scolarité pour le moment)
        dg = User.objects.create_user('dg_reg', password='x')
        pdg = Personnel.objects.create(utilisateur=dg, prenom='Awa', nom='EXEMPLE', telephone='78', email='dg@t.local',
                                       fonc='Directrice')
        pdg.service.add(Service.objects.create(nom='Direction Générale', code='DG'))
        self.connecter('dg_reg')
        for adresse in (reverse('registre'), url, reverse('registre_scan', args=[doc.pk])):
            self.assertEqual(self.client.get(adresse).status_code, 403)
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), reverse('registre'))
        self.connecter('dep')                                                     # autre service : refusé
        self.assertEqual(self.client.get(url).status_code, 403)
        self.connecter('scol')

        # Annulation : chef de la scolarité seulement, avec un motif ; le numéro n'est jamais réattribué
        self.client.post(url, {'action': 'annuler', 'motif': 'Erreur'})
        self.assertFalse(DocumentScolarite.objects.get(pk=doc.pk).annule)                # agent : refusé
        chef = User.objects.create_user('chef_scol', password='x')
        p = Personnel.objects.create(utilisateur=chef, prenom='Chef', nom='EXEMPLE', telephone='77',
                                     email='chef@t.local', fonc='Chef', chef=True)
        p.service.add(self.scol)
        self.connecter('chef_scol')
        r = self.client.post(url, {'action': 'annuler', 'motif': ''}, follow=True)
        self.assertContains(r, "Indiquez le motif de l&#x27;annulation")
        self.client.post(url, {'action': 'annuler', 'motif': 'Lettre refaite'})
        doc.refresh_from_db()
        self.assertEqual((doc.annule, doc.motif_annulation, doc.annule_par), (True, 'Lettre refaite', chef))
        self.assertEqual(Attestation.prochaine_reference(Attestation.INSCRIPTION), f'0051/IST/SS/{aa}')

class SoutenancesSelonDroitsTests(TestCase):
    """Liste des soutenances : département et programme voient leurs programmes, la scolarité et les autres services
    voient tout (lecture seule pour les services)."""
    setUpTestData = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    def test_liste_selon_le_perimetre(self):
        from .models import Soutenance
        for matricule in ('M0', 'M2'):                     # M0 : Informatique, M2 : Génie civil
            e = Etudiant.objects.get(matricule=matricule)
            Soutenance.objects.create(etudiant=e, cycle='Licence', filiere=Inscription.objects.get(etudiant=e).filiere,
                                      session=self.session, promotion=self.p20)
        attendus = {'info': ({'N0'}, {'N2'}), 'scol': ({'N0', 'N2'}, set()), 'dep': ({'N0', 'N2'}, set())}
        for login, (vus, caches) in attendus.items():
            self.connecter(login)
            r = self.client.get(reverse('soutenances'))
            self.assertEqual(r.status_code, 200, login)
            noms = {s.etudiant.nom for s in r.context['liste']}
            self.assertLessEqual(vus, noms, login)
            self.assertFalse(caches & noms, login)
            self.assertEqual(self.client.get(reverse('soutenances_calendrier')).status_code, 200, login)
        # « dep » (autre service) : lecture seule, ni ajout ni modification
        self.connecter('dep')
        r = self.client.get(reverse('soutenances'))
        self.assertNotContains(r, reverse('soutenance_creer'))
        self.assertNotContains(r, 'bi-pencil')
        self.assertEqual(self.client.get(reverse('soutenance_creer')).status_code, 403)
        # Sans service : aucun accès
        self.connecter('sans_service')
        self.assertEqual(self.client.get(reverse('soutenances')).status_code, 403)


class ConnexionDeuxEtapesTests(TestCase):
    """Connexion : mot de passe, puis code à 6 chiffres envoyé par e-mail."""
    MDP = 'Mdp-solide-2026'

    @classmethod
    def setUpTestData(cls):
        cls.agent = User.objects.create_user('agent', email='agent@exemple.org', password=cls.MDP)
        User.objects.create_user('sans_mail', email='', password=cls.MDP)
        User.objects.create_user('fictif', email='admin@gped.local', password=cls.MDP)

    def setUp(self):
        from django.core.cache import cache
        cache.clear()                                    # essais de connexion comptés : chaque test repart de zéro
        self.addCleanup(cache.clear)

    def etape1(self, login='agent', **extra):
        return self.client.post(reverse('login'), {'username': login, 'password': self.MDP, **extra})

    def code_recu(self, k=-1):
        from django.core import mail
        return re.search(r'\b(\d{6})\b', mail.outbox[k].body).group(1)

    def connecte(self):
        return '_auth_user_id' in self.client.session

    def test_code_par_email_puis_connexion(self):
        from django.core import mail
        r = self.etape1()
        self.assertRedirects(r, reverse('connexion_code'))
        self.assertFalse(self.connecte())                                 # rien n'est ouvert avant le code
        self.assertEqual((len(mail.outbox), mail.outbox[0].to), (1, ['agent@exemple.org']))
        code = self.code_recu()
        self.assertNotIn(code, str(dict(self.client.session)))            # jamais en clair dans la session
        r = self.client.get(reverse('connexion_code'))
        self.assertContains(r, 'a•••t@exemple.org')
        faux = '111111' if code != '111111' else '222222'
        r = self.client.post(reverse('connexion_code'), {'code': faux})
        self.assertContains(r, 'Code incorrect. Il vous reste 4 essais.')
        self.assertFalse(self.connecte())
        r = self.client.post(reverse('connexion_code'), {'code': code[:3] + ' ' + code[3:]})
        self.assertRedirects(r, reverse('tableau_de_bord'), fetch_redirect_response=False)
        self.assertTrue(self.connecte())
        self.assertNotIn('connexion_en_attente', self.client.session)

    def test_page_demandee_gardee(self):
        self.etape1(next=reverse('matieres_liste'))
        r = self.client.post(reverse('connexion_code'), {'code': self.code_recu()})
        self.assertRedirects(r, reverse('matieres_liste'), fetch_redirect_response=False)

    def test_cinq_essais_puis_recommencer(self):
        self.etape1()
        code = self.code_recu()
        faux = '111111' if code != '111111' else '222222'
        for _ in range(4):
            self.client.post(reverse('connexion_code'), {'code': faux})
        r = self.client.post(reverse('connexion_code'), {'code': faux})
        self.assertRedirects(r, reverse('login'))
        r = self.client.post(reverse('connexion_code'), {'code': code})     # le bon code ne sert plus
        self.assertRedirects(r, reverse('login'))
        self.assertFalse(self.connecte())

    def test_code_expire(self):
        self.etape1()
        s = self.client.session
        attente = s['connexion_en_attente']
        attente['expire'] = 0
        s['connexion_en_attente'] = attente
        s.save()
        r = self.client.post(reverse('connexion_code'), {'code': self.code_recu()})
        self.assertRedirects(r, reverse('login'))
        self.assertFalse(self.connecte())

    def test_renvoi_du_code(self):
        from django.core import mail
        self.etape1()
        premier = self.code_recu()
        r = self.client.post(reverse('connexion_code'), {'renvoyer': '1'})
        self.assertContains(r, 'Patientez encore')                        # pas plus d'un code par minute
        s = self.client.session
        attente = s['connexion_en_attente']
        attente['envoye'] = 0
        s['connexion_en_attente'] = attente
        s.save()
        self.client.post(reverse('connexion_code'), {'renvoyer': '1'})
        self.assertEqual(len(mail.outbox), 2)
        second = self.code_recu()
        if premier != second:                                            # l'ancien code ne vaut plus
            r = self.client.post(reverse('connexion_code'), {'code': premier})
            self.assertContains(r, 'Code incorrect')
        self.client.post(reverse('connexion_code'), {'code': second})
        self.assertTrue(self.connecte())

    def test_super_utilisateur_aussi_sauf_sans_adresse(self):
        from django.core import mail
        # Sans adresse utilisable (vide, ou fictive en .local) : connexion refusée, avec un message clair
        for login in ('sans_mail', 'fictif'):
            self.client.logout()
            r = self.etape1(login)
            self.assertContains(r, "n'a pas d'adresse e-mail valide")
            self.assertFalse(self.connecte(), login)
        # Super utilisateur avec une vraie adresse : code par e-mail, comme le personnel
        User.objects.create_superuser('patron', email='patron@exemple.org', password=self.MDP)
        r = self.etape1('patron')
        self.assertRedirects(r, reverse('connexion_code'))
        self.assertFalse(self.connecte())
        self.assertEqual(mail.outbox[-1].to, ['patron@exemple.org'])
        self.client.post(reverse('connexion_code'), {'code': self.code_recu()})
        self.assertTrue(self.connecte())
        # Super utilisateur sans adresse utilisable : le mot de passe suffit (jamais enfermé dehors)
        self.client.logout()
        n = len(mail.outbox)
        User.objects.create_superuser('secours', email='secours@gped.local', password=self.MDP)
        r = self.etape1('secours')
        self.assertRedirects(r, reverse('tableau_de_bord'), fetch_redirect_response=False)
        self.assertTrue(self.connecte())
        self.assertEqual(len(mail.outbox), n)

    def test_essais_limites_par_identifiant(self):
        from unittest import mock
        from django.core.cache import cache
        cache.clear()
        for _ in range(5):
            r = self.client.post(reverse('login'), {'username': 'agent', 'password': 'faux'})
            self.assertContains(r, 'Identifiant ou mot de passe incorrect')
        # Au seuil : bloqué, même avec le bon mot de passe, et rien n'est envoyé
        r = self.etape1()
        self.assertContains(r, 'Trop de tentatives de connexion')
        self.assertNotIn('connexion_en_attente', self.client.session)
        # Identifiant qui n'existe pas : exactement le même comportement (rien ne dit si le compte existe)
        for _ in range(5):
            self.client.post(reverse('login'), {'username': 'personne', 'password': 'faux'}, REMOTE_ADDR='10.9.9.9')
        r = self.client.post(reverse('login'), {'username': 'personne', 'password': 'faux'}, REMOTE_ADDR='10.9.9.9')
        self.assertContains(r, 'Trop de tentatives de connexion')
        # Changer d'adresse ou d'écriture de l'identifiant n'y change rien
        r = self.client.post(reverse('login'), {'username': ' AGENT ', 'password': self.MDP}, REMOTE_ADDR='10.1.1.1',
                             HTTP_X_FORWARDED_FOR='10.2.2.2')
        self.assertContains(r, 'Trop de tentatives de connexion')
        # Une minute plus tard : un essai de plus est permis ; un nouvel échec double l'attente
        import time
        plus_tard = time.time() + 61
        with mock.patch('pfe.views_connexion.time.time', return_value=plus_tard):
            r = self.client.post(reverse('login'), {'username': 'agent', 'password': 'faux'})
            self.assertContains(r, 'Identifiant ou mot de passe incorrect')
            r = self.etape1()
            self.assertContains(r, 'réessayez dans 2 minutes')
        with mock.patch('pfe.views_connexion.time.time', return_value=plus_tard + 121):
            r = self.etape1()                                             # bon mot de passe : remis à zéro
        self.assertRedirects(r, reverse('connexion_code'))
        self.client.get(reverse('login'))
        with mock.patch('pfe.views_connexion.time.time', return_value=plus_tard + 122):
            r = self.client.post(reverse('login'), {'username': 'agent', 'password': 'faux'})
        self.assertContains(r, 'Identifiant ou mot de passe incorrect')

    def test_essais_limites_par_appareil(self):
        from django.core.cache import cache
        cache.clear()
        # 20 identifiants différents depuis la même adresse : l'appareil est bloqué, même pour un vrai compte
        for i in range(20):
            self.client.post(reverse('login'), {'username': f'essai{i}', 'password': 'faux'}, REMOTE_ADDR='10.5.5.5',
                             HTTP_X_FORWARDED_FOR=f'1.2.3.{i}')
        r = self.client.post(reverse('login'), {'username': 'agent', 'password': self.MDP}, REMOTE_ADDR='10.5.5.5')
        self.assertContains(r, 'Trop de tentatives de connexion')
        # Une autre adresse n'est pas touchée
        r = self.client.post(reverse('login'), {'username': 'agent', 'password': self.MDP}, REMOTE_ADDR='10.5.5.6')
        self.assertRedirects(r, reverse('connexion_code'))

    def test_interrupteur_d_urgence(self):
        from django.test import override_settings
        with override_settings(GPED_DOUBLE_FACTEUR=False):
            r = self.etape1()
        self.assertRedirects(r, reverse('tableau_de_bord'), fetch_redirect_response=False)
        self.assertTrue(self.connecte())

    def test_mauvais_mot_de_passe_et_echec_d_envoi(self):
        from unittest import mock
        from django.core.cache import cache
        cache.clear()
        r = self.client.post(reverse('login'), {'username': 'agent', 'password': 'faux'})
        self.assertContains(r, 'Identifiant ou mot de passe incorrect')
        with mock.patch('django.core.mail.EmailMultiAlternatives.send', side_effect=OSError('SMTP')):
            r = self.etape1()
        self.assertContains(r, "Le code de connexion n'a pas pu être envoyé")
        self.assertFalse(self.connecte())
        self.assertEqual(self.client.get(reverse('connexion_code')).status_code, 302)

    def test_administration_django_passe_par_la_connexion_gped(self):
        r = self.client.get('/django-admin/login/?next=/django-admin/')
        self.assertRedirects(r, reverse('login') + '?next=%2Fdjango-admin%2F', fetch_redirect_response=False)


class EspaceDirectionTests(TestCase):
    """Directeur général et Directeur des études : voient tout l'établissement, ne modifient rien ; les activités du
    super utilisateur leur restent fermées."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        cls.setUpTestData_base.__func__(cls)
        for k, (login, nom) in enumerate([('dg', 'Direction Générale'), ('dge', 'Direction Générale Des Etudes')]):
            svc = Service.objects.create(nom=nom, code='0000')
            u = User.objects.create_user(login, password='x')
            p = Personnel.objects.create(utilisateur=u, prenom=login, nom='D', telephone=f'7{k}', email=f'{login}@t.local',
                                         fonc='Directeur', chef=True)
            p.service.add(svc)

    def test_guide_de_la_direction_generale(self):
        """La Direction Générale a son guide ; sans guide déposé, elle garde celui de la DGE."""
        from .guides import guide_courant, public_du_profil
        from .models import GuideUtilisation
        from .roles import _calculer_profil
        dg, dge = (_calculer_profil(User.objects.get(username=n)) for n in ('dg', 'dge'))
        self.assertEqual(public_du_profil(dg), GuideUtilisation.DG)
        self.assertEqual(public_du_profil(dge), GuideUtilisation.DGE)
        self.assertIsNone(guide_courant(GuideUtilisation.DG))
        g_dge = GuideUtilisation.objects.create(public=GuideUtilisation.DGE, fichier='guides/test/dge.pdf')
        self.assertEqual(guide_courant(GuideUtilisation.DG), g_dge)
        g_dg = GuideUtilisation.objects.create(public=GuideUtilisation.DG, fichier='guides/test/dg.pdf')
        self.assertEqual(guide_courant(GuideUtilisation.DG), g_dg)
        self.assertEqual(guide_courant(GuideUtilisation.DGE), g_dge)

    def test_profil_direction(self):
        from .roles import _calculer_profil
        for login in ('dg', 'dge'):
            p = _calculer_profil(User.objects.get(username=login))
            self.assertTrue(p.est_direction and p.lecture_seule, login)
            self.assertTrue(p.lit_notes and p.voit_conges and p.consulte_demandes, login)
            self.assertFalse(p.voit_validations or p.voit_autorisations, login)   # chef de département / scolarité
            self.assertFalse(p.gere_etudiants or p.gere_matieres or p.est_scolarite or p.gere_attestations, login)
            self.assertFalse(p.voit_matieres, login)
        self.assertFalse(_calculer_profil(User.objects.get(username='dep')).est_direction)

    def test_voit_tout(self):
        pages = ['tableau_de_bord', 'etudiants_liste', 'preinscriptions_liste', 'demandes_liste', 'conges_liste',
                 'statistiques', 'notes_liste', 'notes_resultats',
                 'notes_deliberation', 'notes_historique', 'notes_imports',
                 'soutenances', 'projets_liste', 'soutenances_calendrier', 'mon_compte']
        for login in ('dg', 'dge'):
            self.connecter(login)
            for nom in pages:
                self.assertEqual(self.client.get(reverse(nom)).status_code, 200, (login, nom))
            # Tous les étudiants de l'établissement (Informatique et Génie civil), toutes les demandes, etc.
            from .roles import _calculer_profil, inscriptions_visibles
            profil = _calculer_profil(User.objects.get(username=login))
            self.assertEqual(inscriptions_visibles(profil).count(), Inscription.objects.count(), login)
            # Relevés, attestations (scolarité) et partie Matières : ni page ni entrée de menu
            for nom in ('releves', 'attestations', 'matieres_liste', 'notes_validations', 'notes_autorisations'):
                self.assertEqual(self.client.get(reverse(nom)).status_code, 403, (login, nom))
            menu = self.client.get(reverse('tableau_de_bord')).content.decode().split('gped-nav', 1)[1]
            menu = menu.split('</nav>', 1)[0]
            for nom in ('releves', 'attestations', 'matieres_liste'):
                self.assertNotIn(f'href="{reverse(nom)}"', menu, (login, nom))

    def test_ne_modifie_rien(self):
        self.connecter('dge')
        # Pages de modification et activités du super utilisateur : fermées
        for nom in ('inscription_creer', 'importer', 'matiere_creer', 'matieres_importer', 'notes_matieres',
                    'notes_importer', 'soutenance_creer', 'projet_creer', 'soutenances_importer', 'personnel_liste',
                    'guides_gestion'):
            self.assertIn(self.client.get(reverse(nom)).status_code, (302, 403), nom)
        self.assertNotEqual(self.client.get('/django-admin/').status_code, 200)
        # Toute modification est refusée, même sur une page qu'il peut voir
        session = Session.objects.get(annee='2025-2026')
        r = self.client.post(reverse('demandes_liste'), {'ouverture': 'inscriptions_ouvertes', 'valeur': '1'})
        self.assertEqual(r.status_code, 403)
        session.refresh_from_db()
        self.assertFalse(getattr(session, 'inscriptions_ouvertes', False))
        self.assertEqual(self.client.post(reverse('releve_creer'), {'type': 'E'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('notes_valider'), {}).status_code, 403)
        # Ni bouton d'ajout dans les pages consultées
        self.assertNotContains(self.client.get(reverse('projets_liste')), reverse('projet_creer'))
        # Son propre compte reste modifiable (mot de passe, e-mail)
        r = self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'dge@t.local', 'telephone': '71'})
        self.assertNotEqual(r.status_code, 403)
        # La déconnexion reste possible
        self.assertEqual(self.client.post(reverse('logout')).status_code, 302)


class EnseignantsTests(TestCase):
    """Enseignants : gérés par le chef de département et le directeur de programme (leur département),
    un seul compte par personne, espace enseignant."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        cls.setUpTestData_base.__func__(cls)
        for k, (login, nom) in enumerate([('dg', 'Direction Générale'), ('dge', 'Direction Générale Des Etudes')]):
            svc = Service.objects.create(nom=nom, code='0000')
            u = User.objects.create_user(login, password='x')
            p = Personnel.objects.create(utilisateur=u, prenom=login, nom='D', telephone=f'7{k}',
                                         email=f'{login}@t.local', fonc='Directeur', chef=True)
            p.service.add(svc)

    def fiche(self, **extra):
        return {'civilite': 'Dr', 'prenom': 'aïssatou', 'nom': 'barry', 'grade': 'docteur', 'statut': 'vacataire',
                'specialite': 'Réseaux', 'departement': self.info.pk, 'email': 'Aissatou.Barry@exemple.org',
                'telephone': '620 11 22 33', **extra}

    def test_enseignant_seul_sans_email_puis_lien(self):
        from django.core import mail
        from .models import Enseignant
        from .roles import ENSEIGNANT, _calculer_profil
        self.connecter('info')
        r = self.client.post(reverse('enseignant_creer'), self.fiche())
        self.assertRedirects(r, reverse('enseignants_liste'))
        e = Enseignant.objects.get()
        u = e.utilisateur
        self.assertEqual((e.prenom, e.nom, e.email, u.email, u.username), ('Aïssatou', 'BARRY', 'aissatou.barry@exemple.org',
                                                                          'aissatou.barry@exemple.org', 'aissatou.barry'))
        self.assertFalse(u.has_usable_password())
        self.assertEqual(len(mail.outbox), 0)                     # case décochée par défaut : aucun e-mail
        r = self.client.get(reverse('enseignant_modifier', args=[e.pk]))       # fiche : compte « À activer »
        self.assertContains(r, "Envoyer le lien d'activation")
        self.assertContains(r, 'À activer')
        r = self.client.post(reverse('enseignant_modifier', args=[e.pk]), self.fiche(statut='permanent'))
        self.assertRedirects(r, reverse('enseignants_liste'))
        e.refresh_from_db()
        self.assertEqual(e.statut, 'permanent')
        self.assertEqual(_calculer_profil(u).role, ENSEIGNANT)
        # Le lien d'activation s'envoie ensuite, depuis la liste
        self.client.post(reverse('enseignant_action', args=[e.pk]), {'action': 'invitation'})
        self.assertEqual((len(mail.outbox), mail.outbox[0].to), (1, ['aissatou.barry@exemple.org']))
        self.assertIn('/compte/activer/', mail.outbox[0].body)
        # L'enseignant seul n'ouvre que son espace
        self.client.force_login(u)
        self.assertRedirects(self.client.get(reverse('tableau_de_bord')), reverse('espace_enseignant'))
        r = self.client.get(reverse('espace_enseignant'))
        self.assertContains(r, 'Espace enseignant')
        self.assertNotContains(r, reverse('etudiants_liste'))
        self.assertRedirects(self.client.get(reverse('etudiants_liste')), reverse('espace_enseignant'))
        for nom in ('notes_liste', 'enseignants_liste', 'soutenances'):
            self.assertEqual(self.client.get(reverse(nom)).status_code, 403, nom)
        self.assertEqual(self.client.get(reverse('mon_compte')).status_code, 200)

    def test_avec_envoi_coche(self):
        from django.core import mail
        self.connecter('info')
        self.client.post(reverse('enseignant_creer'), self.fiche(envoyer_invitation='on'))
        self.assertEqual(len(mail.outbox), 1)

    def test_un_seul_compte_par_personne(self):
        from .models import Enseignant
        from .roles import _calculer_profil
        self.client.force_login(User.objects.create_superuser('admin_ens', 'admin@t.local', 'x'))
        nb_comptes = User.objects.count()
        r = self.client.post(reverse('enseignant_creer'), self.fiche(email='INFO@t.local'))   # e-mail du compte « info »
        self.assertContains(r, 'Cette adresse appartient déjà à un compte GePed')
        self.assertFalse(Enseignant.objects.exists())
        r = self.client.post(reverse('enseignant_creer'), self.fiche(email='info@t.local', rattacher='on'))
        self.assertRedirects(r, reverse('enseignants_liste'))
        info = User.objects.get(username='info')
        self.assertEqual((Enseignant.objects.get().utilisateur, User.objects.count()), (info, nb_comptes))
        p = _calculer_profil(info)
        self.assertEqual((p.role, p.est_enseignant), ('programme', True))   # garde son rôle, gagne l'espace
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('tableau_de_bord')).status_code, 200)
        r = self.client.get(reverse('espace_enseignant'))
        self.assertContains(r, 'Retour à mon espace')
        # Déjà enseignant : refus d'une seconde fiche
        self.client.force_login(User.objects.get(username='admin_ens'))
        r = self.client.post(reverse('enseignant_creer'), self.fiche(email='info@t.local', rattacher='on'))
        self.assertContains(r, 'déjà enregistrée comme enseignant')
        # L'e-mail reste le même partout (compte, personnel, enseignant)
        self.connecter('info')
        self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'nouveau@t.local', 'telephone': '2',
                                                 'mot_de_passe': 'x'})
        info.refresh_from_db()
        self.assertEqual((info.email, info.profil_personnel.email, info.profil_enseignant.email),
                         ('nouveau@t.local',) * 3)

    def test_qui_voit_quoi(self):
        from .models import Enseignant
        for k, (login, dep) in enumerate([('ens_info', self.info), ('ens_gc', self.gc)]):
            u = User.objects.create_user(login, password='x', email=f'{login}@t.local')
            Enseignant.objects.create(utilisateur=u, prenom='P', nom=login.upper(), email=f'{login}@t.local',
                                      departement=dep)
        attendus = {'dge': {'ENS_INFO', 'ENS_GC'}, 'dg': {'ENS_INFO', 'ENS_GC'}, 'scol': {'ENS_INFO', 'ENS_GC'},
                    'info': {'ENS_INFO'}}
        for login, noms in attendus.items():
            self.connecter(login)
            r = self.client.get(reverse('enseignants_liste'))
            self.assertEqual(r.status_code, 200, login)
            self.assertEqual({e.nom for e in r.context['page']}, noms, login)
            self.assertEqual(self.client.get(reverse('enseignants_liste') + '?export=xlsx').status_code, 200, login)
        # Gestion : le chef de département et le directeur de programme (leur département), le super utilisateur ;
        # plus la Direction des Études
        for login in ('dg', 'dge', 'scol'):
            self.connecter(login)
            self.assertEqual(self.client.get(reverse('enseignant_creer')).status_code, 403, login)
            self.assertEqual(self.client.post(reverse('enseignant_creer'), self.fiche()).status_code, 403, login)
            self.assertNotContains(self.client.get(reverse('enseignants_liste')), reverse('enseignant_creer'))
        self.assertFalse(Enseignant.objects.filter(email='aissatou.barry@exemple.org').exists())
        self.connecter('dep')                                    # autre service : pas de liste
        self.assertEqual(self.client.get(reverse('enseignants_liste')).status_code, 403)
        # Le directeur de programme : son département seulement (liste de départements, fiches)
        self.connecter('info')
        r = self.client.get(reverse('enseignant_creer'))
        self.assertEqual([d.pk for d in r.context['form'].fields['departement'].queryset], [self.info.pk])
        r = self.client.post(reverse('enseignant_creer'), self.fiche(departement=self.gc.pk))
        self.assertEqual(r.status_code, 200)                          # Génie civil : refusé par le formulaire
        gc = Enseignant.objects.get(nom='ENS_GC')
        self.assertEqual(self.client.get(reverse('enseignant_modifier', args=[gc.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('enseignant_action', args=[gc.pk]),
                                          {'action': 'desactiver'}).status_code, 404)
        self.assertEqual(self.client.get(reverse('enseignant_modifier',
                                                 args=[Enseignant.objects.get(nom='ENS_INFO').pk])).status_code, 200)
        # La Direction des Études reste en consultation
        self.connecter('dge')
        self.assertEqual(self.client.get(reverse('personnel_liste')).status_code, 403)
        self.assertEqual(self.client.post(reverse('demandes_liste'), {}).status_code, 403)

    def test_desactiver(self):
        from .models import Enseignant
        from .roles import AUCUN, _calculer_profil
        self.connecter('info')
        self.client.post(reverse('enseignant_creer'), self.fiche())
        e = Enseignant.objects.get()
        self.client.post(reverse('enseignant_action', args=[e.pk]), {'action': 'desactiver'})
        e.refresh_from_db()
        self.assertFalse(e.actif)
        self.assertEqual(_calculer_profil(e.utilisateur).role, AUCUN)
        self.client.force_login(e.utilisateur)
        self.assertEqual(self.client.get(reverse('espace_enseignant')).status_code, 403)

    def test_fiche_inscription_imprimee_par_la_scolarite_seulement(self):
        insc = Inscription.objects.get(etudiant__matricule='M0')
        url = reverse('inscription_fiche_pdf', args=[insc.pk])
        for login in ('dge', 'dg', 'info'):
            self.connecter(login)
            r = self.client.get(reverse('etudiant_fiche', args=[insc.pk]))
            self.assertEqual(r.status_code, 200, login)
            self.assertNotContains(r, url)
            self.assertEqual(self.client.get(url).status_code, 403, login)
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('etudiant_fiche', args=[insc.pk])), url)
        r = self.client.get(url)
        self.assertEqual((r.status_code, r['Content-Type']), (200, 'application/pdf'))

    def test_emails_nouveau_compte_ou_compte_existant(self):
        """L'e-mail vient du département et dit si l'enseignant avait déjà un compte (inutile d'en créer)."""
        from django.core import mail
        from .models import Enseignant
        self.connecter('info')
        # Enseignant seul : nouveau compte, lien d'activation
        self.client.post(reverse('enseignant_creer'), self.fiche(envoyer_invitation='on'))
        seul = Enseignant.objects.get(email='aissatou.barry@exemple.org')
        self.assertFalse(seul.compte_existant)
        m = mail.outbox[-1]
        self.assertEqual(m.subject, "GePed : votre compte enseignant a été créé")
        self.assertIn('Le département Informatique vous a enregistré(e)', m.body)
        self.assertIn('a été créé pour vous', m.body)
        self.assertIn('/compte/activer/', m.body)
        self.assertNotIn('DÉJÀ UN COMPTE', m.body)
        self.assertNotIn('Scolarité', m.body + m.alternatives[0][0])
        # Membre du personnel (compte actif) : rattaché, e-mail d'information sans lien d'activation
        r = self.client.post(reverse('enseignant_creer'), self.fiche(email='dep@t.local', rattacher='on',
                                                                     envoyer_invitation='on'), follow=True)
        existant = Enseignant.objects.get(email='dep@t.local')
        self.assertTrue(existant.compte_existant)
        self.assertContains(r, 'inutile d&#x27;en créer un autre')
        m = mail.outbox[-1]
        self.assertEqual((m.to, m.subject), (['dep@t.local'], "GePed : votre accès enseignant, sur votre compte existant"))
        self.assertIn('VOUS AVEZ DÉJÀ UN COMPTE', m.body)
        self.assertIn('il ne sert à rien d\'en créer un', m.body)
        self.assertNotIn('/compte/activer/', m.body)
        self.assertIn('Vous avez déjà un compte GePed', m.alternatives[0][0])
        # La liste distingue les deux et propose « Informer » pour le compte existant
        r = self.client.get(reverse('enseignants_liste'))
        self.assertContains(r, 'Compte existant', count=1)
        self.assertContains(r, 'Nouveau compte', count=1)
        self.assertContains(r, 'value="acces"', count=1)
        n = len(mail.outbox)
        self.client.post(reverse('enseignant_action', args=[existant.pk]), {'action': 'acces'})
        self.assertEqual(len(mail.outbox), n + 1)
        # Compte existant pas encore activé : lien d'activation, mais en disant de ne pas créer d'autre compte
        u = existant.utilisateur
        u.set_unusable_password()
        u.save()
        self.client.post(reverse('enseignant_action', args=[existant.pk]), {'action': 'invitation'})
        m = mail.outbox[-1]
        self.assertIn('/compte/activer/', m.body)
        self.assertIn('VOUS AVEZ DÉJÀ UN COMPTE', m.body)
        self.assertIn('une seule fois', m.body)


class DiplomesTests(TestCase):
    """Registre des diplômés : import Excel (ancien et nouveau format), vérification publique, droits, statistiques."""
    setUpTestData = EspaceDirectionTests.__dict__['setUpTestData']
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    def setUp(self):
        from django.core.cache import cache
        cache.clear()                                   # essais limités de la page publique : repartir de zéro

    def fichier(self):
        return fichier_xlsx([
            ['Promotion 10 : registre'],                                            # titre avant le tableau
            ['N°', 'Mat', 'Réf', 'Nom', 'Prénoms', 'Date_Naiss', 'Lieu_naiss', 'Nationalité', 'MG', 'Mention', 'INE',
             'Date'],
            [1, '1500000001', 'AB/06/18/0001', 'Diallo', 'Fanta', '11/11/1990', 'Abidjan', 'Guinéenne', 7.43,
             'Très Bien', '', '18/06/2018'],
            [2, '', 'ISTM-1000000001', 'SOW', 'Mamadou', '01/01/1999', 'Mamou', '', '', 'Bien',
             'XYZA0101990001', '26/03/2026'],
            [3, 'M0', 'AB/06/18/0001', 'Doublon', 'X', '', '', '', '', '', '', ''],                 # numéro déjà vu
            [4, '', 'GN/01', 'SansIdentifiant', 'Y', '', '', '', '', '', '', ''],                  # ni matricule ni INE
            [5, '0900000001', '', 'CAMARA', 'Note', '', '', '', 6.5, 'Bien', '', ''],             # note de service
            [6, '900000001', '', 'CAMARA', 'Note', '', '', '', '', '', '', ''],     # même matricule (zéro perdu)
        ], 'Diplome P10 CFM.xlsx')

    def test_import_verification_et_droits(self):
        from .models import Diplome, VerificationDiplome
        url = reverse('diplomes_importer')
        self.connecter('scol')
        r = self.client.post(url, {'fichier': self.fichier(), 'simulation': 'on', 'programme': 'CFM', 'format': 'auto'})
        self.assertEqual((r.context['rapport'].crees, Diplome.objects.count()), (3, 0))            # simulation
        r = self.client.post(url, {'fichier': self.fichier(), 'programme': 'CFM', 'format': 'auto'})
        rapport = r.context['rapport']
        self.assertEqual((rapport.crees, len(rapport.deja), len(rapport.erreurs)), (3, 2, 1))
        note = Diplome.objects.get(nom='CAMARA')                                # sans numéro : enregistré quand même
        self.assertEqual((note.numero, note.numero_cle, note.matricule), (None, '', '0900000001'))
        ancien, nouveau = Diplome.objects.get(numero='AB/06/18/0001'), Diplome.objects.get(numero='ISTM-1000000001')
        self.assertEqual((ancien.format, ancien.annee_obtention, ancien.programme, str(ancien.moyenne)),
                         ('ancien', 2018, 'CFM', '7.43'))
        self.assertEqual((nouveau.format, nouveau.ine, nouveau.annee_obtention), ('nouveau', 'XYZA0101990001', 2026))
        # Page publique : structure + contact + matricule ou INE (sans numéro)
        self.client.logout()
        pub = reverse('diplome_verifier')
        self.assertEqual(self.client.get(pub).status_code, 200)
        r = self.client.post(pub, {'structure': 'Société X', 'contact': 'rh@x.gn', 'identifiant': 'xyza0101990001'})
        self.assertContains(r, 'Diplôme authentique')
        self.assertContains(r, 'SOW')
        self.assertNotContains(r, '7.43')
        r = self.client.post(pub, {'structure': 'Société X', 'contact': 'rh@x.gn', 'identifiant': '900000001'})
        self.assertContains(r, 'Diplôme authentique')                          # zéro de tête perdu : retrouvé
        self.assertContains(r, 'CAMARA')
        r = self.client.post(pub, {'structure': 'Société X', 'contact': 'rh@x.gn', 'identifiant': '1599999999'})
        self.assertContains(r, 'Aucun diplôme trouvé')
        r = self.client.post(pub, {'structure': '', 'contact': 'rh@x.gn', 'identifiant': '1500000001'})
        self.assertContains(r, 'Indiquez le nom de votre structure')
        r = self.client.post(pub, {'structure': 'Société X', 'contact': '', 'identifiant': '1500000001'})
        self.assertContains(r, 'Indiquez le nom de votre structure')            # contact obligatoire
        self.assertEqual(VerificationDiplome.objects.count(), 3)
        # Annulation par la scolarité : la vérification l'indique
        self.connecter('scol')
        self.client.post(reverse('diplome_annuler', args=[ancien.pk]), {'motif': 'Fraude'})
        self.client.logout()
        r = self.client.post(pub, {'structure': 'Banque', 'contact': '620000000', 'identifiant': '1500000001'})
        self.assertContains(r, 'Diplôme annulé')
        # Statistiques par année d'obtention
        self.connecter('scol')
        r = self.client.get(reverse('diplomes_liste'))
        annees = {l['annee']: (l['total'], l['annules'], l['verifications']) for l in r.context['stats']['annees']}
        self.assertEqual(annees[2026], (1, 0, 1))
        self.assertEqual(annees[2018], (1, 1, 1))
        self.assertEqual(self.client.get(reverse('diplomes_liste') + '?imprimer=stats').content[:4], b'%PDF')
        self.assertEqual(self.client.get(reverse('diplomes_liste') + '?export=xlsx').status_code, 200)
        self.assertContains(self.client.get(reverse('diplomes_verifications')), 'Banque')
        # Direction : consultation ; département : rien
        self.connecter('dge')
        self.assertEqual(self.client.get(reverse('diplome_fiche', args=[ancien.pk])).status_code, 200)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(reverse('diplome_annuler', args=[nouveau.pk]), {'motif': 'x'}).status_code,
                         403)
        self.connecter('dep')
        self.assertEqual(self.client.get(reverse('diplomes_liste')).status_code, 403)

    def test_essais_limites(self):
        pub = reverse('diplome_verifier')
        for _ in range(10):
            self.client.post(pub, {'structure': 'S', 'contact': 'c', 'identifiant': 'XXXX'})
        r = self.client.post(pub, {'structure': 'S', 'contact': 'c', 'identifiant': 'XXXX'})
        self.assertContains(r, 'réessayez dans')

    def test_annee_de_naissance_seule_et_tranches_d_age(self):
        from .models import Diplome
        self.connecter('scol')
        fichier = fichier_xlsx([
            ['Mat', 'Réf', 'Nom', 'Prénoms', 'Date_Naiss', 'Lieu_naiss', 'Date'],
            ['1100000001', 'AB/06/14/0001', 'BAH', 'Sékou', 1988, 'Labé', '03/06/2014'],          # année seule (nombre)
            ['1100000002', 'AB/06/14/0002', 'SOW', 'Binta', 'Né(e) en 1990', 'Mamou', '03/06/2014'],
            ['1100000003', 'AB/06/14/0003', 'DIALLO', 'Sory', '05/05/1992', 'Pita', '03/06/2014'],
            ['1100000004', 'AB/06/14/0004', 'CAMARA', 'Fodé', '', '', '03/06/2014'],              # âge inconnu
        ], 'Diplome P6.xlsx')
        r = self.client.post(reverse('diplomes_importer'), {'fichier': fichier, 'format': 'auto'})
        self.assertEqual((r.context['rapport'].crees, len(r.context['rapport'].erreurs)), (4, 0))
        bah, sow, diallo = (Diplome.objects.get(nom=n) for n in ('BAH', 'SOW', 'DIALLO'))
        self.assertEqual((bah.date_naissance, bah.annee_naissance), (None, 1988))
        self.assertEqual((sow.annee_naissance, diallo.annee_naissance), (1990, 1992))
        # Tranches sur l'âge ACTUEL (année en cours − année de naissance), pas l'âge au diplôme
        import datetime
        from .diplomes import TRANCHES_AGE
        annee = datetime.date.today().year
        attendu = {}
        for naissance in (1988, 1990, 1992):
            lib = next(l for mini, maxi, l in TRANCHES_AGE if mini <= annee - naissance <= maxi)
            attendu[lib] = attendu.get(lib, 0) + 1
        stats = self.client.get(reverse('diplomes_liste')).context['stats']
        ages = {l['tranche']: l['total'] for l in stats['ages'] if l['total']}
        self.assertEqual(ages, {**attendu, 'Âge inconnu': 1})
        self.assertEqual((stats['ages_connus'], stats['age_moyen'], stats['annee_age']), (3, annee - 1990.0, annee))
        self.assertEqual(self.client.get(reverse('diplomes_liste') + '?imprimer=stats').content[:4], b'%PDF')
        # Page Statistiques : onglet « Diplômés » et son PDF
        r = self.client.get(reverse('statistiques'))
        self.assertContains(r, 'data-bs-target="#st-diplomes"')
        self.assertContains(r, "Âge des diplômés en")
        self.assertEqual(self.client.get(reverse('statistiques') + '?imprimer=pdf&onglet=diplomes').content[:4], b'%PDF')
        # Vérification publique : « Né(e) en 1988 »
        self.client.logout()
        r = self.client.post(reverse('diplome_verifier'), {'structure': 'S', 'contact': 'c', 'identifiant': '1100000001'})
        self.assertContains(r, 'Né(e) en')
        self.assertContains(r, '1988 à Labé')
        # Département : pas d'onglet Diplômés
        self.connecter('dep')
        self.assertNotContains(self.client.get(reverse('statistiques')), 'data-bs-target="#st-diplomes"')

    def test_recherches_limitees_par_heure(self):
        from . import diplomes
        from .models import Diplome
        Diplome.objects.create(nom='SOW', matricule='1500000002')
        pub = reverse('diplome_verifier')
        for _ in range(diplomes.RECHERCHES_HEURE):              # recherches réussies : comptées aussi
            self.assertContains(self.client.post(pub, {'structure': 'S', 'contact': 'c', 'identifiant': '1500000002'}),
                                'Diplôme authentique')
        r = self.client.post(pub, {'structure': 'S', 'contact': 'c', 'identifiant': '1500000002'})
        self.assertContains(r, 'réessayez dans')


def docx_plan(paragraphes, tableau=None):
    """Document Word minimal : paragraphes [(style ou '', texte)] puis, si donné, un tableau (liste de lignes)."""
    from xml.sax.saxutils import escape
    import zipfile as _zip
    corps = []
    for style, texte in paragraphes:
        ppr = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ''
        corps.append(f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{escape(texte)}</w:t></w:r></w:p>')
    if tableau:
        lignes = ''.join('<w:tr>' + ''.join(f'<w:tc><w:p><w:r><w:t>{escape(c)}</w:t></w:r></w:p></w:tc>' for c in l)
                         + '</w:tr>' for l in tableau)
        corps.append(f'<w:tbl>{lignes}</w:tbl>')
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.'
           'org/wordprocessingml/2006/main"><w:body>' + ''.join(corps) + '</w:body></w:document>')
    flux = io.BytesIO()
    with _zip.ZipFile(flux, 'w') as z:
        z.writestr('[Content_Types].xml', '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
                                          'package/2006/content-types"/>')
        z.writestr('word/document.xml', doc)
    return SimpleUploadedFile('plan.docx', flux.getvalue(),
                              'application/vnd.openxmlformats-officedocument.wordprocessingml.document')


class EspaceEnseignantTests(TestCase):
    """Espace enseignant : ses matières (séances), notes, liste d'appel ; plan de cours, délégués, avancement signé."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        from .models import Enseignant, Matiere, Seance, Semestre
        cls.setUpTestData_base.__func__(cls)
        cls.s1 = Semestre.objects.create(nom='SEMESTRE 1', licence=cls.licence)
        cls.algo = Matiere.objects.create(nom='Algorithmique', filiere=cls.info, semestre=cls.s1, licence=cls.licence,
                                          session=cls.session, credit=6)
        cls.autre = Matiere.objects.create(nom='Réseaux', filiere=cls.info, semestre=cls.s1, licence=cls.licence,
                                           session=cls.session, credit=6)
        u = User.objects.create_user('prof', password='x', email='prof@t.local')
        cls.prof = Enseignant.objects.create(utilisateur=u, prenom='Awa', nom='PROF', email='prof@t.local',
                                             departement=cls.info)
        s = Seance.objects.create(matiere=cls.algo, type='CM', jour=1, debut=480, fin=600)
        s.enseignants.add(cls.prof)
        Seance.objects.create(matiere=cls.algo, type='TD', jour=3, debut=600, fin=660).enseignants.add(cls.prof)

    def test_espace_matieres_notes_et_liste_d_appel(self):
        from .models import Note
        self.connecter('prof')
        r = self.client.get(reverse('espace_enseignant'))
        self.assertContains(r, 'Algorithmique')
        self.assertNotContains(r, 'Réseaux')
        self.assertContains(r, '3 h')                                  # 2 h de CM + 1 h de TD par semaine
        self.assertContains(r, reverse('enseignant_heures'))           # menu de l'espace enseignant
        # Une page par entrée du menu
        for nom, texte in (('enseignant_emploi', '08h00–10h00'), ('enseignant_matieres', 'Algorithmique'),
                           ('enseignant_classes', 'Informatique · Licence 1'), ('enseignant_notes', '0 / 2'),
                           ('enseignant_plans', 'À déposer'), ('enseignant_heures', '3 h')):
            self.assertContains(self.client.get(reverse(nom)), texte, msg_prefix=nom)
        self.assertEqual(self.client.get(reverse('enseignant_emploi'), {'imprimer': 'pdf', 'periode': 'impair'})
                         .content[:4], b'%PDF')
        # Impression comme l'écran : jamais de cours « en conflit » dans l'espace enseignant
        from unittest import mock
        from . import views_emplois
        vus, grille = [], views_emplois._grille_pdf
        with mock.patch.object(views_emplois, '_grille_pdf', lambda mode, a: (vus.extend(a), grille(mode, a))[1]):
            self.client.get(reverse('enseignant_emploi'), {'imprimer': 'pdf', 'periode': 'impair'})
        self.assertTrue(vus)
        self.assertFalse(any(m for _, m in vus))
        Etudiant.objects.filter(matricule='M0').update(telephone='620 00 00 07')
        r = self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]))
        self.assertContains(r, 'N0')
        self.assertContains(r, 'href="tel:620000007"')
        self.assertNotContains(r, 'N2')                                # Génie civil : autre classe
        # Recherche d'un étudiant de la matière : nom, matricule ou téléphone, sans majuscules ni accents
        self.assertContains(r, 'placeholder="Nom, prénom, matricule ou téléphone"')
        tous = len(r.context['inscrits'])
        self.assertGreater(tous, 1)
        for q in ('n0', 'M0', '620 00', 'p N0'):
            r = self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]), {'q': q})
            self.assertEqual([i.etudiant.matricule for i in r.context['affiches']], ['M0'], msg=q)
            self.assertContains(r, f'1 sur {tous}')
        Etudiant.objects.filter(matricule='M0').update(nom='Diallo Bérété')
        r = self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]), {'q': 'BERETE'})
        self.assertEqual([i.etudiant.matricule for i in r.context['affiches']], ['M0'])
        r = self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]), {'q': 'introuvable'})
        self.assertEqual(r.context['affiches'], [])
        self.assertContains(r, 'Aucun étudiant de cette matière ne correspond')
        # Saisie des notes : la recherche accepte aussi le nom
        r = self.client.get(reverse('notes_saisie', args=[self.algo.pk]), {'matricule': 'berete'})
        self.assertContains(r, 'placeholder="Matricule, nom ou prénom"')
        self.assertContains(r, '1 étudiant inscrit')
        self.assertEqual(self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]), {'imprimer': 'pdf'})
                         .content[:4], b'%PDF')
        self.assertEqual(self.client.get(reverse('enseignant_etudiants', args=[self.autre.pk])).status_code, 404)
        # Notes de SA matière : saisie et fiche Excel ; pas celles d'une autre matière
        self.assertEqual(self.client.get(reverse('notes_saisie', args=[self.algo.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('notes_saisie', args=[self.autre.pk])).status_code, 404)
        e0 = Etudiant.objects.get(matricule='M0')
        self.client.post(reverse('notes_saisie', args=[self.algo.pk]), {f'moyenne_{e0.pk}': '7'})
        self.assertEqual(Note.objects.get(etudiant=e0, matiere=self.algo).moyenne, 7)
        self.assertEqual(self.client.get(reverse('notes_fiche_enseignant', args=[self.algo.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse('notes_fiche_enseignant', args=[self.autre.pk])).status_code, 404)
        # Pas d'accès aux pages du personnel
        self.assertRedirects(self.client.get(reverse('etudiants_liste')), reverse('espace_enseignant'),
                             fetch_redirect_response=False)

    def test_import_enseignant_fiche_geped_et_code_obligatoires(self):
        from .import_notes import importer_notes
        from .roles import get_profil
        self.connecter('prof')
        r = self.client.get(reverse('notes_importer') + '?espace=enseignant')
        self.assertTrue(r.context['form'].fields['code_fiche'].required)
        prof = get_profil(r.wsgi_request)
        self.assertTrue(prof.importe_comme_enseignant)
        csv_ = SimpleUploadedFile('notes.csv', 'matricule;matiere;moyenne\nM0;Algorithmique;7\n'.encode('utf-8'))
        with self.assertRaisesMessage(ValueError, 'importez la fiche de notes GePed'):
            importer_notes(csv_, prof, simulation=True, pdf_enseignant=SimpleUploadedFile('f.pdf', b'%PDF-1.4 f'))
        # Sans code : refusé par le formulaire
        r = self.client.post(reverse('notes_importer') + '?espace=enseignant',
                             {'fichier': SimpleUploadedFile('notes.csv', b'matricule;matiere;moyenne\n'),
                              'pdf_enseignant': SimpleUploadedFile('f.pdf', b'%PDF-1.4 f'), 'simulation': 'on'})
        self.assertContains(r, 'Saisissez le code de contrôle')
        # Le directeur de programme garde la règle commune (code exigé pour une fiche GePed)
        self.connecter('info')
        self.assertFalse(self.client.get(reverse('notes_importer')).context['form'].fields['code_fiche'].required)

    def test_personnel_qui_enseigne_ouvre_son_espace_dans_un_onglet(self):
        from .models import Enseignant, Seance
        u = User.objects.get(username='info')                       # directeur de programme qui enseigne aussi
        ens = Enseignant.objects.create(utilisateur=u, prenom='Info', nom='T', email='info.ens@t.local',
                                        departement=self.info)
        Seance.objects.create(matiere=self.autre, type='TP', jour=2, debut=480, fin=540).enseignants.add(ens)
        self.connecter('info')
        r = self.client.get(reverse('etudiants_liste'))                # espace habituel : un lien, nouvel onglet
        self.assertContains(r, f'href="{reverse("espace_enseignant")}" target="_blank"')
        self.assertNotContains(r, reverse('enseignant_heures'))
        r = self.client.get(reverse('enseignant_matieres'))           # l'onglet enseignant : le menu de l'enseignant
        self.assertContains(r, reverse('enseignant_heures'))
        self.assertContains(r, 'Retour à mon espace')
        self.assertNotContains(r, f'href="{reverse("etudiants_liste")}"')         # pas le menu habituel
        self.assertContains(r, 'Réseaux')
        # La saisie ouverte depuis l'espace enseignant garde son menu
        r = self.client.get(reverse('notes_saisie', args=[self.autre.pk]) + '?espace=enseignant')
        self.assertContains(r, reverse('enseignant_heures'))

    def test_documents_signes_par_l_enseignant(self):
        from .pdf_listes import _signataire
        self.prof.civilite, self.prof.grade, self.prof.telephone = 'Dr', 'maitre_assistant', '+224 620 00 00 01'
        self.prof.save()
        self.connecter('prof')
        for url in (reverse('enseignant_etudiants', args=[self.algo.pk]), reverse('enseignant_emploi'),
                    reverse('notes_saisie', args=[self.algo.pk]) + '?espace=enseignant'):
            s = _signataire(self.client.get(url).wsgi_request)
            self.assertEqual((s.nom, s.fonction, s.service, s.email, s.telephone),
                             ('Dr Awa PROF', "L'Enseignant · Maître-assistant", 'INFORMATIQUE', 'prof@t.local',
                              '+224 620 00 00 01'), url)
        self.assertEqual(self.client.get(reverse('enseignant_etudiants', args=[self.algo.pk]), {'imprimer': 'pdf'})
                         .content[:4], b'%PDF')
        # Le personnel, dans son espace habituel : toujours le chef de son service
        self.connecter('info')
        self.assertNotEqual(_signataire(self.client.get(reverse('etudiants_liste')).wsgi_request).fonction[:13],
                            "L'Enseignant")

    def test_decoupage_du_document_word(self):
        from .plans_cours import decouper_docx
        chapitres = decouper_docx(docx_plan([
            ('Titre', 'Plan de cours : Algorithmique'), ('', 'Objectifs : apprendre.'),
            ('Titre1', 'Chapitre 1 : Introduction (4 h)'), ('', 'Notions de base'), ('', '• Historique'),
            ('', 'II. Les boucles'), ('', 'Pour, tant que'), ('', 'Volume horaire : 6 h'),
            ('Titre1', 'Chapitre 3 : Les tableaux'), ('Titre2', '3.1 Déclaration'), ('', 'Détail'),
            ('Titre3', '3.1.1 Tableau à une dimension'), ('Titre2', '3.2 Parcours'),
        ]))
        self.assertEqual([(c['titre'], c['elements']) for c in chapitres], [
            ('Chapitre 1 : Introduction (4 h)', ['Notions de base', 'Historique']),
            ('II. Les boucles', ['Pour, tant que']),
            ('Chapitre 3 : Les tableaux', ['3.1 Déclaration', 'Détail', '3.1.1 Tableau à une dimension',
                                           '3.2 Parcours'])])
        self.assertEqual([str(c['heures']) for c in chapitres], ['4', '6', 'None'])
        # Sans titres Word : les lignes numérotées ; « 1.1 » est un contenu
        chapitres = decouper_docx(docx_plan([('', '1) Introduction'), ('', '1.1 Variables'), ('', '1.2 Types'),
                                             ('', 'Séance 2 Les boucles'), ('', 'Pour')]))
        self.assertEqual([(c['titre'], c['elements']) for c in chapitres],
                         [('1) Introduction', ['1.1 Variables', '1.2 Types']), ('Séance 2 Les boucles', ['Pour'])])
        # Tableau « Semaine | Contenu | Heures »
        chapitres = decouper_docx(docx_plan([('', 'Plan')], tableau=[['Semaine', 'Contenu', 'Volume horaire'],
                                                                       ['1', 'Introduction\nHistoire', '3'],
                                                                       ['2', 'Les boucles', '4,5']]))
        self.assertEqual([(c['titre'], str(c['heures']), c['elements']) for c in chapitres],
                         [('1 · Introduction', '3', ['Histoire']), ('2 · Les boucles', '4.5', [])])
        with self.assertRaises(ValueError):
            decouper_docx(SimpleUploadedFile('x.docx', b'pas un zip'))

    def test_plan_cours_seance_validee_par_le_delegue(self):
        import re as _re
        from datetime import time, timedelta
        from django.core import mail
        from django.utils import timezone
        from .models import DelegueClasse, ElementPlan, PlanCours, SeanceCours
        url = reverse('plan_cours', args=[self.algo.pk])
        self.connecter('prof')
        self.client.post(url, {'action': 'deposer', 'fichier': docx_plan([
            ('Titre1', 'Chapitre 1 : Introduction'), ('', 'Bases'), ('', 'Historique'),
            ('Titre1', 'Chapitre 2 : Boucles')])})
        plan = PlanCours.objects.get()
        self.assertEqual((plan.statut, plan.parties.count(), ElementPlan.objects.count()), ('brouillon', 2, 3))
        # Corrections (contenus un par ligne ; un chapitre sans contenu en reçoit un : son titre), puis soumission
        self.client.post(url, {'action': 'soumettre', 'nb_parties': '3', 'titre_0': 'Chapitre 1 : Introduction',
                               'heures_0': '4', 'elements_0': 'Bases\nHistorique\n\n- Vocabulaire',
                               'titre_1': 'Chapitre 2 : Boucles', 'titre_2': 'Chapitre 3 : Tableaux',
                               'heures_2': '2,5', 'elements_2': 'Déclaration\nParcours'})
        plan.refresh_from_db()
        self.assertEqual((plan.statut, plan.parties.count()), ('soumis', 3))
        ch1 = plan.parties.first()
        self.assertEqual([e.texte for e in ch1.elements.all()], ['Bases', 'Historique', 'Vocabulaire'])
        self.assertEqual([e.texte for e in plan.parties.all()[1].elements.all()], ['Chapitre 2 : Boucles'])
        elements = list(ch1.elements.all())
        lundi = timezone.localdate() - timedelta(days=timezone.localdate().weekday() or 7)   # un lundi passé
        cours = {'action': 'declarer', 'elements': [elements[0].pk, elements[1].pk], 'type': 'CM',
                 'date': lundi.isoformat(), **signer()}
        # Avant l'approbation : rien à déclarer
        self.assertEqual(self.client.post(url, cours).status_code, 403)
        # Le directeur du programme approuve et désigne les délégués (deux au plus)
        self.connecter('info')
        self.assertContains(self.client.get(reverse('plans_liste')), 'Algorithmique')
        self.client.post(reverse('plan_detail', args=[plan.pk]), {'action': 'approuver'})
        plan.refresh_from_db()
        self.assertEqual(plan.statut, 'approuve')
        for mat in ('M0', 'M1'):
            insc = Inscription.objects.get(etudiant__matricule=mat)
            self.client.post(reverse('delegues'), {'action': 'designer', 'inscription': insc.pk})
        self.assertEqual(DelegueClasse.objects.count(), 2)
        self.connecter('dep')
        self.assertEqual(self.client.get(reverse('delegues')).status_code, 403)
        # L'enseignant déclare le cours (contenus cochés, type, date, signature) : les deux délégués reçoivent le lien
        self.connecter('prof')
        r = self.client.post(url, {**cours, 'elements': []})
        self.assertContains(r, 'Cochez les contenus')
        r = self.client.post(url, {**cours, 'date': (timezone.localdate() + timedelta(days=1)).isoformat()})
        self.assertContains(r, 'dans le futur')
        n = len(mail.outbox)
        self.client.post(url, cours)
        s = SeanceCours.objects.get()
        self.assertEqual((s.statut, s.type, s.elements.count()), ('attente', 'CM', 2))
        self.assertEqual((s.heure_arrivee, s.heure_depart), (time(8, 0), time(10, 0)))   # proposées : emploi du temps
        self.assertAlmostEqual((s.expire_le - timezone.now()).total_seconds() / 3600, 72, delta=0.1)
        self.assertEqual(len(mail.outbox), n + 2)
        self.assertEqual(plan.avancement(), {'confirmees': 0, 'total': 6, 'attente': 1, 'en_cours': 0, 'pct': 0})
        lien = _re.search(r'https?://[^\s]+/plan-de-cours/confirmer/[^\s]+/', mail.outbox[-1].body).group(0)
        chemin = '/' + lien.split('/', 3)[3]
        # Le délégué : le lien exige son compte étudiant ; sans compte, il est invité à le créer
        self.client.logout()
        delegue = Etudiant.objects.get(email=mail.outbox[-1].to[0])
        matricule = delegue.matricule
        self.assertContains(self.client.get(chemin), "Créez d'abord votre compte étudiant")
        delegue.utilisateur = User.objects.create_user(f'etu_{matricule}', password='x', email=delegue.email)
        delegue.save()
        valider = reverse('etu_cours_valider', args=[s.pk])
        self.assertRedirects(self.client.get(chemin), f"{reverse('login')}?next={valider}", fetch_redirect_response=False)
        self.client.force_login(delegue.utilisateur)
        self.assertRedirects(self.client.get(chemin), valider, fetch_redirect_response=False)
        r = self.client.get(valider)
        self.assertContains(r, 'Chapitre 1 : Introduction')
        self.assertContains(r, 'Historique')
        self.assertContains(r, 'value="08:00"')
        r = self.client.post(valider, {'heure_arrivee': '10:00', 'heure_depart': '08:15', **signer()})
        self.assertContains(r, 'après l&#x27;heure d&#x27;arrivée')
        self.client.post(valider, {'heure_arrivee': '08:15', 'heure_depart': '10:00', **signer()})
        s.refresh_from_db()
        self.assertEqual((s.statut, s.validee_par.matricule, s.heure_arrivee, s.duree),
                         ('validee', matricule, time(8, 15), 1.75))
        self.assertEqual(plan.avancement()['confirmees'], 2)
        # Contenus validés : cochés et verrouillés ; les redéclarer est refusé
        self.connecter('prof')
        r = self.client.get(url)
        self.assertContains(r, 'checked disabled aria-label="Contenu validé, verrouillé"', count=2)
        self.assertNotContains(r, 'Chapitres du plan</h3>')            # plus de section en double une fois approuvé
        self.assertNotContains(r, f'name="elements" value="{elements[0].pk}"')
        self.assertContains(self.client.post(url, {**cours, 'elements': [elements[0].pk, elements[2].pk]}),
                            'verrouillé')
        self.assertEqual(SeanceCours.objects.count(), 1)
        self.client.logout()
        self.assertContains(self.client.get(reverse('plan_confirmer', args=['faux'])), 'Lien invalide')
        # L'enseignant voit les heures validées et qui a validé ; « Mes heures » : prévu / fait
        self.connecter('prof')
        r = self.client.get(url)
        self.assertContains(r, '08:15 – 10:00')
        self.assertContains(r, '1 h 45')
        self.assertContains(self.client.get(reverse('enseignant_heures')), '1 h 45 sur')
        # Suivi : le directeur du programme voit le plan et les cours ; plus la scolarité (ni menu, ni page)
        self.connecter('info')
        r = self.client.get(reverse('plan_detail', args=[plan.pk]))
        self.assertContains(r, '2 contenus dispensés')
        self.assertContains(r, '08:15 – 10:00')
        self.connecter('scol')
        self.assertEqual(self.client.get(reverse('plan_detail', args=[plan.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse('plans_liste')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), reverse('plans_liste'))


class SuiviCoursTests(TestCase):
    """Heures (prévu / fait, équivalent TD, heures supplémentaires), CIAQ, Direction des Études (réajustement)."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        from .models import ElementPlan, Enseignant, Matiere, PartiePlan, PlanCours, Seance, Semestre
        EspaceEnseignantTests.__dict__['setUpTestData'].__func__(cls)
        cls.prof.grade = 'maitre_assistant'
        cls.prof.save()
        u = User.objects.create_user('vac', password='x', email='vac@t.local')
        cls.vac = Enseignant.objects.create(utilisateur=u, prenom='Ibrahima', nom='VACATAIRE', email='vac@t.local',
                                            departement=cls.info, statut='vacataire', grade='assistant')
        Seance.objects.create(matiere=cls.autre, type='TP', jour=2, debut=480, fin=660).enseignants.add(cls.vac)
        cls.plan = PlanCours.objects.create(matiere=cls.algo, enseignant=cls.prof, statut='approuve')
        ch = PartiePlan.objects.create(plan=cls.plan, ordre=0, titre='Chapitre 1 : Introduction')
        cls.el = ElementPlan.objects.create(partie=ch, ordre=0, texte='Bases')
        for k, (login, nom, code) in enumerate([('ciaq', 'Cellule Interne de Contrôle de Qualité', 'CIAQ'),
                                                ('dge', 'Direction Générale Des Etudes', '0000')]):
            svc = Service.objects.filter(code=code).first() if code == 'CIAQ' else None
            svc = svc or Service.objects.create(nom=nom, code=code)
            u = User.objects.create_user(login, password='x')
            pers = Personnel.objects.create(utilisateur=u, prenom=login, nom='Q', telephone=f'8{k}',
                                            email=f'{login}@t.local', fonc='Chef', chef=True)
            pers.service.add(svc)

    def cours(self, type_, debut, fin, enseignant=None, statut='validee', jour=None):
        from datetime import date, time
        from .models import SeanceCours
        s = SeanceCours.objects.create(plan=self.plan, matiere=self.algo, enseignant=enseignant or self.prof,
                                       date=jour or date(2026, 10, 5), type=type_, statut=statut,
                                       heure_arrivee=time(*debut), heure_depart=time(*fin))
        s.elements.add(self.el)
        return s

    def semaines(self, nombre, seances, debut=(8, 0), fin=(18, 0), type_='TD', enseignant=None):
        """`nombre` semaines (dès le lundi 5/10/2026), avec `seances` cours validés de début à fin chacune."""
        from datetime import date, timedelta
        for k in range(nombre):
            for j in range(seances):
                self.cours(type_, debut, fin, enseignant=enseignant, jour=date(2026, 10, 5) + timedelta(7 * k + j))

    def test_contenu_sur_plusieurs_cours_a_suivre_puis_termine(self):
        """Un contenu étalé sur trois jours : « à suivre » les deux premiers (il reste ouvert), terminé le troisième."""
        from datetime import date
        from .models import SeanceCours
        url = reverse('plan_cours', args=[self.algo.pk])
        self.connecter('prof')
        el = self.el.pk
        declarer = {'action': 'declarer', 'elements': [el], 'type': 'CM', **signer()}

        def jour(n, suite):
            self.client.post(url, {**declarer, 'date': date(2026, 10, n).isoformat(),
                                   f'fin_{el}': 'suivre' if suite else 'terminer'})
            s = SeanceCours.objects.latest('pk')
            s.statut = SeanceCours.VALIDEE                   # le délégué valide (voir la validation ailleurs)
            s.save()
            return s

        s1 = jour(5, suite=True)
        self.assertEqual(list(s1.elements_a_suivre.values_list('pk', flat=True)), [el])
        a = self.plan.avancement()
        self.assertEqual((a['confirmees'], a['en_cours']), (0, 1))
        r = self.client.get(url)
        self.assertContains(r, f'name="elements" value="{el}"')            # toujours ouvert
        self.assertContains(r, f'name="fin_{el}" value="suivre">')            # Suivre / Terminer : Terminer par défaut
        self.assertContains(r, f'name="fin_{el}" value="terminer" checked')
        self.assertContains(r, 'commencé le 05/10, à suivre')
        self.assertContains(r, '(à suivre)')                               # dans la liste des cours dispensés
        jour(6, suite=True)
        self.assertEqual(self.plan.avancement()['en_cours'], 1)
        jour(7, suite=False)                                               # terminé : verrouillé
        a = self.plan.avancement()
        self.assertEqual((a['confirmees'], a['en_cours'], a['pct']), (1, 0, 100))
        r = self.client.get(url)
        self.assertContains(r, 'checked disabled aria-label="Contenu validé, verrouillé"')
        self.assertContains(r, 'du 05/10 au 07/10')
        self.assertContains(self.client.post(url, {**declarer, 'date': '2026-10-08'}), 'verrouillé')
        self.assertEqual(SeanceCours.objects.count(), 3)
        # « Suivre » sans le contenu coché : ignoré (rien à déclarer)
        self.client.post(url, {**declarer, 'elements': [], f'fin_{el}': 'suivre', 'date': '2026-10-08'})
        self.assertEqual(SeanceCours.objects.count(), 3)

    def test_heures_supplementaires_selon_l_arrete_et_le_decret(self):
        from datetime import date
        from . import heures
        from .models import DatesSemestre, ParametresHeures, SeanceCours
        params = ParametresHeures.actuels()
        self.assertEqual((params.semaines_annee, params.grade('maitre_assistant'), params.grade('docteur')),
                         (30, {'charge': 210, 'taux': 150000}, {'charge': None, 'taux': None}))
        self.assertEqual([params.coefficient(t) for t in ('CM', 'TD', 'TP', 'CTRL')], [1.5, 1, 2 / 3, 1])
        # Maître-assistant : 20 semaines de 11 h de TD, puis 2 h de CM ; charge annuelle 210 h (7 h par semaine)
        self.semaines(20, 1, (8, 0), (19, 0))
        self.cours('CM', (8, 0), (10, 0), jour=date(2026, 3, 2))
        self.cours('TP', (8, 0), (11, 0), statut='attente')       # pas encore validé : ne compte pas
        permanents, vacataires = heures.situation(self.session, params=params)
        l = next(x for x in permanents if x['enseignant'] == self.prof)
        self.assertEqual((l['reel'], l['eq_td'], l['charge'], l['depassement'], l['plafond_charge'],
                          l['plafond_semaines'], l['hs'], l['montant']), (222, 223, 210, 13, 105, 80, 13, 1950000))
        self.assertEqual((l['hs_txt'], l['montant_txt'], len(l['semaines_detail'])), ('13 h', '1 950 000 GNF', 21))
        # Fonction administrative : charge réduite de moitié (105 h) ; plafond : la moitié de la charge
        self.prof.fonction_administrative = True
        self.prof.save()
        l = next(x for x in heures.situation(self.session, params=params)[0] if x['enseignant'] == self.prof)
        self.assertEqual((l['charge'], l['depassement'], l['hs']), (105, 118, 52.5))
        self.assertIn('moitié de la charge', ' '.join(l['alertes']))
        # 6 h par semaine au plus : 8 semaines de 40 h de TD → 48 h et non 110
        self.prof.fonction_administrative = False
        self.prof.save()
        SeanceCours.objects.all().delete()
        self.semaines(8, 4)
        l = next(x for x in heures.situation(self.session, params=params)[0] if x['enseignant'] == self.prof)
        self.assertEqual((l['eq_td'], l['depassement'], l['hs']), (320, 110, 48))
        self.assertIn('6 h par semaine', ' '.join(l['alertes']))
        # Vacataire : heures faites et validées × taux du grade (service fait), sans charge ni plafond
        self.semaines(2, 1, (8, 0), (11, 0), type_='TP', enseignant=self.vac)
        v = next(x for x in heures.situation(self.session, params=params)[1] if x['enseignant'] == self.vac)
        self.assertEqual((v['edt_annee'], v['reel'], v['montant']), (45, 6, 600000))
        # Prévu à ce jour : semaines écoulées depuis le début du semestre (dates de la Direction des Études)
        self.assertIsNone(heures.semaines_ecoulees(self.session, 'impair'))
        DatesSemestre.objects.create(session=self.session, periode='impair', debut=date(2026, 10, 1),
                                     fin=date(2027, 1, 31))
        self.assertEqual(heures.semaines_ecoulees(self.session, 'impair', aujourd_hui=date(2026, 10, 15)), 3)
        self.assertEqual(heures.semaines_ecoulees(self.session, 'impair', aujourd_hui=date(2027, 6, 1)), 15)
        # L'enseignant voit le calcul pas à pas, avec ses chiffres
        self.connecter('prof')
        r = self.client.get(reverse('enseignant_heures_sup'))
        for texte in ('320 h', '110 h', '48 h', '7 200 000 GNF', 'arrêté, art. 3', 'décret, art. 16'):
            self.assertContains(r, texte, msg_prefix=texte)
        self.assertContains(self.client.get(reverse('espace_enseignant')), reverse('enseignant_heures_sup'))
        self.client.force_login(self.vac.utilisateur)
        self.assertContains(self.client.get(reverse('enseignant_heures_sup')), '600 000 GNF')

    def test_emploi_du_temps_de_toute_l_annee(self):
        from .models import Matiere, Seance, Semestre
        s2 = Semestre.objects.create(nom='SEMESTRE 2', licence=self.licence)
        poo = Matiere.objects.create(nom='Programmation objet', filiere=self.info, semestre=s2, licence=self.licence,
                                     session=self.session, credit=6)
        Seance.objects.create(matiere=poo, type='CM', jour=2, debut=480, fin=600).enseignants.add(self.prof)
        self.connecter('dge')
        url = reverse('emploi_du_temps')
        # Enseignant : une grille par période ; la classe est écrite sur chaque cours
        r = self.client.get(url, {'vue': 'enseignant', 'session': self.session.pk, 'enseignant': self.prof.pk,
                                  'periode': 'annee'})
        self.assertEqual([(g['titre'][:16], len(g['analyses'])) for g in r.context['grilles_annee']],
                         [('Semestres impair', 2), ('Semestres pairs ', 1)])
        self.assertContains(r, "toute l&#x27;année")
        # Classe : les semestres du niveau, chacun sa grille ; impression et export
        params = {'vue': 'classe', 'session': self.session.pk, 'programme': self.info.pk,
                  'licence': self.licence.pk, 'semestre': 'annee'}
        r = self.client.get(url, params)
        self.assertEqual([g['titre'] for g in r.context['grilles_annee']], ['SEMESTRE 1', 'SEMESTRE 2'])
        self.assertContains(r, 'Programmation objet')
        self.assertEqual(self.client.get(url, {**params, 'imprimer': 'pdf'}).content[:4], b'%PDF')
        self.assertIn('spreadsheetml', self.client.get(url, {**params, 'export': 'xlsx'})['Content-Type'])
        # Les heures des enseignants restent par semaine type (pas de « toute l'année »)
        self.assertEqual(self.client.get(url, {'vue': 'heures', 'periode': 'annee'}).context['sel']['periode'],
                         'impair')

    def test_guide_de_la_ciaq(self):
        """La CIAQ a son propre guide d'utilisation ; la Direction des Études garde le sien."""
        from .guides import public_du_profil
        from .models import GuideUtilisation
        from .roles import _calculer_profil
        self.assertIn(GuideUtilisation.CIAQ, dict(GuideUtilisation.PUBLICS))
        self.assertEqual(public_du_profil(_calculer_profil(User.objects.get(username='ciaq'))), GuideUtilisation.CIAQ)
        self.assertEqual(public_du_profil(_calculer_profil(User.objects.get(username='dge'))), GuideUtilisation.DGE)

    def test_ciaq_consulte_et_definit_les_parametres(self):
        from .models import ParametresHeures
        self.cours('CM', (8, 0), (10, 0))
        self.connecter('ciaq')
        r = self.client.get(reverse('ciaq_avancement'), {'vue': 'enseignant'})
        self.assertContains(r, 'PROF')
        self.assertContains(r, 'Prévu / fait')
        for vue in ('programme', 'matiere'):
            self.assertEqual(self.client.get(reverse('ciaq_avancement'), {'vue': vue}).status_code, 200, vue)
        r = self.client.get(reverse('ciaq_situation'))
        self.assertContains(r, 'Awa PROF')
        self.assertContains(self.client.get(reverse('ciaq_situation'), {'onglet': 'vacataires'}), 'VACATAIRE')
        for url in (reverse('ciaq_avancement'), reverse('ciaq_situation')):
            self.assertEqual(self.client.get(url, {'imprimer': 'pdf'}).content[:4], b'%PDF', url)
        # Pas d'étudiants, de matières ni de soutenances ; son tableau de bord : l'avancement des cours
        insc = Inscription.objects.get(etudiant__matricule='M0')
        for url in (reverse('etudiants_liste'), reverse('preinscriptions_liste'), reverse('statistiques'),
                    reverse('etudiant_fiche', args=[insc.pk]), reverse('exclusions_liste'), reverse('matieres_liste'),
                    reverse('soutenances'), reverse('projets_liste'), reverse('soutenances_calendrier')):
            self.assertEqual(self.client.get(url).status_code, 403, url)
        # Son tableau de bord : heures, plans, contenus, cours en attente, programmes en retard, l'année
        r = self.client.get(reverse('tableau_de_bord'))
        for texte in ('Heures enseignées', 'Plans de cours approuvés', 'Contenus dispensés',
                      'Cours en attente du délégué', 'Programmes les plus en retard', 'Heures supplémentaires',
                      'Accès rapides'):
            self.assertContains(r, texte, msg_prefix=texte)
        for page in (r, self.client.get(reverse('ciaq_avancement'))):
            for url in (reverse('etudiants_liste'), reverse('matieres_liste'), reverse('soutenances'),
                        reverse('statistiques')):
                self.assertNotContains(page, f'href="{url}"')
        for lien in ('ciaq_avancement', 'ciaq_situation', 'cours_dispenses', 'plans_liste', 'enseignants_liste',
                     'ciaq_parametres'):
            self.assertContains(r, f'href="{reverse(lien)}"')
            self.assertEqual(self.client.get(reverse(lien)).status_code, 200, lien)
        self.assertEqual(self.client.get(reverse('emploi_du_temps')).status_code, 200)    # emploi du temps : lecture
        self.assertEqual(self.client.get(reverse('plans_liste')).status_code, 200)
        self.assertEqual(self.client.get(reverse('cours_dispenses')).status_code, 200)
        # Paramètres : la CIAQ les modifie (tout), et c'est sa seule modification
        donnees = {'semaines_semestre': 14, 'coef_cm': '1.5', 'coef_tp': '0.75', 'reduction_fonction': 50,
                   'hs_plafond_hebdo': '6', 'hs_plafond_pct': 50, 'cm_rang_a_pct': 50,
                   'charge_assistant': '230', 'taux_assistant': '120000', 'charge_maitre_assistant': '210',
                   'taux_maitre_assistant': '150000', 'charge_maitre_conferences': '180',
                   'taux_maitre_conferences': '200000', 'charge_professeur': '150', 'taux_professeur': '200000'}
        self.assertRedirects(self.client.post(reverse('ciaq_parametres'), donnees), reverse('ciaq_parametres'))
        p = ParametresHeures.actuels()
        self.assertEqual((p.semaines_semestre, float(p.coef_tp), p.grade('assistant'), p.grade('maitre_assistant')),
                         (14, 0.75, {'charge': 230.0, 'taux': 120000}, {'charge': 210.0, 'taux': 150000}))
        self.assertEqual(self.client.post(reverse('plan_detail', args=[self.plan.pk]),
                                          {'action': 'approuver'}).status_code, 403)
        self.assertEqual(self.client.post(reverse('dates_semestres'), {}).status_code, 403)
        # Les autres : pas les paramètres (la Direction les voit sans les modifier)
        self.connecter('dge')
        self.assertEqual(self.client.get(reverse('ciaq_parametres')).status_code, 200)
        self.assertEqual(self.client.post(reverse('ciaq_parametres'), donnees).status_code, 403)
        for login in ('info', 'scol', 'prof'):
            self.connecter(login)
            self.assertIn(self.client.get(reverse('ciaq_situation')).status_code, (302, 403), login)

    def test_reajustement_par_la_direction_des_etudes(self):
        import re as _re
        from datetime import date, time, timedelta
        from django.core import mail
        from django.utils import timezone
        from .models import DelegueClasse, SeanceCours
        insc = Inscription.objects.get(etudiant__matricule='M0')
        DelegueClasse.objects.create(etudiant=insc.etudiant, filiere_id=insc.filiere_id, licence_id=insc.licence_id,
                                     session=self.session)
        s = self.cours('CM', (8, 0), (10, 0))
        # Dates des semestres : la Direction des Études
        self.connecter('dge')
        self.client.post(reverse('dates_semestres') + f'?session={self.session.pk}',
                         {'debut_impair': '2026-10-01', 'fin_impair': '2027-01-31', 'debut_pair': '', 'fin_pair': ''})
        self.assertEqual(self.session.dates_semestres.get().debut, date(2026, 10, 1))
        # Réajustement (motif obligatoire) : l'enseignant doit signer de nouveau
        url = reverse('cours_dispense', args=[s.pk])
        self.assertContains(self.client.post(url, {'arrivee': '08:30', 'depart': '10:00', 'motif': ''}), 'motif')
        n = len(mail.outbox)
        self.client.post(url, {'arrivee': '08:30', 'depart': '10:00', 'motif': 'Réclamation du délégué, PV du 6/10'})
        s.refresh_from_db()
        self.assertEqual((s.statut, s.heure_arrivee, s.validee_par), ('resigner', time(8, 30), None))
        # Conflit (réajustement en cours) : les contenus de ce cours ne sont plus verrouillés
        self.connecter('prof')
        self.assertContains(self.client.get(reverse('plan_cours', args=[self.algo.pk])),
                            f'name="elements" value="{self.el.pk}"')
        self.connecter('dge')
        self.assertEqual(mail.outbox[n].to, ['prof@t.local'])
        self.connecter('prof')
        self.assertContains(self.client.get(reverse('espace_enseignant')), 'réajusté')
        r = self.client.get(reverse('plan_cours', args=[self.algo.pk]), {'resigner': s.pk})
        self.assertContains(r, 'Heures réajustées')
        self.client.post(reverse('seance_cours_action', args=[s.pk]), {'action': 'resigner', **signer()})
        s.refresh_from_db()
        self.assertEqual(s.statut, 'reaj_delegue')
        self.assertIsNotNone(s.reajustements.get().signe_enseignant_le)
        lien = _re.search(r'https?://[^\s]+/plan-de-cours/confirmer/[^\s]+/', mail.outbox[-1].body).group(0)
        chemin = '/' + lien.split('/', 3)[3]
        # Le délégué signe les heures réajustées (avec son compte) : il ne peut plus les changer
        insc.etudiant.utilisateur = User.objects.create_user('etu_m0', password='x', email=insc.etudiant.email)
        insc.etudiant.save()
        self.client.force_login(insc.etudiant.utilisateur)
        valider = reverse('etu_cours_valider', args=[s.pk])
        self.assertRedirects(self.client.get(chemin), valider, fetch_redirect_response=False)
        self.assertContains(self.client.get(valider), 'readonly')
        self.client.post(valider, {'heure_arrivee': '07:00', 'heure_depart': '12:00', **signer()})
        s.refresh_from_db()
        self.assertEqual((s.statut, s.heure_arrivee, s.heure_depart), ('validee', time(8, 30), time(10, 0)))
        self.assertIsNotNone(s.reajustements.get().signe_delegue_le)
        # Délai de 72 h dépassé : le délégué ne valide plus ; la Direction des Études relance
        s2 = self.cours('TD', (10, 0), (11, 0), statut='attente')
        s2.expire_le = timezone.now() - timedelta(hours=1)
        s2.save()
        self.assertContains(self.client.get(reverse('etu_cours_valider', args=[s2.pk])), 'Délai dépassé')
        self.connecter('dge')
        self.assertContains(self.client.get(reverse('cours_dispenses'), {'etat': 'expires'}), 'Relancer')
        self.client.post(reverse('cours_dispenses'), {'cours': s2.pk})
        s2.refresh_from_db()
        self.assertFalse(s2.expiree)
        # Un directeur de programme : pas d'accès aux cours dispensés de tout l'établissement
        self.connecter('info')
        self.assertEqual(self.client.get(reverse('cours_dispenses')).status_code, 403)


class EspaceEtudiantTests(TestCase):
    """Espace étudiant : compte (matricule + e-mail, activation, connexion sans code), blocage, inscriptions, notes
    provisoires et définitives, relevé brouillon, emploi du temps, cours à valider (délégués)."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        EspaceEnseignantTests.__dict__['setUpTestData'].__func__(cls)
        cls.e0 = Etudiant.objects.get(matricule='M0')
        Etudiant.objects.filter(pk=cls.e0.pk).update(email='m0@exemple.org')
        cls.e0.refresh_from_db()

    def creer_compte(self):
        import re as _re
        from django.core import mail
        r = self.client.post(reverse('etu_creer_compte'), {'matricule': 'M0', 'email': 'M0@exemple.org'})
        self.assertContains(r, "un e-mail vient d'être envoyé")
        lien = _re.search(r'https?://[^\s]+/compte/activer/[^\s]+/', mail.outbox[-1].body).group(0)
        chemin = '/' + lien.split('/', 3)[3]
        r = self.client.get(chemin, follow=True)
        url = r.redirect_chain[-1][0] if r.redirect_chain else chemin
        r = self.client.post(url, {'new_password1': 'Mamou-2026!', 'new_password2': 'Mamou-2026!'})
        self.assertRedirects(r, reverse('login'), fetch_redirect_response=False)
        self.assertFalse('_auth_user_id' in self.client.session)              # pas connecté d'office
        self.e0.refresh_from_db()
        return self.e0.utilisateur

    def test_compte_activation_connexion_sans_code_et_blocage(self):
        import re as _re
        from django.core import mail
        # Matricule et e-mail qui ne correspondent pas : même réponse que s'ils correspondaient, et aucun e-mail
        n = len(mail.outbox)
        r = self.client.post(reverse('etu_creer_compte'), {'matricule': 'M0', 'email': 'autre@exemple.org'})
        self.assertContains(r, "un e-mail vient d'être envoyé")
        self.assertEqual(len(mail.outbox), n)
        u = self.creer_compte()
        self.assertEqual(u.username, 'M0')
        # Compte déjà créé : la page ne le dit pas ; l'e-mail, envoyé à l'adresse de la fiche, le dit
        r = self.client.post(reverse('etu_creer_compte'), {'matricule': 'M0', 'email': 'm0@exemple.org'})
        self.assertContains(r, "un e-mail vient d'être envoyé")
        self.assertNotContains(r, 'existe déjà')
        self.assertEqual(mail.outbox[-1].to, ['m0@exemple.org'])
        self.assertIn('Votre compte existe déjà', mail.outbox[-1].body)
        n = len(mail.outbox)
        r = self.client.post(reverse('login'), {'username': 'M0', 'password': 'Mamou-2026!'})
        self.assertRedirects(r, '/', fetch_redirect_response=False)             # connecté, sans code par e-mail
        self.assertEqual(len(mail.outbox), n)
        self.assertRedirects(self.client.get('/'), reverse('etu_accueil'))
        r = self.client.get(reverse('etu_accueil'))
        self.assertContains(r, 'Espace étudiant')
        self.assertNotContains(r, reverse('etudiants_liste'))
        # Tuiles du menu et recherche du bandeau : seulement les pages de l'espace étudiant
        self.assertContains(r, 'class="tuile-menu t-')
        self.assertContains(r, 'id="rf-catalogue"')
        titres = [f['t'] for f in r.context['fonctionnalites']]
        self.assertEqual(titres, ['Tableau de bord', 'Mes inscriptions', 'Mes notes', 'Emploi du temps', 'Mon compte'])
        for f in r.context['fonctionnalites']:
            self.assertEqual(self.client.get(f['u']).status_code, 200, f['u'])
        # Aucune page du personnel ni de l'espace enseignant
        self.assertRedirects(self.client.get(reverse('etudiants_liste')), reverse('etu_accueil'))
        for nom in ('notes_liste', 'emploi_du_temps', 'enseignants_liste', 'espace_enseignant'):
            self.assertIn(self.client.get(reverse(nom)).status_code, (302, 403), nom)
        # Mon compte : téléphone et e-mail sur la fiche ; nouvelle adresse = mot de passe, puis code à l'ancienne
        self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'm0.nouveau@exemple.org',
                                                 'telephone': '620 00 00 99', 'mot_de_passe': 'Mamou-2026!'})
        self.assertEqual(mail.outbox[-1].to, ['m0@exemple.org'])
        code = _re.search(r'\b(\d{6})\b', mail.outbox[-1].subject).group(1)
        self.e0.refresh_from_db()
        self.assertEqual((self.e0.email, self.e0.telephone), ('m0@exemple.org', '620 00 00 99'))
        self.client.post(reverse('mon_compte'), {'confirmer_email': '1', 'code': code})
        self.e0.refresh_from_db()
        self.assertEqual((self.e0.email, self.e0.telephone, self.e0.utilisateur.email),
                         ('m0.nouveau@exemple.org', '620 00 00 99', 'm0.nouveau@exemple.org'))
        # La scolarité bloque : plus de connexion
        self.connecter('scol')
        r = self.client.get(reverse('etudiant_fiche', args=[Inscription.objects.get(etudiant=self.e0).pk]))
        self.assertContains(r, 'Compte étudiant')
        self.client.post(reverse('etudiant_compte_action', args=[self.e0.pk]), {'action': 'bloquer', 'motif': 'Fraude'})
        self.e0.refresh_from_db()
        self.assertTrue(self.e0.compte_bloque)
        self.client.logout()
        r = self.client.post(reverse('login'), {'username': 'M0', 'password': 'Mamou-2026!'})
        # Même réponse qu'un mauvais mot de passe : rien ne dit que celui-ci est bon
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, 'bloqué')
        self.assertFalse('_auth_user_id' in self.client.session)
        self.connecter('scol')
        self.client.post(reverse('etudiant_compte_action', args=[self.e0.pk]), {'action': 'debloquer'})
        self.e0.refresh_from_db()
        self.assertFalse(self.e0.compte_bloque)

    def test_attestation_inscription_telechargee_une_seule_fois(self):
        from .models import Attestation
        self.creer_compte()
        self.client.post(reverse('login'), {'username': 'M0', 'password': 'Mamou-2026!'})
        insc = Inscription.objects.get(etudiant=self.e0, session=self.session)
        url = reverse('etu_attestation_inscription')
        # Préinscrit : pas encore d'attestation
        Etudiant.objects.filter(pk=self.e0.pk).update(preinscrit=True)
        self.assertContains(self.client.get(reverse('etu_inscriptions')), 'préinscrit(e)')
        self.assertRedirects(self.client.post(url), reverse('etu_inscriptions'), fetch_redirect_response=False)
        self.assertFalse(Attestation.objects.exists())
        Etudiant.objects.filter(pk=self.e0.pk).update(preinscrit=False)
        # Inscrit : un bouton, un seul téléchargement (PDF à garder), l'attestation est créée avec le n° suivant
        r = self.client.get(reverse('etu_inscriptions'))
        self.assertContains(r, 'Télécharger mon attestation')
        self.assertContains(r, 'une seule fois')
        self.assertEqual(self.client.get(url).status_code, 405)                        # POST seulement
        r = self.client.post(url)
        self.assertEqual((r['Content-Type'], r.content[:4]), ('application/pdf', b'%PDF'))
        self.assertIn('attachment;', r['Content-Disposition'])
        a = Attestation.objects.get()
        self.assertEqual((a.type, a.etudiant, a.session, a.licence, a.filiere),
                         (Attestation.INSCRIPTION, self.e0, insc.session, insc.licence, insc.filiere))
        self.assertIsNotNone(a.telechargee_par_etudiant_le)
        # Deuxième fois : refusé, il faut passer à la scolarité
        self.assertNotContains(self.client.get(reverse('etu_inscriptions')), 'carte-attestation')   # la carte disparaît
        r = self.client.post(url, follow=True)
        self.assertContains(r, 'Déjà téléchargée le')
        self.assertContains(r, 'adressez-vous au Service de la Scolarité')
        self.assertNotContains(r, 'Télécharger mon attestation')
        self.assertEqual(Attestation.objects.count(), 1)
        # La scolarité le voit dans sa liste, et peut toujours imprimer un autre exemplaire
        self.connecter('scol')
        self.assertContains(self.client.get(reverse('attestations_type', args=['inscription'])), "Par l'étudiant")
        self.assertEqual(self.client.get(reverse('attestation_pdf', args=[a.pk])).content[:4], b'%PDF')

    def test_attestation_deja_delivree_par_la_scolarite_pas_de_telechargement(self):
        """L'attestation de l'année déjà délivrée par la scolarité : pas d'option de téléchargement."""
        from .models import Attestation
        insc = Inscription.objects.get(etudiant=self.e0, session=self.session)
        faite = Attestation.objects.create(type=Attestation.INSCRIPTION, etudiant=self.e0, licence=insc.licence,
                                           session=insc.session, filiere=insc.filiere)
        self.creer_compte()
        self.client.post(reverse('login'), {'username': 'M0', 'password': 'Mamou-2026!'})
        self.assertNotContains(self.client.get(reverse('etu_inscriptions')), 'carte-attestation')   # pas de carte
        r = self.client.post(reverse('etu_attestation_inscription'), follow=True)
        self.assertRedirects(r, reverse('etu_inscriptions'))
        self.assertContains(r, f'Déjà délivrée par la scolarité le {faite.date_delivrance:%d/%m/%Y} (n° {faite.num_ref})')
        self.assertEqual(Attestation.objects.count(), 1)
        faite.refresh_from_db()
        self.assertIsNone(faite.telechargee_par_etudiant_le)

    def test_notes_provisoires_puis_definitives_et_releve_brouillon(self):
        import re as _re
        from .models import Deliberation, Note
        Note.objects.create(etudiant=self.e0, matiere=self.algo, moyenne=7, moyenne_deposee=True)
        n = Note.objects.get(etudiant=self.e0, matiere=self.algo)
        n.calculer()
        n.save()
        self.creer_compte()
        self.client.post(reverse('login'), {'username': 'M0', 'password': 'Mamou-2026!'})
        r = self.client.get(reverse('etu_notes'))
        self.assertContains(r, 'Algorithmique')
        self.assertContains(r, 'Notes provisoires')
        insc = Inscription.objects.get(etudiant=self.e0)
        r = self.client.get(reverse('etu_releve_brouillon', args=[insc.pk]))
        self.assertEqual((r['Content-Type'], r.content[:4]), ('application/pdf', b'%PDF'))
        # Le QR code mène à une page publique : « Ce relevé est un brouillon »
        from django.core import signing
        from .views_etudiant import SEL_BROUILLON
        jeton = signing.dumps({'e': self.e0.pk, 'i': insc.pk, 't': 0}, salt=SEL_BROUILLON, compress=True)
        anonyme = self.client_class()
        self.assertContains(anonyme.get(reverse('releve_brouillon', args=[jeton])), 'Ce relevé est un brouillon')
        # Après la délibération : définitives
        Deliberation.objects.create(filiere=self.info, session=self.session, semestre=self.s1)
        self.assertContains(self.client.get(reverse('etu_notes')), 'Délibéré : notes définitives')
        # Mes inscriptions, emploi du temps de la classe
        r = self.client.get(reverse('etu_inscriptions'))
        self.assertContains(r, self.session.annee)
        self.assertContains(r, 'carte-inscription')
        self.assertContains(r, f"{reverse('etu_notes')}?inscription={insc.pk}")
        self.assertContains(r, 'Notes définitives')
        r = self.client.get(reverse('etu_emploi'))
        self.assertContains(r, 'Algorithmique')
        # Pas délégué : pas de cours à valider
        self.assertEqual(self.client.get(reverse('etu_cours')).status_code, 403)
        self.assertNotContains(self.client.get(reverse('etu_accueil')), reverse('etu_cours'))
        # Délégué(e) : la tuile et la recherche proposent « Cours à valider »
        from .models import DelegueClasse
        DelegueClasse.objects.create(etudiant=self.e0, filiere_id=insc.filiere_id, licence_id=insc.licence_id,
                                     session_id=insc.session_id)
        r = self.client.get(reverse('etu_accueil'))
        self.assertContains(r, f'class="tuile-menu t-rouge" href="{reverse("etu_cours")}"')
        self.assertIn('Cours à valider', [f['t'] for f in r.context['fonctionnalites']])


class ApplicationTelephoneTests(TestCase):
    """GePed installable (PWA) : manifeste, service worker à la racine, page hors connexion ; pas de page gardée."""

    def test_manifeste_service_worker_et_hors_ligne(self):
        import json as _json
        r = self.client.get(reverse('manifeste'))
        self.assertEqual(r['Content-Type'], 'application/manifest+json; charset=utf-8')
        m = _json.loads(r.content)
        self.assertEqual((m['short_name'], m['start_url'], m['display']), ('GePed', '/', 'standalone'))
        self.assertIn('maskable', [i['purpose'] for i in m['icons']])
        r = self.client.get('/sw.js')
        self.assertEqual(r['Content-Type'], 'application/javascript; charset=utf-8')
        self.assertIn('no-cache', r['Cache-Control'])
        js = r.content.decode()
        self.assertIn("'/hors-ligne/'", js)
        # Seuls les fichiers du design sont gardés sur l'appareil
        self.assertEqual(js.count('c.put('), 1)
        self.assertIn("url.pathname.indexOf(STATIQUE) === 0", js)
        self.assertContains(self.client.get(reverse('hors_ligne')), 'Vous êtes hors connexion')
        r = self.client.get(reverse('login'))
        self.assertContains(r, 'rel="manifest"')
        self.assertContains(r, 'gped-app.js')
        self.assertContains(r, 'data-installer hidden')


class SallesBatimentsTests(TestCase):
    """Salles et bâtiments : gérés par la Direction des Études sur une même page, import Excel / CSV, exports."""
    setUpTestData = EnseignantsTests.__dict__['setUpTestData']
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    def test_gestion_par_la_direction_des_etudes(self):
        from .models import Batiment, Salle
        self.connecter('dge')
        self.assertEqual(self.client.get(reverse('salles')).status_code, 200)
        r = self.client.post(reverse('batiment_enregistrer'), {'nom': '  Bâtiment   A ', 'code': 'ba'})
        self.assertRedirects(r, reverse('salles'))
        a = Batiment.objects.get()
        self.assertEqual((a.nom, a.code), ('Bâtiment A', 'BA'))
        r = self.client.post(reverse('salle_enregistrer'), {'batiment': a.pk, 'nom': 'Salle 12', 'type': 'cours',
                                                            'capacite': 45, 'disponible': 'on'})
        self.assertRedirects(r, reverse('salles'))
        s = Salle.objects.get()
        # Même nom dans le même bâtiment : refusé, la fenêtre se rouvre avec l'erreur
        r = self.client.post(reverse('salle_enregistrer'), {'batiment': a.pk, 'nom': 'salle 12', 'type': 'cours',
                                                            'capacite': 30})
        self.assertContains(r, 'a déjà une salle de ce nom')
        self.assertEqual(r.context['ouvrir'], 'salle-nouvelle')
        r = self.client.post(reverse('salle_enregistrer', args=[s.pk]), {'batiment': a.pk, 'nom': 'Salle 12',
                                                                        'type': 'amphi', 'capacite': 120})
        s.refresh_from_db()
        self.assertEqual((s.type, s.capacite, s.disponible), ('amphi', 120, False))
        r = self.client.get(reverse('salles'))
        self.assertContains(r, 'Salle 12')
        self.assertContains(r, '1 salle')
        # Un bâtiment qui a des salles ne se supprime pas
        self.client.post(reverse('batiment_supprimer', args=[a.pk]))
        self.assertTrue(Batiment.objects.exists())
        self.client.post(reverse('salle_supprimer', args=[s.pk]))
        self.client.post(reverse('batiment_supprimer', args=[a.pk]))
        self.assertFalse(Batiment.objects.exists() or Salle.objects.exists())

    def test_import_et_exports(self):
        from .models import Batiment, Salle
        self.connecter('dge')
        lignes = [['Bâtiment', 'Salle', 'Capacité', 'Type', 'Équipements', 'Disponible'],
                  ['Bâtiment A', 'Salle 1', 40, 'Salle de cours', 'Vidéoprojecteur', 'oui'],
                  ['Bâtiment A', 'Amphi 1', 200, 'amphi', '', ''],
                  ['Bâtiment B', 'Labo chimie', '30', 'TP', '', 'non'],
                  ['Bâtiment B', 'Labo chimie', 30, '', '', ''],              # répétée
                  ['Bâtiment B', 'Salle 9', 'beaucoup', '', '', '']]           # capacité invalide
        r = self.client.post(reverse('salles_importer'), {'fichier': fichier_xlsx(lignes), 'simulation': 'on'})
        rapport = r.context['rapport']
        self.assertEqual((rapport.creees, rapport.nb_erreurs, rapport.batiments_crees), (3, 2, ['Bâtiment A', 'Bâtiment B']))
        self.assertFalse(Salle.objects.exists() or Batiment.objects.exists())      # simulation : rien d'enregistré
        r = self.client.post(reverse('salles_importer'), {'fichier': fichier_xlsx(lignes)})
        self.assertEqual(r.context['rapport'].creees, 3)
        self.assertEqual({(s.batiment.nom, s.nom, s.capacite, s.type, s.disponible) for s in Salle.objects.all()},
                         {('Bâtiment A', 'Salle 1', 40, 'cours', True), ('Bâtiment A', 'Amphi 1', 200, 'amphi', True),
                          ('Bâtiment B', 'Labo chimie', 30, 'labo', False)})
        # CSV : mise à jour d'une salle existante
        csv_ = SimpleUploadedFile('salles.csv', 'batiment;salle;capacite\nBâtiment A;Salle 1;55\n'.encode('utf-8'))
        r = self.client.post(reverse('salles_importer'), {'fichier': csv_})
        self.assertEqual(r.context['rapport'].mises_a_jour, 1)
        self.assertEqual(Salle.objects.get(nom='Salle 1').capacite, 55)
        # Filtres et exports
        r = self.client.get(reverse('salles'), {'capacite': 50})
        self.assertEqual({s.nom for s in r.context['salles']}, {'Salle 1', 'Amphi 1'})
        for params, type_ in (({'export': 'xlsx'}, 'spreadsheetml'), ({'export': 'csv'}, 'text/csv'),
                              ({'imprimer': 'pdf'}, 'application/pdf')):
            r = self.client.get(reverse('salles'), params)
            self.assertEqual(r.status_code, 200, params)
            self.assertIn(type_, r['Content-Type'], params)
        self.assertEqual(self.client.get(reverse('salles_modele')).status_code, 200)

    def test_droits(self):
        from .models import Batiment
        for login in ('dg',):                                         # consultation
            self.connecter(login)
            r = self.client.get(reverse('salles'))
            self.assertEqual(r.status_code, 200, login)
            self.assertNotContains(r, 'data-salle-nouvelle')
            self.assertEqual(self.client.post(reverse('batiment_enregistrer'), {'nom': 'X'}).status_code, 403, login)
            self.assertEqual(self.client.get(reverse('salles_importer')).status_code, 403, login)
        for login in ('info', 'dep', 'scol'):                         # pas d'accès (scolarité : retiré de son espace)
            self.connecter(login)
            self.assertEqual(self.client.get(reverse('salles')).status_code, 403, login)
        self.connecter('scol')
        self.assertNotContains(self.client.get(reverse('tableau_de_bord')), reverse('salles'))
        self.assertFalse(Batiment.objects.exists())


class EmploisDuTempsTests(TestCase):
    """Emploi du temps : semaine type, plusieurs enseignants, conflits signalés et forçables, vues et exports."""
    setUpTestData_base = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    @classmethod
    def setUpTestData(cls):
        import json  # noqa: F401
        from .models import Batiment, Enseignant, Matiere, Salle, Semestre
        EnseignantsTests.__dict__['setUpTestData'].__func__(cls)
        cls.s1 = Semestre.objects.create(nom='SEMESTRE 1', licence=cls.licence)
        cls.s2 = Semestre.objects.create(nom='SEMESTRE 2', licence=cls.licence)
        cls.s3 = Semestre.objects.create(nom='SEMESTRE 3', licence=cls.l2)

        def mat(nom, prog, sem, lic=None):
            return Matiere.objects.create(nom=nom, filiere=prog, semestre=sem, licence=lic or cls.licence,
                                          session=cls.session, credit=6)
        cls.algo, cls.maths = mat('Algorithmique', cls.info, cls.s1), mat('Mathématiques', cls.info, cls.s1)
        cls.beton = mat('Béton armé', cls.gc, cls.s1)
        cls.physique = mat('Physique', cls.info, cls.s2)
        bat = Batiment.objects.create(nom='Bâtiment A', code='BA')
        cls.petite = Salle.objects.create(batiment=bat, nom='Salle 1', capacite=1)
        cls.grande = Salle.objects.create(batiment=bat, nom='Amphi', capacite=100, type='amphi')
        cls.ens = []
        for k, (login, dep) in enumerate([('ens1', cls.info), ('ens2', cls.gc)]):
            u = User.objects.create_user(login, password='x', email=f'{login}@t.local')
            cls.ens.append(Enseignant.objects.create(utilisateur=u, prenom='Prof', nom=login.upper(),
                                                     email=f'{login}@t.local', departement=dep))

    def poster(self, corps, pk=None):
        import json
        url = reverse('seance_enregistrer', args=[pk]) if pk else reverse('seance_enregistrer')
        return self.client.post(url, json.dumps(corps), content_type='application/json')

    def cours(self, matiere, jour=1, debut=480, fin=600, salle=None, enseignants=(), **extra):
        return {'matiere': matiere.pk, 'type': 'CM', 'jour': jour, 'debut': debut, 'fin': fin,
                'salle': salle.pk if salle else None, 'enseignants': [e.pk for e in enseignants], **extra}

    def test_composer_avec_conflits_forcables(self):
        from .models import Seance
        self.connecter('dge')
        # Plusieurs enseignants pour un même cours
        r = self.poster(self.cours(self.algo, salle=self.grande, enseignants=self.ens))
        self.assertEqual(r.status_code, 200, r.content)
        s = Seance.objects.get()
        self.assertEqual({e.pk for e in s.enseignants.all()}, {e.pk for e in self.ens})
        self.assertFalse(s.conflit_force)
        # Enseignant déjà pris (autre classe, même période) : 409, puis « Enregistrer quand même »
        r = self.poster(self.cours(self.beton, debut=540, fin=660, enseignants=[self.ens[0]]))
        self.assertEqual(r.status_code, 409)
        self.assertIn('ENS1 est déjà pris', ' '.join(r.json()['conflits']))
        r = self.poster(self.cours(self.beton, debut=540, fin=660, enseignants=[self.ens[0]], forcer=True))
        self.assertEqual(r.status_code, 200)
        force = Seance.objects.get(matiere=self.beton)
        self.assertTrue(force.conflit_force)
        self.assertEqual(force.force_par.username, 'dge')
        self.assertTrue(r.json()['seance']['conflits'])                    # reste en rouge clair
        # Même classe au même moment ; salle déjà prise ; salle trop petite
        r = self.poster(self.cours(self.maths, debut=570, fin=630))
        self.assertIn('La classe a déjà', ' '.join(r.json()['conflits']))
        r = self.poster(self.cours(self.beton, jour=2, salle=self.petite))      # 1 inscrit, 1 place : assez grande
        self.assertEqual(r.status_code, 200)
        r = self.poster(self.cours(self.maths, jour=2, debut=540, fin=600, salle=self.petite))
        self.assertIn('La salle Salle 1 est déjà prise', ' '.join(r.json()['conflits']))
        r = self.poster(self.cours(self.maths, jour=3, salle=self.petite))
        self.assertIn('1 places pour 2 inscrits', ' '.join(r.json()['conflits']))
        # Autre période (semestre pair) : pas de conflit d'enseignant
        r = self.poster(self.cours(self.physique, enseignants=[self.ens[0]], salle=self.grande))
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()['seance']['type_court'], 'CM')
        # Type « CM, TD et TP » (tout)
        r = self.poster(self.cours(self.physique, jour=6, type='TOUT'))
        self.assertEqual((r.status_code, r.json()['seance']['type_court']), (200, 'CM·TD·TP'))
        # Déplacer (autre jour) et étirer
        r = self.poster(self.cours(self.algo, jour=4, debut=420, fin=720, salle=self.grande, enseignants=self.ens), pk=s.pk)
        self.assertEqual(r.status_code, 200)
        s.refresh_from_db()
        self.assertEqual((s.jour, s.debut, s.fin), (4, 420, 720))
        # Horaires hors grille ou hors demi-heure : refusés
        for debut, fin in ((400, 480), (425, 480), (1290, 1350), (600, 600)):
            self.assertEqual(self.poster(self.cours(self.algo, debut=debut, fin=fin)).status_code, 400, (debut, fin))
        # Suppression
        self.client.post(reverse('seance_supprimer', args=[s.pk]))
        self.assertFalse(Seance.objects.filter(pk=s.pk).exists())

    def test_vues_exports_et_droits(self):
        from .models import Seance
        self.connecter('dge')
        self.poster(self.cours(self.algo, salle=self.grande, enseignants=[self.ens[0]]))
        classe = {'vue': 'classe', 'session': self.session.pk, 'programme': self.info.pk, 'licence': self.licence.pk,
                  'semestre': self.s1.pk}
        r = self.client.get(reverse('emploi_du_temps'), classe)
        self.assertTrue(r.context['donnees']['modifiable'])
        self.assertEqual([m['nom'] for m in r.context['donnees']['matieres']], ['Algorithmique', 'Mathématiques'])
        self.assertEqual(r.context['donnees']['effectif'], 2)
        noms = [e['nom'] for e in r.context['donnees']['enseignants']]
        self.assertEqual(len(noms), 2)
        for params in ({'imprimer': 'pdf'}, {'export': 'xlsx'}):
            r = self.client.get(reverse('emploi_du_temps'), {**classe, **params})
            self.assertEqual(r.status_code, 200, params)
        self.assertEqual(len(self.client.get(reverse('emploi_donnees'), classe).json()['seances']), 1)
        # Vues enseignant et salle (consultation), pour la scolarité
        self.connecter('scol')
        for vue, cle, obj in (('enseignant', 'enseignant', self.ens[0]), ('salle', 'salle', self.grande)):
            r = self.client.get(reverse('emploi_du_temps'), {'vue': vue, 'session': self.session.pk, cle: obj.pk,
                                                             'periode': 'impair'})
            self.assertEqual(len(r.context['donnees']['seances']), 1, vue)
            self.assertFalse(r.context['donnees']['modifiable'])
            r = self.client.get(reverse('emploi_du_temps'), {'vue': vue, 'session': self.session.pk, cle: obj.pk,
                                                             'periode': 'pair'})
            self.assertEqual(len(r.context['donnees']['seances']), 0, vue)
        self.assertFalse(self.client.get(reverse('emploi_du_temps'), classe).context['donnees']['modifiable'])
        # Composer : la Direction des Études seulement
        nb = Seance.objects.count()
        for login in ('scol', 'dg', 'info'):
            self.connecter(login)
            self.assertEqual(self.poster(self.cours(self.maths, jour=5)).status_code, 403, login)
        self.assertEqual(Seance.objects.count(), nb)
        # Le directeur de programme voit l'emploi du temps de son programme, pas celui d'un autre
        self.connecter('info')
        self.assertEqual(len(self.client.get(reverse('emploi_du_temps'), classe).context['donnees']['seances']), 1)
        autre = {**classe, 'programme': self.gc.pk}                     # un seul programme : ramené au sien
        self.assertEqual(self.client.get(reverse('emploi_du_temps'), autre).context['sel']['programme'], self.info)
        # Programme sans matière dans la session choisie : on explique et on propose les sessions qui en ont
        self.connecter('dge')
        vide = Session.objects.create(annee='2030-2031')
        r = self.client.get(reverse('emploi_du_temps'), {'vue': 'classe', 'session': vide.pk, 'programme': self.info.pk})
        self.assertContains(r, 'aucune matière en <strong>2030-2031</strong>')
        self.assertContains(r, f'session={self.session.pk}&amp;programme={self.info.pk}')
        self.connecter('sans_service')
        self.assertEqual(self.client.get(reverse('emploi_du_temps')).status_code, 403)


class EmploisParDepartementTests(EmploisDuTempsTests):
    """Vue « département » : toutes les classes des programmes d'un département (ou de tous), empilées."""
    test_composer_avec_conflits_forcables = None
    test_vues_exports_et_droits = None

    def test_vue_departement(self):
        from .emplois import nom_court
        self.connecter('dge')
        self.poster(self.cours(self.algo, salle=self.grande, enseignants=self.ens))
        self.poster(self.cours(self.beton, jour=2, enseignants=[self.ens[1]]))
        self.poster(self.cours(self.physique, jour=3))                         # semestre pair : autre période
        base = {'vue': 'departement', 'session': self.session.pk, 'periode': 'impair'}
        r = self.client.get(reverse('emploi_du_temps'), base)
        self.assertEqual([g['departement'] for g in r.context['groupes']], [self.gc, self.info])
        self.assertEqual(r.context['nb_classes'], 2)
        self.assertContains(r, 'P. ENS1, P. ENS2')                              # noms abrégés, bien visibles
        self.assertContains(r, 'Prof ENS1')                                      # nom complet dans l'infobulle
        r = self.client.get(reverse('emploi_du_temps'), {**base, 'departement': self.info.pk})
        classes = [c for g in r.context['groupes'] for c in g['classes']]
        self.assertEqual([(c['programme'], c['semestre'], len(c['analyses'])) for c in classes],
                         [(self.info, self.s1, 1)])
        r = self.client.get(reverse('emploi_du_temps'), {**base, 'periode': 'pair', 'departement': self.info.pk})
        self.assertEqual([c['semestre'] for g in r.context['groupes'] for c in g['classes']], [self.s2])
        for params, type_ in (({'imprimer': 'pdf'}, 'application/pdf'), ({'export': 'xlsx'}, 'spreadsheetml')):
            r = self.client.get(reverse('emploi_du_temps'), {**base, **params})
            self.assertEqual(r.status_code, 200, params)
            self.assertIn(type_, r['Content-Type'])
        # Un directeur de programme ne voit que son département
        self.connecter('info')
        r = self.client.get(reverse('emploi_du_temps'), base)
        self.assertEqual([g['departement'] for g in r.context['groupes']], [self.info])
        self.assertEqual(nom_court(type('E', (), {'prenom': 'Sékou  Oumar', 'nom': 'DIALLO'})), 'S.-O. DIALLO')


class HeuresEnseignantsTests(EmploisDuTempsTests):
    """Heures des enseignants d'après l'emploi du temps : total par semaine, heures supplémentaires au-delà du seuil."""
    test_composer_avec_conflits_forcables = None
    test_vues_exports_et_droits = None

    def test_heures_et_heures_supplementaires(self):
        import openpyxl
        from .views_emplois import fmt_heures
        e1, e2 = self.ens
        self.connecter('dge')
        self.poster(self.cours(self.algo, debut=480, fin=600, enseignants=[e1]))                     # 2 h
        self.poster(self.cours(self.beton, jour=2, debut=480, fin=600, enseignants=[e1, e2]))        # 2 h chacun
        self.poster(self.cours(self.maths, jour=3, debut=840, fin=1020, enseignants=[e1], type='TP'))  # 3 h
        self.poster(self.cours(self.physique, jour=4, enseignants=[e1]))     # semestre pair : autre période
        base = {'vue': 'heures', 'session': self.session.pk, 'periode': 'impair'}
        r = self.client.get(reverse('emploi_du_temps'), {**base, 'seuil': '5'})
        lignes = r.context['heures']
        self.assertEqual([(l['enseignant'], l['total'], l['sup']) for l in lignes], [(e1, 7, 2), (e2, 2, 0)])
        self.assertEqual([x['matiere'] for x in lignes[0]['lignes']], ['Algorithmique', 'Béton armé', 'Mathématiques'])
        self.assertContains(r, '+ 2 h')
        self.assertEqual(r.context['nb_sup'], 1)
        self.assertEqual((fmt_heures(4.5), fmt_heures(6)), ('4 h 30', '6 h'))
        # Sans seuil : pas d'heures supplémentaires ; filtre par département
        r = self.client.get(reverse('emploi_du_temps'), base)
        self.assertEqual([l['sup'] for l in r.context['heures']], [0, 0])
        r = self.client.get(reverse('emploi_du_temps'), {**base, 'departement': self.gc.pk})
        self.assertEqual([l['enseignant'] for l in r.context['heures']], [e2])
        # Impression et export : détail (matières puis total) et résumé (total seulement)
        for fmt in ('detail', 'resume'):
            r = self.client.get(reverse('emploi_du_temps'), {**base, 'seuil': 5, 'format': fmt, 'imprimer': 'pdf'})
            self.assertEqual(r['Content-Type'], 'application/pdf', fmt)
            r = self.client.get(reverse('emploi_du_temps'), {**base, 'seuil': 5, 'format': fmt, 'export': 'xlsx'})
            ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
            valeurs = [[c for c in ligne] for ligne in ws.iter_rows(min_row=3, values_only=True)]
            if fmt == 'resume':
                self.assertEqual([(v[1], v[5], v[6]) for v in valeurs], [('Prof ENS1', 7, 2), ('Prof ENS2', 2, None)])
            else:
                totaux = [(v[0], v[7], v[8]) for v in valeurs if str(v[0]).startswith('Total')]
                self.assertEqual(totaux, [('Total Prof ENS1', 7, 2), ('Total Prof ENS2', 2, None)])
                self.assertEqual(len(valeurs), 3 + 1 + 1 + 1)        # 3 matières + total, 1 matière + total
        # Un directeur de programme : les enseignants de son département seulement
        self.connecter('info')
        r = self.client.get(reverse('emploi_du_temps'), base)
        self.assertEqual([l['enseignant'] for l in r.context['heures']], [e1])


class SecuriteTests(TestCase):
    """Corrections de l'audit de sécurité du 13/12/2026."""
    setUpTestData = GpedTests.__dict__['setUpTestData']
    connecter = GpedTests.connecter

    # --- Export des listes d'étudiants : scolarité, Direction, départements, programmes
    def test_export_reserve(self):
        url = reverse('etudiants_export') + '?format=csv'
        self.connecter('dep')                                    # autre service (ni direction, ni département)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.get(reverse('etudiants_export') + '?format=pdf').status_code, 403)
        self.assertNotContains(self.client.get(reverse('etudiants_liste')), 'data-export=')
        for login in ('scol', 'info'):
            self.connecter(login)
            self.assertEqual(self.client.get(url).status_code, 200, login)
            self.assertContains(self.client.get(reverse('etudiants_liste')), 'data-export=')
        Service.objects.filter(pk=self.dep.pk).update(nom='Direction Générale des Études')
        self.connecter('dep')
        self.assertEqual(self.client.get(url).status_code, 200)

    # --- Formules neutralisées dans les exports
    def test_exports_sans_formule(self):
        from .tableur import cellule_csv, texte_sur
        self.assertEqual(texte_sur('=HYPERLINK("http://x")'), '\'=HYPERLINK("http://x")')
        self.assertEqual(texte_sur('+224 620'), '+224 620')
        self.assertEqual(cellule_csv('@SUM(A1)'), "'@SUM(A1)")
        self.assertEqual(cellule_csv('-3,5'), '-3,5')            # un nombre négatif : laissé tel quel
        self.assertEqual(cellule_csv('+224 628 00 00 00'), '+224 628 00 00 00')
        self.assertEqual(cellule_csv('=cmd|"/c calc"!A1'), '\'=cmd|"/c calc"!A1')
        Etudiant.objects.filter(matricule='M0').update(adresse='=HYPERLINK("http://pirate.example","x")')
        self.connecter('scol')
        r = self.client.get(reverse('etudiants_export'), {'format': 'xlsx'})
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        adresses = [c.value for c in next(ws.iter_cols(min_col=[c.value for c in ws[1]].index('Adresse') + 1,
                                                       max_col=[c.value for c in ws[1]].index('Adresse') + 1))]
        cellules = [c for c in ws.iter_rows() for c in c if c.data_type == 'f']
        self.assertEqual(cellules, [])
        self.assertIn('\'=HYPERLINK("http://pirate.example","x")', adresses)
        r = self.client.get(reverse('etudiants_export'), {'format': 'csv'})
        contenu = b''.join(r.streaming_content).decode('utf-8-sig')
        self.assertIn(';\'=HYPERLINK(', contenu.replace('"', ''))

    # --- Changement d'e-mail : mot de passe, puis code envoyé à l'ancienne adresse
    def test_changement_email_mot_de_passe_et_code(self):
        from django.core import mail
        Personnel.objects.filter(utilisateur__username='info').update(email='info@exemple.org')
        User.objects.filter(username='info').update(email='info@exemple.org')
        self.connecter('info')
        base = {'coordonnees': '1', 'email': 'nouveau@exemple.org', 'telephone': '2'}
        r = self.client.post(reverse('mon_compte'), base)
        self.assertIn('mot_de_passe', r.context['form_coord'].errors)
        r = self.client.post(reverse('mon_compte'), {**base, 'mot_de_passe': 'faux'})
        self.assertIn('mot_de_passe', r.context['form_coord'].errors)
        self.assertEqual(len(mail.outbox), 0)
        self.client.post(reverse('mon_compte'), {**base, 'mot_de_passe': 'x'})
        self.assertEqual(mail.outbox[-1].to, ['info@exemple.org'])            # l'ANCIENNE adresse
        self.assertIn('nouveau@exemple.org', mail.outbox[-1].body)
        code = re.search(r'\b(\d{6})\b', mail.outbox[-1].subject).group(1)
        p = Personnel.objects.get(utilisateur__username='info')
        self.assertEqual((p.email, p.telephone), ('info@exemple.org', '2'))   # téléphone tout de suite, e-mail non
        self.assertContains(self.client.get(reverse('mon_compte')), 'Confirmer la nouvelle adresse')
        faux = '000000' if code != '000000' else '111111'
        self.client.post(reverse('mon_compte'), {'confirmer_email': '1', 'code': faux})
        p.refresh_from_db()
        self.assertEqual(p.email, 'info@exemple.org')
        self.client.post(reverse('mon_compte'), {'confirmer_email': '1', 'code': code})
        p.refresh_from_db()
        self.assertEqual((p.email, p.utilisateur.email), ('nouveau@exemple.org', 'nouveau@exemple.org'))
        self.assertNotContains(self.client.get(reverse('mon_compte')), 'Confirmer la nouvelle adresse')
        # 5 codes faux : la demande tombe
        self.client.post(reverse('mon_compte'), {**base, 'email': 'troisieme@exemple.org', 'mot_de_passe': 'x'})
        for _ in range(5):
            self.client.post(reverse('mon_compte'), {'confirmer_email': '1', 'code': faux})
        self.assertNotIn('changement_email', self.client.session)
        p.refresh_from_db()
        self.assertEqual(p.email, 'nouveau@exemple.org')

    # --- Mon compte : pas de faux succès, et la page ne saute plus au formulaire du mot de passe
    def test_mon_compte_coordonnees_sans_changement(self):
        self.connecter('info')
        r = self.client.get(reverse('mon_compte'))
        self.assertNotIn('autofocus', r.content.decode())
        self.assertContains(r, 'id="bloc-mdp-email"')
        r = self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'INFO@t.local', 'telephone': ' 2 '},
                             follow=True)
        self.assertContains(r, 'Aucune modification')
        self.assertNotContains(r, 'ont été mises à jour')
        self.assertNotContains(r, 'téléphone a été mis à jour')
        r = self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'info@t.local', 'telephone': '3'},
                             follow=True)
        self.assertContains(r, 'Votre numéro de téléphone a été mis à jour.')
        self.assertEqual(Personnel.objects.get(utilisateur__username='info').telephone, '3')
        # Nouvelle adresse sans mot de passe : l'erreur reste visible dans les coordonnées
        r = self.client.post(reverse('mon_compte'), {'coordonnees': '1', 'email': 'autre@exemple.org', 'telephone': '3'})
        html = r.content.decode()
        bloc = html.split('id="bloc-mdp-email"', 1)[1].split('</div>', 1)[0]
        self.assertNotIn('hidden', bloc)
        self.assertIn("Saisissez votre mot de passe actuel", html)

    # --- Retours après une action : jamais vers un autre site
    def test_redirections_internes_seulement(self):
        self.connecter('scol')
        e = Etudiant.objects.get(matricule='M0')
        for suivant in ('https://pirate.example/', '//pirate.example/', '/\\pirate.example/'):
            r = self.client.post(reverse('etudiant_compte_action', args=[e.pk]), {'action': 'debloquer',
                                                                                  'suivant': suivant})
            self.assertEqual(r['Location'], reverse('etudiants_liste'), suivant)
        r = self.client.post(reverse('etudiant_compte_action', args=[e.pk]), {'action': 'debloquer',
                                                                              'suivant': '/etudiants/?page=2'})
        self.assertEqual(r['Location'], '/etudiants/?page=2')

    # --- Directeur de Master : seulement les comptes des étudiants de ses Masters
    def test_blocage_compte_par_directeur_de_master(self):
        master = Service.objects.create(nom='MASTER EN ENERGIE', code='M03', programme=True, cycle='Master')
        m1 = Licence.objects.create(nom='MASTER 1')
        u = User.objects.create_user('directeur', password='x')
        p = Personnel.objects.create(utilisateur=u, prenom='Awa', nom='Bah', telephone='901', email='dir@t.local',
                                     fonc='Directeur du Master', chef=True)
        p.service.add(master)
        etu = Etudiant.objects.create(matricule='MM1', prenom='Ali', nom='SOW', email='mm1@t.local')
        Inscription.objects.create(etudiant=etu, session=self.session, licence=m1, filiere=master, cycle='Master')
        licence = Etudiant.objects.get(matricule='M0')
        self.connecter('directeur')
        url = lambda e: reverse('etudiant_compte_action', args=[e.pk])
        self.assertEqual(self.client.post(url(licence), {'action': 'bloquer', 'motif': 'x'}).status_code, 404)
        self.client.post(url(etu), {'action': 'bloquer', 'motif': 'Essai'})
        licence.refresh_from_db()
        etu.refresh_from_db()
        self.assertEqual((licence.compte_bloque, etu.compte_bloque), (False, True))

    # --- QR code d'un relevé brouillon : 30 jours
    def test_releve_brouillon_expire(self):
        import time
        from unittest import mock
        from django.core import signing
        from .views_etudiant import SEL_BROUILLON, VALIDITE_BROUILLON
        e = Etudiant.objects.get(matricule='M0')
        jeton = signing.dumps({'e': e.pk, 'i': 0, 't': int(time.time())}, salt=SEL_BROUILLON, compress=True)
        r = self.client.get(reverse('releve_brouillon', args=[jeton]))
        self.assertContains(r, 'Ce relevé est un brouillon')
        self.assertContains(r, 'N0')
        plus_tard = time.time() + VALIDITE_BROUILLON + 60
        with mock.patch('django.core.signing.time.time', return_value=plus_tard):
            r = self.client.get(reverse('releve_brouillon', args=[jeton]))
        self.assertContains(r, 'Ce QR code a expiré')
        self.assertNotContains(r, 'N0')

    # --- Démonstration : jamais hors développement, aucun mot de passe dans le code
    def test_gped_demo_refuse_hors_developpement(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command('gped_demo', '--etudiants', '1')
        from .management.commands import gped_demo
        self.assertFalse(hasattr(gped_demo, 'MOT_DE_PASSE_DEMO'))

    # --- DEBUG : désactivé tant que GPED_DEBUG=1 n'est pas écrit
    def test_debug_desactive_par_defaut(self):
        # Sans GPED_DEBUG : production (site Passenger, migrate, gped_demo…), sauf runserver et test sur le poste
        import subprocess
        import sys
        racine = pathlib_path(__file__).resolve().parent.parent
        if (racine / '.env').exists():
            self.skipTest('.env présent : il fixe GPED_DEBUG')
        env = {k: v for k, v in os.environ.items() if k != 'GPED_DEBUG'}
        for commande, attendu in (('passenger', 'False True'), ('migrate', 'False True'), ('gped_demo', 'False True'),
                                  ('runserver', 'True None'), ('test', 'True None')):
            code = (f"import sys; sys.argv=['manage.py', '{commande}'];"
                    "import config.settings as s; print(s.DEBUG, getattr(s, 'SECURE_SSL_REDIRECT', None))")
            sortie = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, env=env,
                                    cwd=str(racine))
            self.assertEqual(sortie.stdout.strip(), attendu, f'{commande} : {sortie.stderr}')
