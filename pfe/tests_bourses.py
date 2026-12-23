"""Problèmes de bourses : page publique (INE + matricule) et suivi par la scolarité (données fictives)."""
import datetime
import io

import openpyxl
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from .models import Etudiant, Inscription, Licence, Personnel, ReglageBourses, Service, Session, SignalementBourse


class BoursesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        session = Session.objects.create(annee='2026-2027', en_cours=True)
        l1 = Licence.objects.create(nom='1ère Année')
        tc = Service.objects.create(nom='TRONC COMMUN', code='TC', programme=True, cycle='Licence')
        scol = Service.objects.create(nom='Scolarité', code='SCOL')
        cls.agent = User.objects.create_user('scol', password='x')
        p = Personnel.objects.create(utilisateur=cls.agent, prenom='Agent', nom='SCOL', telephone='1',
                                     email='s@t.local', fonc='Agent')
        p.service.add(scol)
        cls.autre = User.objects.create_user('autre', password='x')
        cls.etu = Etudiant.objects.create(matricule='2699000017', ine='EXFA0101070001', prenom='Fatoumata',
                                          nom='EXEMPLE', sexe='F', email='f@t.local', pvbac='12345',
                                          annee_obtention_bac='2025', boursier='boursier')
        Inscription.objects.create(etudiant=cls.etu, session=session, licence=l1, filiere=tc, cycle='Licence')

    def setUp(self):
        cache.clear()

    def envoyer(self, **kw):
        donnees = {'ine': 'exfa 0101070001', 'matricule': '2699000017', 'probleme': 'non_admissible',
                   'telephone': '+224 620 00 00 01', 'biometrie': 'oui', 'message_recu': 'oui',
                   'message_texte': 'Non admissible', 'description': ''}
        donnees.update(kw)
        return self.client.post(reverse('bourse_signaler'), donnees)

    def test_signalement_public(self):
        r = self.client.get(reverse('bourse_signaler'))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'Changement de numéro de téléphone')
        self.assertContains(r, 'Inscription non validée')
        self.assertNotContains(r, reverse('diplome_verifier'))      # pas de lien « Vérifier un diplôme »

        r = self.envoyer(matricule='2699000025')                     # matricule d'un autre : refusé
        self.assertContains(r, 'ne correspondent à aucun étudiant')
        self.assertFalse(SignalementBourse.objects.exists())

        r = self.envoyer(message_texte='')                           # « Oui » sans le message
        self.assertContains(r, 'Écrivez le message que vous avez reçu')
        r = self.envoyer(probleme='changement_telephone')           # sans le nouveau numéro
        self.assertContains(r, 'le nouveau')
        r = self.envoyer(telephone='12345')
        self.assertContains(r, '9 chiffres')
        self.assertFalse(SignalementBourse.objects.exists())

        r = self.envoyer()
        self.assertContains(r, 'Demande enregistrée')
        s = SignalementBourse.objects.get()
        self.assertEqual((s.etudiant, s.telephone, s.message_recu, s.message_texte),
                         (self.etu, '620000001', True, 'Non admissible'))

        # deuxième demande, même incomplète : refusée avec le message « en cours de traitement »
        r = self.envoyer(probleme='changement_telephone', nouveau_telephone='', message_recu='non')
        self.assertContains(r, 'Votre demande est prise en compte')
        self.assertContains(r, 'en cours de traitement')
        self.assertNotContains(r, 'Envoyer mon signalement')
        s = SignalementBourse.objects.get()                          # une seule demande ouverte par étudiant
        self.assertEqual(s.probleme, 'non_admissible')

        s.statut = SignalementBourse.REGLE
        s.save()
        self.envoyer()
        self.assertEqual(SignalementBourse.objects.count(), 2)       # réglé : un nouvel envoi en ouvre un autre

    def test_inscrit_deux_fois_au_meme_niveau(self):
        avant = Session.objects.create(annee='2025-2026')
        Inscription.objects.create(etudiant=self.etu, session=avant, licence=Licence.objects.get(nom='1ère Année'),
                                   filiere=Service.objects.get(code='TC'), cycle='Licence')
        r = self.envoyer()
        self.assertContains(r, 'Vous ne pouvez pas bénéficier de la bourse')
        self.assertContains(r, 'inscrite <strong>2 fois au même niveau (1ère Année)')
        self.assertContains(r, '2025-2026')
        self.assertNotContains(r, 'Envoyer mon signalement')
        self.assertFalse(SignalementBourse.objects.exists())          # rien n'est enregistré
        r = self.envoyer(telephone='12345')                           # même avec un formulaire incomplet
        self.assertContains(r, 'Vous ne pouvez pas bénéficier de la bourse')

    def test_matricule_avec_lettres(self):
        e = Etudiant.objects.create(matricule='27L05', ine='EXMA0202070002', prenom='Mamadou', nom='EXEMPLE',
                                    email='m@t.local')
        r = self.envoyer(ine='EXMA0202070002', matricule=' 27l05 ')
        self.assertContains(r, 'Demande enregistrée')
        self.assertEqual(SignalementBourse.objects.get().etudiant, e)
        self.assertNotContains(self.client.get(reverse('bourse_signaler')), 'inputmode="numeric"')

    def test_trop_d_essais(self):
        for _ in range(10):
            self.envoyer(matricule='2699000025')
        r = self.envoyer()
        self.assertContains(r, 'réessayez dans')
        self.assertFalse(SignalementBourse.objects.exists())

    def test_fermer_et_rouvrir_le_lien(self):
        self.client.force_login(self.autre)                           # hors scolarité : refusé
        self.client.post(reverse('bourses_liste'), {'lien': 'fermer'})
        self.assertTrue(ReglageBourses.actuel().lien_ouvert)

        self.client.force_login(self.agent)
        r = self.client.post(reverse('bourses_liste'), {'lien': 'fermer'}, follow=True)
        self.assertContains(r, 'Le lien public est fermé')
        self.assertContains(r, 'Ouvrir le lien')
        self.assertFalse(ReglageBourses.actuel().lien_ouvert)
        self.client.logout()

        r = self.client.get(reverse('bourse_signaler'))
        self.assertContains(r, 'Les demandes sont fermées')
        self.assertNotContains(r, 'Envoyer mon signalement')
        r = self.envoyer()                                            # un envoi direct est ignoré
        self.assertContains(r, 'Les demandes sont fermées')
        self.assertFalse(SignalementBourse.objects.exists())

        self.client.force_login(self.agent)
        r = self.client.post(reverse('bourses_liste'), {'lien': 'ouvrir'}, follow=True)
        self.assertContains(r, 'Fermer le lien')
        self.client.logout()
        self.assertContains(self.envoyer(), 'Demande enregistrée')

    def test_liste_suivi_et_export(self):
        self.envoyer(probleme='a_payer', message_texte='A PAYER', description='Rien reçu sur Orange Money.')
        self.client.force_login(self.autre)
        self.assertEqual(self.client.get(reverse('bourses_liste')).status_code, 403)

        self.client.force_login(self.agent)
        r = self.client.get(reverse('bourses_liste'))
        self.assertContains(r, 'Fatoumata EXEMPLE')
        self.assertContains(r, 'A PAYER')
        self.assertContains(r, reverse('bourse_signaler'))
        self.assertContains(self.client.get(reverse('bourses_liste'), {'message': 'non'}), 'Aucun signalement')

        s = SignalementBourse.objects.get()
        r = self.client.post(reverse('bourses_liste'), {'signalement': s.pk, 'statut': 'en_cours',
                                                        'note': 'Transmis au ministère'})
        self.assertEqual(r.status_code, 302)
        s.refresh_from_db()
        self.assertEqual((s.statut, s.note_scolarite, s.traite_par), ('en_cours', 'Transmis au ministère',
                                                                      self.agent))

        r = self.client.get(reverse('bourses_liste'), {'export': 'xlsx'})           # sans date : refusé
        self.assertEqual(r.status_code, 302)
        r = self.client.get(reverse('bourses_liste'), {'export': 'xlsx', 'jour': s.date_demande.isoformat()})
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        self.assertEqual([c.value for c in ws[5]],
                         ['N°', 'Prénoms', 'Nom', 'INE', 'Matricule', 'Niveau', 'Programme', 'Boursier',
                          'Biométrie', 'PV Bac', 'Session', 'Téléphone', 'Observation'])
        ligne = [c.value for c in ws[6]]
        self.assertEqual(ligne[:12], [1, 'FATOUMATA', 'EXEMPLE', 'EXFA0101070001', '2699000017', '1ère Année',
                                      'TRONC COMMUN', 'OUI', 'OUI', '12345', '2025', '620000001'])
        self.assertIn('Message « A PAYER »', ligne[12])
        self.assertIn('Orange Money', ligne[12])

    def test_lecture_des_observations(self):
        from .bourses import lire_observation
        self.assertEqual(lire_observation('Message "Non admissible"'), ('non_admissible', 'Non admissible', []))
        self.assertEqual(lire_observation('Changement de numéro Tél;  627000011 en 613000022 ; Message "A PAYER" '
                                          'mais rien réçu'),
                         ('changement_telephone', 'A PAYER', ['627000011', '613000022']))
        self.assertEqual(lire_observation('Message "Non admissible" avec changement de num tel 622000033 en '
                                          '629000044')[0], 'changement_telephone')
        self.assertEqual(lire_observation('Problème activation')[0], 'activation')
        self.assertEqual(lire_observation('Enrôlée ;  inscription validé aujourdhui')[0], 'inscription')
        self.assertEqual(lire_observation('Lien et SMS non réçus')[0], 'rien_recu')

    def test_import_des_demandes_deja_recues(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .bourses import classeur
        wb = openpyxl.load_workbook(io.BytesIO(classeur([])))             # le modèle : en-tête de l'IST, ligne 5
        ws = wb.active
        ws.append([1, 'FATOUMATA', 'EXEMPLE', 'EXFA0101070001', 2699000017, '1ereA', 'CPC', 'OUI', 'OUI', 12345, 2025,
                   627000001, 'Changement de numéro Tél; 627000001 en 613000002 ; Message "A PAYER" mais rien reçu'])
        ws.append([2, 'INCONNU', 'EXEMPLE', 'EXIN0101070009', 2699000099, '1ereA', 'CPC', 'OUI', 'OUI', 1, 2025,
                   620000009, 'Message "Non admissible"'])
        flux = io.BytesIO()
        wb.save(flux)
        fichier = lambda: SimpleUploadedFile('IST_Probleme_Bourses_exemple.xlsx', flux.getvalue())

        self.client.force_login(self.agent)
        self.assertEqual(self.client.get(reverse('bourses_importer'), {'modele': 1}).status_code, 200)
        r = self.client.post(reverse('bourses_importer'), {'fichier': fichier(), 'jour': ''})
        self.assertContains(r, 'Indiquez la date des demandes')
        r = self.client.post(reverse('bourses_importer'), {'fichier': fichier(), 'jour': '2099-01-01'})
        self.assertContains(r, 'dans le futur')
        r = self.client.post(reverse('bourses_importer'), {'fichier': fichier(), 'simulation': 'on',
                                                           'jour': '2026-12-21'})
        self.assertContains(r, 'demandes du 21/12/2026')
        self.assertContains(r, 'Simulation')
        self.assertContains(r, 'inconnus dans GePed')
        self.assertFalse(SignalementBourse.objects.exists())

        self.client.post(reverse('bourses_importer'), {'fichier': fichier(), 'jour': '2026-12-21'})
        s = SignalementBourse.objects.get()
        self.assertEqual(s.date_demande, datetime.date(2026, 12, 21))
        self.assertEqual((s.etudiant, s.probleme, s.telephone, s.nouveau_telephone, s.message_texte, s.statut,
                          s.biometrie),
                         (self.etu, 'changement_telephone', '627000001', '613000002', 'A PAYER', 'en_cours', True))
        r = self.client.post(reverse('bourses_importer'), {'fichier': fichier(), 'jour': '2026-12-22'})  # relancé
        self.assertContains(r, 'déjà en cours')
        self.assertEqual(SignalementBourse.objects.count(), 1)

        # export par jour : seules les demandes du 21/12/2026, titre et nom du fichier datés
        r = self.client.get(reverse('bourses_liste'), {'export': 'xlsx', 'jour': '2026-12-21'})
        self.assertIn('IST_Probleme_Bourses_21122026.xlsx', r['Content-Disposition'])
        ws = openpyxl.load_workbook(io.BytesIO(r.content)).active
        self.assertIn('demandes du 21/12/2026', ws['A3'].value)
        self.assertEqual(ws['B6'].value, 'FATOUMATA')
        r = self.client.get(reverse('bourses_liste'), {'export': 'xlsx', 'jour': '2026-12-20'})
        self.assertIsNone(openpyxl.load_workbook(io.BytesIO(r.content)).active['B6'].value)
        self.assertContains(self.client.get(reverse('bourses_liste')), '21/12/2026 (1)')

        self.client.logout()                                         # l'étudiant importé ne peut pas redemander
        r = self.envoyer()
        self.assertContains(r, 'Votre demande est prise en compte')
        self.assertContains(r, '21 décembre 2026')
