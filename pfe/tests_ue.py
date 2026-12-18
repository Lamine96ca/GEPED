"""
Relevé par UE des nouveaux étudiants de Licence et de DUT (arrêtés 878 et 879) : UE, compensation entre ECUE,
types de cours, mentions spéciales, décision de passage. Les anciens étudiants gardent leur relevé et leurs calculs.
Données fictives.
"""
import io

import openpyxl
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse

from .models import (Etudiant, Inscription, Licence, Matiere, Note, Personnel, ReleveNote, Semestre, Service,
                     Session)


class ReleveParUeTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.s2526 = Session.objects.create(annee='2025-2026')
        cls.s2627 = Session.objects.create(annee='2026-2027')
        Session.objects.create(annee='2027-2028', en_cours=True)       # 2026-2027 écoulée : relevés définitifs
        cls.l1 = Licence.objects.create(nom='Licence 1')
        cls.s1 = Semestre.objects.create(nom='SEMESTRE 1', abrege='S1', licence=cls.l1)
        cls.s2 = Semestre.objects.create(nom='SEMESTRE 2', abrege='S2', licence=cls.l1)
        scol = Service.objects.create(nom='Scolarité', code='SCOL')
        u = User.objects.create_user('scol', password='x')
        p = Personnel.objects.create(utilisateur=u, prenom='Agent', nom='SCOL', telephone='1', email='s@t.local',
                                     fonc='Agent')
        p.service.add(scol)
        cls.gi = Service.objects.create(nom='GENIE INFORMATIQUE', code='GI', programme=True, cycle='Licence')
        cls.neuve = Etudiant.objects.create(matricule='2699000017', prenom='Fatoumata', nom='EXEMPLE', sexe='F',
                                            email='f@t.local')
        cls.i_neuve = Inscription.objects.create(etudiant=cls.neuve, session=cls.s2627, licence=cls.l1,
                                                 filiere=cls.gi, cycle='Licence')
        cls.ancien = Etudiant.objects.create(matricule='2699000025', prenom='Mamadou', nom='EXEMPLE',
                                             email='m@t.local')
        Inscription.objects.create(etudiant=cls.ancien, session=cls.s2526, licence=cls.l1, filiere=cls.gi,
                                   cycle='Licence')                               # déjà inscrit avant 2026-2027
        cls.i_ancien = Inscription.objects.create(etudiant=cls.ancien, session=cls.s2627, licence=cls.l1,
                                                  filiere=cls.gi, cycle='Licence', redouble=True)

    def matiere(self, nom, semestre, ue='', intitule='', credit=3, type_cours='O', compensable=True):
        return Matiere.objects.create(nom=nom, filiere=self.gi, semestre=semestre, licence=self.l1,
                                      session=self.s2627, credit=credit, ue_code=ue, ue_intitule=intitule,
                                      type_cours=type_cours, ue_compensable=compensable)

    def note(self, etudiant, matiere, moyenne=None, rattrapage=None, speciale=''):
        return Note.objects.create(etudiant=etudiant, matiere=matiere, moyenne=moyenne, moyenne_deposee=True,
                                   rattrapage=rattrapage, mention_speciale=speciale)

    def test_releve_par_ue_tous_les_cas(self):
        from .notes import recalculer
        from .releves import contenu
        m = self.matiere
        s1 = [m('Analyse 1', self.s1, 'UE101', "Mathématiques pour l'informatique"),
              m('Algèbre 1', self.s1, 'UE101'),
              m('Algorithmique 1', self.s1, 'UE102', 'Programmation et algorithmique'),
              m('Architecture des ordinateurs', self.s1, 'UE102'),
              m('Électricité générale', self.s1, 'UE103', 'Électricité et électronique'),
              m('Électronique numérique', self.s1, 'UE103'),
              m('Anglais 1', self.s1, 'UE104', 'Compétences transversales 1'),
              m('Bureautique', self.s1, 'UE104'),
              m('Droit du numérique', self.s1, 'UE105', 'Option 1', type_cours='P'),
              m('Gestion de projet', self.s1, 'UE105', 'Option 1', type_cours='P'),        # non choisie
              m('Mise à niveau en mathématiques', self.s1, credit=2, type_cours='A'),
              m('Algorithmique 2', self.s2, 'UE200', 'Programmation 2', type_cours='Q')]
        s2 = [m('Projet tutoré 1', self.s2, 'UE201', 'Projet tutoré 1', credit=6),
              m('Anglais 2', self.s2, 'UE202', 'Compétences transversales 2'),
              m('Stage', self.s2, 'UE203', 'Stage', compensable=False),
              m('Rapport de stage', self.s2, 'UE203', 'Stage', compensable=False)]
        n = self.note
        for mat, moy, ratt, sp in [(0, 7.36, None, ''), (1, 4.24, 6.5, ''), (2, 8.62, None, ''), (3, 4.62, None, ''),
                                   (4, 4.0, None, ''), (5, 5.21, None, ''), (6, None, None, 'K'),
                                   (7, 6.3, None, ''), (8, 5.92, None, ''), (10, 6.0, None, ''), (11, 7.91, None, '')]:
            n(self.neuve, s1[mat], moy, ratt, sp)
        n(self.neuve, s2[0], speciale='R')
        n(self.neuve, s2[1], 3.0, speciale='F')
        n(self.neuve, s2[2], 6.0)
        n(self.neuve, s2[3], 4.5)
        # L'ancien étudiant suit les mêmes matières : UE et mentions spéciales sans effet pour lui
        n(self.ancien, s1[3], 4.62)
        n(self.ancien, s1[2], 8.62)
        recalculer([self.neuve.pk, self.ancien.pk])

        self.client.login(username='scol', password='x')
        for insc in (self.i_neuve, self.i_ancien):
            self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': insc.pk, 'semestre': self.s1.pk})
            self.client.post(reverse('releve_creer'), {'type': 'A', 'inscription': insc.pk})

        c = contenu(ReleveNote.objects.get(type='S', etudiant=self.neuve))
        b = c['blocs'][0]
        self.assertTrue(c['par_ue'])
        self.assertEqual((c['titre'], c['niveau']), ('RELEVÉ DE NOTES DU SEMESTRE 1', 'Licence 1 · S1'))
        # Optionnel non choisi : absent ; appoint : hors moyenne et hors crédits
        lignes = {l['matiere']: l for u in b['unites'] for l in u['lignes']}
        self.assertNotIn('Gestion de projet', lignes)
        self.assertEqual({k: (l['observation'], l['lettre']) for k, l in lignes.items()}, {
            'Analyse 1': ('Validée', 'B'), 'Algèbre 1': ('Validée au rattrapage', 'D-'),
            'Algorithmique 1': ('Validée', 'A'), 'Architecture des ordinateurs': ('Compensée', 'E'),
            'Électricité générale': ('Dette', 'E'), 'Électronique numérique': ('Validée', 'D-'),
            'Anglais 1': ('Exemption (K)', 'K'), 'Bureautique': ('Validée', 'C-'),
            'Droit du numérique': ('Validée', 'D+'), 'Mise à niveau en mathématiques': ('Réussi', 'C-')})
        cases = [u['cellule'] for u in b['unites']]
        self.assertIn([('UE105', 'b'), ('Option 1', 'r'), ('Cours optionnel', 'i')], cases)
        self.assertIn([("Cours d'appoint", 'i'), ('hors moyenne', 'i')], cases)
        # 8 ECUE notés × 3 crédits : (7,36 + 5 + 8,62 + 4,62 + 4 + 5,21 + 6,3 + 5,92) / 8 = 5,87 ; UE103 en dette
        self.assertEqual((c['moyenne'], b['credits_valides'], b['credits_total']), (5.87, 21, 27))
        self.assertEqual((c['cumul']['moyenne'], c['cumul']['credits_valides']), (5.87, 21))

        a = contenu(ReleveNote.objects.get(type='A', etudiant=self.neuve))
        ba = a['blocs'][0]
        lignes = {l['matiere']: l for u in ba['unites'] for l in u['lignes']}
        self.assertEqual(lignes['Algorithmique 2 (préal.)']['observation'], 'Validée')
        self.assertEqual([lignes[k]['observation'] for k in ('Projet tutoré 1', 'Anglais 2', 'Stage',
                                                               'Rapport de stage')],
                         ['Note attendue (R)', 'Échec (F)', 'Validée', 'Dette'])     # stage non compensable
        self.assertEqual((lignes['Anglais 2']['note'], lignes['Projet tutoré 1']['note']), (0, None))
        # S1 : 21 / 27 ; S2 : UE200 (3) seule acquise sur 18 → 24 / 45, 21 crédits de dettes
        self.assertEqual((ba['credits_valides'], ba['credits_total']), (24, 45))
        self.assertEqual(a['decision'], 'Réinscrite au même niveau (21 crédits de dettes > 18)')
        self.assertEqual(ba['par_semestre'][self.s2.pk]['credits_valides'], 3)

        # Ancien étudiant : relevé et calculs d'avant (matière par matière, pas de compensation)
        for type_ in ('S', 'A'):
            ca = contenu(ReleveNote.objects.get(type=type_, etudiant=self.ancien))
            self.assertNotIn('par_ue', ca)
            self.assertNotIn('unites', ca['blocs'][0])
        ca = contenu(ReleveNote.objects.get(type='S', etudiant=self.ancien))
        self.assertEqual(ca['blocs'][0]['credits_valides'], 3)                # Architecture (4,62) non validée

        for rel in ReleveNote.objects.filter(etudiant__in=[self.neuve, self.ancien]):
            r = self.client.get(reverse('releve_pdf', args=[rel.pk]))
            self.assertEqual((r.status_code, r.content[:4]), (200, b'%PDF'))

    def test_sans_code_d_ue_le_releve_reste_l_ancien(self):
        """Nouvel étudiant, mais matières sans code d'UE : présentation habituelle (chaque matière est son UE)."""
        from .releves import contenu
        mat = self.matiere('Analyse 1', self.s1)
        self.note(self.neuve, mat, 7)
        self.client.login(username='scol', password='x')
        self.client.post(reverse('releve_creer'), {'type': 'S', 'inscription': self.i_neuve.pk,
                                                    'semestre': self.s1.pk})
        c = contenu(ReleveNote.objects.get(type='S', etudiant=self.neuve))
        self.assertNotIn('par_ue', c)
        self.assertEqual((c['moyenne'], c['blocs'][0]['credits_valides']), (7, 3))

    def test_import_des_matieres_avec_ue_et_type(self):
        from .import_matieres import importer_matieres
        from .roles import get_profil
        self.client.login(username='scol', password='x')
        profil = get_profil(self.client.get(reverse('tableau_de_bord')).wsgi_request)
        page = self.client.get(reverse('matiere_creer'))
        for texte in ('name="ue_code"', 'name="ue_intitule"', 'name="ue_compensable"', 'name="type_cours"',
                      'Type de cours', 'Hors programme', 'UE compensable'):
            self.assertContains(page, texte)
        r = self.client.post(reverse('matiere_creer'), {
            'nom': 'Projet tutoré 1', 'credit': 6, 'session': self.s2627.pk, 'filiere': self.gi.pk,
            'licence': self.l1.pk, 'semestre': self.s2.pk, 'ue_code': 'UE204', 'ue_intitule': 'Projet tutoré 1',
            'type_cours': 'O'})
        self.assertEqual(r.status_code, 302)
        projet = Matiere.objects.get(nom='Projet tutoré 1')
        self.assertEqual((projet.ue_code, projet.ue_compensable, projet.type_cours), ('UE204', False, 'O'))
        projet.delete()
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(['nom', 'programme', 'licence', 'semestre', 'session', 'credit', 'ue', 'ue_intitule',
                   'compensable', 'type'])
        ws.append(['Stage', 'GENIE INFORMATIQUE', 'Licence 1', 'S2', '2026-2027', 6, 'UE203', 'Stage', 'non', ''])
        ws.append(['Gestion de projet', 'GENIE INFORMATIQUE', 'Licence 1', 'S1', '2026-2027', 3, 'UE105',
                   'Option 1', '', 'optionnel'])
        ws.append(['Danse', 'GENIE INFORMATIQUE', 'Licence 1', 'S1', '2026-2027', 3, '', '', 'peut-être', 'loisir'])
        flux = io.BytesIO()
        wb.save(flux)
        r = importer_matieres(SimpleUploadedFile('matieres.xlsx', flux.getvalue()), profil)
        self.assertEqual(r.creees, 2)
        self.assertEqual([(ligne, 'type de cours inconnu « loisir »' in msg) for ligne, msg in r.erreurs], [(4, True)])
        self.assertEqual([(x.nom, x.ue_code, x.ue_intitule, x.ue_compensable, x.type_cours)
                          for x in Matiere.objects.order_by('nom')],
                         [('Gestion de projet', 'UE105', 'Option 1', True, 'P'), ('Stage', 'UE203', 'Stage', False, 'O')])

    def test_saisie_et_import_des_mentions_speciales(self):
        """Grille de saisie et import des notes : K, S, R, X, F pour les nouveaux étudiants seulement."""
        from .import_notes import importer_notes
        from .models import NoteHistorique
        from .roles import SCOLARITE, Profil
        anglais = self.matiere('Anglais 1', self.s1, 'UE104', 'Compétences transversales 1')
        User.objects.filter(username='scol').update(is_superuser=True)      # 2026-2027 écoulée : super utilisateur
        self.client.login(username='scol', password='x')
        url = reverse('notes_saisie', args=[anglais.pk])
        page = self.client.get(url)
        self.assertContains(page, 'Mention spéciale')
        self.assertContains(page, f'name="mention_{self.neuve.pk}"')
        self.assertNotContains(page, f'name="mention_{self.ancien.pk}"')          # ancien régime : pas de liste

        # Exemption sans note pour la nouvelle étudiante ; une mention envoyée pour l'ancien est refusée
        vide = {f'{c}_{e.pk}': '' for c in ('controle', 'tp', 'examen', 'moyenne', 'rattrapage')
                for e in (self.neuve, self.ancien)}
        r = self.client.post(url, {**vide, f'mention_{self.neuve.pk}': 'K', f'mention_{self.ancien.pk}': 'K'})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'réservée aux étudiants des arrêtés 878 et 879')
        self.assertFalse(Note.objects.filter(matiere=anglais).exists())
        r = self.client.post(url, {**vide, f'mention_{self.neuve.pk}': 'K'})
        self.assertEqual(r.status_code, 302)
        note = Note.objects.get(matiere=anglais)
        self.assertEqual((note.etudiant, note.mention_speciale, note.moyenne_finale), (self.neuve, 'K', None))

        # Modification par l'import (super utilisateur : sans justificatif) : K → F avec une note, tracée
        def fichier(lignes):
            wb = openpyxl.Workbook()
            for l in lignes:
                wb.active.append(l)
            flux = io.BytesIO()
            wb.save(flux)
            return SimpleUploadedFile('notes.xlsx', flux.getvalue())
        profil = Profil(SCOLARITE, superuser=True)
        r = importer_notes(fichier([['matricule', 'matiere', 'session', 'moyenne', 'Mention spéciale'],
                                    ['2699000017', 'Anglais 1', '2026-2027', 3, 'f'],
                                    ['2699000025', 'Anglais 1', '2026-2027', 6, 'S'],
                                    ['2699000017', 'Bureautique', '2026-2027', '', 'Z']]), profil,
                           User.objects.get(username='scol'))
        note.refresh_from_db()
        self.assertEqual((note.mention_speciale, note.moyenne_finale, r.mises_a_jour), ('F', 3.0, 1))
        self.assertEqual(r.nb_erreurs, 2)
        textes = ' '.join(str(e) for e in r.erreurs)
        self.assertIn('réservée aux étudiants des arrêtés 878 et 879', textes)
        self.assertIn('mention spéciale inconnue « Z »', textes)
        h = NoteHistorique.objects.get(note=note)
        self.assertEqual((h.avant['mention'], h.apres['mention']), ('K', 'F'))
        # Un fichier sans colonne de mention garde la mention déjà saisie
        importer_notes(fichier([['matricule', 'matiere', 'session', 'moyenne'],
                                ['2699000017', 'Anglais 1', '2026-2027', 4]]), profil, User.objects.get(username='scol'))
        note.refresh_from_db()
        self.assertEqual((note.mention_speciale, note.moyenne_finale), ('F', 4.0))
