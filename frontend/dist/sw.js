/* StudyPilot service worker: makes the app open fast and work offline.
   - App files (/assets/...) never change once built, so they are served from the phone's cache.
   - Pages: try the internet first; if offline, open the saved copy of the app.
   - /api/... (lessons, AI) always go to the server; saved lessons are stored by the app itself. */
const VERSION = 'sp-v1'
const SHELL = ['/', '/manifest.json', '/icons/icon-192.png', '/icons/icon-512.png']

self.addEventListener('install', (event) => {
  event.waitUntil(caches.open(VERSION).then((c) => c.addAll(SHELL)).catch(() => null))
  self.skipWaiting()
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => Promise.all(keys.filter((k) => k !== VERSION).map((k) => caches.delete(k)))).then(() => self.clients.claim())
  )
})

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return
  const url = new URL(req.url)

  if (url.origin === self.location.origin && url.pathname.startsWith('/api/')) return // always live

  // built app files and fonts: cache first (they never change)
  if (url.pathname.startsWith('/assets/') || url.pathname.startsWith('/icons/') || url.hostname.includes('fonts.g')) {
    event.respondWith(
      caches.match(req).then(
        (hit) =>
          hit ||
          fetch(req).then((res) => {
            if (res.ok || res.type === 'opaque') {
              const copy = res.clone()
              caches.open(VERSION).then((c) => c.put(req, copy))
            }
            return res
          })
      )
    )
    return
  }

  // pages: internet first, saved app when offline
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone()
          caches.open(VERSION).then((c) => c.put('/', copy))
          return res
        })
        .catch(() => caches.match('/'))
    )
  }
})