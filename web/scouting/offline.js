'use strict';

importScripts('/scouting/visit-drafts.js');

const prefix = 'agropulse-scouting-';
const cacheName = prefix + '15';
const shell = '/scouting';
const pages = [shell, '/scouting/inspections', '/workstation/'];
const visits = self.ScoutingVisitDrafts;
const assets = [
  'app.js', 'map.js', 'plans.js', 'drafts.js', 'visit-drafts.js', 'review-card.js', 'design.js', 'shell.js', 'shell.css',
  'pulse.js', 'showcase.js', 'today.js', 'pulse.css', 'pulse-screens.css',
  'assets/fonts/manrope-cyrillic-wght-normal.woff2', 'assets/fonts/manrope-latin-wght-normal.woff2',
  'styles.css', 'workspace.css', 'theme.css', 'interior.css', 'experience.css',
  'experience-interior.css', 'hightech.css', 'design-controls.css', 'review-card.css', 'today.css',
  'assets/leaflet.js', 'assets/leaflet.css', 'assets/public-context.json', 'assets/basemap.jpg',
  'assets/wide-basemap.jpg', 'assets/terrain.png', 'assets/clay.png', 'assets/ph.png'
].map(path => shell + '/' + path).concat([
  '/workstation/workstation.js', '/workstation/field20-morning.js', '/workstation/microzone-pilot.js', '/workstation/workstation.css',
  '/workstation/field20-presentation.css', '/workstation/field20-map.css', '/workstation/field20-landscape.jpg',
  '/workstation/farm-basemap.jpg'
]);

self.addEventListener('install', event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.addAll([...pages, ...assets])).then(() => self.skipWaiting()));
});

self.addEventListener('activate', event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith(prefix) && name !== cacheName) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

async function publishVisitStatus(exclude) {
  const windows = await self.clients.matchAll({type: 'window', includeUncontrolled: true});
  for (const client of windows) {
    if (client.id !== exclude) client.postMessage(visits.syncMessage);
  }
}

self.addEventListener('message', event => {
  if (event.data === visits.syncMessage) event.waitUntil(publishVisitStatus(event.source?.id));
});

self.addEventListener('sync', event => {
  if (event.tag !== visits.syncTag) return;
  event.waitUntil((async () => {
    const pending = (await visits.list()).filter(draft => draft.queued);
    if (!pending.length) return;
    const state = await visits.getJournal();
    let changed = false;
    try {
      for (const draft of pending) {
        try {
          await visits.deliver(draft, state);
          changed = await visits.acknowledge(draft) || changed;
        } catch (error) {
          if (!visits.needsCorrection(error)) throw error;
          changed = await visits.reject(draft, error.message) || changed;
        }
      }
    } finally {
      if (changed) {
        await visits.saveWorkspace(state).catch(() => {});
        await publishVisitStatus();
      }
    }
  })());
});

self.addEventListener('fetch', event => {
  const {request} = event;
  const url = new URL(request.url);
  if (request.method !== 'GET' || url.origin !== self.location.origin) return;
  const page = request.mode === 'navigate' && (url.pathname === '/' || pages.includes(url.pathname));
  if (!page && !assets.includes(url.pathname)) return;

  // Only public shell assets are cached here. Journal requests go straight to the server.
  event.respondWith((async () => {
    const cache = await caches.open(cacheName);
    const key = url.pathname === '/' ? shell : url.pathname;
    try {
      const response = await fetch(request);
      if (response.ok) await cache.put(key, response.clone()).catch(() => {});
      return response;
    } catch (error) {
      const cached = await cache.match(key);
      if (cached) return cached;
      throw error;
    }
  })());
});
