from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, re_path

from pfe.forms import MotDePasseOublieForm, NouveauMotDePasseForm
from pfe.views import media_protege
from pfe import views_connexion, views_espace, views_espace_enseignant, views_etudiant, views_pwa, views_textes

urlpatterns = [
    # Application installable sur téléphone : manifeste, service worker (à la racine), page hors connexion
    path('manifest.webmanifest', views_pwa.manifeste, name='manifeste'),
    path('sw.js', views_pwa.service_worker, name='service_worker'),
    path('hors-ligne/', views_pwa.hors_ligne, name='hors_ligne'),
    # Textes réglementaires : pages publiques (sans compte), proposées aux moteurs de recherche
    path('robots.txt', views_textes.robots_txt, name='robots_txt'),
    path('sitemap.xml', views_textes.sitemap, name='sitemap'),
    path('textes/', views_textes.textes_public, name='textes_public'),
    path('textes/<slug:slug>/', views_textes.texte_public, name='texte_public'),
    path('textes/<slug:slug>.pdf', views_textes.texte_pdf, name='texte_pdf'),
    # La connexion de l'administration Django passe par celle de GePed (code par e-mail)
    path('django-admin/login/', views_connexion.admin_vers_connexion),
    path('django-admin/', admin.site.urls),
    # Espace étudiant public (sans compte) : inscription et réinscription en ligne
    path('etudiant/', views_espace.espace_accueil, name='espace_accueil'),
    path('etudiant/inscription/', views_espace.espace_demarche, {'mode': 'inscription'}, name='espace_inscription'),
    path('etudiant/reinscription/', views_espace.espace_demarche, {'mode': 'reinscription'}, name='espace_reinscription'),
    path('etudiant/master/', views_espace.espace_demarche, {'mode': 'master'}, name='espace_master'),
    path('etudiant/lien/<str:jeton>/', views_espace.espace_lien, name='espace_lien'),
    path('etudiant/dossier/', views_espace.espace_dossier, name='espace_dossier'),
    path('etudiant/dossier/envoye/', views_espace.espace_confirmation, name='espace_confirmation'),
    path('etudiant/quitter/', views_espace.espace_quitter, name='espace_quitter'),
    path('etudiant/dossier/photo/', views_espace.espace_photo, name='espace_photo'),
    path('etudiant/dossier/signature/', views_espace.espace_signature, name='espace_signature'),
    # Lien reçu par un délégué de classe : valider un cours dispensé (contenus, heures ; sans compte)
    path('plan-de-cours/confirmer/<str:jeton>/', views_espace_enseignant.plan_confirmer, name='plan_confirmer'),
    # Espace étudiant : créer son compte (matricule + e-mail) ; QR code d'un relevé brouillon
    path('etudiant/compte/creer/', views_etudiant.etu_creer_compte, name='etu_creer_compte'),
    path('releve-brouillon/<str:jeton>/', views_etudiant.releve_brouillon, name='releve_brouillon'),
    path('connexion/', views_connexion.Connexion.as_view(), name='login'),
    path('connexion/code/', views_connexion.connexion_code, name='connexion_code'),
    path('connexion/recommencer/', views_connexion.recommencer_connexion, name='connexion_recommencer'),
    path('deconnexion/', auth_views.LogoutView.as_view(), name='logout'),

    # Mot de passe oublié
    path('mot-de-passe-oublie/', auth_views.PasswordResetView.as_view(
        template_name='pfe/mdp_oublie.html',
        form_class=MotDePasseOublieForm,
        subject_template_name='pfe/emails/mdp_oublie_sujet.txt',
        email_template_name='pfe/emails/mdp_oublie.txt',
        html_email_template_name='pfe/emails/mdp_oublie.html',
    ), name='password_reset'),
    path('mot-de-passe-oublie/envoye/', auth_views.PasswordResetDoneView.as_view(
        template_name='pfe/mdp_oublie_envoye.html'), name='password_reset_done'),
    path('reinitialiser/<uidb64>/<token>/', auth_views.PasswordResetConfirmView.as_view(
        template_name='pfe/mdp_nouveau.html', form_class=NouveauMotDePasseForm), name='password_reset_confirm'),
    path('reinitialiser/termine/', auth_views.PasswordResetCompleteView.as_view(
        template_name='pfe/mdp_termine.html'), name='password_reset_complete'),

    path('', include('pfe.urls')),
    # Photos des étudiants (media/) : réservées aux utilisateurs connectés, en développement comme en production
    re_path(r'^media/(?P<chemin>.+)$', media_protege, name='media'),
]
