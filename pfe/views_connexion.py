"""
Connexion en deux étapes (double facteur) : identifiant + mot de passe, puis un code à 6 chiffres envoyé par
e-mail, à saisir pour ouvrir la session. Rien n'est ouvert avant le code : l'utilisateur en attente est gardé
dans la session anonyme (le code y est stocké haché, jamais en clair).

- Code valable GPED_CODE_CONNEXION_MINUTES minutes (10 par défaut), 5 essais au plus, puis il faut recommencer.
- « Renvoyer le code » : un nouveau code au plus toutes les 60 secondes, 3 renvois au plus.
- TOUS les comptes du personnel et les super utilisateurs reçoivent un code. Exceptions : les comptes étudiants
  (mot de passe seul, économie des e-mails) et un super utilisateur sans adresse utilisable (mot de passe seul, pour
  que l'administrateur ne soit jamais enfermé dehors : donnez-lui une vraie adresse).
- Compte du personnel sans adresse e-mail utilisable (vide, ou fictive en .local hors développement) : connexion
  refusée, avec un message pour contacter l'administrateur (qui ajoute l'adresse dans « Personnel » ou « Enseignants »).
- Interrupteur d'urgence : GPED_DOUBLE_FACTEUR=0 dans le .env coupe le code pour tout le monde.
- Essais limités à l'étape 1 (mot de passe) : échecs comptés par identifiant saisi ET par adresse de l'appareil
  (REMOTE_ADDR, jamais X-Forwarded-For que le client choisit). Au-delà du seuil, blocage de plus en plus long (1, 2,
  4… minutes, 60 au plus) ; même message que le compte existe ou non, et même avec le bon mot de passe.
"""
import hashlib
import hmac
import logging
import secrets
import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, login as auth_login
from django.contrib.auth.views import LoginView
from django.core.mail import EmailMultiAlternatives
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters

logger = logging.getLogger(__name__)

CLE = 'connexion_en_attente'
ESSAIS_MAX = 5
RENVOIS_MAX = 3
DELAI_RENVOI = 60          # secondes entre deux envois


def _minutes():
    return getattr(settings, 'GPED_CODE_CONNEXION_MINUTES', 10)


def email_utilisable(user):
    """Adresse à laquelle envoyer le code, ou '' (vide, ou fictive en .local). En développement, une adresse
    .local est acceptée : le code est écrit dans emails_dev/ (ou MailHog), rien ne part."""
    return adresse_utilisable(user.email)


def adresse_utilisable(email):
    """L'adresse si un code peut y être envoyé, sinon '' (vide, ou fictive en .local hors développement)."""
    email = (email or '').strip()
    if not email or '@' not in email or (email.lower().endswith('.local') and not settings.DEBUG):
        return ''
    return email


def _empreinte(code, user_id, sel):
    message = f'{user_id}:{sel}:{code}'.encode()
    return hmac.new(settings.SECRET_KEY.encode(), message, hashlib.sha256).hexdigest()


def masquer(email):
    """l••••••a@gmail.com : assez pour reconnaître son adresse, sans l'afficher en entier."""
    nom, _, domaine = email.partition('@')
    if len(nom) <= 2:
        return f'{nom[:1]}•••@{domaine}'
    return f'{nom[0]}{"•" * min(len(nom) - 2, 6)}{nom[-1]}@{domaine}'


def _envoyer_code(request, user, email):
    """Nouveau code : envoyé par e-mail, son empreinte gardée en session. Renvoie False si l'envoi a échoué."""
    code = f'{secrets.randbelow(10 ** 6):06d}'
    sel = secrets.token_hex(8)
    attente = request.session.get(CLE, {})
    contexte = {'user': user, 'code': code, 'minutes': _minutes(), 'protocol': request.scheme,
                'domain': request.get_host()}
    message = EmailMultiAlternatives(
        subject=f'GePed : votre code de connexion {code}',
        body=render_to_string('pfe/emails/code_connexion.txt', contexte),
        to=[email])
    message.attach_alternative(render_to_string('pfe/emails/code_connexion.html', contexte), 'text/html')
    try:
        message.send()
    except Exception:                                           # SMTP injoignable, refus du serveur…
        logger.exception("Code de connexion : envoi impossible à %s (utilisateur %s)", email, user.pk)
        return False
    maintenant = time.time()
    attente.update({'empreinte': _empreinte(code, user.pk, sel), 'sel': sel, 'expire': maintenant + 60 * _minutes(),
                    'essais': 0, 'envoye': maintenant})
    request.session[CLE] = attente
    return True


# ------------------------------------------------------------------ essais limités (étape 1)

SEUIL_IDENTIFIANT = 5           # échecs pour un même identifiant avant le premier blocage
SEUIL_APPAREIL = 20             # échecs depuis une même adresse (plusieurs agents derrière le Wi-Fi de l'IST)
BLOCAGE_MAX_MINUTES = 60
OUBLI = 24 * 3600               # un compteur sans nouvel échec pendant 24 h repart de zéro


def _cles_essais(request, identifiant):
    def h(v):
        return hashlib.sha256(v.encode()).hexdigest()[:32]
    return [(f"connexion:id:{h(' '.join(str(identifiant or '').split()).lower())}", SEUIL_IDENTIFIANT),
            (f"connexion:ip:{h(request.META.get('REMOTE_ADDR', '') or 'inconnue')}", SEUIL_APPAREIL)]


def _duree_blocage(n, seuil):
    """Secondes de blocage après n échecs (0 sous le seuil) : 1 min au seuil, puis le double à chaque échec."""
    if n < seuil:
        return 0
    return 60 * min(BLOCAGE_MAX_MINUTES, 2 ** (n - seuil))


def connexion_bloquee(request, identifiant):
    """Secondes d'attente avant un nouvel essai (0 : essai permis)."""
    from django.core.cache import cache
    reste = 0
    for cle, seuil in _cles_essais(request, identifiant):
        d = cache.get(cle)
        if d:
            reste = max(reste, int(d['dernier'] + _duree_blocage(d['n'], seuil) - time.time()))
    return max(0, reste)


def compter_echec(request, identifiant):
    from django.core.cache import cache
    for cle, _ in _cles_essais(request, identifiant):
        d = cache.get(cle) or {'n': 0}
        d['n'] += 1
        d['dernier'] = time.time()
        cache.set(cle, d, OUBLI)
    logger.warning("Connexion refusée (adresse %s)", request.META.get('REMOTE_ADDR', '?'))


def oublier_echecs(request, identifiant):
    """Bon mot de passe : l'identifiant repart de zéro (l'appareil garde ses échecs sur d'autres comptes)."""
    from django.core.cache import cache
    cache.delete(_cles_essais(request, identifiant)[0][0])


class Connexion(LoginView):
    """Étape 1 : identifiant et mot de passe (même page qu'avant). Si le double facteur s'applique, aucun accès :
    un code est envoyé et l'on passe à l'étape 2."""
    template_name = 'pfe/connexion.html'
    redirect_authenticated_user = True
    erreur_envoi = False
    sans_email = False
    attente = 0

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), 'erreur_envoi': self.erreur_envoi, 'sans_email': self.sans_email,
                'attente_minutes': -(-self.attente // 60) if self.attente else 0}

    def post(self, request, *args, **kwargs):
        reste = connexion_bloquee(request, request.POST.get('username', ''))
        if reste:
            # Bloqué : le mot de passe n'est même pas vérifié (formulaire vide, sans erreur d'identifiants)
            self.attente = reste
            form = self.get_form_class()(request=request, initial={'username': request.POST.get('username', '')})
            return self.render_to_response(self.get_context_data(form=form))
        return super().post(request, *args, **kwargs)

    def form_invalid(self, form):
        if (self.request.method == 'POST' and not (self.sans_email or self.erreur_envoi)
                and self.request.POST.get('username') and self.request.POST.get('password')):
            compter_echec(self.request, self.request.POST.get('username'))
        return super().form_invalid(form)

    def form_valid(self, form):
        user = form.get_user()
        etudiant = getattr(user, 'profil_etudiant', None)
        if etudiant is not None and etudiant.compte_bloque:
            # Compte étudiant bloqué : même réponse qu'un mauvais mot de passe (rien ne dit que celui-ci est bon)
            form.add_error(None, form.get_invalid_login_error())
            return self.form_invalid(form)
        oublier_echecs(self.request, self.request.POST.get('username', ''))
        seulement_etudiant = (etudiant is not None and not hasattr(user, 'profil_personnel')
                              and not hasattr(user, 'profil_enseignant'))
        email = email_utilisable(user)
        if (not getattr(settings, 'GPED_DOUBLE_FACTEUR', True) or seulement_etudiant
                or (user.is_superuser and not email)):
            # compte étudiant, et super utilisateur sans adresse utilisable : connexion directe
            return super().form_valid(form)
        if not email:
            self.sans_email = True                           # pas d'adresse pour le code : connexion refusée
            return self.form_invalid(form)
        self.request.session.pop(CLE, None)
        self.request.session[CLE] = {'user_id': user.pk, 'backend': user.backend, 'suivant': self.get_success_url(),
                                     'renvois': 0}
        if not _envoyer_code(self.request, user, email):
            self.request.session.pop(CLE, None)
            self.erreur_envoi = True
            return self.form_invalid(form)
        return redirect('connexion_code')


@sensitive_post_parameters('code')
@csrf_protect
@never_cache
def connexion_code(request):
    """Étape 2 : saisie du code reçu par e-mail ; « Renvoyer le code » ; « Recommencer »."""
    attente = request.session.get(CLE)
    if request.user.is_authenticated:
        return redirect(settings.LOGIN_REDIRECT_URL)
    if not attente or 'empreinte' not in attente:
        return redirect('login')
    user = get_user_model().objects.filter(pk=attente['user_id'], is_active=True).first()
    if user is None:
        request.session.pop(CLE, None)
        return redirect('login')
    email = email_utilisable(user)
    erreur = None
    if request.method == 'POST' and 'renvoyer' in request.POST:
        attendre = int(DELAI_RENVOI - (time.time() - attente.get('envoye', 0)))
        if attente.get('renvois', 0) >= RENVOIS_MAX:
            erreur = "Nombre maximal de renvois atteint : recommencez la connexion."
        elif attendre > 0:
            erreur = f"Patientez encore {attendre} seconde{'s' if attendre > 1 else ''} avant de demander un nouveau code."
        else:
            attente['renvois'] = attente.get('renvois', 0) + 1
            request.session[CLE] = attente
            if _envoyer_code(request, user, email):
                messages.success(request, f"Un nouveau code a été envoyé à {masquer(email)}.")
                return redirect('connexion_code')
            erreur = "Le code n'a pas pu être envoyé. Réessayez dans un instant."
    elif request.method == 'POST':
        saisi = ''.join(c for c in request.POST.get('code', '') if c.isdigit())
        if time.time() > attente['expire']:
            request.session.pop(CLE, None)
            messages.error(request, "Le code a expiré. Reconnectez-vous pour en recevoir un nouveau.")
            return redirect('login')
        attente['essais'] = attente.get('essais', 0) + 1
        request.session[CLE] = attente
        bon = len(saisi) == 6 and hmac.compare_digest(_empreinte(saisi, user.pk, attente['sel']), attente['empreinte'])
        if bon:
            suivant = attente.get('suivant') or settings.LOGIN_REDIRECT_URL
            request.session.pop(CLE, None)
            user.backend = attente['backend']
            auth_login(request, user, backend=attente['backend'])    # change aussi la clé de session
            if not url_has_allowed_host_and_scheme(suivant, allowed_hosts={request.get_host()},
                                                   require_https=request.is_secure()):
                suivant = reverse(settings.LOGIN_REDIRECT_URL)
            return redirect(suivant)
        if attente['essais'] >= ESSAIS_MAX:
            request.session.pop(CLE, None)
            messages.error(request, "Trop d'essais avec un code incorrect. Reconnectez-vous pour recevoir un nouveau code.")
            return redirect('login')
        reste = ESSAIS_MAX - attente['essais']
        erreur = f"Code incorrect. Il vous reste {reste} essai{'s' if reste > 1 else ''}."
    return render(request, 'pfe/connexion_code.html', {
        'email_masque': masquer(email), 'erreur': erreur, 'minutes': _minutes(),
        'renvoi_possible': attente.get('renvois', 0) < RENVOIS_MAX,
    })


def recommencer_connexion(request):
    """Abandonne la connexion en attente (mauvais compte, e-mail non reçu…) et revient à l'étape 1."""
    request.session.pop(CLE, None)
    return redirect('login')


def admin_vers_connexion(request):
    """La page de connexion de l'administration Django passerait outre le code : on la renvoie vers celle de GePed."""
    from urllib.parse import urlencode
    suivant = request.GET.get('next') or reverse('admin:index')
    return redirect(f"{reverse('login')}?{urlencode({'next': suivant})}")

