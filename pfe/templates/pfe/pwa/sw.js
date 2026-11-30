/*
 * GePed — service worker (application installée sur téléphone).
 * Règle de sécurité : seuls les fichiers du design (/static/) et la page « hors connexion » sont gardés sur
 * l'appareil. Les pages de GePed (notes, fiches, relevés, PDF, photos) passent toujours par Internet et ne
 * sont jamais conservées : rien de personnel ne reste lisible sur un téléphone perdu ou partagé.
 */
'use strict';
var CACHE = 'gped-{{ version }}';
var ESSENTIELS = {{ essentiels|safe }};
var STATIQUE = '{{ prefixe_statique }}';
var HORS_LIGNE = '/hors-ligne/';

self.addEventListener('install', function (e) {
  e.waitUntil(caches.open(CACHE).then(function (c) {
    return c.addAll(ESSENTIELS.map(function (u) { return new Request(u, {credentials: 'omit'}); }));
  }).then(function () { return self.skipWaiting(); }));
});

// Nouvelle version de GePed : l'ancien cache est supprimé
self.addEventListener('activate', function (e) {
  e.waitUntil(caches.keys().then(function (noms) {
    return Promise.all(noms.filter(function (n) { return n.indexOf('gped-') === 0 && n !== CACHE; })
      .map(function (n) { return caches.delete(n); }));
  }).then(function () { return self.clients.claim(); }));
});

self.addEventListener('fetch', function (e) {
  var r = e.request;
  if (r.method !== 'GET') return;
  var url = new URL(r.url);
  if (url.origin !== self.location.origin) return;

  // Pages : toujours Internet ; sans connexion, la page « hors connexion »
  if (r.mode === 'navigate') {
    e.respondWith(fetch(r).catch(function () {
      return caches.match(HORS_LIGNE).then(function (p) {
        return p || new Response('Hors connexion', {status: 503, headers: {'Content-Type': 'text/plain; charset=utf-8'}});
      });
    }));
    return;
  }

  // Fichiers du design : depuis l'appareil s'ils y sont (leur adresse change à chaque mise à jour), sinon Internet
  if (url.pathname.indexOf(STATIQUE) === 0) {
    e.respondWith(caches.open(CACHE).then(function (c) {
      return c.match(r).then(function (trouve) {
        return trouve || fetch(r).then(function (rep) {
          if (rep.ok && rep.type === 'basic') c.put(r, rep.clone());
          return rep;
        });
      });
    }));
  }
  // Tout le reste (PDF, Excel, photos, données) : ni lu ni gardé par le service worker
});
