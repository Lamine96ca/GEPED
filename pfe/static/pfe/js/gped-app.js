/*
 * GePed installable sur téléphone :
 *  1. enregistre le service worker (/sw.js) : page « hors connexion », design gardé sur l'appareil ;
 *  2. bouton « Installer l'application » (éléments [data-installer], cachés par défaut) :
 *     Android / ordinateur : la fenêtre d'installation du navigateur ;
 *     iPhone / iPad : la marche à suivre (Partager, puis « Sur l'écran d'accueil »).
 *  Rien n'est affiché si GePed est déjà ouvert comme application.
 */
(function () {
  'use strict';
  if ('serviceWorker' in navigator && window.isSecureContext) {
    window.addEventListener('load', function () {
      navigator.serviceWorker.register('/sw.js', {scope: '/'}).catch(function () {});
    });
  }

  var installee = window.matchMedia('(display-mode: standalone)').matches || window.navigator.standalone === true;
  var ios = /iphone|ipad|ipod/i.test(navigator.userAgent) ||
            (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
  var invite = null;

  function boutons() { return document.querySelectorAll('[data-installer]'); }
  function montrer(oui) {
    boutons().forEach(function (b) { b.hidden = !oui; });
  }

  window.addEventListener('beforeinstallprompt', function (e) {
    e.preventDefault();
    invite = e;
    montrer(true);
  });
  window.addEventListener('appinstalled', function () { invite = null; montrer(false); });

  document.addEventListener('DOMContentLoaded', function () {
    if (installee) return;
    if (ios) montrer(true);
    boutons().forEach(function (b) {
      b.addEventListener('click', function (ev) {
        ev.preventDefault();
        ev.stopPropagation();          // le menu du compte reste ouvert pour afficher l'aide iPhone
        if (invite) {
          invite.prompt();
          invite.userChoice.then(function () { invite = null; montrer(false); });
        } else if (ios) {
          var aide = document.getElementById('aide-installation');
          if (aide) aide.hidden = !aide.hidden;
        }
      });
    });
  });
})();
