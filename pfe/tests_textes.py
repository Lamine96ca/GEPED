"""Textes réglementaires : espace des utilisateurs, dépôt par la Direction Générale et l'administrateur, pages publiques et référencement."""
import shutil
import tempfile
from pathlib import Path

from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import Etudiant, Personnel, Service, TexteReglementaire


def pdf(nom='texte.pdf', contenu=b'%PDF-1.4 texte'):
    return SimpleUploadedFile(nom, contenu, content_type='application/pdf')


class TextesReglementairesTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        scol = Service.objects.create(nom='Scolarité', code='SCOL')
        dep = Service.objects.create(nom='Département', code='DEP')
        dg = Service.objects.create(nom='Direction Générale', code='DG')
        dge = Service.objects.create(nom='Direction Générale Des Etudes', code='DGE')
        for i, (login, service) in enumerate([('scol', scol), ('dep', dep), ('dg', dg), ('dge', dge)]):
            u = User.objects.create_user(login, password='x')
            p = Personnel.objects.create(utilisateur=u, prenom=login, nom='T', telephone=str(i),
                                         email=f'{login}@t.local', fonc='Agent')
            p.service.add(service)
        User.objects.create_superuser('admin', 'admin@t.local', 'x')
        etu = User.objects.create_user('etu', password='x')
        Etudiant.objects.create(matricule='M0', prenom='Sékou', nom='EXEMPLE', email='m0@exemple.org',
                                utilisateur=etu)

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)
        reglage = override_settings(BASE_DIR=Path(self.dossier), GPED_URL_PUBLIQUE='https://geped.exemple.org')
        reglage.enable()
        self.addCleanup(reglage.disable)

    def ajouter(self, **champs):
        donnees = {'type': 'arrete', 'numero': 'A/2026/0001/EXEMPLE', 'titre': 'portant règlement des études de Licence',
                   'date_signature': '2026-10-01', 'autorite': 'Ministère de l’Exemple',
                   'resume': 'Crédits, rattrapage plafonné à 5/10, progression.', 'publie': 'on', 'fichier': pdf()}
        donnees.update(champs)
        return self.client.post(reverse('texte_ajouter'), donnees)

    def test_depot_par_la_direction_generale_et_l_administrateur(self):
        self.client.login(username='dg', password='x')
        self.assertContains(self.client.get(reverse('textes_liste')), 'Ajouter un texte')
        self.assertEqual(self.client.get(reverse('texte_ajouter')).status_code, 200)
        for login in ('dep', 'scol', 'dge', 'etu'):          # tous les autres consultent seulement
            self.client.login(username=login, password='x')
            self.assertEqual(self.client.get(reverse('texte_ajouter')).status_code, 403, login)
            self.assertEqual(self.ajouter().status_code, 403, login)
            self.assertNotContains(self.client.get(reverse('textes_liste')), 'Ajouter un texte')
        self.client.login(username='admin', password='x')
        self.assertContains(self.client.get(reverse('textes_liste')), 'Ajouter un texte')
        # Pas un PDF : refusé
        r = self.ajouter(fichier=SimpleUploadedFile('texte.pdf', b'pas un pdf'))
        self.assertContains(r, 'doit être un fichier PDF')
        self.assertRedirects(self.ajouter(), reverse('textes_liste'))
        t = TexteReglementaire.objects.get()
        self.assertEqual(t.intitule, 'Arrêté n° A/2026/0001/EXEMPLE du 1er octobre 2026')
        self.assertEqual(t.slug, 'arrete-a20260001exemple-portant-reglement-des-etudes-de-licence')
        self.assertEqual(t.ajoute_par.username, 'admin')
        self.assertTrue((Path(self.dossier) / 'prive' / t.fichier.name).is_file())
        # Modification sans nouveau PDF : le fichier reste ; retrait de la publication
        r = self.client.post(reverse('texte_modifier', args=[t.pk]), {
            'type': 'arrete', 'numero': t.numero, 'titre': t.titre, 'date_signature': '2026-10-01', 'resume': 'Nouveau'})
        self.assertRedirects(r, reverse('textes_liste'))
        t2 = TexteReglementaire.objects.get()
        self.assertEqual((t2.fichier.name, t2.resume, t2.publie, t2.slug), (t.fichier.name, 'Nouveau', False, t.slug))
        # Suppression : le PDF part avec le texte
        self.client.post(reverse('texte_supprimer', args=[t.pk]))
        self.assertFalse(TexteReglementaire.objects.exists())
        self.assertFalse((Path(self.dossier) / 'prive' / t.fichier.name).exists())

    def test_espace_de_chaque_utilisateur_et_page_publique(self):
        self.client.login(username='admin', password='x')
        self.ajouter()
        self.ajouter(type='decret', numero='D/2026/0002', titre='portant statut des exemples', publie='',
                     date_signature='')
        publie, brouillon = TexteReglementaire.objects.get(type='arrete'), TexteReglementaire.objects.get(type='decret')
        self.client.logout()
        # Étudiant et personnel : menu, liste des seuls textes publiés, recherche
        for login in ('etu', 'dep'):
            self.client.login(username=login, password='x')
            r = self.client.get(reverse('textes_liste'))
            self.assertContains(r, 'Textes réglementaires</a>')
            self.assertContains(r, publie.intitule)
            self.assertNotContains(r, brouillon.titre)
            self.assertNotContains(r, 'Ajouter un texte')
            self.assertNotContains(self.client.get(reverse('textes_liste'), {'q': 'inexistant'}), publie.intitule)
            self.assertContains(self.client.get(reverse('textes_liste'), {'q': 'rattrapage'}), publie.intitule)
            self.client.logout()
        # Public (sans compte) : liste, page du texte (titre, description, adresse canonique, données structurées), PDF
        r = self.client.get(reverse('textes_public'))
        self.assertContains(r, publie.intitule)
        self.assertNotContains(r, brouillon.titre)
        self.assertContains(r, '<meta name="robots" content="index, follow')
        r = self.client.get(reverse('texte_public', args=[publie.slug]))
        self.assertContains(r, f'<title>{publie.intitule_complet} · GePed</title>', html=False)
        self.assertContains(r, f'<link rel="canonical" href="https://geped.exemple.org/textes/{publie.slug}/">')
        self.assertContains(r, '<meta property="og:site_name" content="GePed">')
        self.assertContains(r, '"@type": "Legislation"')
        self.assertContains(r, '"legislationIdentifier": "A/2026/0001/EXEMPLE"')
        self.assertContains(r, '"name": "GePed"')
        r = self.client.get(reverse('texte_pdf', args=[publie.slug]))
        self.assertEqual((r.status_code, r['Content-Type'], b''.join(r.streaming_content)[:5]),
                         (200, 'application/pdf', b'%PDF-'))
        self.assertIn('public', r['Cache-Control'])
        # Non publié : introuvable pour le public
        self.assertEqual(self.client.get(reverse('texte_public', args=[brouillon.slug])).status_code, 404)
        self.assertEqual(self.client.get(reverse('texte_pdf', args=[brouillon.slug])).status_code, 404)

    def test_robots_et_sitemap(self):
        self.client.login(username='admin', password='x')
        self.ajouter()
        self.ajouter(type='decret', numero='D/2026/0002', titre='portant statut des exemples', publie='')
        self.client.logout()
        r = self.client.get('/robots.txt')
        self.assertEqual(r['Content-Type'], 'text/plain; charset=utf-8')
        self.assertIn(b'Allow: /textes/\nAllow: /static/\nDisallow: /', r.content)
        self.assertIn(b'Sitemap: https://geped.exemple.org/sitemap.xml', r.content)
        r = self.client.get('/sitemap.xml')
        publie = TexteReglementaire.objects.get(type='arrete')
        self.assertContains(r, f'<loc>https://geped.exemple.org/textes/{publie.slug}/</loc>')
        self.assertContains(r, f'<loc>https://geped.exemple.org/textes/{publie.slug}.pdf</loc>')
        self.assertNotContains(r, 'statut-des-exemples')
