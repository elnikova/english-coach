/* The service worker keeps the app usable while the laptop is off. The page
   comes from the cache at once; data is fetched from the network first and,
   when there is none, from the last saved snapshot. Nothing has to be
   downloaded by hand: the cache fills itself while you use the app online. */

/* The version is not taken from this line but from the files themselves: the
   page asks for /sw.js?v=<build stamp>, so after any interface change the
   browser sees a new worker and rebuilds the shell cache. */
const BUILD = new URL(self.location.href).searchParams.get('v') || 'dev';
const VERSION = 'coach-' + BUILD;
const SHELL = VERSION + '-shell';   // page, styles, script, manifest
// The data snapshot is not tied to the build: the interface changing is no
// reason to throw away the vocabulary you could read on the train.
const DATA = 'coach-data';          // /api responses

// The typefaces go into the shell too, or offline the page falls back to
// whatever the phone has and the words look like another app.
const FONTS = ['literata-latin-wght-normal', 'literata-latin-ext-wght-normal',
               'literata-cyrillic-wght-normal', 'literata-cyrillic-ext-wght-normal',
               'literata-latin-wght-italic',
               'ibm-plex-sans-latin-wght-normal', 'ibm-plex-sans-latin-ext-wght-normal',
               'ibm-plex-sans-cyrillic-wght-normal', 'ibm-plex-sans-cyrillic-ext-wght-normal']
  .map((name) => '/fonts/' + name + '.woff2');
const SHELL_PATHS = ['/', '/app.css', '/app.js', '/manifest.json', ...FONTS];
// What is kept offline. /api/review is not cached on its own: the deck is
// built from /api/words, or every filter would be a separate cache entry.
const DATA_PATHS = ['/api/stats', '/api/words', '/api/collections',
                    '/api/materials', '/api/categories', '/api/warmup',
                    '/api/irregulars', '/api/tips', '/api/book', '/api/progress'];

/* Take a snapshot of the data now, rather than hoping the right tab gets
   opened before the laptop goes off. The review deck is built from the saved
   vocabulary, so without /api/words there is no deck — and finding that out
   with the laptop already off is too late. Failures are tolerated one by one:
   a missing snapshot must never stop the worker from installing, or the app
   would not open offline at all. */
async function saveSnapshot() {
  const cache = await caches.open(DATA);
  await Promise.allSettled(DATA_PATHS.map(async (path) => {
    const response = await fetch(path, {credentials: 'same-origin'});
    if (response.ok) await cache.put(path, response.clone());
  }));
  await stamp(cache);
}

/* When the saved copy was last written. Without it, an empty cache and a cache
   that was never filled look the same, and they have different causes: one is
   the browser throwing the data away, the other is the app never saving it. */
async function stamp(cache) {
  try {
    await cache.put('/when-saved', new Response(new Date().toISOString()));
  } catch (error) { /* nothing to report: this is only a note to ourselves */ }
}

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL);
    await cache.addAll(SHELL_PATHS);
    await saveSnapshot();
    self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    // Drop the shells of earlier versions so they do not pile up
    for (const name of await caches.keys()) {
      if (name !== DATA && !name.startsWith(VERSION)) await caches.delete(name);
    }
    await self.clients.claim();
    await saveSnapshot();        // a new build starts from fresh cards
  })());
});

/* The shell: served from the cache at once, with a fresh copy quietly stored
   for next time. That is what makes the app open instantly and work with the
   laptop off — but it also means the copy on screen is the previous one. So
   whenever the fresh page turns out to be newer, the page is told, and it
   offers to reload. Without that, a change needed two reloads to appear and
   looked like it had not been saved. */
async function shellFirst(request, key) {
  const cache = await caches.open(SHELL);
  const cached = await cache.match(key);
  const fresh = fetch(request).then(async (response) => {
    if (response.ok) {
      await cache.put(key, response.clone());
      if (key === '/') await announceNewBuild(response.clone());
    }
    // A gateway's error page is not the app: never hand it over as one
    return response.status >= 500 ? null : response;
  }).catch(() => null);
  return cached || (await fresh)
      || new Response('The app is not running on the computer right now.',
                      {status: 503, statusText: 'App not running',
                       headers: {'Content-Type': 'text/plain; charset=utf-8'}});
}

/* The server stamps the page with the date of the newest interface file. If the
   stamp that just arrived is not the one this worker was installed with, a
   newer version is on the laptop. */
async function announceNewBuild(response) {
  let stamp = '';
  try {
    stamp = (/data-build="([^"]+)"/.exec(await response.text()) || [])[1] || '';
  } catch (error) { return; }
  if (!stamp || stamp === BUILD) return;
  for (const client of await self.clients.matchAll({includeUncontrolled: true})) {
    client.postMessage({type: 'new-build', build: stamp});
  }
}

/* Mark answers built from the cache: that is how the page knows it is showing
   a snapshot, even before the browser has flipped navigator.onLine.
   The headers are rebuilt so the server's Content-Encoding is not carried over. */
async function fromCache(response) {
  return new Response(await response.blob(), {
    status: 200,
    headers: {'Content-Type': 'application/json; charset=utf-8', 'X-Coach-Cache': '1'},
  });
}

/* Data: network first, because it changes; with no network, the last snapshot.
   "No network" is not only a broken connection. When the app is reached through
   something that proxies to it — Tailscale Serve, say — a computer that is on
   with the app not running answers 502 instead of failing, and a page that
   passes that through shows "Bad Gateway" while a perfectly good snapshot sits
   in the cache. Anything from 500 up means the app is not really there. */
async function dataFirst(request, url) {
  const cache = await caches.open(DATA);
  try {
    const response = await fetch(request);
    if (response.status >= 500) throw new Error('the app answered ' + response.status);
    // Only the bare path is the snapshot. /api/book?kind=gap is one sheet, not
    // the overview, and must neither overwrite it nor be answered with it.
    if (response.ok && !url.search && DATA_PATHS.includes(url.pathname)) {
      await cache.put(url.pathname, response.clone());
      await stamp(cache);
    }
    return response;
  } catch (error) {
    const cached = url.search ? null : await cache.match(url.pathname);
    if (cached) return fromCache(cached);
    if (url.pathname === '/api/review') return reviewFromCache(url, cache);
    return new Response(JSON.stringify({error: 'offline'}),
      {status: 503, headers: {'Content-Type': 'application/json'}});
  }
}

/* The review deck without a server: take the saved vocabulary and repeat the
   same selection the server makes — learned apart, favourites apart, the rest
   by their due date. */
async function reviewFromCache(url, cache) {
  const snapshot = await cache.match('/api/words');
  if (!snapshot) {
    return new Response(JSON.stringify(
      {error: 'The cards have not been saved on this device yet'}),
      {status: 503, statusText: 'No snapshot',
       headers: {'Content-Type': 'application/json'}});
  }
  const {words} = await snapshot.json();
  const scope = url.searchParams.get('collection') || '';
  const size = Number(url.searchParams.get('size') || 0);
  const full = url.searchParams.get('complete') === '1';
  const today = new Date().toISOString().slice(0, 10);
  const complete = (w) => (w.examples || []).length > 0;
  let deck, due = null;
  if (scope === 'favorites') {
    deck = words.filter((w) => w.favorite && !w.learned);
  } else if (scope === 'learned') {
    deck = words.filter((w) => w.learned);
  } else if (scope === 'study') {
    deck = words.filter((w) => !w.learned && (!full || complete(w)));
  } else {
    deck = words.filter((w) => !w.learned && (!w.due || w.due <= today));
    due = deck.length;                       // before the session is cut out of it
    if (scope) deck = deck.filter((w) => (w.collections || []).includes(Number(scope)));
    if (full) deck = deck.filter(complete);
    // The same order as the server: cards already on the ladder come back first
    deck.sort((a, b) => ((a.reps ? 0 : 1) - (b.reps ? 0 : 1))
                        || String(a.due).localeCompare(String(b.due)) || a.id - b.id);
  }
  if (size > 0) deck = deck.slice(0, size);
  const body = {words: deck, offline: true};
  if (due !== null) body.due_total = due;
  return new Response(JSON.stringify(body),
    {headers: {'Content-Type': 'application/json', 'X-Coach-Cache': '1'}});
}

self.addEventListener('fetch', (event) => {
  const {request} = event;
  if (request.method !== 'GET') return;            // the page sends changes itself
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname === '/api/export') return;      // a file download always comes from the server

  if (request.mode === 'navigate' || url.pathname === '/' || url.pathname === '/index.html') {
    return event.respondWith(shellFirst(request, '/'));
  }
  if (url.pathname === '/app.css' || url.pathname === '/app.js'
      || url.pathname.startsWith('/fonts/')) {
    return event.respondWith(shellFirst(request, url.pathname));
  }
  if (url.pathname.startsWith('/api/')) {
    return event.respondWith(dataFirst(request, url));
  }
  if (url.pathname === '/manifest.json') {
    return event.respondWith(caches.match(url.pathname).then((r) => r || fetch(request)));
  }
});
