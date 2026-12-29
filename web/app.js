// ---------- Helpers ----------
const $ = (id) => document.getElementById(id);
function h(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value === true) node.setAttribute(key, '');
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  // 0 is dropped too: it comes out of expressions like w.learned && h(...)
  for (const child of children.flat())
    if (child != null && child !== false && child !== '' && child !== 0) node.append(child);
  return node;
}
/* Changes the laptop has not confirmed. They sit in the phone's browser until
   the app answers, and those it could not be reached for go out one by one
   later. */
const QUEUE_KEY = 'coach-pending';
let staleData = false;          // the latest data came from the cache, not the laptop
function pending() {
  try { return JSON.parse(localStorage.getItem(QUEUE_KEY) || '[]'); } catch (e) { return []; }
}
function savePending(list) {
  // Returns false when the browser refused to keep it — private mode, or a body
  // too large for the storage quota. The caller has to say so: pretending a
  // change is safe when it was dropped is worse than an error.
  try { localStorage.setItem(QUEUE_KEY, JSON.stringify(list)); return true; }
  catch (e) { return false; }
}
/* What may wait in the queue. Only small decisions about one card: they mean
   the same thing whenever they arrive, and they cost nothing to repeat.
   Everything else is deliberately left out — a lesson or a new card needs the
   model, and a task for the assistant must never run hours later with nobody
   watching the answer. */
const QUEUEABLE = [
  /^\/api\/review\/\d+$/,                       // learned, later, bring back
  /^\/api\/words\/\d+$/,                        // level, category, star, note, rename
  /^\/api\/words\/\d+\/collections$/,
  /^\/api\/materials\/\d+$/,                    // lesson notes and level
  /^\/api\/warmup\/answer$/,                   // one answer on today's sheet
  /^\/api\/tips\/known$/,                      // a tip known, or back to learn
];
function canQueue(path, method) {
  const clean = String(path).split('?')[0];
  return method !== 'DELETE' && QUEUEABLE.some((shape) => shape.test(clean));
}
/* Being sent by this page at the moment: written down like the rest, but not
   for the queue to send a second time, nor to be shown as waiting. */
const live = new Set();
const waitingChanges = () => pending().filter((c) => !live.has(c.id));
function dropChange(item) {
  const list = pending(), text = JSON.stringify(item);
  // A change kept by an earlier version of the page has no id
  const at = list.findIndex((c) => (item.id ? c.id === item.id : JSON.stringify(c) === text));
  if (at >= 0) list.splice(at, 1);
  return savePending(list);
}
/* What a change is about. Two changes to the same thing only mean what they
   should in the order they were made; the rest do not depend on each other. */
function changeTarget(path, body) {
  const clean = String(path).split('?')[0];
  const word = /^\/api\/(?:words|review)\/(\d+)/.exec(clean);
  return word ? 'word ' + word[1] : `${clean} ${(body && (body.key || body.id)) || ''}`;
}
const isWaiting = (target) => waitingChanges().some((c) => changeTarget(c.path, c.body) === target);

/* Changes the app refused. Said until dismissed, a reload included: they are
   no longer in the queue, so nothing else remembers them. */
const UNSAVED_KEY = 'coach-unsaved';
let unsaved = 0;
try { unsaved = Number(localStorage.getItem(UNSAVED_KEY)) || 0; } catch (e) {}
function setUnsaved(count) {
  unsaved = count;
  try { localStorage.setItem(UNSAVED_KEY, String(count)); } catch (e) { /* this page still knows */ }
}
let flushing = null;
/** Send what is waiting. Asked again while it runs, it is still the same run.
    Gives back false when there was no connection to send it over. */
function flushPending() {
  if (!flushing) flushing = sendPending().finally(() => { flushing = null; });
  return flushing;
}
/* The queue is read again at every step and only the change just sent is taken
   out of it: a request can hang for a long time, and what was added meanwhile
   must still be there afterwards. */
async function sendPending() {
  if (!waitingChanges().length) return true;
  const held = new Set();
  let tips = false, reached = true;
  for (;;) {
    const item = waitingChanges().find((c) => !held.has(changeTarget(c.path, c.body)));
    if (!item) break;
    let res;
    try {
      res = await fetch(item.path, {
        method: item.method,
        headers: item.body ? {'Content-Type': 'application/json'} : undefined,
        body: item.body ? JSON.stringify(item.body) : undefined,
      });
    } catch (e) { reached = false; break; }   // everything waits for later
    // 5xx is the server's fault, so try again later, and let nothing newer
    // about the same thing go ahead of it
    if (res.status >= 500) { held.add(changeTarget(item.path, item.body)); continue; }
    if (!dropChange(item)) break;
    // 4xx means this change no longer makes sense (the word is gone, the
    // collection does not exist): it is dropped, but not passed off as saved.
    if (!res.ok) setUnsaved(unsaved + 1);
    if (item.path === TIP_KNOWN) tips = true;
  }
  showOffline();
  // The saved tips are from before these marks, and nothing else would renew them
  if (tips) api('/api/tips').catch(() => {});
  return reached;
}
/* Changes on their way right now, by what they are about. A request to a laptop
   that is asleep hangs for a long time and only then joins the queue, so a
   newer change to the same thing waits for it to end one way or the other. */
const running = new Map();
function inTurn(target, send) {
  const mine = (running.get(target) || Promise.resolve()).then(send, send);
  running.set(target, mine);
  const done = () => { if (running.get(target) === mine) running.delete(target); };
  mine.then(done, done);
  return mine;
}

// Nothing here changes a card or depends on one, so it need not wait for them
const UNORDERED = ['/api/start', '/api/chat', '/api/book/answer', '/api/assistant/reset'];
function needsComputer() {
  // Nothing is pretended here: this one needs the laptop, so it waits for you
  const error = new Error('This needs the app on your computer, so it has to wait'
                          + ' until it is reachable again');
  error.offline = true;
  return error;
}

async function api(path, options = {}) {
  const method = options.method || (options.body ? 'POST' : 'GET');
  if (method === 'GET') return request(path, method, options);
  if (canQueue(path, method)) return change(path, method, options);
  if (!UNORDERED.includes(path)) {
    // This may touch many things at once, so whatever was changed before goes
    // first. When that finds no connection, trying again here would only hang
    // for as long once more.
    const ended = await Promise.allSettled([...running.values()]);
    if (ended.some((r) => r.value && r.value.offline)) throw needsComputer();
    if (waitingChanges().length && !await flushPending()) throw needsComputer();
    if (waitingChanges().length && path === '/api/review/resume-all') {
      // A “Later” still waiting would put its card off again after this
      throw new Error('Earlier changes are still waiting to be saved — try again when they are');
    }
  }
  return request(path, method, options);
}
/* A change that may wait. It is written down before it is sent and crossed out
   when the app has answered, so closing the page in between loses nothing. */
function change(path, method, options) {
  const item = {id: Date.now().toString(36) + Math.random().toString(36).slice(2),
                path, method, body: options.body || null};
  const target = changeTarget(path, item.body);
  live.add(item.id);
  const kept = savePending([...pending(), item]);
  const hold = (offline) => {
    live.delete(item.id);
    if (!kept) throw new Error('There is no room left in this browser to hold the change —'
                               + ' nothing was saved');
    showOffline();
    return {ok: true, queued: true, offline};
  };
  return inTurn(target, async () => {
    // An older change to the same thing goes first, or arriving later it would
    // undo this one. While it cannot go, this one waits behind it.
    if (isWaiting(target)) {
      const reached = await flushPending();
      if (isWaiting(target)) return hold(!reached);
    }
    try {
      const data = await request(path, method, options);
      dropChange(item);
      return data;
    } catch (err) {
      if (err.offline) return hold(true);
      dropChange(item);                  // refused, and the caller says so
      throw err;
    } finally { live.delete(item.id); }
  });
}
async function request(path, method, options) {
  let res;
  try {
    res = await fetch(path, {
      method,
      headers: options.body ? {'Content-Type': 'application/json'} : undefined,
      body: options.body ? JSON.stringify(options.body) : undefined,
    });
  } catch (error) {
    // The service worker handles reads offline; only changes reach this point
    if (method === 'GET') {
      staleData = true; showOffline();        // say it on screen, not only here
      throw new Error('No connection to the app');
    }
    throw needsComputer();
  }
  if (method === 'GET') {
    // The worker marks cached snapshots — that is how we know the laptop is away
    staleData = res.headers.get('X-Coach-Cache') === '1';
    showOffline();
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 503) { staleData = true; showOffline(); }
    if (res.status === 503 && data.error === 'offline') throw new Error('Nothing saved for offline yet');
    // A blank message is the worst kind: it says something broke and nothing else
    throw new Error(data.error || res.statusText
                    || `The app answered with ${res.status} and no explanation`);
  }
  return data;
}
/* The error message. What the server sends describes what happened; a person
   also needs a way forward, so one is added according to the kind of error. */
const WAY_OUT = [
  [/needs the app on your computer/i,
   'Nothing was lost — try again once the laptop is reachable.'],
  [/no room left in this browser/i,
   'Close some tabs or reload the page, then try again.'],
  [/not been saved on this device|nothing saved for offline yet|no connection to the app/i,
   'Open the app once while the computer is on — the cards are saved then, and stay.'],
  [/failed to fetch|networkerror|load failed/i,
   'The computer with the app is not reachable. Small changes to a card are saved here'
   + ' and will go through by themselves.'],
  [/quota|rate limit|429|resource_exhausted/i,
   'The free Gemini limit is used up for now. Try again in a few minutes.'],
  [/look at the terminal|something went wrong/i,
   'Look at the terminal where the app is running — the details are there.'],
  [/already in your vocabulary/i, 'Open that card instead of making a second one.'],
  [/not found/i, 'It may have been deleted. Refresh the page.'],
];

function errorText(err) {
  const message = (err && err.message) ? err.message : 'Something went wrong';
  const hint = (WAY_OUT.find(([test]) => test.test(message)) || [])[1];
  // When the hint already says everything, the server text is not repeated
  return hint ? (/look at the terminal|something went wrong/i.test(message) ? hint
                 : `${message}. ${hint}`) : message;
}

function showError(node, err) { node.textContent = errorText(err); node.hidden = false; }

/* “Deleted — Undo”. Instead of a question before the action: it happens at
   once, and there are a few seconds to change your mind. A wrong press then
   costs one click, not a card. `token` is the key to the trash, or a function
   that takes the change back when nothing was deleted. */
let undoTimer = null;
function showUndo(text, token, after) {
  const box = $('undo'), go = $('undo-go');
  $('undo-text').textContent = text;
  box.hidden = false;
  go.hidden = !token;              // without a key this is just a message
  go.disabled = false;
  go.textContent = 'Undo';
  if (!token) {
    clearTimeout(undoTimer);
    undoTimer = setTimeout(() => { box.hidden = true; }, 6000);
    return;
  }
  clearTimeout(undoTimer);
  undoTimer = setTimeout(() => { box.hidden = true; }, 12000);
  go.onclick = async () => {
    go.disabled = true;
    try {
      await (typeof token === 'function' ? token() : api('/api/undo', {body: {token}}));
      $('undo-text').textContent = 'Brought back.';
      go.textContent = '';
      clearTimeout(undoTimer);
      undoTimer = setTimeout(() => { box.hidden = true; }, 3000);
      if (after) await after();
    } catch (err) { $('undo-text').textContent = errorText(err); go.disabled = false; }
  };
}
$('undo-close').onclick = () => { clearTimeout(undoTimer); $('undo').hidden = true; };

/* A newer version is on the laptop. The page on screen was served from the
   cache, so it is the previous one; saying so is better than leaving a change
   invisible until the second reload. */
function offerReload() {
  const box = $('undo'), go = $('undo-go');
  clearTimeout(undoTimer);                       // this one waits, it does not time out
  $('undo-text').textContent = 'A newer version of the app is ready.';
  go.hidden = false; go.disabled = false; go.textContent = 'Reload';
  go.onclick = () => location.reload();
  box.hidden = false;
}
/* Pronunciation. On phones the voice list arrives late, and speak() right
   after cancel() is often swallowed — so the voice is chosen separately and
   the previous phrase is cancelled only when it is really being spoken. */
/* Some browsers — mostly the ones built into other apps — have the property
   but nothing behind it. Asking for the voices there used to throw at load
   time and took the whole file down with it, so the engine is picked up once,
   defensively, and everything below goes through `synth`. */
const synth = (() => {
  try {
    const engine = window.speechSynthesis;
    return engine && typeof engine.speak === 'function' ? engine : null;
  } catch (e) { return null; }
})();
const canSpeak = !!synth;
if (canSpeak) {
  try {
    synth.getVoices();  // nudge the browser into loading the list
    synth.addEventListener('voiceschanged', () => {});
  } catch (e) { /* the list arrives later, or never */ }
}
function stopSpeaking() {
  // A browser that cannot speak also cannot stop: nothing to report either way.
  try { if (canSpeak) synth.cancel(); } catch (e) { /* the engine is already gone */ }
}
function safeVoices() {
  try { return (canSpeak && synth.getVoices()) || []; } catch (e) { return []; }
}
/* Which English to speak. It belongs to the device, not to the vocabulary:
   the voices installed on a phone and on a laptop are different sets, so the
   choice is kept in this browser and the other accent is still used as a
   fallback when the wanted one is not installed. */
let accent = 'en-us';
try { if (localStorage.getItem('coach-accent') === 'en-gb') accent = 'en-gb'; } catch (e) {}
function setAccent(code) {
  accent = code === 'en-gb' ? 'en-gb' : 'en-us';
  try { localStorage.setItem('coach-accent', accent); } catch (e) {}
}
function englishVoice() {
  const voices = safeVoices();
  const en = (code) => voices.find((v) => (v.lang || '').replace('_', '-').toLowerCase().startsWith(code));
  const other = accent === 'en-us' ? 'en-gb' : 'en-us';
  return en(accent) || en(other) || en('en') || null;
}
function speak(text, button) {
  if (!text) return;
  if (!canSpeak) {
    // Silence here looked like a broken button. Say what is wrong instead.
    if (button) {
      button.textContent = '⚠';
      button.title = 'This browser cannot speak. Open the app in Chrome or Safari;'
                   + ' in a browser inside another app speech is often missing.';
      setTimeout(() => { button.textContent = '🔊'; }, 4000);
    }
    return;
  }
  const say = () => {
    const phrase = new SpeechSynthesisUtterance(String(text));
    const voice = englishVoice();
    phrase.lang = voice ? voice.lang : 'en-GB';
    if (voice) phrase.voice = voice;
    phrase.rate = 0.95;
    let started = false;
    phrase.onstart = () => { started = true; if (button) button.classList.add('on'); };
    phrase.onend = phrase.onerror = () => { if (button) button.classList.remove('on'); };
    // Fail quietly: a phone may have no English voice at all
    setTimeout(() => {
      if (started || !button) return;
      button.textContent = '⚠';
      button.title = 'The browser has no English voice. Android: Settings → Languages & input'
                   + ' → Text-to-speech → install English. iPhone: Settings → Accessibility → Spoken Content.';
      setTimeout(() => { button.textContent = '🔊'; }, 4000);
    }, 1200);
    try {
      synth.resume();  // in case the engine is stuck on pause
      synth.speak(phrase);
    } catch (e) { if (button) button.classList.remove('on'); }
  };
  if (synth.speaking || synth.pending) {
    synth.cancel();
    setTimeout(say, 120);
  } else {
    say();
  }
}
/* The favourite star. The state is changed on the word object itself, so one
   click does not redraw the whole list. */
function starButton(w, after) {
  const label = () => (w.favorite ? '★' : '☆');
  const hint = () => (w.favorite ? 'Remove from favourites' : 'Add to favourites');
  const btn = h('button', {class: 'star' + (w.favorite ? ' on' : ''), type: 'button',
    title: hint(), 'aria-label': 'Favourite', 'aria-pressed': w.favorite ? 'true' : 'false',
    onclick: async (e) => {
      e.stopPropagation(); e.preventDefault();
      const next = w.favorite ? 0 : 1;
      btn.disabled = true;
      try {
        await api('/api/words/' + w.id, {body: {favorite: !!next}});
        w.favorite = next;
        btn.textContent = label(); btn.title = hint();
        btn.classList.toggle('on', !!next);
        btn.setAttribute('aria-pressed', next ? 'true' : 'false');
        refreshStats();
        if (after) after();
      } catch (err) { /* leave it as it was */ }
      btn.disabled = false;
    }}, label());
  return btn;
}
function speakButton(text) {
  return h('button', {class: 'speak', type: 'button', title: 'Pronunciation', 'aria-label': 'Play pronunciation',
                      onclick: (e) => { e.stopPropagation(); e.preventDefault();
                        speak(typeof text === 'function' ? text() : text, e.currentTarget); }}, '🔊');
}
function examplesList(examples, onDelete) {
  return h('ul', {class: 'examples'}, (examples || []).map((ex, i) => {
    const wrong = ex.correct === false;
    return h('li', null,
      h('div', {class: wrong ? 'ex-wrong' : ''},
        ex.correct !== undefined && h('span', {class: wrong ? 'mark bad' : 'mark ok'}, wrong ? '✗ ' : '✓ '),
        ex.tense && h('span', {class: 'chip tense'}, ex.tense), ex.tense && ' ',
        ex.own && h('span', {class: 'chip mine'}, 'mine'), ex.own && ' ',
        h('span', {class: 'en'}, ex.en), ' ', !wrong && speakButton(ex.en),
        onDelete && h('button', {class: 'speak', type: 'button', title: 'Remove this example',
                                 'aria-label': 'Remove this example',
                                 onclick: () => onDelete(i)}, '✕')),
      ex.uk && h('div', {class: 'uk'}, ex.uk));
  }));
}
function fileToBase64(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(new Error('Could not read the file'));
    reader.readAsDataURL(file);
  });
}
function segment(box, options, current, onPick) {
  box.replaceChildren(...options.map(([value, label, count, disabled]) =>
    h('button', {type: 'button', class: value === current ? 'on' : '', disabled: !!disabled,
                 'aria-pressed': String(value === current), onclick: () => onPick(value)},
      label, count != null && h('small', null, count))));
}

// ---------- Navigation ----------
const TITLES = {
  upload: ['Upload', 'Paste a phrase or text, or upload images, PDFs and text files — the agent turns them into a lesson.'],
  materials: ['Materials', 'Lessons the agent built from your material.'],
  words: ['Vocabulary', 'Add a word or phrase and the agent creates a card with a translation and examples.'],
  review: ['Review', 'Cards come back at growing intervals: the better you know a word, the less often you see it.'],
  warmup: ['Warm-up', 'One sheet a day, built from your own cards. Nothing to choose from — '
                      + 'you write the answer yourself.'],
  quiz: ['Quiz', 'Quizzes are built from your vocabulary and use no model requests.'],
  stats: ['Progress', 'How your practice is going and what your vocabulary is made of.'],
  verbs: ['Irregular verbs', 'Grouped by what the forms do, not by the alphabet — '
                             + 'put, cut and shut behave the same, so they sit together.'],
  tips: ['Tips & life hacks', 'Short rules worth keeping at hand.'],
  book: ['Exercises', 'Pick an exercise and practise twenty words at a time.'],
  chat: ['Coach', 'Write or speak in English — the coach replies and corrects your mistakes.'],
  assistant: ['Assistant', 'Describe a task in your own words. It checks the vocabulary first '
                           + 'and writes only after you confirm.'],
};
let meta = {categories: [], levels: []};
const loaders = {};
function activate(view) {
  document.querySelectorAll('.view').forEach((s) => s.classList.toggle('on', s.id === view));
  document.querySelectorAll('#nav button[data-view]').forEach((b) => b.classList.toggle('on', b.dataset.view === view));
  const [title, sub] = TITLES[view] || ['English Coach', ''];
  $('view-title').textContent = title; $('view-sub').textContent = sub;
  document.body.dataset.view = view;   // this is how the styles know which view is open
  try { localStorage.setItem('view', view); } catch (e) {}
}
/* The view lives in the address, not only in browser storage. That makes the
   back button work — in the installed app it used to just close it — and gives
   every lesson a link of its own. */
const VIEWS = [...document.querySelectorAll('#nav button[data-view]')].map((b) => b.dataset.view);

function routeFromHash() {
  const raw = decodeURIComponent((location.hash || '').replace(/^#\/?/, ''));
  const [view, id] = raw.split('/');
  return VIEWS.includes(view) ? {view, id: id || ''} : null;
}

function applyRoute() {
  const route = routeFromHash();
  if (!route) return;
  activate(route.view);
  $('scroll').scrollTop = 0;
  if (route.view === 'materials' && route.id) return openLesson(route.id);
  if (loaders[route.view]) loaders[route.view]();
}

/** Move to a view through the address; applyRoute redraws the page itself. */
function openView(view, id) {
  const target = '#' + view + (id ? '/' + id : '');
  if (location.hash === target) return applyRoute();
  location.hash = target;
}

window.addEventListener('hashchange', applyRoute);
document.querySelectorAll('#nav button[data-view]').forEach((b) => b.addEventListener('click', () => openView(b.dataset.view)));

// ---------- Theme ----------
const systemDark = window.matchMedia('(prefers-color-scheme: dark)');
function themeNow() {
  const picked = document.documentElement.dataset.theme;
  if (picked === 'light' || picked === 'dark') return picked;
  return systemDark.matches ? 'dark' : 'light';
}
function markTheme() {
  const now = themeNow();
  document.querySelectorAll('[data-theme-set]').forEach((b) => {
    const on = b.dataset.themeSet === now;
    b.classList.toggle('sel', on);
    b.setAttribute('aria-pressed', on ? 'true' : 'false');
  });
  const bar = document.querySelector('meta[name="theme-color"]');  // the browser bar colour on a phone
  if (bar) bar.content = now === 'dark' ? '#0f0b1f' : '#2a1b54';
}
document.querySelectorAll('[data-theme-set]').forEach((b) => b.addEventListener('click', () => {
  const mode = b.dataset.themeSet;
  document.documentElement.dataset.theme = mode;
  try { localStorage.setItem('coach-theme', mode); } catch (e) {}
  markTheme();
}));
systemDark.addEventListener('change', markTheme);
markTheme();
async function refreshStats() {
  try {
    meta = await api('/api/stats');
    for (const [id, n] of [['n-materials', meta.materials], ['n-words', meta.words], ['n-due', meta.due]]) {
      $(id).textContent = n; $(id).hidden = !n;
    }
    drawToday();
  } catch (e) {
    // A background refresh of the counters. Not worth making noise about: the
    // offline badge already reports a lost connection — but it should not
    // vanish silently either, so a trace stays in the console.
    console.warn('Stats are stale:', e.message);
  }
}

/* How much was done today. The rest of the app shows only what is left, and
   900 cards left is disheartening; this is the one place that shows movement. */
function drawToday() {
  const t = meta.today;
  const box = $('st-today');
  if (!t || !box) return;                // only the statistics page shows this
  const cards = (count) => `${count} ${count === 1 ? 'card' : 'cards'}`;
  const done = [t.learned && `${t.learned} learned`, t.postponed && `${t.postponed} put off`,
                t.warmup && `${t.warmup} right in the warm-up`].filter(Boolean);
  box.replaceChildren(
    h('div', {class: 'st-today-main'},
      h('div', {class: 'st-kicker'}, 'Today'),
      h('div', {class: 'st-big'}, t.done ? `${cards(t.done)} reviewed` : 'Nothing reviewed yet'),
      h('div', {class: 'st-sub'}, done.length ? done.join(' · ')
        : meta.due ? `${cards(meta.due)} are waiting for you.` : 'Nothing is due today.'),
      meta.due ? h('button', {class: 'btn primary sm st-go', type: 'button',
                              onclick: () => openView('review')}, 'Start review') : null),
    h('div', {class: 'st-streak' + (t.streak ? '' : ' st-streak-none')},
      h('div', {class: 'st-streak-n'}, String(t.streak)),
      h('div', {class: 'st-streak-l'}, t.streak === 1 ? 'day in a row' : 'days in a row')));
}

/* Collapsing the filters. The button only appears on a narrow screen — CSS
   does that — and this handles state, accessibility and the summary line. */
function setupFilterPanel(panelId, toggleId, summary) {
  const panel = $(panelId), toggle = $(toggleId);
  if (!panel || !toggle) return () => {};
  const apply = () => {
    const open = panel.classList.contains('open');
    toggle.setAttribute('aria-expanded', open ? 'true' : 'false');
    const text = summary ? summary() : '';
    const label = toggle.querySelector('span:first-child');
    if (label && text) label.textContent = text;
  };
  toggle.addEventListener('click', () => { panel.classList.toggle('open'); apply(); });
  return apply;
}

// ---------- Upload ----------
const typeNames = {text: 'Text', image: 'Image', pdf: 'PDF', file: 'File', files: 'Files'};
const MAX_FILES = 8, MAX_BYTES = 10 * 1024 * 1024;
let picked = [];
function renderPicked() {
  const total = picked.reduce((sum, f) => sum + f.size, 0);
  $('m-count').textContent = picked.length
    ? `${picked.length} of ${MAX_FILES} selected · ${(total / 1048576).toFixed(1)} MB`
    : 'No files selected';
  $('m-files').replaceChildren(...picked.map((f, i) =>
    h('span', {class: 'chip'}, f.name, ' ',
      h('button', {class: 'speak', type: 'button', 'aria-label': 'Remove ' + f.name,
                   onclick: () => { picked.splice(i, 1); renderPicked(); }}, '✕'))));
}
$('m-file').addEventListener('change', (e) => {
  for (const f of e.target.files) {
    if (!picked.some((p) => p.name === f.name && p.size === f.size)) picked.push(f);
  }
  e.target.value = ''; $('m-error').hidden = true; renderPicked();
});
$('material-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const text = $('m-text').value.trim();
  $('m-error').hidden = true;
  if (!text && !picked.length) return showError($('m-error'), new Error('add some text or a file'));
  if (picked.length > MAX_FILES) return showError($('m-error'), new Error(`too many files, ${MAX_FILES} at most`));
  if (picked.reduce((sum, f) => sum + f.size, 0) > MAX_BYTES)
    return showError($('m-error'), new Error('the files are over 10 MB in total'));
  $('m-submit').disabled = true; $('m-result').hidden = true;
  $('m-status').textContent = 'Building the lesson, this can take a minute…';
  try {
    const body = {text};
    body.files = await Promise.all(picked.map(async (f) => ({name: f.name, type: f.type, data: await fileToBase64(f)})));
    const res = await api('/api/materials', {body});
    // The form is cleared only once there is something to show for it. Emptying
    // it first meant a failed upload took the typed text with it.
    if (res.kind === 'words') {
      e.target.reset(); picked = []; renderPicked(); refreshStats();
      showWordsResult(res);
    } else if (res.material && res.material.id) {
      e.target.reset(); picked = []; renderPicked(); refreshStats();
      openView('materials', res.material.id);   // a lesson gets its own address
    } else {
      throw new Error('The app answered, but the lesson is not in the answer —'
                      + ' your text is still here, try again');
    }
  } catch (err) { showError($('m-error'), err); }
  finally { $('m-submit').disabled = false; $('m-status').textContent = ''; }
});
/* A word list from an article. Every line is a separate model request, so
   there is a pause between them: free Gemini allows about 10 a minute.
   A word already in the vocabulary costs nothing, so it is not waited on. */
const LIST_PAUSE = 12000;
let listStop = false;

function parseWordList(text) {
  return text.split('\n')
    .map((line) => line.trim())
    .filter((line) => line && !line.startsWith('#'))
    .map((line) => {
      const match = line.match(/^(.+?)\s+[—–-]\s+(.*)$/);
      return match ? {term: match[1].trim(), hint: match[2].trim()} : {term: line, hint: ''};
    })
    .filter((entry) => entry.term);
}

$('list-stop').addEventListener('click', () => { listStop = true; $('list-stop').disabled = true; });

$('list-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('list-error').hidden = true;
  const entries = parseWordList($('list-text').value);
  if (!entries.length) return showError($('list-error'), new Error('paste a list of words first'));

  listStop = false;
  const log = $('list-log'), bar = $('list-bar');
  log.replaceChildren(); bar.hidden = false;
  $('list-submit').disabled = true;
  $('list-stop').hidden = false; $('list-stop').disabled = false;

  const note = (text, kind) => log.prepend(h('div', {class: kind}, text));
  let created = 0, known = 0, failed = 0;

  for (let i = 0; i < entries.length; i++) {
    if (listStop) { note('Stopped.', 'muted'); break; }
    const {term, hint} = entries[i];
    $('list-status').textContent = `${i + 1} of ${entries.length} · ${term}`;
    bar.firstChild.style.width = `${(i / entries.length) * 100}%`;
    let spent = false;
    try {
      const res = await api('/api/words', {body: {term, hint}});
      if (res.existed) { known++; note(`${res.term} — already in your vocabulary`, 'muted'); }
      else {
        created++; spent = true;
        note(res.term, 'ok-line');
      }
    } catch (err) { failed++; spent = true; note(`${term} — ${err.message}`, 'bad-line'); }
    // Pause only after a real model request, and not after the last word
    if (spent && i < entries.length - 1 && !listStop) await new Promise((r) => setTimeout(r, LIST_PAUSE));
  }

  bar.firstChild.style.width = '100%';
  $('list-status').textContent = `Added ${created}` + (known ? `, already there ${known}` : '')
                               + (failed ? `, failed ${failed}` : '');
  $('list-submit').disabled = false; $('list-stop').hidden = true;
  if (created) refreshStats();
});

/** Material with no grammar: its words went straight into the vocabulary. */
function showWordsResult(res) {
  const group = (title, terms) => terms.length ? h('div', {style: 'margin-top:12px'},
    h('span', {class: 'label'}, `${title} · ${terms.length}`),
    h('div', {class: 'family'}, terms.map((t) => h('span', {class: 'chip'}, t)))) : null;
  $('m-result').replaceChildren(
    h('h3', null, res.added.length ? 'Added to your vocabulary' : 'Nothing new to add'),
    h('p', {class: 'muted'}, 'There was no grammar to build a lesson from, so these went straight into your vocabulary as cards.'),
    group('New cards', res.added),
    group('Already in your vocabulary', res.skipped),
    h('button', {class: 'btn primary', type: 'button', style: 'margin-top:16px',
                 onclick: () => openView('words')}, 'Open vocabulary'));
  $('m-result').hidden = false;
}
loaders.upload = () => { $('m-error').hidden = true; };

// ---------- Materials ----------
let allMaterials = [], materialLevel = '';
const lessonLevel = (m) => m.lesson.level || '';
const lessonKind = (m) => ((m.lesson.sections || []).length ? 'grammar' : 'vocabulary');
const LEVEL_NAMES = {A1: 'Beginner', A2: 'Elementary', B1: 'Intermediate',
                     B2: 'Upper-intermediate', C1: 'Advanced', C2: 'Proficient',
                     '': 'Level not set'};
const KINDS = [['grammar', 'Grammar'], ['vocabulary', 'Vocabulary']];
function lessonRow(m) {
  return h('div', {class: 'card row', style: 'justify-content:space-between'},
    h('div', null,
      h('b', null, m.title),
      h('div', {class: 'muted small'},
        `${typeNames[m.source_type] || m.source_type} · ${m.lesson.items.length} words and phrases · ${m.created_at}`)),
    h('button', {class: 'btn', type: 'button', onclick: () => openView('materials', m.id)}, 'Open'));
}
function renderMaterials() {
  const q = $('mf-search').value.trim().toLowerCase(), box = $('materials-list');
  const count = (lvl) => allMaterials.filter((m) => lessonLevel(m) === lvl).length;
  segment($('mf-level'), [['', 'All levels', allMaterials.length], ...meta.levels.map((l) => [l, l, count(l)])],
    materialLevel, (value) => { materialLevel = value; renderMaterials(); });
  const shown = allMaterials.filter((m) => (!materialLevel || lessonLevel(m) === materialLevel) &&
    (!q || m.title.toLowerCase().includes(q)));
  // Level → lesson type. Inside a group, in the order added, which follows the course.
  const groups = [...meta.levels, ''].map((lvl) => ({
    lvl, items: shown.filter((m) => lessonLevel(m) === lvl).sort((a, b) => a.id - b.id),
  })).filter((g) => g.items.length);
  box.replaceChildren(...groups.map((g) =>
    h('details', {class: 'group', open: true},
      h('summary', null,
        h('span', {class: 'chip lvl'}, g.lvl || '—'),
        h('span', {class: 'gname'}, LEVEL_NAMES[g.lvl] ?? g.lvl),
        h('span', {class: 'muted small'}, `${g.items.length} ${g.items.length === 1 ? 'lesson' : 'lessons'}`)),
      h('div', {class: 'gbody'}, KINDS.map(([kind, label]) => {
        const items = g.items.filter((m) => lessonKind(m) === kind);
        if (!items.length) return null;
        return h('div', {class: 'subgroup'},
          h('span', {class: 'label'}, `${label} · ${items.length}`),
          h('div', {class: 'stack'}, items.map(lessonRow)));
      })))));
  if (!shown.length) box.append(h('div', {class: 'empty'},
    allMaterials.length ? h('p', null, 'No lessons match these filters.') : [
      h('p', null, 'No lessons yet.'),
      h('button', {class: 'btn primary', type: 'button', onclick: () => openView('upload')}, 'Upload your first material')]));
}
loaders.materials = async () => {
  $('lesson').hidden = true; $('materials-home').hidden = false;
  if (!allMaterials.length) showSkeleton($('materials-list'), 4);
  try { await refreshStats(); allMaterials = (await api('/api/materials')).materials; renderMaterials(); }
  catch (err) {
    $('materials-list').replaceChildren(h('div', {class: 'empty'},
      h('div', null, errorText(err)),
      h('button', {class: 'btn', type: 'button', style: 'margin-top:12px',
        onclick: () => loaders.materials()}, 'Try again')));
  } finally { $('materials-list').removeAttribute('aria-busy'); }
};
$('mf-search').addEventListener('input', renderMaterials);

function normalize(text) {
  return String(text).toLowerCase().replace(/[’‘`]/g, "'").replace(/[.!?,;]+$/g, '').replace(/\s+/g, ' ').trim();
}
function exerciseBlock(exercise, number) {
  const questions = exercise.questions.map((q, i) => {
    const result = h('span', {class: 'small'});
    const accepted = q.answers.map(normalize);
    const verdict = (given) => {
      const right = accepted.includes(normalize(given));
      result.className = 'small ' + (right ? 'mark ok' : 'mark bad');
      result.textContent = right ? '✓ Correct' : '✗ Correct answer: ' + q.answers.join(' / ');
      return right;
    };
    let control;
    if (q.options && q.options.length) {
      control = h('div', {class: 'row'}, q.options.map((opt) =>
        h('button', {class: 'btn opt', type: 'button', onclick: (e) => {
          control.querySelectorAll('button').forEach((b) => b.classList.remove('right', 'wrong'));
          e.target.classList.add(verdict(opt) ? 'right' : 'wrong');
        }}, opt)));
    } else {
      const field = h('input', {type: 'text', class: 'grow', 'aria-label': 'Answer ' + (i + 1), autocomplete: 'off'});
      const check = () => { if (field.value.trim()) verdict(field.value); };
      field.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); check(); } });
      control = h('div', {class: 'row'}, field, h('button', {class: 'btn', type: 'button', onclick: check}, 'Check'));
    }
    return h('li', null, h('div', {class: 'en'}, q.prompt), control, result);
  });
  const key = h('ol', {class: 'key', hidden: true}, exercise.questions.map((q) => h('li', null, q.answers.join(' / '))));
  return h('div', {class: 'card exercise'},
    h('h3', null, `Exercise ${number}. ${exercise.title}`),
    exercise.instruction_uk && h('p', {class: 'muted'}, exercise.instruction_uk),
    h('ol', {class: 'questions'}, questions),
    h('button', {class: 'btn link no-print', type: 'button',
      onclick: (e) => { key.hidden = !key.hidden; e.target.textContent = key.hidden ? 'Show answers' : 'Hide answers'; }},
      'Show answers'),
    key);
}
function sectionBlock(section) {
  return h('div', {class: 'card'},
    h('h3', {class: 'sec'}, section.heading),
    section.explanation_uk && h('p', null, section.explanation_uk),
    section.table && h('div', {class: 'table-wrap'}, h('table', null,
      section.table.headers.length ? h('thead', null, h('tr', null, section.table.headers.map((c) => h('th', null, c)))) : null,
      h('tbody', null, section.table.rows.map((row) => h('tr', null, row.map((c) => h('td', null, c))))))),
    examplesList(section.examples));
}
/** Your own notes on a lesson: saved as soon as the field loses focus. */
function notesBox(m) {
  // role=status: a screen reader has to announce the change from “Saving…” to “Saved”
  const status = h('span', {class: 'muted small no-print', role: 'status', 'aria-live': 'polite'});
  const field = h('textarea', {rows: 3, 'aria-label': 'My notes',
                               placeholder: 'Your notes about this lesson — questions, examples from work, things to revise…'});
  field.value = m.notes || '';
  const grow = () => { field.style.height = 'auto'; field.style.height = field.scrollHeight + 'px'; };
  field.addEventListener('input', () => { grow(); status.textContent = ''; });
  field.addEventListener('blur', async () => {
    if (field.value === (m.notes || '')) return;
    status.textContent = 'Saving…';
    try { await api('/api/materials/' + m.id, {body: {notes: field.value}}); m.notes = field.value; status.textContent = 'Saved'; }
    catch (err) { status.textContent = errorText(err); }
  });
  setTimeout(grow, 0);
  return h('div', {class: 'card notes'},
    h('div', {class: 'row', style: 'justify-content:space-between;margin-bottom:8px'},
      h('h3', {style: 'margin:0'}, 'My notes'), status),
    field);
}
/** Open a lesson by the id in the address — works even when the page was
    opened straight from a link, before the lesson list has loaded. */
async function openLesson(id) {
  const known = allMaterials.find((m) => String(m.id) === String(id));
  if (known) return showLesson(known);
  $('lesson').hidden = true; $('materials-home').hidden = false;
  showSkeleton($('materials-list'), 3);
  try {
    allMaterials = (await api('/api/materials')).materials;
    const found = allMaterials.find((m) => String(m.id) === String(id));
    if (found) return showLesson(found);
    renderMaterials();
    showUndo('That lesson is no longer here.', null, null);
  } catch (err) {
    $('materials-list').replaceChildren(h('div', {class: 'empty'},
      h('div', null, errorText(err)),
      h('button', {class: 'btn', type: 'button', style: 'margin-top:12px',
        onclick: () => openLesson(id)}, 'Try again')));
  } finally { $('materials-list').removeAttribute('aria-busy'); }
}

function showLesson(m) {
  const lesson = m.lesson, box = $('lesson'), status = h('span', {class: 'muted small'});
  const sections = lesson.sections || [], exercises = lesson.exercises || [];
  async function add(indexes, button) {
    button.disabled = true;
    try {
      const r = await api('/api/words/from-material', {body: {material_id: m.id, indexes}});
      status.textContent = `Added: ${r.added}` + (r.skipped ? `, already there: ${r.skipped}` : '');
      if (indexes) button.textContent = 'Added'; else button.disabled = false;
      refreshStats();
    } catch (err) { status.textContent = errorText(err); button.disabled = false; }
  }
  // replaceChildren, unlike h(), would turn null into the text “null” — so filter it out
  const parts = [
    h('div', {class: 'row no-print', style: 'justify-content:space-between'},
      h('button', {class: 'btn link', type: 'button',
                   onclick: () => openView('materials')}, '← Back to lessons'),
      h('button', {class: 'btn', type: 'button', onclick: () => window.print()}, 'Print / save as PDF')),
    h('div', {style: 'margin:12px 0 20px'},
      h('h2', null, m.title),
      h('div', {class: 'row'},
        h('select', {class: 'no-print', 'aria-label': 'Lesson level', title: 'Lesson level', onchange: async (e) => {
          const wanted = e.target.value, had = lesson.level;
          try {
            await api('/api/materials/' + m.id, {body: {level: wanted}});
            lesson.level = wanted;
          } catch (err) {
            // Put the box back to what is really stored, and say what happened
            e.target.value = had || '';
            status.textContent = errorText(err);
          }
        }}, !lesson.level && h('option', {value: '', selected: true}, 'No level'),
          meta.levels.map((l) => h('option', {value: l, selected: l === lesson.level}, l))),
        h('span', {class: 'chip'}, sections.length ? 'Grammar' : 'Vocabulary'),
        h('span', {class: 'chip'}, lesson.topic_type === 'programming' ? 'Programming' : 'General'),
        h('span', {class: 'chip'}, typeNames[m.source_type] || m.source_type),
        m.file_name && h('span', {class: 'muted small'}, m.file_name))),
    h('div', {class: 'card'}, h('h3', null, 'About this material'), h('p', null, lesson.summary_uk),
      lesson.tips_uk.length ? h('div', {class: 'note'}, h('b', null, 'Watch out'),
        h('ul', {style: 'margin:0;padding-left:18px'}, lesson.tips_uk.map((t) => h('li', null, t)))) : null),
    notesBox(m),
    sections.length ? h('h3', {class: 'part'}, 'Theory') : null,
    h('div', {class: 'stack'}, sections.map(sectionBlock)),
    exercises.length ? h('h3', {class: 'part'}, 'Exercises') : null,
    h('div', {class: 'stack'}, exercises.map((ex, i) => exerciseBlock(ex, i + 1))),
    lesson.items.length ? h('div', {class: 'row', style: 'margin:26px 0 12px;justify-content:space-between'},
      h('h3', {style: 'margin:0;font-size:19px'}, 'Words and phrases'),
      h('div', {class: 'row no-print'}, status,
        h('button', {class: 'btn primary', type: 'button', onclick: (e) => add(null, e.target)}, 'Add all to vocabulary'))) : null,
    h('div', {class: 'stack'}, lesson.items.map((item, i) =>
      h('div', {class: 'card'},
        h('div', {class: 'row', style: 'justify-content:space-between'},
          h('div', null, h('span', {class: 'term'}, item.term), ' ', speakButton(item.term), ' ',
            h('span', {class: 'ipa'}, item.transcription), ' ', h('span', {class: 'pos'}, item.part_of_speech)),
          h('div', {class: 'row'}, h('span', {class: 'chip lvl'}, item.level), h('span', {class: 'chip'}, item.category),
            h('button', {class: 'btn no-print', type: 'button', onclick: (e) => add([i], e.target)}, 'Add'))),
        item.forms && h('div', {class: 'ipa'}, 'Forms: ', item.forms),
        h('div', {class: 'translation'}, item.translation_uk),
        h('div', {class: 'muted'}, item.definition_en),
        [['family', 'Word family'], ['synonyms', 'Synonyms']].map(([key, label]) =>
          (item[key] || []).length ? h('div', {style: 'margin-top:12px'},
            h('span', {class: 'label'}, label),
            h('div', {class: 'family'}, item[key].map((rel) =>
              h('span', {class: 'fam', title: [rel.translation_uk, rel.note_uk].filter(Boolean).join(' — ')},
                h('span', null, rel.term),
                rel.part_of_speech && h('span', {class: 'pos'}, rel.part_of_speech))))) : null),
        examplesList(item.examples)))),
    h('div', {class: 'no-print', style: 'margin-top:24px'},
      h('button', {class: 'btn danger', type: 'button', onclick: async (e) => {
        e.target.disabled = true;
        try {
          const res = await api('/api/materials/' + m.id, {method: 'DELETE'});
          refreshStats(); openView('materials');   // the address must not point at a deleted lesson
          showUndo(`Lesson “${m.title}” deleted. Words you had added stay in your vocabulary.`,
            res.undo, () => { refreshStats(); openView('materials', m.id); });
        } catch (err) { e.target.disabled = false; status.textContent = errorText(err); }
      }}, 'Delete lesson')),
  ];
  box.replaceChildren(...parts.filter((node) => node != null));
  activate('materials');
  $('materials-home').hidden = true; box.hidden = false; $('scroll').scrollTop = 0;
}

// ---------- Vocabulary ----------
const LETTERS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ'.split('');
const POS_GROUPS = [['noun', 'Nouns'], ['verb', 'Verbs'], ['adjective', 'Adjectives'],
                    ['adverb', 'Adverbs'], ['phrase', 'Phrases'], ['other', 'Other']];
/** The part of speech of a card; anything with several words counts as a phrase. */
function posGroup(w) {
  const pos = (w.part_of_speech || '').toLowerCase();
  // The order matters: “adverb” contains “verb”, “pronoun” contains “noun”
  if (/phrase|phrasal|idiom|expression|collocation/.test(pos)) return 'phrase';
  if (/adverb/.test(pos)) return 'adverb';
  if (/adjective/.test(pos)) return 'adjective';
  if (/pronoun|preposition|conjunction|determiner|article|interjection|numeral/.test(pos)) return 'other';
  if (/noun/.test(pos)) return 'noun';
  if (/verb/.test(pos)) return 'verb';          // modal and auxiliary verbs land here too
  if (/\s/.test((w.term || '').trim())) return 'phrase';   // unlabelled: decide by word count
  return 'other';
}
const posLabel = (key) => (POS_GROUPS.find(([k]) => k === key) || [, 'Other'])[1];
/* There is no "All" among the letters: ten thousand cards on one page is too
   many to draw or to read. The list opens on A. A search is the exception: it
   looks under every letter, and foundLetter can narrow what it found. One that
   finds too much stays under one letter too: "ти" alone is in four thousand. */
const MAX_FOUND = 500;
const looksEverywhere = (query, found) => !!query && found <= MAX_FOUND;
let allWords = [], wordPos = '', wordLetter = 'A', foundLetter = '';
/* An article is not what a phrase is filed under: "a bit" belongs with B next
   to "bite", "the former" with F. The server's term_key drops the article the
   same way, so the two agree on where a card sits. */
const sortName = (term) => {
  const text = String(term || '').trim();
  return text.replace(/^(a|an|the)\s+/i, '') || text;
};
const firstLetter = (w) => {
  const name = sortName(w.term);
  const c = name[0] ? name[0].toUpperCase() : '#';
  return LETTERS.includes(c) ? c : '#';
};
/** The letter to show, given the letters that have cards; '' means all of them (a search). */
function letterToShow(used, searching) {
  if (searching) return used.has(foundLetter) ? foundLetter : '';
  // Other filters can empty the chosen letter. The first one with cards is
  // shown meanwhile, and the choice is kept for when the filters are cleared.
  return used.has(wordLetter) ? wordLetter
    : [...LETTERS, '#'].find((c) => used.has(c)) || wordLetter;
}
/** The line above the cards: how many passed the filters, and how many of them are here. */
function countLine(shown, total, letter, query) {
  if (!total) return '';
  const cards = `${total} ${total === 1 ? 'card' : 'cards'}`;
  if (shown === total) return cards;
  const hint = looksEverywhere(query, total) ? ` · click ${letter} again to see them all`
    : query ? ' · pick a letter or type more' : '';
  return `${shown} of ${cards}, under ${letter}${hint}`;
}
/* A search also reads the inside of the cards: the definition, the examples and
   her note. Those cards come after the ones whose word or translation matched,
   under a line of their own, or "run" would drown in every sentence that has it.
   Two letters are in nearly every sentence, so the inside is read from three on. */
const INSIDE_FROM = 3, MAX_INSIDE = 100;
const matchesWord = (w, q) => !q || w.term.toLowerCase().includes(q)
  || (w.translation || '').toLowerCase().includes(q);
// An imported file can hold examples of any shape; one odd card must not stop the search
const matchesInside = (w, q) => q.length >= INSIDE_FROM
  && [w.definition, w.note, ...(Array.isArray(w.examples) ? w.examples : []).flatMap((e) => [e?.en, e?.uk])]
    .some((text) => String(text || '').toLowerCase().includes(q));
/** The line above the cards that matched only inside: how many are here, out of
    how many. wide: the list shows every letter unless one was clicked. */
function insideLine(count, total, letter, wide) {
  const cards = `${total} ${total === 1 ? 'card' : 'cards'}`;
  return 'In definitions, examples and notes: '
    + (count === total ? cards : `${count} of ${cards}, under ${letter}`)
    + (count !== total && wide ? ` · click ${letter} again to see them all` : '')
    + (count > MAX_INSIDE ? ` · the first ${MAX_INSIDE} are here, type more to narrow it` : '');
}
const findWord = (term) => allWords.find((w) => w.term.toLowerCase() === String(term).toLowerCase());
function fillFilters() {
  const fill = (select, first, values) => {
    const keep = select.value;
    select.replaceChildren(h('option', {value: ''}, first), ...values.map((v) => h('option', {value: v}, v)));
    select.value = values.includes(keep) ? keep : '';
  };
  fill($('f-category'), 'All categories', meta.categories);
  fill($('f-level'), 'All levels', meta.levels);
  const keep = $('f-collection').value;
  $('f-collection').replaceChildren(h('option', {value: ''}, 'All collections'),
    ...(meta.collections || []).map((c) => h('option', {value: String(c.id)}, `${c.name} (${c.words})`)));
  $('f-collection').value = (meta.collections || []).some((c) => String(c.id) === keep) ? keep : '';
}
/** The collection chips on a card: a click puts the word in or takes it out. */
/* A word's collections. Collapsed, only the ones it already belongs to are
   shown; the full list opens on a button, because there can be many and
   there is no need to see them every time. */
function collectionsBlock(w) {
  const all = meta.collections || [];
  if (!all.length) return null;
  const mine = () => all.filter((c) => (w.collections || []).includes(c.id));

  const chips = h('div', {class: 'family'});
  const draw = () => {
    const inside = mine();
    chips.replaceChildren(...inside.map((c) => h('span', {class: 'fam flat'}, c.name)));
    chips.hidden = !inside.length;
    button.textContent = inside.length ? '+ Change collections' : '+ Add to collection';
  };

  // size is at least 3 so the select reads as a multiple-choice list straight
  // away, rather than as an ordinary dropdown
  const select = h('select', {multiple: true, size: Math.min(Math.max(all.length, 3), 6),
    'aria-label': 'Collections for this word'},
    all.map((c) => h('option', {value: String(c.id)}, `${c.name} (${c.words})`)));
  const saveBtn = h('button', {class: 'btn primary sm', type: 'button', onclick: () => save()}, 'Save');
  const form = h('div', {class: 'coll-pick', hidden: true}, select,
    h('p', {class: 'muted small', style: 'margin:6px 0 0'},
      'Hold Ctrl (⌘ on a Mac) to pick more than one.'),
    h('div', {class: 'row', style: 'margin-top:10px'}, saveBtn,
      h('button', {class: 'btn link sm', type: 'button', onclick: () => close()}, 'Cancel')));

  function open() {
    const inside = (w.collections || []);
    for (const option of select.options) option.selected = inside.includes(Number(option.value));
    form.hidden = false; button.disabled = true;
  }
  function close() { form.hidden = true; button.disabled = false; }
  async function save() {
    const wanted = [...select.selectedOptions].map((o) => Number(o.value));
    const now = w.collections || [];
    const changes = [...all.filter((c) => wanted.includes(c.id) && !now.includes(c.id))
                            .map((c) => [c.id, true]),
                     ...all.filter((c) => !wanted.includes(c.id) && now.includes(c.id))
                            .map((c) => [c.id, false])];
    saveBtn.disabled = true;
    try {
      for (const [id, on] of changes) {
        await api(`/api/words/${w.id}/collections`, {body: {collection_id: id, on}});
      }
      w.collections = wanted;
      draw(); close();
      await refreshStats(); fillFilters();   // counters in the filters and in the collection list
    } catch (err) { showError($('w-error'), err); }
    saveBtn.disabled = false;
  }

  const button = h('button', {class: 'btn link sm', type: 'button', onclick: () => open()}, '');
  draw();
  return h('div', {class: 'collections', style: 'margin-top:18px'},
    h('span', {class: 'label'}, 'Collections'), chips, button, form);
}
/* Redraw one card in place. The whole list is left alone: otherwise the card
   would collapse and the page would jump to the top. */
function refreshCard(node, w) {
  if (!node) return null;
  const fresh = wordCard(w);
  if (node.open) fresh.openCard();
  node.replaceWith(fresh);
  return fresh;
}
/** Clear the filters, open the word's card and highlight it. */
function revealWord(term) {
  $('f-search').value = ''; $('f-category').value = ''; $('f-level').value = ''; $('f-collection').value = '';
  $('f-status').value = 'all';  // the word may already be marked learned
  wordPos = '';
  turnToWord(term);
}
/** Turn to the word's letter and open its card; false when another filter hides it. */
function turnToWord(term) {
  const before = [wordLetter, foundLetter];
  wordLetter = firstLetter(findWord(term) || {term}); foundLetter = '';
  renderWords();
  if (focusWord(term)) return true;
  [wordLetter, foundLetter] = before;
  renderWords();
  return false;
}
/** Open the word's card in the list as it is filtered now; false when the filters hide it. */
function focusWord(term) {
  const card = $('words-list').querySelector(`[data-term="${CSS.escape(String(term).toLowerCase())}"]`);
  if (!card) return false;
  $('words-list').querySelectorAll('.word[open]').forEach((d) => { if (d !== card) d.open = false; });
  card.openCard();
  card.scrollIntoView({block: 'center', behavior: 'smooth'});
  card.classList.remove('flash'); void card.offsetWidth; card.classList.add('flash');
  return true;
}
/* Word family and synonyms are words, not cards. The model lists them with
   every card; one that already has a card of its own is a link to it, the
   rest are plain text — nothing is made from them unless she adds it herself. */
function relatedWords(items) {
  return h('div', {class: 'rel-list'}, items.map((rel) => {
    const own = rel.term && findWord(rel.term);
    const hint = [rel.translation_uk, rel.note_uk].filter(Boolean).join(' — ');
    const pos = rel.part_of_speech && h('span', {class: 'pos'}, rel.part_of_speech);
    return own
      ? h('button', {class: 'rel rel-link', type: 'button', title: hint ? `${hint} · open the card` : 'Open the card',
                     onclick: (e) => { e.preventDefault(); revealWord(own.term); }},
          h('span', {class: 'rel-term'}, rel.term), pos)
      : h('span', {class: 'rel', title: hint}, h('span', {class: 'rel-term'}, rel.term), pos);
  }));
}
function relatedBlock(w, key, label) {
  const items = w[key] || [];
  if (!items.length) return null;
  return h('div', {style: 'margin-top:14px'},
    h('span', {class: 'label'}, label), relatedWords(items));
}
/** A short card with no examples, or an old one with no lists — filled out in one request. */
function enrichBlock(w) {
  const partial = !(w.examples || []).length;
  if (!partial && ((w.family || []).length || (w.synonyms || []).length)) return null;
  // role=status: a screen reader has to announce the change from “Saving…” to “Saved”
  const status = h('span', {class: 'muted small', role: 'status', 'aria-live': 'polite'});
  const btn = h('button', {class: 'btn link sm no-print', type: 'button', onclick: async () => {
    const node = btn.closest('.word');
    btn.disabled = true; status.textContent = 'Looking…';
    try {
      const res = await api(`/api/words/${w.id}/enrich`, {body: {}});
      Object.assign(w, res.word || {});
      refreshStats();
      refreshCard(node, w);
    } catch (err) { btn.disabled = false; status.textContent = errorText(err); }
  }}, partial ? '+ Complete this card' : '+ Find word family and synonyms');
  return h('div', {class: 'row', style: 'margin-top:14px'}, btn, status);
}
/* Editing the term in the card's own heading: the spelling decides which
   letter the card sits under in the vocabulary, so "a bit" sometimes has to
   become plain "bit". The other fields are not editable here. */
function termEditor(w) {
  const view = h('span', {class: 'term'}, w.term);
  const input = h('input', {class: 'term-edit', type: 'text', hidden: true, 'aria-label': 'Word or phrase'});
  const close = () => {
    input.hidden = true; ok.hidden = true; no.hidden = true;
    view.hidden = false; pencil.hidden = false;
  };
  const open = () => {
    input.value = w.term;
    view.hidden = true; pencil.hidden = true;
    input.hidden = false; ok.hidden = false; no.hidden = false;
    input.focus(); input.select();
  };
  const save = async () => {
    const term = input.value.trim();
    if (!term || term === w.term) return close();
    ok.disabled = true;
    try {
      const res = await api('/api/words/' + w.id, {body: {term}});
      // Fix the card in place: reloading the list would collapse it and throw
      // the page over to a different letter.
      Object.assign(w, res.word || {term});
      view.textContent = w.term;
      const card = view.closest('.word');
      if (card) card.dataset.term = w.term.toLowerCase();
      ok.disabled = false; close();
    } catch (e) { ok.disabled = false; showError($('w-error'), e); close(); }
  };
  // Inside <summary> a click opens the card, so every action stops the event itself
  const quiet = (fn) => (e) => { e.stopPropagation(); e.preventDefault(); fn(); };
  const pencil = h('button', {class: 'pencil edit', type: 'button', title: 'Rename this word',
    'aria-label': 'Rename', onclick: quiet(open)}, '✎');
  const ok = h('button', {class: 'pencil ok', type: 'button', hidden: true,
    title: 'Save', 'aria-label': 'Save', onclick: quiet(save)}, '✓');
  const no = h('button', {class: 'pencil', type: 'button', hidden: true,
    title: 'Cancel', 'aria-label': 'Cancel', onclick: quiet(close)}, '✕');
  input.addEventListener('click', (e) => e.stopPropagation());
  input.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); save(); }
    if (e.key === 'Escape') { e.preventDefault(); close(); }
  });
  return [view, input, ok, no, pencil];
}


function wordCard(w) {
  const pick = (values, current, field) => h('select', {'aria-label': field === 'level' ? 'Level' : 'Category',
    onchange: async (e) => {
      const wanted = e.target.value, had = w[field];
      try {
        await api('/api/words/' + w.id, {body: {[field]: wanted}});
        w[field] = wanted;
        // The list is not redrawn: the select already shows the new value and
        // the card should stay open where it is.
      } catch (err) {
        e.target.value = had;      // the card must not show what was not saved
        showError($('w-error'), err);
      }
    }}, values.map((v) => h('option', {value: v, selected: v === current}, v)));
  const partial = !(w.examples || []).length;
  const learnedToggle = h('button', {class: w.learned ? 'btn sm' : 'btn link sm', type: 'button',
    title: w.learned ? 'Put it back into the review rotation' : 'Hide it from reviews',
    onclick: async () => {
      const node = learnedToggle.closest('.word');
      learnedToggle.disabled = true;
      try {
        const res = await api('/api/words/' + w.id, {body: {learned: !w.learned}});
        Object.assign(w, res.word || {learned: w.learned ? 0 : 1});
        refreshStats();
        refreshCard(node, w);     // the learned chip and the button label both change
      } catch (err) { learnedToggle.disabled = false; showError($('w-error'), err); }
    }}, w.learned ? 'Back to study' : 'Mark as learned');
  /* The inside of a card is built when it is first opened. It is ten times the
     size of the line in the list, and a letter can hold over a thousand cards. */
  const body = () => h('div', {class: 'body'},
      h('div', {class: 'meta'},
        h('div', null, h('span', {class: 'ipa'}, w.transcription), ' ',
          h('span', {class: 'pos'}, w.part_of_speech)),
        h('div', {class: 'translation'}, w.translation),
        w.forms && h('div', {class: 'ipa', style: 'margin-top:6px'}, 'Forms: ', w.forms),
        w.definition && h('p', {class: 'muted', style: 'margin-top:10px'}, w.definition),
        relatedBlock(w, 'family', 'Word family'),
        relatedBlock(w, 'synonyms', 'Synonyms'),
        enrichBlock(w),
        noteBox(w),
        h('div', {class: 'row', style: 'margin-top:16px'},
          pick(meta.categories, w.category, 'category'), pick(meta.levels, w.level, 'level'),
          learnedToggle,
          h('button', {class: 'btn danger sm', type: 'button', onclick: async (e) => {
            e.target.disabled = true;
            try {
              const res = await api('/api/words/' + w.id, {method: 'DELETE'});
              loaders.words();
              showUndo(`“${w.term}” deleted.`, res.undo, () => loaders.words());
            } catch (err) { e.target.disabled = false; showError($('w-error'), err); }
          }}, 'Delete card')),
        collectionsBlock(w)),
      h('div', {class: 'ex'}, h('span', {class: 'label'}, 'Examples'), exampleBox(w)));
  const node = h('details', {class: 'card word', 'data-term': w.term.toLowerCase(), ontoggle: () => fill()},
    h('summary', {onclick: () => fill()},
      h('div', {class: 'w-head'},
        h('div', {class: 'w-line'}, termEditor(w),
          // w.learned arrives as a number: 0 && … gives 0, and the zero used to show as text
          w.learned ? h('span', {class: 'chip done', title: 'Learned: not shown in reviews'}, 'learned') : null,
          partial && h('span', {class: 'chip partial',
            title: 'Short card: open it and press “Complete this card” to add examples'}, 'to complete')),
        // The translation right in the list: otherwise every word has to be opened
        w.translation ? h('div', {class: 'w-tr', title: w.translation}, w.translation) : null),
      h('div', {class: 'w-marks'}, starButton(w), speakButton(() => w.term))));
  const fill = () => { if (node.children.length === 1) node.append(body()); };
  node.openCard = () => { fill(); node.open = true; };
  return node;
}
/** The card's examples; the form for your own example opens on a button. */
function exampleBox(w) {
  const list = h('div', null);
  const error = h('div', {class: 'error small', hidden: true});
  const en = h('input', {type: 'text', class: 'grow', placeholder: 'Your own example in English',
                         'aria-label': 'Your own example in English', autocomplete: 'off'});
  const uk = h('input', {type: 'text', class: 'grow', placeholder: 'Translation (optional)',
                         'aria-label': 'Translation', autocomplete: 'off'});
  const draw = () => list.replaceChildren(examplesList(w.examples, async (i) => {
    try { w.examples = (await api(`/api/words/${w.id}/examples/${i}`, {method: 'DELETE'})).examples; draw(); }
    catch (err) { showError(error, err); }
  }));
  const addBtn = h('button', {class: 'btn sm', type: 'button', onclick: async () => {
    if (!en.value.trim()) return;
    error.hidden = true; addBtn.disabled = true;
    try {
      w.examples = (await api(`/api/words/${w.id}/examples`, {body: {en: en.value, uk: uk.value}})).examples;
      en.value = ''; uk.value = ''; draw(); en.focus();
    } catch (err) { showError(error, err); }
    finally { addBtn.disabled = false; }
  }}, 'Add example');
  for (const field of [en, uk]) {
    field.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); addBtn.click(); } });
  }
  const form = h('div', {class: 'own-form', hidden: true}, h('div', {class: 'row'}, en, uk, addBtn), error);
  const toggle = h('button', {class: 'btn link sm no-print', type: 'button', onclick: () => {
    form.hidden = !form.hidden;
    toggle.textContent = form.hidden ? '+ Add your own example' : 'Done';
    if (!form.hidden) en.focus();
  }}, '+ Add your own example');
  draw();
  return h('div', null, list, h('div', {style: 'margin-top:8px'}, toggle), form);
}
/** Your own note on a word: a button opens the field, it saves on blur. */
function noteBox(w) {
  const view = h('div', {class: 'note small', hidden: !w.note}, w.note || '');
  // role=status: a screen reader has to announce the change from “Saving…” to “Saved”
  const status = h('span', {class: 'muted small', role: 'status', 'aria-live': 'polite'});
  const field = h('textarea', {rows: 2, hidden: true, 'aria-label': 'Note about this word',
                               placeholder: 'Your note: where you met this word, how to remember it…'});
  field.value = w.note || '';
  const grow = () => { field.style.height = 'auto'; field.style.height = field.scrollHeight + 'px'; };
  const label = () => (w.note ? 'Edit note' : '+ Add note');
  const toggle = h('button', {class: 'btn link sm no-print', type: 'button', onclick: () => {
    const opening = field.hidden;
    field.hidden = !opening;
    view.hidden = opening || !w.note;
    toggle.textContent = opening ? 'Done' : label();
    if (opening) { grow(); field.focus(); } else { status.textContent = ''; }
  }}, label());
  field.addEventListener('input', () => { grow(); status.textContent = ''; });
  field.addEventListener('blur', async () => {
    if (field.value === (w.note || '')) return;
    status.textContent = 'Saving…';
    try {
      await api('/api/words/' + w.id, {body: {note: field.value}});
      w.note = field.value;
      view.textContent = w.note;
      view.hidden = !w.note || !field.hidden;  // while the field is open, do not repeat the text
      status.textContent = 'Saved';
    } catch (err) { status.textContent = errorText(err); }
  });
  return h('div', {style: 'margin-top:14px'}, view, field,
    h('div', {class: 'row', style: 'margin-top:6px'}, toggle, status));
}
/* The summary on the collapsed vocabulary panel: what is narrowing the list now. */
const wordsSummary = () => {
  const named = (id) => ($(id).value ? ($(id).selectedOptions[0] || {}).textContent : '');
  const status = $('f-status').value;
  const parts = [
    status === 'learned' ? 'Learned' : status === 'all' ? 'All' : '',
    named('f-category'), named('f-level'), named('f-collection'),
    wordPos ? posLabel(wordPos) : '', ($('f-alpha').querySelector('.on') || {}).textContent,
  ].filter(Boolean);
  return parts.length ? 'Filters · ' + parts.join(' · ') : 'Filters';
};
const applyWordsPanel = setupFilterPanel('w-panel', 'w-ftoggle', wordsSummary);

function renderWords() {
  $('w-note').textContent = '';   // it may speak of filters that have just changed
  const q = $('f-search').value.trim().toLowerCase(), cat = $('f-category').value, lvl = $('f-level').value;
  const col = $('f-collection').value;
  // Learned words stay in the database but are hidden by default
  const learned = allWords.filter((w) => w.learned).length;
  const status = $('f-status').value || 'study';
  $('f-status').replaceChildren(
    h('option', {value: 'study', selected: status === 'study'}, `In study (${allWords.length - learned})`),
    h('option', {value: 'learned', selected: status === 'learned'}, `Learned (${learned})`),
    h('option', {value: 'all', selected: status === 'all'}, `All (${allWords.length})`));
  const passed = allWords.filter((w) => (!wordPos || posGroup(w) === wordPos) &&
    (status === 'all' || (status === 'learned' ? w.learned : !w.learned)) &&
    (!cat || w.category === cat) && (!lvl || w.level === lvl) &&
    (!col || (w.collections || []).includes(Number(col))));
  const base = passed.filter((w) => matchesWord(w, q));
  const inside = passed.filter((w) => !matchesWord(w, q) && matchesInside(w, q));
  const counts = {};
  for (const w of allWords) counts[posGroup(w)] = (counts[posGroup(w)] || 0) + 1;
  segment($('f-pos'), [['', 'All', allWords.length],
      ...POS_GROUPS.filter(([key]) => counts[key]).map(([key, label]) => [key, label, counts[key]])],
    wordPos, (value) => { wordPos = value; renderWords(); });
  const wide = looksEverywhere(q, base.length);
  const used = new Set((wide ? [...base, ...inside] : base).map(firstLetter));
  const letter = letterToShow(used, wide);
  segment($('f-alpha'), [...LETTERS.map((c) => [c, c, null, !used.has(c)]),
                         ...(used.has('#') ? [['#', '#']] : [])],
    letter, (value) => {
      if (wide) foundLetter = value === letter ? '' : value;   // a second click: every match again
      else wordLetter = value;
      renderWords();
    });
  const here = (w) => !letter || firstLetter(w) === letter;
  const shown = base.filter(here), within = inside.filter(here);
  $('w-count').textContent = countLine(shown.length, base.length, letter, q);
  applyWordsPanel();   // the collapsed panel shows which filters are in force
  $('words-list').replaceChildren(...shown.map(wordCard));
  if (inside.length) $('words-list').append(
    h('div', {class: 'muted small', style: 'grid-column:1/-1;margin-top:8px'}, insideLine(within.length, inside.length, letter, wide)),
    ...within.slice(0, MAX_INSIDE).map(wordCard));
  if (!shown.length && !within.length) $('words-list').append(h('div', {class: 'empty', style: 'grid-column:1/-1'},
    allWords.length ? 'Nothing matches these filters.'
                    : 'Your vocabulary is empty. Add a word above, or create a lesson on the Upload page.'));
}
/* While hundreds of cards are on their way, show where they will go: an empty
   screen looks like “nothing found”, and 900 words take a noticeable moment. */
function showSkeleton(box, count = 8) {
  box.replaceChildren(...Array.from({length: count}, () => h('div', {class: 'skeleton'})));
  box.setAttribute('aria-busy', 'true');
}

/* Cards that are only a word and a translation. Completing one is a request to
   the model, so five hundred of them is not something anyone will click through:
   the server works down the list on its own and this only shows where it is.
   Polling stops the moment the job does, or the view is left. */
let fillTimer = null;
function drawFill(state) {
  const box = $('w-fill'), go = $('w-fill-go'), note = $('w-fill-note');
  go.hidden = false;
  const left = state ? state.left : (meta.incomplete || 0);
  if (!left && !(state && state.running)) { box.hidden = true; return; }
  box.hidden = false;
  if (state && state.running) {
    $('w-fill-text').textContent =
      `Filling in cards… ${state.done} done, ${left} left`
      + (state.failed ? `, ${state.failed} could not be built` : '');
    go.textContent = 'Stop';
    note.textContent = state.current ? 'Now: ' + state.current : (state.message || '');
  } else {
    $('w-fill-text').textContent =
      `${left} ${left === 1 ? 'card has' : 'cards have'} only a translation —`
      + ' no examples, no transcription.';
    go.textContent = 'Fill them in';
    note.textContent = (state && state.message)
      || 'It runs on the computer, slowly enough for the free limit.'
         + ' You can close this tab.';
  }
}
async function pollFill() {
  clearTimeout(fillTimer);
  if (!$('words').classList.contains('on')) return;     // not looking: stop asking
  try {
    const state = await api('/api/complete');
    drawFill(state);
    if (state.running) fillTimer = setTimeout(pollFill, 5000);
    else refreshStats();
  } catch (e) { /* offline: the line simply stops updating */ }
}
$('w-fill-go').onclick = async () => {
  const stopping = $('w-fill-go').textContent === 'Stop';
  $('w-fill-go').disabled = true;
  try {
    drawFill(await api('/api/complete', {body: {action: stopping ? 'stop' : 'start'}}));
    if (!stopping) fillTimer = setTimeout(pollFill, 2000);
  } catch (err) { $('w-fill-note').textContent = errorText(err); }
  $('w-fill-go').disabled = false;
};

/* Reading an export back in. It only adds, so there is nothing to confirm —
   but there is something to report, because "nothing happened" and "all of it
   was already here" look the same otherwise. */
$('w-import').addEventListener('change', async (e) => {
  const file = e.target.files[0];
  e.target.value = '';
  if (!file) return;
  const note = $('w-fill-note');
  $('w-fill').hidden = false;
  $('w-fill-text').textContent = `Reading ${file.name}…`;
  try {
    const data = JSON.parse(await file.text());
    const res = await api('/api/import', {body: {file: data}});
    const parts = [
      res.words && `${res.words} new ${res.words === 1 ? 'card' : 'cards'}`,
      res.collections && `${res.collections} collections`,
      res.categories && `${res.categories} categories`,
      res.lessons && `${res.lessons} lessons`,
    ].filter(Boolean);
    allWords = [];
    await loaders.words();      // redraws this line, so the result is written after it
    $('w-fill').hidden = false;
    $('w-fill-text').textContent = parts.length ? 'Added ' + parts.join(', ') + '.'
                                                : 'Everything in that file was already here.';
    $('w-fill-go').hidden = true;
    note.textContent = res.skipped ? `${res.skipped} ${res.skipped === 1 ? 'card was' : 'were'}`
                                     + ' already in your vocabulary and left exactly as it is.' : '';
  } catch (err) {
    $('w-fill-text').textContent = 'Could not read that file.';
    note.textContent = errorText(err);
  }
});

loaders.words = async () => {
  if (!allWords.length) showSkeleton($('words-list'));
  await refreshStats(); fillFilters(); drawFill(null); pollFill();
  try {
    allWords = (await api('/api/words')).words;
    allWords.sort((a, b) =>
      sortName(a.term).localeCompare(sortName(b.term), 'en', {sensitivity: 'base'}));
    renderWords();
    if (!$('cat-panel').hidden) renderCategories();
  } catch (err) {
    // A separate error state: otherwise a server failure looks like an empty vocabulary
    $('w-count').textContent = '';
    $('words-list').replaceChildren(h('div', {class: 'empty', style: 'grid-column:1/-1'},
      h('div', null, errorText(err)),
      h('button', {class: 'btn', type: 'button', style: 'margin-top:12px',
        onclick: () => loaders.words()}, 'Try again')));
  } finally { $('words-list').removeAttribute('aria-busy'); }
};
$('f-search').addEventListener('input', () => { foundLetter = ''; });   // a new search starts wide
['f-search', 'f-category', 'f-level', 'f-collection', 'f-status']
  .forEach((id) => $(id).addEventListener('input', renderWords));
$('word-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const term = $('w-term').value.trim();
  if (!term) return;
  $('w-error').hidden = true; $('w-note').textContent = '';
  $('w-submit').disabled = true; $('w-submit').textContent = 'Creating…';
  try {
    const r = await api('/api/words', {body: {term}});
    $('w-term').value = '';
    await loaders.words();
    // The list turns to the card's letter. The other filters stay as they were;
    // a card they hide is offered, not forced into view
    const visible = focusWord(r.term) || (!!findWord(r.term) && turnToWord(r.term));
    const text = r.existed ? `“${r.term}” was already in your vocabulary` : visible ? '' : `“${r.term}” added`;
    // Not in the list at all: the word is saved, but the list could not be reloaded
    const hidden = !visible && !!findWord(r.term);
    $('w-note').replaceChildren(visible ? text
      : text + (hidden ? ', but the current filters hide it. ' : ', but the list could not be refreshed.'),
      ...(!hidden ? [] : [h('button', {class: 'btn link sm', type: 'button',
                                       onclick: () => revealWord(r.term)}, 'Show it')]));
  } catch (err) { showError($('w-error'), err); }
  finally { $('w-submit').disabled = false; $('w-submit').textContent = 'Add card'; }
});
$('w-term').addEventListener('input', () => { $('w-note').textContent = ''; $('w-error').hidden = true; });

// ---------- Categories ----------
let categories = [], fallback = 'Other';
function renderCategories() {
  $('cat-list').replaceChildren(...categories.map((c) => {
    const field = h('input', {type: 'text', value: c.name, 'aria-label': 'Category name'});
    const save = async () => {
      const name = field.value.trim();
      if (!name || name === c.name) { field.value = c.name; return; }
      $('cat-error').hidden = true;
      try { await applyCategories(await api('/api/categories/' + c.id, {body: {name}})); }
      catch (err) { field.value = c.name; showError($('cat-error'), err); }
    };
    field.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); field.blur(); } });
    field.addEventListener('blur', save);
    const isFallback = c.name.toLowerCase() === fallback.toLowerCase();
    return h('div', {class: 'cat-row'}, field,
      h('span', {class: 'muted small'}, `${c.words} ${c.words === 1 ? 'card' : 'cards'}`),
      h('button', {class: 'btn danger sm', type: 'button', disabled: isFallback,
        title: isFallback ? 'Cards from deleted categories move here' : '', onclick: async () => {
        $('cat-error').hidden = true;
        try {
          const res = await api('/api/categories/' + c.id, {method: 'DELETE'});
          await applyCategories(res);
          showUndo(`Category “${c.name}” deleted.`
            + (c.words ? ` Its ${c.words} ${c.words === 1 ? 'card' : 'cards'} moved to “${fallback}”.` : ''),
            res.undo, async () => applyCategories(await api('/api/categories')));
        } catch (err) { showError($('cat-error'), err); }
      }}, 'Delete category'));
  }));
  if (!categories.length) $('cat-list').append(h('div', {class: 'muted small'}, 'No categories yet.'));
}
async function applyCategories(data) {
  categories = data.categories;
  if (data.fallback) fallback = data.fallback;
  meta.categories = categories.map((c) => c.name);
  renderCategories(); fillFilters();
  await loaders.words();
}
$('cat-toggle').addEventListener('click', async () => {
  const panel = $('cat-panel');
  panel.hidden = !panel.hidden;
  $('cat-toggle').classList.toggle('primary', !panel.hidden);
  if (!panel.hidden) {
    $('cat-error').hidden = true;
    try {
      const data = await api('/api/categories');
      categories = data.categories; fallback = data.fallback || fallback; renderCategories();
    } catch (err) { showError($('cat-error'), err); }
  }
});
let collections = [];
function renderCollections() {
  $('col-list').replaceChildren(...collections.map((c) => {
    const field = h('input', {type: 'text', value: c.name, 'aria-label': 'Collection name'});
    const save = async () => {
      const name = field.value.trim();
      if (!name || name === c.name) { field.value = c.name; return; }
      $('col-error').hidden = true;
      try { await applyCollections(await api('/api/collections/' + c.id, {body: {name}})); }
      catch (err) { field.value = c.name; showError($('col-error'), err); }
    };
    field.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); field.blur(); } });
    field.addEventListener('blur', save);
    return h('div', {class: 'cat-row'}, field,
      h('span', {class: 'muted small'}, `${c.words} ${c.words === 1 ? 'word' : 'words'}`),
      h('button', {class: 'btn danger sm', type: 'button', onclick: async () => {
        $('col-error').hidden = true;
        try {
          const res = await api('/api/collections/' + c.id, {method: 'DELETE'});
          await applyCollections(res);
          showUndo(`Collection “${c.name}” deleted. Its words stay in your vocabulary.`,
            res.undo, async () => applyCollections(await api('/api/collections')));
        } catch (err) { showError($('col-error'), err); }
      }}, 'Delete collection'));
  }));
  if (!collections.length) $('col-list').append(h('div', {class: 'muted small'},
    'No collections yet. Create one below, then add words to it from their cards.'));
}
async function applyCollections(data) {
  collections = data.collections;
  meta.collections = collections;
  renderCollections(); fillFilters();
  await loaders.words();
}
$('col-toggle').addEventListener('click', async () => {
  const panel = $('col-panel');
  panel.hidden = !panel.hidden;
  $('col-toggle').classList.toggle('primary', !panel.hidden);
  if (!panel.hidden) {
    $('col-error').hidden = true;
    try { collections = (await api('/api/collections')).collections; renderCollections(); }
    catch (err) { showError($('col-error'), err); }
  }
});
$('col-add').addEventListener('submit', async (e) => {
  e.preventDefault();
  const name = $('col-name').value.trim();
  if (!name) return;
  $('col-error').hidden = true;
  try { await applyCollections(await api('/api/collections', {body: {name}})); $('col-name').value = ''; }
  catch (err) { showError($('col-error'), err); }
});
$('cat-add').addEventListener('submit', async (e) => {
  e.preventDefault();
  const name = $('cat-name').value.trim();
  if (!name) return;
  $('cat-error').hidden = true;
  try { await applyCategories(await api('/api/categories', {body: {name}})); $('cat-name').value = ''; }
  catch (err) { showError($('cat-error'), err); }
});

// ---------- Review ----------
const SIDES = [['en', 'English'], ['uk', 'Ukrainian'], ['random', 'Random']];
let reviewDeck = '';   // '' study · favorites · learned
let reviewSide = 'en', reviewCollection = '', reviewPos = '', reviewLevel = '', reviewActions = null;
try { reviewSide = localStorage.getItem('reviewSide') || 'en'; } catch (e) {}

/** The front of the card. */
function reviewFront(w, side) {
  if (side === 'uk') return h('div', null, h('div', {class: 'term'}, w.translation));
  return h('div', null,
    h('div', {class: 'term'}, h('span', {class: 'hl'}, w.term), ' ', speakButton(w.term)),
    h('div', {class: 'ipa'}, w.transcription));
}
/** The back: what the front did not show, plus the details. */
/* Related words on the back of the card. Not clickable: a click would take
   you out of the review, and here they are only there to be seen alongside. */
function relatedList(w, key, label) {
  const items = w[key] || [];
  if (!items.length) return null;
  return h('div', {style: 'margin-top:14px'},
    h('span', {class: 'label'}, label),
    h('div', {class: 'rel-list'}, items.map((rel) =>
      h('span', {class: 'rel', title: rel.translation_uk || ''},
        h('span', {class: 'rel-term'}, rel.term),
        rel.part_of_speech && h('span', {class: 'pos'}, rel.part_of_speech)))));
}
function reviewBack(w, side) {
  const detail = [
    w.forms && h('div', {class: 'ipa', style: 'margin-top:6px'}, 'Forms: ', w.forms),
    w.definition && h('p', {class: 'muted', style: 'margin-top:8px'}, w.definition),
    examplesList(w.examples),
    relatedList(w, 'family', 'Word family'),
    relatedList(w, 'synonyms', 'Synonyms'),
    w.note && h('div', {class: 'note small', style: 'margin-top:12px'}, w.note)];
  if (side === 'uk') return h('div', {class: 'flip'},
    h('div', {class: 'term'}, h('span', {class: 'hl'}, w.term), ' ', speakButton(w.term)),
    h('div', {class: 'ipa'}, w.transcription, ' ', h('span', {class: 'pos'}, w.part_of_speech)),
    ...detail);
  return h('div', {class: 'flip'},
    h('div', {class: 'term'}, w.translation), ...detail);
}

$('rv-collection').addEventListener('change', (e) => {
  reviewCollection = e.target.value;
  if (reviewCollection) reviewDeck = '';   // picking a collection leaves the special decks
  loaders.review();
});
$('rv-pos').addEventListener('change', (e) => {
  reviewPos = e.target.value;
  loaders.review();
});
$('rv-level').addEventListener('change', (e) => {
  reviewLevel = e.target.value;
  loaders.review();
});
/* The download link carries the same deck the screen is showing. Built fresh
   each time the filters change, so what is saved is what was chosen. */
function updateOfflineLink() {
  const query = new URLSearchParams();
  const scope = reviewDeck || reviewCollection;
  if (scope) query.set('collection', scope);
  $('rv-offline').href = '/api/deck' + (query.toString() ? '?' + query : '');
}
// Keys: space shows the answer, 1 and 2 act on the card, arrows flip through
document.addEventListener('keydown', (e) => {
  if (!$('review').classList.contains('on') || !reviewActions) return;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
  if (e.key === 'ArrowLeft' && reviewActions.move) { e.preventDefault(); reviewActions.move(-1); }
  else if (e.key === 'ArrowRight' && reviewActions.move) { e.preventDefault(); reviewActions.move(1); }
  else if ((e.key === ' ' || e.key === 'Enter') && reviewActions.flip) { e.preventDefault(); reviewActions.flip(); }
  else if (e.key === '1' && reviewActions.act) { e.preventDefault(); reviewActions.act(); }
  else if (e.key === '2' && reviewActions.later) { e.preventDefault(); reviewActions.later(); }
});

/* Swiping on a phone flips cards like the arrows. Vertical movement is left
   to scrolling and a short tap to the buttons, so only a clear horizontal
   gesture counts. The listener sits on the stage itself: its contents are
   redrawn, but the element stays the same. */
function onSwipe(stage, move) {
  const MIN = 60;           // the shortest gesture that counts, px
  let x0 = 0, y0 = 0, tracking = false;
  stage.addEventListener('touchstart', (e) => {
    tracking = e.touches.length === 1;
    if (tracking) { x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; }
  }, {passive: true});
  stage.addEventListener('touchend', (e) => {
    if (!tracking) return;
    tracking = false;
    const dx = e.changedTouches[0].clientX - x0, dy = e.changedTouches[0].clientY - y0;
    if (Math.abs(dx) < MIN || Math.abs(dx) < Math.abs(dy) * 1.5) return;
    move(dx < 0 ? 1 : -1);   // left is next, right is previous
  }, {passive: true});
}
onSwipe($('review-stage'), (step) => reviewActions && reviewActions.move && reviewActions.move(step));

/* The controls hint. It used to be a line under the card and took up room
   every time; now it is a “?” that opens on a click — a phone has no hover,
   so a plain title would not do. */
function helpTip(rows) {
  const tip = h('div', {class: 'help-tip', hidden: true, role: 'tooltip'},
    ...rows.map(([keys, does]) => h('div', null, ...keys.map((key) => h('kbd', null, key)), ' ' + does)),
    h('div', null, 'Swipe left or right on a phone'));
  const btn = h('button', {class: 'help-btn', type: 'button', 'aria-expanded': 'false',
    'aria-label': 'How to use this page',
    onclick: (e) => {
      e.stopPropagation();
      tip.hidden = !tip.hidden;
      btn.setAttribute('aria-expanded', tip.hidden ? 'false' : 'true');
    }}, '?');
  return h('div', {class: 'rv-help'}, tip, btn);
}
// One listener for the whole page: a click anywhere else closes an open hint
document.addEventListener('click', () => {
  for (const tip of document.querySelectorAll('.help-tip:not([hidden])')) {
    tip.hidden = true;
    const btn = tip.parentElement.querySelector('.help-btn');
    if (btn) btn.setAttribute('aria-expanded', 'false');
  }
});

/* The ladder of pauses, the same as on the server in coach/db.py. Here it only
   feeds the button label: how long this card's next postponement will be. */
const POSTPONE_LADDER = [1, 3, 7, 14, 30, 60];
function nextPause(w) {
  const days = POSTPONE_LADDER[Math.min(Number(w.reps) || 0, POSTPONE_LADDER.length - 1)];
  return days === 1 ? 'a day' : days + ' days';
}

/* The summary on the collapsed panel: what the deck is showing right now. */
const reviewSummary = () => {
  const chosen = $('rv-collection').selectedOptions[0];
  const deck = reviewDeck === 'favorites' ? '★ Favourites'
             : reviewDeck === 'learned' ? '✓ Learned'
             : chosen && chosen.value ? chosen.textContent : 'Study';
  const side = SIDES.find(([key]) => key === reviewSide);
  return [deck, side ? side[1] : null,
          reviewPos ? posLabel(reviewPos) : null, reviewLevel || null].filter(Boolean).join(' · ');
};
const applyReviewPanel = setupFilterPanel('rv-panel', 'rv-ftoggle', reviewSummary);

/* One evening's deck. A thousand cards due is not a queue, it is a wall: the
   session is what turns it into something a person can finish. Kept per device,
   like the theme — a phone on the bus is not a laptop in the evening. */
loaders.review = async () => {
  const stage = $('review-stage');
  reviewActions = null;
  segment($('rv-side'), SIDES, reviewSide, (value) => {
    reviewSide = value;
    try { localStorage.setItem('reviewSide', value); } catch (err) {}
    loaders.review();
  });
  /* Favourites and Learned are decks, not collections: they answer "which
     cards", where a collection answers "about what". They are tabs of their
     own, and the dropdown below holds collections and nothing else. */
  segment($('rv-deck'), [['', 'Study', meta.due || 0],
                         ['favorites', '★ Favourites', meta.favorites || 0],
                         ['learned', '✓ Learned', meta.learned || 0]],
    reviewDeck, (value) => {
      reviewDeck = value;
      reviewCollection = '';          // a deck and a collection cannot both pick the cards
      loaders.review();
    });
  const keep = $('rv-collection').value;
  $('rv-collection').replaceChildren(
    h('option', {value: ''}, 'All'),
    ...(meta.collections || []).map((c) => h('option', {value: String(c.id)}, `${c.name} (${c.words})`)));
  $('rv-collection').value = (meta.collections || []).some((c) => String(c.id) === keep) ? keep : '';
  reviewCollection = reviewDeck ? '' : $('rv-collection').value;
  const scope = reviewDeck || reviewCollection;
  const browsing = reviewDeck === 'learned';   // learned cards are not graded, only sent back to study

  // An old running server does not know these decks and quietly returns everything.
  // Better to say so than to show the wrong deck.
  if (meta.favorites === undefined && (reviewDeck === 'favorites' || browsing)) {
    reviewActions = null;
    return stage.replaceChildren(h('div', {class: 'card'},
      h('h3', null, 'Restart the app'),
      h('p', {class: 'muted', style: 'margin:0'},
        'Favourites and Learned need the newer server code, but the running server is older.'),
      h('p', {class: 'muted', style: 'margin:6px 0 0'},
        'Press ', h('kbd', null, 'Ctrl'), ' + ', h('kbd', null, 'C'),
        ' in the terminal running python web.py, then start it again.')));
  }
  const keepPos = $('rv-pos').value;
  $('rv-pos').replaceChildren(h('option', {value: ''}, 'All'),
    ...POS_GROUPS.map(([key, label]) => h('option', {value: key}, label)));
  $('rv-pos').value = keepPos; reviewPos = keepPos;
  const keepLevel = $('rv-level').value;
  $('rv-level').replaceChildren(h('option', {value: ''}, 'All'),
    ...(meta.levels || []).map((lvl) => h('option', {value: lvl}, lvl)));
  $('rv-level').value = (meta.levels || []).includes(keepLevel) ? keepLevel : '';
  reviewLevel = $('rv-level').value;

  updateOfflineLink();
  applyReviewPanel();   // the collapsed panel's summary has to show the fresh choice

  let cards = [], index = 0, done = 0, postponed = 0, dueTotal = null;

  // How many cards were put off by hand, shown together with the bring-them-back
  // button, so nothing postponed is ever lost for good.
  // postponed is what was put off just now, before is what was already waiting.
  const before = meta.postponed || 0;
  const waiting = () => before + postponed;
  const drawPostponed = () => {
    const total = waiting();
    $('rv-postponed').hidden = !total;
    $('rv-postponed-text').hidden = false;
    $('rv-postponed-text').textContent = total
      ? `${total} ${total === 1 ? 'card is' : 'cards are'} postponed`
        + ' and will come back on their own.'
      : '';
  };
  drawPostponed();
  $('rv-resume-all').onclick = async () => {
    $('rv-resume-all').disabled = true;
    try { await api('/api/review/resume-all', {body: {}}); await refreshStats(); loaders.review(); }
    catch (err) { showError($('rv-postponed-text'), err); }
    finally { $('rv-resume-all').disabled = false; }
  };
  const sides = new Map();  // so that in Random mode the side stays put when you flip back
  try {
    const query = new URLSearchParams();
    if (scope) query.set('collection', scope);
    const answer = await api('/api/review' + (query.toString() ? '?' + query : ''));
    dueTotal = answer.due_total;
    cards = answer.words
      .filter((w) => !reviewPos || posGroup(w) === reviewPos)
      .filter((w) => !reviewLevel || w.level === reviewLevel);
  } catch (err) {
    reviewActions = null;
    return stage.replaceChildren(h('div', {class: 'error'}, errorText(err)));
  }
  const total = cards.length;
  $('rv-shuffle').onclick = () => {
    for (let i = cards.length - 1; i > 0; i--) {     // Fisher-Yates
      const j = Math.floor(Math.random() * (i + 1));
      [cards[i], cards[j]] = [cards[j], cards[i]];
    }
    index = 0; show();
  };
  $('rv-shuffle').disabled = cards.length < 2;

  const sideFor = (w) => {
    if (reviewSide !== 'random') return reviewSide;
    if (!sides.has(w.id)) sides.set(w.id, Math.random() < 0.5 ? 'en' : 'uk');
    return sides.get(w.id);
  };

  // The counters change when a card is dealt with, not when one is looked at
  const next = () => { refreshStats(); show(); };
  function show() {
    drawPostponed();
    if (!cards.length) {
      reviewActions = null;
      const special = reviewDeck === 'favorites' ? 'favourites'
                    : reviewDeck === 'learned' ? 'learned' : '';
      const title = total ? (browsing ? 'All of them are back in study' : 'All done!')
                          : special === 'favourites' ? 'No favourites yet'
                          : special === 'learned' ? 'Nothing learned yet'
                          : 'Nothing to review';
      const summary = [done && `${done} learned`, postponed && `${postponed} put off`]
        .filter(Boolean).join(', ');
      const text = total
        ? (summary ? summary + '.' : `Cards: ${total}.`)
          + (browsing || special ? '' : ' Come back tomorrow.')
        : special === 'favourites'
          ? 'Tap the star on a card to collect the ones you want to come back to.'
          : special === 'learned'
            ? 'Cards you mark as learned appear here, and you can send them back to study.'
            : waiting()
              ? `Everything is put off for now. ${waiting()} `
                + (waiting() === 1 ? 'card' : 'cards')
                + ' will come back on their own, or bring them back above.'
              : (scope || reviewPos || reviewLevel
                  ? 'Nothing is due today with these filters.'
                  : 'Add words to your vocabulary and they will show up here.');
      return stage.replaceChildren(h('div', {class: 'card'},
        h('h3', null, title), h('p', {class: 'muted', style: 'margin:0'}, text)));
    }
    index = (index % cards.length + cards.length) % cards.length;
    const w = cards[index], side = sideFor(w);
    const back = reviewBack(w, side);
    back.hidden = true;

    const move = (step) => { index += step; show(); };
    // Learned: the card leaves the reviews but stays in the vocabulary.
    const learned = async () => {
      reviewActions = null;
      try { await api('/api/review/' + w.id, {body: {learned: true}}); }
      catch (err) { return showError($('rv-postponed-text'), err); }
      cards.splice(index, 1); done++;
      next();
    };
    // In the Learned deck it is the other way round: the word goes back to study.
    const relearn = async () => {
      reviewActions = null;
      try { await api('/api/words/' + w.id, {body: {learned: false}}); }
      catch (err) { return showError($('rv-postponed-text'), err); }
      cards.splice(index, 1); done++;
      next();
    };
    // Later is the person's decision, not automation: the card leaves the queue
    // for a few days and comes back by itself. Flipping postpones nothing.
    const later = async () => {
      reviewActions = null;
      try { await api('/api/review/' + w.id, {body: {postpone: true}}); }
      catch (err) { return showError($('rv-postponed-text'), err); }
      cards.splice(index, 1); postponed++;
      next();
    };
    const corner = (label, title, action, extra) =>
      h('button', {class: 'btn sm ' + extra, type: 'button', title, onclick: action}, label);
    const reveal = h('button', {class: 'btn primary', type: 'button', style: 'margin-top:20px',
      onclick: () => flip()}, 'Show answer');
    // The same actions again under the answer: after reading the examples there
    // is no need to scroll back up — on a phone the button is off screen by then.
    const bottom = h('div', {class: 'row rv-bottom', hidden: true},
      ...(browsing
        ? [h('button', {class: 'btn', type: 'button', onclick: relearn}, '↩ Back to study')]
        : [h('button', {class: 'btn', type: 'button', onclick: later}, `⏳ Later · ${nextPause(w)}`),
           h('button', {class: 'btn ok', type: 'button', onclick: learned}, '✓ Learned')]));
    const act = browsing ? relearn : learned;   // the single action on the card
    function flip() {
      back.hidden = false; reveal.hidden = true; bottom.hidden = false;
      reviewActions = browsing ? {act, move} : {act, later, move};
    }
    reviewActions = browsing ? {flip, act, move} : {flip, act, later, move};

    const nav = (step, label, title) => h('button', {class: 'btn sm', type: 'button', title,
      disabled: cards.length < 2, onclick: () => move(step)}, label);
    stage.replaceChildren(
      h('div', {class: 'row rv-nav'},
        nav(-1, '← Previous', 'Previous card, without grading'),
        h('span', {class: 'muted small'},
          `Card ${index + 1} of ${cards.length}` + (done ? ` · ${done} done` : '') +
          (postponed ? ` · ${postponed} put off` : '') +
          ` · ${reviewSummary().split(' · ')[0]}` +
          (reviewPos ? ` · ${posLabel(reviewPos)}` : '') +
          (reviewLevel ? ` · ${reviewLevel}` : '')),
        nav(1, 'Next →', 'Next card, without grading')),
      h('div', {class: 'card'},
        h('div', {class: 'row rv-top'},
          h('div', {class: 'row'}, starButton(w), h('span', {class: 'chip lvl'}, w.level),
            h('span', {class: 'chip'}, w.category)),
          browsing ? corner('↩ Back to study', 'Return this word to the review rotation', relearn, '')
                   : h('div', {class: 'row rv-acts'},
                       corner('⏳ Later', `Put it off for ${nextPause(w)} — it will come back by itself`
                                          + '. Nothing is postponed unless you press this.', later, ''),
                       corner('✓ Learned',
                         'Hide it from reviews — you can bring it back from the Learned collection',
                         learned, 'ok'))),
        h('div', {style: 'margin-top:14px'}, reviewFront(w, side)),
        reveal, back, bottom),
      helpTip([[['Space'], 'show answer'], [['1'], browsing ? 'back to study' : 'learned'],
               ...(browsing ? [] : [[['2'], 'later']]), [['←', '→'], 'flip through']]));
  }
  next();
};

// ---------- Statistics ----------
/* One page for the numbers, so that Review can be nothing but cards. It reads
   top to bottom from now to always: today and the streak, the last eight
   weeks, how much of the vocabulary is learned, what it is made of, and last
   of all this device, folded away because it is a check, not a statistic. */
const ST_ROWS = ['Mon', '', 'Wed', '', 'Fri', '', ''];

/* Eight weeks as a calendar: a week a column, a day a square, darker for a
   busier day. Unlike a bar chart it still reads when most days are empty. */
function stCalendar(days) {
  const total = (d) => d.learned + d.postponed + d.warmup;
  const top = Math.max(1, ...days.map(total));
  const first = new Date(days[0].day + 'T00:00:00');
  const lead = (first.getDay() + 6) % 7;            // Monday is the first row
  const cells = Array.from({length: lead}, () => h('span', {class: 'st-day st-pad'}));
  for (const d of days) {
    const n = total(d);
    const step = n ? Math.min(4, Math.ceil((n / top) * 4)) : 0;
    const when = new Date(d.day + 'T00:00:00')
      .toLocaleDateString('en-GB', {weekday: 'short', day: 'numeric', month: 'short'});
    cells.push(h('span', {class: `st-day st-l${step}`,
      title: n ? `${when}: ${d.learned} learned, ${d.postponed} put off, ${d.warmup} in the warm-up`
               : `${when}: nothing`}));
  }
  const sum = (key) => days.reduce((n, d) => n + d[key], 0);
  const active = days.filter((d) => total(d)).length;
  const fact = (n, label) => h('div', {class: 'st-fact'},
    h('b', {}, String(n)), h('span', {}, label));
  return h('div', {class: 'st-activity'},
    h('div', {class: 'st-cal'},
      h('div', {class: 'st-rows'}, ...ST_ROWS.map((r) => h('span', {}, r))),
      h('div', {class: 'st-days'}, ...cells)),
    h('div', {class: 'st-facts'},
      fact(active, `of ${days.length} days with practice`),
      fact(sum('learned'), 'cards learned'),
      fact(sum('postponed'), 'put off for later'),
      fact(sum('warmup'), 'right in the warm-up')),
    h('div', {class: 'st-scale muted small'}, 'Less',
      ...[0, 1, 2, 3, 4].map((i) => h('span', {class: `st-day st-l${i}`})), 'More'));
}

/** How much of the vocabulary is learned, as one bar and a few plain numbers. */
function stVocabulary() {
  const share = meta.words ? (meta.learned / meta.words) * 100 : 0;
  const pct = share > 0 && share < 1 ? '<1' : String(Math.round(share));
  const item = (n, label, note) => h('div', {class: 'st-item'},
    h('b', {}, String(n)), h('span', {}, label), note ? h('em', {}, note) : null);
  return h('div', {class: 'card st-vocab'},
    h('h3', {class: 'sec'}, 'Your vocabulary'),
    h('div', {class: 'st-big'}, `${meta.learned} of ${meta.words} learned`,
      h('span', {class: 'st-pct'}, ` · ${pct}%`)),
    h('div', {class: 'st-meter', role: 'img', 'aria-label': `${pct}% learned`},
      h('span', {style: `width:${Math.max(share, meta.learned ? 0.6 : 0)}%`})),
    h('div', {class: 'st-items'},
      item(meta.study, 'still in study'),
      item(meta.due, 'due today'),
      item(meta.postponed, 'put off'),
      item(meta.favorites, 'favourites'),
      item(meta.incomplete, 'only a translation',
           meta.incomplete ? 'Fill them in on Vocabulary' : ''),
      item(meta.materials, 'lessons')));
}

/** A labelled list of proportional bars: levels, parts of speech, months. */
function stSplit(title, pairs, cls = '') {
  const top = Math.max(1, ...pairs.map(([, n]) => n));
  return h('div', {class: 'card ' + cls},
    h('h3', {class: 'sec'}, title),
    h('div', {class: 'st-split'}, ...pairs.flatMap(([name, n]) => [
      h('span', {class: 'st-split-l'}, name),
      h('span', {class: 'st-split-bar'}, h('span', {style: `width:${(n / top) * 100}%`})),
      h('span', {class: 'st-split-n'}, String(n))])));
}

/** "2024-11" as "Nov 2024". */
const stMonth = (key) => new Date(key + '-01T00:00:00')
  .toLocaleDateString('en-GB', {month: 'short', year: 'numeric'});

loaders.stats = async () => {
  const body = $('st-body');
  if (!body.children.length) showSkeleton(body, 3);
  try {
    await refreshStats();
    const data = await api('/api/progress');
    $('st-error').hidden = true;
    const shape = data.shape;
    // the long tail of parts of speech goes into one line rather than ten short bars
    const parts = Object.entries(shape.parts);
    const main = parts.slice(0, 7);
    const rest = parts.slice(7).reduce((n, [, c]) => n + c, 0);
    if (rest) main.push(['other', rest]);

    body.replaceChildren(
      h('div', {class: 'card st-today', id: 'st-today'}),
      h('div', {class: 'card'},
        h('h3', {class: 'sec'}, 'The last eight weeks'),
        stCalendar(data.days)),
      stVocabulary(),
      h('div', {class: 'st-pair'},
        stSplit('By level', Object.entries(shape.levels)),
        stSplit('By part of speech', main)),
      shape.added.length
        ? stSplit('Cards added', shape.added.slice(-6).map((r) => [stMonth(r.day), r.n])) : null,
      h('details', {class: 'card st-device'},
        h('summary', {}, h('span', {class: 'sec'}, 'This device'),
          h('span', {class: 'muted small'}, 'offline mode, voices, accent')),
        h('div', {class: 'diag', id: 'st-device'})));
    drawToday();
    await drawDiagnostics();
  } catch (err) {
    showError($('st-error'), err);
    body.replaceChildren();
  }
};

// ---------- Irregular verbs ----------
/* These are usually printed alphabetically, which is the worst order to learn
   them in: put, cut and shut behave identically and sit pages apart. The
   server groups them by what the forms do, easiest group first; this draws
   the groups, narrowed by the search box. */
let ivData = null, ivGroup = '';

const ivShown = () => (ivData ? ivData.groups.filter((g) => !ivGroup || g.key === ivGroup) : []);

function ivMatches(verb, query) {
  if (!query) return true;
  return [verb.base, verb.past, verb.participle, verb.uk]
    .some((field) => field.toLowerCase().includes(query));
}

/** One verb: the three forms in a row, the translation, and a note if it has one. */
function ivRow(verb) {
  const row = h('div', {class: 'iv-row'},
    h('span', {class: 'iv-base'}, verb.base, ' ', speakButton(verb.base)),
    h('span', {class: 'iv-form'}, verb.past),
    h('span', {class: 'iv-form'}, verb.participle),
    h('span', {class: 'iv-uk'}, verb.uk));
  if (verb.note) row.append(h('span', {class: 'iv-note'}, verb.note));
  return row;
}

function ivDraw() {
  document.querySelector('#verbs .iv-tools').hidden = !ivData.groups.length;
  if (!ivData.groups.length) {
    return $('iv-list').replaceChildren(h('div', {class: 'empty'},
      'No verbs here yet. Run “python seed.py” on the computer to load them.'));
  }
  const query = $('iv-search').value.trim().toLowerCase();
  const counts = {};
  let all = 0;
  for (const group of ivData.groups) {
    counts[group.key] = group.verbs.filter((v) => ivMatches(v, query)).length;
    all += counts[group.key];
  }
  if (ivGroup && !counts[ivGroup]) ivGroup = '';
  // Six patterns are too many for a row of tabs: one list, with the counts in it
  const pick = $('iv-groups');
  pick.replaceChildren(h('option', {value: ''}, `All patterns (${all})`),
    ...ivData.groups.map((g) => h('option', {value: g.key, disabled: !counts[g.key]},
                                  `${g.title} (${counts[g.key]})`)));
  pick.value = ivGroup;

  const blocks = [];
  for (const group of ivShown()) {
    const verbs = group.verbs.filter((v) => ivMatches(v, query));
    if (!verbs.length) continue;
    blocks.push(h('div', {class: 'card iv-group'},
      h('h3', {class: 'sec'}, group.title),
      h('p', {class: 'muted small', style: 'margin:2px 0 12px'}, group.note_uk),
      h('div', {class: 'iv-table'}, ...verbs.map(ivRow))));
  }
  $('iv-list').replaceChildren(...(blocks.length ? blocks
    : [h('div', {class: 'empty'}, 'No verb matches that. Try its past form or its translation.')]));
}

loaders.verbs = async () => {
  if (ivData) return ivDraw();
  showSkeleton($('iv-list'), 5);
  try {
    ivData = await api('/api/irregulars');
    $("iv-error").hidden = true;
    ivDraw();
  } catch (err) { showError($('iv-error'), err); $('iv-list').replaceChildren(); }
};

$('iv-search').addEventListener('input', () => ivData && ivDraw());
$('iv-groups').addEventListener('change', (e) => { ivGroup = e.target.value; if (ivData) ivDraw(); });

// ---------- Tips ----------
/* Short rules of thumb, read from the database. Everything arrives at once, and
   the search, the topic and the “known” mark narrow it here. The same tips are
   either a list of titles that open, or cards to go through one at a time. */
const TIP_KNOWN = '/api/tips/known';
const TIP_SHOW = [['learn', 'To learn'], ['known', 'Known'], ['all', 'All']];
const TIP_MODES = [['list', 'List'], ['cards', 'Cards']];
let tpData = null, tpShow = 'learn', tpMode = 'list';
let tpDeck = [], tpIndex = 0, tpActions = null;
let tpSearched = false;          // the list on screen was drawn for a search
const tpOpen = new Set();        // the topics and tips left open, by data-key

function tpMatches(tip, query) {
  return !query || [tip.title, tip.text, ...tip.examples.flatMap((x) => [x.right, x.note, x.wrong])]
    .some((field) => field.toLowerCase().includes(query));
}
// Phones type a curly apostrophe, and the tips are written with a straight one
function tpQuery() { return $('tp-search').value.trim().toLowerCase().replace(/[’‘ʼ`]/g, "'"); }

function tpExample(x) {
  return h('li', {},
    h('div', {class: 'en'}, x.right, ' ', speakButton(x.right)),
    x.wrong && h('div', {class: 'tp-wrong'}, 'not ', h('s', {}, x.wrong)),
    x.note && h('div', {class: 'uk'}, x.note));
}
function tpBody(t) {
  return [h('p', {}, t.text),
          t.examples.length > 0 && h('ul', {class: 'examples'}, t.examples.map(tpExample))];
}
function tpKnownButton(t, onclick) {
  return h('button', {class: t.known ? 'btn sm' : 'btn sm ok', type: 'button', onclick},
    t.known ? '↩ Back to learn' : '✓ Known');
}

/** Save the mark, on the server or in the queue. Gives back the error, or
    nothing when it is kept: where to say it depends on who asked. */
async function tpSave(tip, known) {
  // The page is newer than the running server: it did not say which tip is which
  if (!tip.key) return new Error('Marking tips needs the newer server code: restart python web.py');
  let res;
  try { res = await api(TIP_KNOWN, {body: {key: tip.key, known}}); }
  catch (err) { return err; }
  tip.known = known;
  if (res.queued) return null;
  // The saved copy still has the old mark, and offline it is all there is
  api('/api/tips').catch(() => {});
  return null;
}

/* Show a mark that was made a moment ago, when the person may already be
   somewhere else on the page: nothing they opened closes or loses its place. */
function tpRefresh(tip) {
  const list = $('tp-list');
  if (tpMode === 'cards') {
    if (!tpActions) return tpDraw();       // no card on screen, maybe there is one now
    tpPick();
    const entry = tpDeck[tpIndex];
    if (entry && entry.tip !== tip) return;
    const back = list.querySelector('.tp-card .flip');
    return tpCard(list.contains(document.activeElement), !!back && !back.hidden);
  }
  const inOpenTopics = () => [...list.querySelectorAll('.group[open] .tp-tip')];
  const place = inOpenTopics().findIndex((row) => row.dataset.key === tip.key);
  const focused = list.contains(document.activeElement) || document.activeElement === document.body;
  tpDraw();
  if (place < 0 || !focused) return;
  const now = inOpenTopics();
  const next = now.find((row) => row.dataset.key === tip.key) || now[Math.min(place, now.length - 1)]
    || list.querySelector('.group');       // that was the last tip of the only open topic
  if (next) next.querySelector('summary').focus({preventScroll: true});
}

/** Redraw the controls and return the topics with the tips to show. */
function tpPick() {
  const query = tpQuery(), pick = $('tp-topic');
  const found = tpData.groups.map((g) => ({...g, tips: g.tips.filter((t) => tpMatches(t, query))}));
  // A search looks through every tip: “nothing found” about one that is only
  // marked as known would be a lie
  const show = query ? 'all' : tpShow;
  const shows = (t, which) => which === 'all' || !!t.known === (which === 'known');
  // A topic the search has emptied gives way to all of them, or the page would
  // say "nothing" while the tip sits one topic over
  const topic = found.some((g) => g.key === pick.value && g.tips.length) ? pick.value : '';
  const count = (groups, which) =>
    groups.reduce((sum, g) => sum + g.tips.filter((t) => shows(t, which)).length, 0);
  pick.replaceChildren(h('option', {value: ''}, `All topics (${count(found, show)})`),
    ...found.map((g) => h('option', {value: g.key, disabled: !g.tips.length},
                          `${g.title} (${count([g], show)})`)));
  pick.value = topic;
  const inTopic = found.filter((g) => !topic || g.key === topic);
  segment($('tp-show'), TIP_SHOW.map(([key, label]) =>
    [key, label, String(count(inTopic, key)), !!query && key !== 'all']), show,
    (key) => { tpShow = key; tpDraw(); });
  segment($('tp-mode'), TIP_MODES, tpMode, (key) => { tpMode = key; tpDraw(); });
  return inTopic.map((g) => ({...g, tips: g.tips.filter((t) => shows(t, show))}))
    .filter((g) => g.tips.length);
}

function tpEmpty() {
  if (tpQuery()) return h('div', {class: 'empty'},
    'No tip matches that. Try one word, in English or Ukrainian.');
  if (tpShow === 'known') return h('div', {class: 'empty'},
    'Nothing marked as known here yet.');
  return h('div', {class: 'empty'}, h('p', {}, 'All known here.'),
    h('button', {class: 'btn', type: 'button', onclick: () => { tpShow = 'known'; tpDraw(); }},
      'Look through known'));
}

/* What is open on screen now. A search opens everything it finds by itself, so
   that says nothing about what the person had open. A topic that is not drawn
   at the moment keeps what was known about it. */
function tpRemember() {
  if (tpSearched) return;
  for (const row of document.querySelectorAll('#tp-list details[data-key]'))
    if (row.open) tpOpen.add(row.dataset.key); else tpOpen.delete(row.dataset.key);
}

/** Draw everything again, with what was open left open. */
function tpDraw() {
  tpRemember();
  tpSearched = false;
  tpActions = null;
  $('tp-error').hidden = true;
  // Nothing written yet: a search box over an empty page would only confuse
  const empty = !tpData.groups.length;
  document.querySelector('#tips .iv-tools').hidden = empty;
  if (empty) return $('tp-list').replaceChildren(h('div', {class: 'empty'}, 'No tips here yet.'));
  const shown = tpPick();
  if (!shown.length) return $('tp-list').replaceChildren(tpEmpty());
  if (tpMode === 'cards') {
    tpDeck = shown.flatMap((g) => g.tips.map((tip) => ({tip, topic: g.title})));
    tpIndex = 0;
    return tpCard();
  }
  // A topic is one word until it is opened. What the search found may be deep
  // inside, so there everything comes open, and so does a topic picked by name.
  const searching = tpSearched = !!tpQuery(), picked = $('tp-topic').value;
  $('tp-list').replaceChildren(h('div', {class: 'tp-topics'}, shown.map((g) => {
    const key = 'topic ' + g.key;
    return h('details', {class: 'group', 'data-key': key,
                         open: searching || picked === g.key || tpOpen.has(key)},
      h('summary', {}, h('span', {class: 'gname'}, g.title),
        h('span', {class: 'muted small'}, String(g.tips.length))),
      h('div', {class: 'gbody'}, g.note_uk && h('p', {class: 'muted small'}, g.note_uk),
        h('div', {class: 'tp-tips'}, g.tips.map((t) => tpRow(t, searching || tpOpen.has(t.key))))));
  })));
}

function tpRow(t, open) {
  const button = tpKnownButton(t, () => tpMark(t, button));
  return h('details', {class: 'tp-tip', open, 'data-key': t.key},
    h('summary', {}, h('span', {class: 'tp-title'}, t.title),
      t.known && h('span', {class: 'chip done'}, 'known')),
    h('div', {class: 'tp-body'}, ...tpBody(t), button));
}

/* A mark made in the list. The tip may leave the list at once, so there is an
   Undo, and the focus goes to whatever took its place. */
async function tpMark(tip, button) {
  const known = !tip.known;
  button.disabled = true;
  const failed = await tpSave(tip, known);
  if (failed) { button.disabled = false; return showError($('tp-error'), failed); }
  tpRefresh(tip);
  showUndo(`${tip.title}: ${known ? 'known' : 'back to learn'}.`, async () => {
    const err = await tpSave(tip, !known);
    if (err) throw err;                    // the message with the Undo says it
  }, () => tpRefresh(tip));
}

/* One card. The deck stays as it was when it was opened: a tip marked as known
   keeps its place, so Previous always leads back to it and to its way back. */
function tpCard(focus, open) {
  const stage = $('tp-list');
  const total = tpDeck.length, entry = tpDeck[tpIndex];
  const move = (step) => {
    const to = tpIndex + step;
    if (to < 0 || to > total) return;
    tpIndex = to;
    tpCard(true);
  };
  const nav = h('div', {class: 'row rv-nav'},
    h('button', {class: 'btn sm', type: 'button', disabled: tpIndex === 0,
                 onclick: () => move(-1)}, '← Previous'),
    h('span', {class: 'muted small'}, entry ? `Tip ${tpIndex + 1} of ${total}` : 'The end'),
    h('button', {class: 'btn sm', type: 'button', disabled: !entry,
                 onclick: () => move(1)}, 'Next →'));
  let card;
  if (!entry) {
    const known = tpDeck.filter(({tip}) => tip.known).length;
    tpActions = {move};
    card = h('div', {class: 'card', tabindex: '-1'},
      h('h3', {}, 'That was the last one'),
      h('p', {class: 'muted'}, `${known} of ${total} known.`),
      h('button', {class: 'btn primary', type: 'button', onclick: () => {
        tpDraw();
        const first = stage.querySelector('.tp-card');
        if (first) first.focus({preventScroll: true});
      }}, 'Start again'));
  } else {
    const {tip, topic} = entry;
    let busy = false;
    const mark = async () => {
      if (busy) return;
      busy = button.disabled = true;
      const known = !tip.known;
      const failed = await tpSave(tip, known);
      if (failed) { busy = button.disabled = false; return showError($('tp-error'), failed); }
      // The answer may come after the person has moved on, or left the cards
      if (tpMode !== 'cards' || !card.isConnected) return tpRefresh(tip);
      tpPick();
      if (known) move(1); else tpCard(true);
    };
    const button = tpKnownButton(tip, mark);
    const back = h('div', {class: 'flip tp-body', hidden: !open}, ...tpBody(tip));
    const reveal = h('button', {class: 'btn primary', type: 'button', hidden: !!open,
                                onclick: () => flip()}, 'Show');
    const flip = () => {
      back.hidden = false; reveal.hidden = true;
      tpActions = {act: mark, move};
      card.focus({preventScroll: true});     // the button that had it is gone
    };
    card = h('div', {class: 'card tp-card', tabindex: '-1'},
      h('div', {class: 'row rv-top'},
        h('div', {class: 'row'}, h('span', {class: 'chip'}, topic),
          tip.known && h('span', {class: 'chip done'}, 'known')),
        button),
      h('h3', {class: 'tp-front'}, tip.title),
      reveal, back);
    tpActions = open ? {act: mark, move} : {flip, act: mark, move};
  }
  $('tp-error').hidden = true;
  stage.replaceChildren(h('div', {class: 'stage'}, nav, card,
    helpTip([[['Space'], 'show the rule'], [['1'], 'known, or back to learn'],
             [['←', '→'], 'flip through']])));
  if (focus) card.focus({preventScroll: true});
}

document.addEventListener('keydown', (e) => {
  if (!$('tips').classList.contains('on') || !tpActions) return;
  if (e.ctrlKey || e.altKey || e.metaKey) return;      // Alt+← is the browser's Back
  const on = document.activeElement.tagName;
  if (/^(INPUT|TEXTAREA|SELECT)$/.test(on)) return;
  if (e.key === 'ArrowLeft') { e.preventDefault(); tpActions.move(-1); }
  else if (e.key === 'ArrowRight') { e.preventDefault(); tpActions.move(1); }
  // On a button Space and Enter press that button
  else if ((e.key === ' ' || e.key === 'Enter') && on !== 'BUTTON' && tpActions.flip) {
    e.preventDefault(); tpActions.flip();
  } else if (e.key === '1' && !e.repeat && tpActions.act) { e.preventDefault(); tpActions.act(); }
});
onSwipe($('tp-list'), (step) => tpActions && tpActions.move(step));

loaders.tips = async () => {
  if (tpData) return;                 // still on screen, the open card included
  showSkeleton($('tp-list'), 5);
  try {
    // Marks still waiting for the laptop are not in what it, or the cache, sends.
    // Read before asking: they may go out while the answer is on its way.
    const waiting = new Map(pending().filter((c) => c.path === TIP_KNOWN)
      .map((c) => [c.body.key, c.body.known]));
    const data = await api('/api/tips');
    for (const tip of data.groups.flatMap((g) => g.tips))
      if (waiting.has(tip.key)) tip.known = waiting.get(tip.key);
    tpData = data;
    tpDraw();
  } catch (err) { showError($('tp-error'), err); $('tp-list').replaceChildren(); }
};

$('tp-search').addEventListener('input', () => tpData && tpDraw());
$('tp-topic').addEventListener('change', () => tpData && tpDraw());

// ---------- Book exercises ----------
/* 4000 Essential English Words, Book 1. The first screen offers the kinds of
   exercise; picking one opens a sheet of twenty drawn from the whole book,
   what she has not seen first, then what she missed.

   Two kinds are built from her own cards, so an edited card changes the
   exercise with it. Three are the book's own — a choice between sentences, a
   pair to spot, a clue to answer — which no card can produce, so those are
   stored as they were read off the page. Every answer is kept on the server;
   the sheet itself stays until Next sheet. */
let bkOverview = null, bkSheet = null, bkDrill = 'gap';
const BK_DRILLS = {
  gap: ['Fill the gap', 'Write the missing word into each sentence. Click a word in the box to cross it out.'],
  clue: ['Name the word', 'Read the definition and write the word it describes.'],
  choose: ['Choose', 'Pick the answer that makes sense.'],
  pick2: ['Find the pair', 'Two of the four go together the way the question says.'],
  puzzle: ['One word for it', 'Replace the words in bold with one word.'],
  domake: ['do or make', 'Which verb goes with the phrase. Nothing decides it but habit.'],
};

const bkSame = (given, wanted) => {
  const tidy = (s) => String(s).toLowerCase().replace(/[’']/g, "'").replace(/\s+/g, ' ').trim();
  return tidy(given) === tidy(wanted);
};

function bkDrawProgress() {
  if (!bkSheet) return;
  let answered = 0, right = 0;
  for (const item of bkSheet.items) {
    if (!item.given) continue;
    answered++;
    if (item.given.state === 'right') right++;
  }
  $('bk-progress').textContent = `${answered} of ${bkSheet.items.length}`
    + (answered ? ` · ${right} right` : '');
}

async function bkKeep(item, state, typed) {
  item.given = {state, typed};
  try {
    await api('/api/book/answer',
      {body: {unit: item.unit, kind: bkDrill, item: item.id, typed, state}});
    bkOverview = null;                 // its tallies are out of date now
    $('bk-error').hidden = true;
  } catch (err) { showError($('bk-error'), err); }
  bkDrawProgress();
}

const bkVerdict = (state, answer) => (state === 'right' ? '✓'
  : h('span', {}, state === 'shown' ? '👁 ' : '✗ ', h('b', {}, answer), ' ',
      speakButton(String(answer).replace(/\*\*/g, ''))));

/** The sentence of a one-word exercise, with the part to replace in bold. */
function bkBold(text) {
  const out = [];
  for (const [i, piece] of String(text).split('**').entries()) {
    out.push(i % 2 ? h('b', {}, piece) : piece);
  }
  return out;
}

/** An exercise answered by typing: the gap, the definition, the one-word swap. */
function bkTyped(item) {
  const row = h('div', {class: 'bk-row'});
  const box = h('input', {type: 'text', autocomplete: 'off', autocapitalize: 'none',
                          spellcheck: 'false', 'aria-label': 'The word that fits'});
  // In a gap-fill the box stands where the word was cut out, so the sentence
  // is read and written in one go; the other drills keep it under the prompt.
  const [before, ...after] = String(item.prompt).split('____');
  // A definition hides the word too, so Name the word writes it in the same place;
  // one that never names its word gets the box at the end of its line instead
  const inline = (bkDrill === 'gap' || bkDrill === 'clue') && after.length > 0;
  const trailing = bkDrill === 'clue' && !inline;
  if (inline || trailing) { box.classList.add('bk-inline'); row.classList.add('bk-row-inline'); }
  const prompt = h('p', {class: 'bk-prompt'},
    ...(inline ? [before, box, after.join('____')]
        : trailing ? [item.prompt, h('span', {class: 'bk-arrow', 'aria-hidden': 'true'}, ' → '), box]
        : bkDrill === 'puzzle' ? bkBold(item.prompt) : [item.prompt]));
  const verdict = h('span', {class: 'bk-verdict'});
  const uk = h('span', {class: 'bk-uk'});
  const give = h('button', {class: 'wu-eye', type: 'button', onclick: () => {
    box.value = item.answer; settle('shown', item.answer);
  }}, 'Show');

  function settle(state, typed) {
    row.classList.remove('bk-right', 'bk-wrong', 'bk-looked');
    row.classList.add(state === 'right' ? 'bk-right' : state === 'shown' ? 'bk-looked' : 'bk-wrong');
    box.disabled = true;
    give.hidden = true;
    verdict.replaceChildren(bkVerdict(state, item.answer));
    uk.textContent = item.uk || item.sentence_uk || '';
    if (!item.given || item.given.state !== state || item.given.typed !== typed) {
      bkKeep(item, state, typed);
    }
    if (bkDrill === 'gap' && state === 'right') bkMarkBank(item.answer);
  }
  const check = () => {
    if (item.given || !box.value.trim()) return;
    settle(bkSame(box.value, item.answer) ? 'right' : 'wrong', box.value.trim());
  };
  box.addEventListener('blur', check);
  box.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter') return;
    e.preventDefault();
    check();
    const next = $('bk-list').querySelector('.bk-row input:not([disabled])');
    if (next) next.focus();
  });

  row.append(prompt, h('div', {class: 'bk-answer'}, inline || trailing ? null : box, verdict, uk, give));
  if (item.given) {
    box.value = item.given.state === 'wrong' ? item.given.typed : item.answer;
    settle(item.given.state, item.given.typed);
  }
  return row;
}

/** An exercise answered by picking: one of the options, or two of them. */
function bkPicked(item) {
  const two = bkDrill === 'pick2';
  // do/make: the two verbs stand where the gap is, so the line reads as the phrase
  const phrase = bkDrill === 'domake' ? item.prompt.replace(/^_+ /, '') : '';
  const row = h('div', {class: 'bk-row' + (phrase ? ' bk-dm' : '')});
  const chosen = new Set();
  const buttons = [];
  const verdict = h('span', {class: 'bk-verdict'});
  const note = h('span', {class: 'bk-uk'});
  const answers = two ? item.answer : [item.answer];

  function settle(state, typed) {
    row.classList.remove('bk-right', 'bk-wrong', 'bk-looked');
    row.classList.add(state === 'right' ? 'bk-right' : state === 'shown' ? 'bk-looked' : 'bk-wrong');
    for (const button of buttons) {
      button.disabled = true;
      button.classList.remove('on');     // the mark for "picked" would fight the verdict
      if (answers.includes(button.dataset.value)) button.classList.add('bk-correct');
      else if (chosen.has(button.dataset.value)) button.classList.add('bk-chosen');
    }
    // The right verb is already lit up in a do/make line: saying it in words is
    // for a screen reader, which may pass over a tick
    if (phrase) {
      verdict.replaceChildren(
        h('span', {'aria-hidden': 'true'}, state === 'right' ? '✓' : '✗'),
        h('span', {class: 'vh'}, `${state === 'right' ? 'Right' : 'Wrong'}: ${item.answer} ${phrase}`));
      // Beside the live region, not in it, or its label is read out every time
      row.querySelector('.bk-answer').append(speakButton(`${item.answer} ${phrase}`));
    } else verdict.replaceChildren(state === 'right' ? '✓'
      : h('span', {}, '✗ ', h('b', {}, answers.join(two ? ' · ' : ''))));
    note.textContent = item.note || '';
    if (!item.given || item.given.state !== state) bkKeep(item, state, typed);
  }
  const pick = (value) => {
    if (item.given) return;
    if (two) {
      chosen.has(value) ? chosen.delete(value) : chosen.add(value);
      for (const button of buttons) {
        button.classList.toggle('on', chosen.has(button.dataset.value));
      }
      if (chosen.size < 2) return;
    } else {
      chosen.clear();
      chosen.add(value);
    }
    const typed = [...chosen].join(', ');
    const right = chosen.size === answers.length
      && answers.every((a) => [...chosen].some((c) => bkSame(c, a)));
    settle(right ? 'right' : 'wrong', typed);
  };
  for (const option of item.options) {
    const button = h('button', {type: 'button', class: 'bk-option', 'data-value': option,
                                onclick: () => pick(option)}, option);
    buttons.push(button);
  }
  if (item.prompt && !phrase) row.append(h('p', {class: 'bk-prompt'}, item.prompt));
  // Whole sentences need a line each; two short words sit side by side.
  const short = item.options.every((o) => o.length < 14);
  if (phrase) row.append(
    h('div', {class: 'bk-verbs', role: 'group', 'aria-label': `do or make: ${phrase}`}, ...buttons),
    h('p', {class: 'bk-prompt'}, phrase),
    h('div', {class: 'bk-answer'}, h('div', {class: 'bk-said', role: 'status'}, verdict, note)));
  else row.append(h('div', {class: 'bk-options' + (two || short ? ' bk-two' : '')}, ...buttons),
    h('div', {class: 'bk-answer'}, verdict, note));
  if (item.given) {
    for (const value of (item.given.typed || '').split(', ')) {
      if (value) chosen.add(value);
    }
    settle(item.given.state, item.given.typed);
  }
  return row;
}

/* The word box. A word is crossed off by hand — a click, as with a pencil —
   and on its own once it is placed right. Crossing is a note for this sheet
   only, so it lives with the sheet and goes when Next sheet comes. */
function bkCross(word, on) {
  const crossed = bkSheet.crossed || (bkSheet.crossed = new Set());
  // A word already placed right stays crossed. Clicking it takes the focus out
  // of a box, the box is checked first and crosses the word, and the click
  // that follows would otherwise uncross it at once.
  const placed = bkSheet.items.some((i) => i.answer === word && i.given && i.given.state === 'right');
  if (on === undefined) on = placed || !crossed.has(word);
  on ? crossed.add(word) : crossed.delete(word);
  for (const chip of $('bk-list').querySelectorAll('.bk-word')) {
    if (chip.dataset.word === word) {
      chip.classList.toggle('bk-used', on);
      chip.setAttribute('aria-pressed', String(on));
    }
  }
}
const bkMarkBank = (word) => bkCross(word, true);

/** The first screen: one card a kind of exercise, with how far it has got. */
function bkDrawKinds() {
  bkSheet = null;
  document.querySelector('#book .bk-top').hidden = true;
  const cards = Object.entries(BK_DRILLS).map(([kind, [title, hint]]) => {
    const tally = bkOverview.kinds[kind] || {total: 0, answered: 0, right: 0};
    return h('button', {class: 'bk-kind', type: 'button', disabled: !tally.total,
                        onclick: () => bkOpen(kind)},
      h('b', {}, title),
      h('span', {class: 'muted small'}, hint),
      h('span', {class: 'bk-count'}, tally.answered
        ? `${tally.right} right of ${tally.answered} done · ${tally.total} in all`
        : `${tally.total} exercises`));
  });
  $('bk-list').replaceChildren(h('div', {class: 'bk-kinds'}, ...cards));
}

/** A sheet: the word box where it helps, then the exercises. */
function bkDrawSheet() {
  document.querySelector('#book .bk-top').hidden = false;
  const items = bkSheet.items;
  const blocks = [h('h3', {class: 'sec bk-title'}, BK_DRILLS[bkDrill][0]),
                  h('p', {class: 'muted small bk-hint'}, BK_DRILLS[bkDrill][1])];
  if (bkDrill === 'gap' && bkSheet.bank && bkSheet.bank.length) {
    const crossed = bkSheet.crossed || (bkSheet.crossed = new Set());
    for (const i of items) if (i.given && i.given.state === 'right') crossed.add(i.answer);
    blocks.push(h('div', {class: 'card bk-bank'},
      h('div', {class: 'bk-words', role: 'group', 'aria-label': 'Words to use'},
        ...bkSheet.bank.map((w) => h('button', {
          type: 'button', class: 'bk-word' + (crossed.has(w) ? ' bk-used' : ''),
          'data-word': w, 'aria-pressed': String(crossed.has(w)),
          title: 'Cross out', onclick: () => bkCross(w)}, w)))));
  }
  const draw = ['choose', 'pick2', 'domake'].includes(bkDrill) ? bkPicked : bkTyped;
  blocks.push(items.length
    ? h('div', {class: 'card'}, h('div', {class: 'bk-rows' + (bkDrill === 'domake' ? ' bk-dms' : '')}, ...items.map(draw)))
    : h('div', {class: 'empty'}, 'Nothing to practise here yet.'));
  $('bk-list').replaceChildren(...blocks);
  bkDrawProgress();
}

async function bkOpen(kind) {
  bkDrill = kind;
  showSkeleton($('bk-list'), 6);
  try {
    bkSheet = await api('/api/book?kind=' + kind);
    $('bk-error').hidden = true;
    bkDrawSheet();
    window.scrollTo(0, 0);
  } catch (err) { showError($('bk-error'), err); $('bk-list').replaceChildren(); }
}

loaders.book = async () => {
  if (bkSheet) return bkDrawSheet();
  showSkeleton($('bk-list'), 5);
  try {
    if (!bkOverview) bkOverview = await api('/api/book');
    $('bk-error').hidden = true;
    bkDrawKinds();
  } catch (err) { showError($('bk-error'), err); $('bk-list').replaceChildren(); }
};

$('bk-back').addEventListener('click', () => { bkSheet = null; loaders.book(); });
$('bk-next').addEventListener('click', () => bkOpen(bkDrill));

// ---------- Quiz ----------
loaders.quiz = () => {
  const stage = $('quiz-stage');
  const error = h('div', {class: 'error', hidden: true});
  async function start(kind) {
    error.hidden = true;
    let questions;
    try { questions = (await api('/api/quiz?kind=' + kind)).questions; }
    catch (err) { return showError(error, err); }
    let index = 0, score = 0;
    function show() {
      if (index >= questions.length) {
        return stage.replaceChildren(h('div', {class: 'card'},
          h('h3', null, `Score: ${score} of ${questions.length}`),
          h('button', {class: 'btn primary', type: 'button', onclick: loaders.quiz}, 'Try again')));
      }
      const q = questions[index];
      const nextBtn = h('button', {class: 'btn primary', type: 'button', hidden: true, style: 'margin-top:18px',
        onclick: () => { index++; show(); }}, index + 1 < questions.length ? 'Next' : 'Result');
      const options = h('div', {class: 'options'}, q.options.map((opt) =>
        h('button', {class: 'btn', type: 'button', onclick: (e) => {
          if (opt === q.answer) score++; else e.target.classList.add('wrong');
          options.querySelectorAll('button').forEach((b) => {
            b.disabled = true; if (b.textContent === q.answer) b.classList.add('right'); });
          nextBtn.hidden = false; nextBtn.focus();
        }}, opt)));
      stage.replaceChildren(
        h('div', {class: 'progress'}, h('i', {style: `width:${(index / questions.length) * 100}%`})),
        h('div', {class: 'card'},
          h('div', {class: 'muted small'}, `Question ${index + 1} of ${questions.length}`),
          h('div', {class: 'term', style: kind === 'gap' ? 'font-size:21px;margin-top:10px' : 'margin-top:10px'}, q.prompt),
          h('div', {class: 'ipa'}, q.hint), options, nextBtn));
    }
    show();
  }
  stage.replaceChildren(h('div', {class: 'card'},
    h('h3', null, 'Pick a quiz type'),
    h('div', {class: 'row', style: 'justify-content:center;margin-top:14px'},
      h('button', {class: 'btn primary', type: 'button', onclick: () => start('choice')}, 'Choose the translation'),
      h('button', {class: 'btn primary', type: 'button', onclick: () => start('gap')}, 'Fill the gap')),
    error));
};

// ---------- Coach ----------
const MARK = '--- Feedback ---';
let chatBusy = false, chatStarted = false;
function chatAdd(node) { $('chat-list').append(node); node.scrollIntoView({block: 'end'}); }
function chatCoach(text) {
  const cut = text.indexOf(MARK);
  const talk = (cut === -1 ? text : text.slice(0, cut)).trim();
  const notes = cut === -1 ? '' : text.slice(cut + MARK.length).trim();
  chatAdd(h('div', {class: 'msg coach'},
    talk && h('div', {class: 'bubble'}, talk, ' ', speakButton(talk)),
    notes && h('div', {class: 'note'}, h('b', null, 'Feedback'), notes)));
  if (talk && $('chat-voice').checked) speak(talk);
}
async function chatCall(path, body) {
  const typing = h('div', {class: 'typing'}, 'Coach is typing…');
  chatAdd(typing); chatBusy = true; $('chat-send').disabled = $('chat-new').disabled = true;
  try { chatCoach((await api(path, {body: body || {}})).reply); }
  catch (err) { chatAdd(h('div', {class: 'error', style: 'align-self:center'}, 'Error: ' + err.message)); }
  finally {
    typing.remove(); chatBusy = false;
    $('chat-send').disabled = $('chat-new').disabled = false; $('chat-input').focus();
  }
}
function chatStart() { chatStarted = true; $('chat-list').replaceChildren(); chatCall('/api/start'); }
loaders.chat = () => {
  if (chatStarted) return;
  $('chat-list').replaceChildren(h('div', {class: 'empty'},
    h('p', null, 'The coach will say hello and ask the first question.'),
    h('button', {class: 'btn primary', type: 'button', onclick: chatStart}, 'Start the conversation')));
};
$('chat-new').addEventListener('click', chatStart);
$('chat-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('chat-input').value.trim();
  if (!text || chatBusy) return;
  if (!chatStarted) { chatStarted = true; $('chat-list').replaceChildren(); }
  $('chat-voice-note').textContent = '';
  $('chat-input').value = ''; $('chat-input').style.height = 'auto';
  chatAdd(h('div', {class: 'msg me'}, h('div', {class: 'bubble'}, text)));
  chatCall('/api/chat', {text});
});
$('chat-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('chat-form').requestSubmit(); }
});
$('chat-input').addEventListener('input', (e) => {
  e.target.style.height = 'auto'; e.target.style.height = e.target.scrollHeight + 'px';
});

// Speech recognition (Chrome, Edge)
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recognition = null, listening = false;
function micStart() {
  if (chatBusy) return;
  stopSpeaking();
  recognition = new Recognition();
  recognition.lang = 'en-GB'; recognition.interimResults = true; recognition.continuous = false;
  const before = $('chat-input').value.trim();
  recognition.onresult = (e) => {
    const said = Array.from(e.results).map((r) => r[0].transcript).join(' ');
    $('chat-input').value = (before + ' ' + said).trim();
  };
  recognition.onerror = (e) => {
    const reasons = {'not-allowed': 'no microphone access — allow it in the browser',
                     'no-speech': 'nothing was heard, try again', 'network': 'no connection for recognition'};
    $('chat-voice-note').textContent = '· Microphone: ' + (reasons[e.error] || e.error);
  };
  recognition.onend = () => {
    listening = false; $('chat-mic').classList.remove('rec'); $('chat-mic').textContent = '🎤';
    if ($('chat-input').value.trim() && $('chat-input').value.trim() !== before) $('chat-form').requestSubmit();
  };
  $('chat-voice-note').textContent = '· Listening… speak in English';
  listening = true; $('chat-mic').classList.add('rec'); $('chat-mic').textContent = '⏹';
  recognition.start();
}
if (Recognition) {
  $('chat-mic').addEventListener('click', () => (listening ? recognition.stop() : micStart()));
} else {
  $('chat-mic').disabled = true;
  $('chat-mic').title = 'Speech recognition works in Chrome and Edge';
  $('chat-voice-note').textContent = '· The microphone is not available in this browser — open the page in Chrome or Edge';
}
try { $('chat-voice').checked = localStorage.getItem('voice') === '1'; } catch (e) {}
$('chat-voice').addEventListener('change', (e) => {
  try { localStorage.setItem('voice', e.target.checked ? '1' : '0'); } catch (err) {}
  if (!e.target.checked) stopSpeaking();
});

// ---------- Offline ----------
function showOffline() {
  const box = $('offline');
  if (!box) return;
  const waiting = waitingChanges().length;
  const off = !navigator.onLine || staleData;
  const text = [
    off ? (waiting ? `Offline — ${waiting} change${waiting > 1 ? 's' : ''} waiting to be saved`
                   : 'Offline — showing the last saved copy')
        : waiting ? `Reconnecting — ${waiting} change${waiting > 1 ? 's' : ''} to send` : '',
    unsaved ? `${unsaved} ${unsaved === 1 ? 'change' : 'changes'} could not be saved —`
              + ' open the card and check it.' : '',
  ].filter(Boolean).join(' · ');
  box.hidden = !text;
  if (box.dataset.text === text) return;   // the same words are not read out again
  box.dataset.text = text;
  box.replaceChildren(text, ...(unsaved ? [' ', h('button', {class: 'btn sm', type: 'button',
    onclick: () => { setUnsaved(0); showOffline(); }}, 'Got it')] : []));
}
window.addEventListener('online', async () => { await flushPending(); refreshStats(); });
window.addEventListener('offline', showOffline);

/* The service worker caches the page and the data so the app opens even when
   the laptop is off. It only works on https or localhost — on a phone that
   means the Tailscale https address, not the bare 100.x address.
   Why it may not work is worth saying out loud rather than swallowing: on a
   phone the address is usually plain http, and then the browser refuses to
   register a worker at all — the app looks fine until the laptop goes off. */
let swState = {ok: false, why: 'not started yet'};
if (!window.isSecureContext) {
  swState = {ok: false, why: 'the address is http — offline needs https or localhost'};
} else if (!('serviceWorker' in navigator)) {
  swState = {ok: false, why: 'this browser has no service workers (private mode?)'};
} else {
  // The listener goes on before anything is registered: the worker may notice a
  // newer build while this page is still starting up, and a message sent before
  // we are listening is simply lost.
  navigator.serviceWorker.addEventListener('message', (event) => {
    if (event.data && event.data.type === 'new-build') offerReload();
  });
  window.addEventListener('load', () => {
    // The server fills in the build stamp: after an interface change the worker's
    // address changes, the browser sees a new file and rebuilds the shell cache.
    const build = document.documentElement.dataset.build || 'dev';
    navigator.serviceWorker.register('/sw.js?v=' + encodeURIComponent(build))
      .then(() => { swState = {ok: true, why: 'the page and the deck are cached'}; })
      .catch((err) => { swState = {ok: false, why: errorText(err)}; });
  });
}

/* Saved data is "best effort" unless the browser is asked to keep it. On a
   phone that matters: a site kept in a tab, never added to the home screen,
   is exactly the kind of thing Android clears when it wants space — which
   looks like the app losing everything by itself. Asking costs nothing and is
   granted silently once the app is installed. */
let storageKept = 'not asked yet';
async function keepStorage() {
  try {
    if (!navigator.storage || !navigator.storage.persist) {
      storageKept = 'this browser does not say';
      return;
    }
    const already = await navigator.storage.persisted();
    const granted = already || await navigator.storage.persist();
    storageKept = granted
      ? 'kept until you clear it'
      : 'best effort — the phone may clear it. Add the app to the home screen';
  } catch (error) { storageKept = errorText(error); }
}
keepStorage();

/* Device check. On a phone there is no console to look into, so the few
   things that silently differ between devices are shown on request. */
async function drawDiagnostics() {
  const box = $('st-device');
  if (!box) return;
  const voices = safeVoices();
  const english = voices.filter((v) => (v.lang || '').toLowerCase().startsWith('en'));
  let cached = 0, savedAt = '', used = '';
  try {
    for (const name of await caches.keys()) {
      cached += (await (await caches.open(name)).keys()).length;
    }
    const note = await (await caches.open('coach-data')).match('/when-saved');
    if (note) savedAt = new Date(await note.text()).toLocaleString();
  } catch (e) { cached = -1; }
  try {
    const room = await navigator.storage.estimate();
    if (room && room.usage) used = Math.round(room.usage / 1024 / 1024 * 10) / 10 + ' MB';
  } catch (e) { /* not every browser offers it */ }
  const lines = [
    ['Address', location.protocol.replace(':', '') + (window.isSecureContext ? ' (secure)' : ' (not secure)')],
    ['Works offline', swState.ok ? 'yes' : 'no — ' + swState.why],
    ['Pages kept', cached < 0 ? 'cannot tell'
                 : String(cached) + (used ? ' · ' + used : '')],
    ['Cards saved', savedAt || (cached > 0 ? 'not yet' : 'never')],
    ['Storage', storageKept],
    ['Speaking', !canSpeak ? 'this browser cannot speak'
                : english.length ? english.length + ' English voice(s)'
                : voices.length ? 'voices, but none English — install one in the system settings'
                : 'no voices installed'],
    ['Microphone', !window.isSecureContext ? 'off — needs https'
                 : ('mediaDevices' in navigator) ? 'available' : 'not in this browser'],
    ['Network', navigator.onLine ? 'online' : 'offline'],
  ];
  box.textContent = '';
  for (const [name, value] of lines) {
    box.appendChild(h('div', {class: 'diag-row'},
      h('span', {class: 'muted'}, name), h('span', {}, value)));
  }
  box.appendChild(accentRow(english));
}

/* The accent lives here because it is a property of this device: which
   voices exist differs between a phone and a laptop. Choosing one speaks a
   word that sounds different on each side, so the choice can be heard. */
function accentRow(english) {
  const has = (code) => english.some((v) => (v.lang || '').replace('_', '-').toLowerCase().startsWith(code));
  const seg = h('div', {class: 'seg sm'});
  const note = h('div', {class: 'muted small'});
  // Said in writing, not in a title: a hint only a mouse can reach is no hint
  const tellIfMissing = () => {
    const other = accent === 'en-us' ? 'British' : 'American';
    note.textContent = (canSpeak && english.length && !has(accent))
      ? 'No such voice on this device — ' + other.toLowerCase() + ' is used instead' : '';
  };
  for (const [code, label] of [['en-us', 'American'], ['en-gb', 'British']]) {
    const button = h('button', {type: 'button',
      class: accent === code ? 'on' : '', 'aria-pressed': accent === code ? 'true' : 'false',
      onclick: () => {
        setAccent(code);
        for (const other of seg.children) {
          const on = other === button;
          other.classList.toggle('on', on);
          other.setAttribute('aria-pressed', on ? 'true' : 'false');
        }
        tellIfMissing();
        speak('water');   // short, and plainly different in the two accents
      }}, label);
    seg.appendChild(button);
  }
  tellIfMissing();
  return h('div', {class: 'diag-row stack'}, h('span', {class: 'muted'}, 'Accent'), seg, note);
}

// ---------- Start ----------
// The address wins over browser storage: a link has to open what it names,
// and without one, the view you were in last time.
let first = 'materials';
try { first = localStorage.getItem('view') || first; } catch (e) {}
showOffline();
flushPending();
refreshStats()
  .catch(() => {})                       // with no network we start from the cache
  .then(() => (routeFromHash() ? applyRoute()
                               : openView(VIEWS.includes(first) ? first : 'materials')));

// ---------- Assistant ----------
/* A chat that can change the vocabulary. The model does not edit the database
   directly: it calls the tools in coach/tools.py, and those refuse to write
   until the person presses Confirm. This file only draws the exchange — the
   lock lives on the server, so closing the tab does not unlock anything. */

let asBusy = false, asStarted = false, asWrites = false;

function asAdd(node) { $('as-list').append(node); node.scrollIntoView({block: 'end'}); }

const ACTION_WORDS = {card: 'added', collection: 'new collection', moved: 'moved',
                      level: 'level', deleted: 'deleted'};

/** The list of what actually changed, built from the server's answer rather
    than from the model's words — so the report cannot claim work it skipped. */
function asReport(actions) {
  if (!actions || !actions.length) return null;
  return h('div', {class: 'as-done'},
    h('b', null, `Done: ${actions.length} ${actions.length === 1 ? 'change' : 'changes'}`),
    h('ul', null, ...actions.map((a) =>
      h('li', null, `${ACTION_WORDS[a.kind] || a.kind}: ${a.detail}`))));
}

/** What the assistant claimed but the database does not back up. Built on the
    server by looking every change up again, so it cannot be talked around. */
function asProblems(problems) {
  if (!problems || !problems.length) return null;
  return h('div', {class: 'as-problem'},
    h('b', null, `${problems.length} ${problems.length === 1 ? 'change did' : 'changes did'} not land`),
    h('ul', null, ...problems.map((p) => h('li', null, `${p.what} — ${p.why}`))));
}

/** The open plan. It is kept in the database, so an unfinished job survives a
    new session, a reload and a restart of the server. */
function asDrawPlan(plan) {
  const box = $('as-plan');
  if (!plan || !plan.total || !plan.pending) { box.hidden = true; return; }
  box.hidden = false;
  $('as-plan-text').textContent =
    `Plan: ${plan.done} of ${plan.total} done, ${plan.pending} left`
    + (plan.failed ? `, ${plan.failed} could not be done` : '');
}

/** The standing rules, remembered between sessions. */
function asDrawNotes(notes) {
  const toggle = $('as-notes-toggle'), box = $('as-notes');
  const list = notes || [];
  toggle.hidden = !list.length;
  if (!list.length) { box.hidden = true; return; }
  toggle.textContent = `Remembered (${list.length})`;
  box.replaceChildren(
    h('b', null, 'Rules the assistant keeps between sessions'),
    h('ul', null, ...list.map((n) => h('li', null, n.note))));
}

$('as-notes-toggle').onclick = () => {
  const box = $('as-notes');
  box.hidden = !box.hidden;
  $('as-notes-toggle').setAttribute('aria-expanded', box.hidden ? 'false' : 'true');
};

/** Confirm turns the write tools on for the rest of the session. */
function asGate() {
  const button = h('button', {class: 'btn primary', type: 'button'}, 'Confirm — let it write');
  const gate = h('div', {class: 'as-gate'},
    h('span', {class: 'muted small'}, 'Writing is locked. Nothing has changed yet.'), button);
  button.onclick = async () => {
    button.disabled = true;
    try {
      await api('/api/assistant/confirm', {body: {}});
      asWrites = true;
      asSetMode();
      gate.replaceChildren(h('span', {class: 'muted small'},
        'Writing is on. Tell the assistant to go ahead.'));
    } catch (err) { button.disabled = false; showError(gate, err); }
  };
  return gate;
}

function asSetMode() {
  const label = $('as-mode');
  label.textContent = asWrites
    ? 'Writing is on for this session'
    : 'Reading only — nothing is written until you confirm';
  label.classList.toggle('live', asWrites);
}

async function asSend(text) {
  asAdd(h('div', {class: 'msg me'}, h('div', {class: 'bubble'}, text)));
  const typing = h('div', {class: 'typing'}, 'Working…');
  asAdd(typing); asBusy = true; $('as-send').disabled = $('as-new').disabled = true;
  try {
    const res = await api('/api/assistant', {body: {text}});
    asWrites = !!res.writes_allowed; asSetMode();
    // Only the newest message carries the gate: one Confirm button on screen,
    // not one under every reply.
    $('as-list').querySelectorAll('.as-gate').forEach((old) => old.remove());
    asAdd(h('div', {class: 'msg coach'},
      h('div', {class: 'bubble'}, res.text),
      asReport(res.actions),
      asProblems(res.problems),
      asWrites ? null : asGate()));
    asDrawPlan(res.plan);
    asDrawNotes(res.notes);
    if (res.actions && res.actions.length) { refreshStats(); allWords = []; }
  } catch (err) {
    asAdd(h('div', {class: 'error', style: 'align-self:center'}, errorText(err)));
  } finally {
    typing.remove(); asBusy = false;
    $('as-send').disabled = $('as-new').disabled = false; $('as-input').focus();
  }
}

// One click carries on from the step the assistant stopped at.
$('as-continue').onclick = () => {
  if (asBusy) return;
  if (!asStarted) { asStarted = true; $('as-list').replaceChildren(); }
  asSend('Continue from where you stopped.');
};

$('as-plan-drop').onclick = async () => {
  try {
    const res = await api('/api/assistant/plan/clear', {body: {}});
    asDrawPlan(res.plan);
    showUndo('The plan was dropped.', res.undo, asLoadState);
  } catch (err) { asAdd(h('div', {class: 'error', style: 'align-self:center'}, errorText(err))); }
};

/** The plan and the rules come from the database, not from this session, so
    they have to be read back whenever the tab is opened. */
async function asLoadState() {
  try {
    const res = await api('/api/assistant/state');
    asWrites = !!res.writes_allowed; asSetMode();
    asDrawPlan(res.plan); asDrawNotes(res.notes);
  } catch (e) { /* offline: the tab still works, just without the plan */ }
}

loaders.assistant = () => {
  asLoadState();
  if (asStarted) return;
  $('as-list').replaceChildren(h('div', {class: 'empty'},
    h('p', null, 'Describe the task in your own words. The assistant checks the '
                 + 'vocabulary first and shows a plan; nothing is written until you confirm.'),
    h('p', {class: 'muted small'},
      'For example: “check whether these words are in the vocabulary and add '
      + 'the missing ones to a new Travel collection”.')));
};

$('as-new').addEventListener('click', async () => {
  // The lock lives on the server, so the screen is only cleared once the
  // server has actually forgotten the session — otherwise the old one would
  // keep running with writing still on.
  try {
    await api('/api/assistant/reset', {body: {}});
  } catch (err) {
    return asAdd(h('div', {class: 'error', style: 'align-self:center'},
      errorText(err) + ' The previous session is still open.'));
  }
  asStarted = false; asWrites = false; asSetMode();
  $('as-list').replaceChildren(); loaders.assistant();
});

$('as-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const text = $('as-input').value.trim();
  if (!text || asBusy) return;
  if (!asStarted) { asStarted = true; $('as-list').replaceChildren(); }
  $('as-input').value = ''; $('as-input').style.height = 'auto';
  asSend(text);
});
$('as-input').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); $('as-form').requestSubmit(); }
});
$('as-input').addEventListener('input', (e) => {
  e.target.style.height = 'auto'; e.target.style.height = e.target.scrollHeight + 'px';
});

/* ------------------------------------------------------------------ Warm-up
   The one place in the app with nothing to choose from: the answer is typed.
   Recognising a word and being able to produce it are different skills, and a
   thousand cards of multiple choice only trains the first. Each answer is
   checked here as it is given, and sent to the server, which checks it again
   against its own copy of the sheet. */
let sheet = null;

function wuSettle(line, input, item, state) {
  /* One of three endings: right, wrong, or looked up. Looking it up is not a
     wrong answer — it is the honest "I did not know", and it is counted apart. */
  input.dataset.done = '1';
  input.disabled = true;
  line.querySelector('.wu-eye')?.remove();
  line.classList.add(state === 'right' ? 'wu-right' : state === 'wrong' ? 'wu-wrong' : 'wu-shown');
  const mark = state === 'right' ? '✓' : state === 'wrong' ? '✗' : '👁';
  const verdict = h('span', {class: 'wu-verdict'}, mark);
  if (state !== 'right') verdict.append(' ' + item.answers[0]);
  line.appendChild(verdict);
  wuProgress();
}

function wuCheckable(input, item, line) {
  return () => {
    const typed = input.value;
    if (!typed.trim() || input.dataset.done === '1') return;
    const tidy = (t) => t.trim().toLowerCase().replace(/[.,!?;:]+$/, '');
    const right = item.answers.some((a) => tidy(a) === tidy(typed));
    wuSettle(line, input, item, right ? 'right' : 'wrong');
    api('/api/warmup/answer', {body: {id: item.id, typed}})
      .catch((err) => { $('wu-error').hidden = false; $('wu-error').textContent = errorText(err); });
  };
}

function wuProgress() {
  const right = document.querySelectorAll('#wu-sheet .wu-right').length;
  const shown = document.querySelectorAll('#wu-sheet .wu-shown').length;
  const done = document.querySelectorAll('#wu-sheet input[data-done="1"]').length;
  const total = (sheet && sheet.items.length) || 0;
  $('wu-progress').textContent = done
    ? `${done} of ${total} · ${right} right` + (shown ? ` · ${shown} looked up` : '')
    : `${total} to write out`;
}

function wuDraw() {
  const box = $('wu-sheet');
  box.replaceChildren();
  if (!sheet || !sheet.items.length) {
    box.appendChild(h('div', {class: 'empty'},
      h('h3', {}, 'No sheet yet'),
      h('p', {}, 'Add a few cards to the vocabulary and the warm-up builds itself from them.')));
    return;
  }
  let lastKind = null;
  let number = 0;
  for (const item of sheet.items) {
    if (item.kind !== lastKind) {
      lastKind = item.kind;
      box.appendChild(h('div', {class: 'wu-head'},
        h('h3', {}, sheet.titles[item.kind] || item.kind),
        h('p', {class: 'muted small'}, sheet.notes[item.kind] || ''),
        item.box && item.box.length
          ? h('div', {class: 'wu-box'}, item.box.map((w) => h('span', {}, w)))
          : null));
    }
    number += 1;
    // The box sits where the gap is, so the line reads straight through
    const input = h('input', {type: 'text', autocomplete: 'off', autocapitalize: 'off',
      spellcheck: 'false', size: '10',
      'aria-label': 'The missing word in item ' + number});
    const text = h('span', {class: 'wu-text'},
      item.before ? h('span', {}, item.before + ' ') : null,
      input,
      item.after ? h('span', {}, ' ' + item.after) : null);

    const line = h('div', {class: 'wu-line'},
      h('span', {class: 'wu-no'}, String(number)),
      text,
      item.hint ? h('span', {class: 'wu-hint muted small',
                             onclick: (e) => e.target.classList.toggle('open')}, item.hint) : null);

    const check = wuCheckable(input, item, line);
    input.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      e.preventDefault();
      check();
      const all = [...document.querySelectorAll('#wu-sheet input:not([disabled])')];
      if (all.length) all[0].focus();
    });
    input.addEventListener('blur', check);

    const already = sheet.answers[item.id];
    if (already) {
      input.value = already.shown ? item.answers[0] : already.typed;
      wuSettle(line, input, item,
               already.right ? 'right' : already.shown ? 'shown' : 'wrong');
    } else {
      // Not knowing is allowed: the answer can be asked for, and is counted apart
      line.appendChild(h('button', {class: 'wu-eye', type: 'button',
        'aria-label': 'Show the answer for item ' + number,
        onclick: () => {
          input.value = item.answers[0];
          wuSettle(line, input, item, 'shown');
          api('/api/warmup/answer', {body: {id: item.id, typed: '', shown: true}})
            .catch((err) => { $('wu-error').hidden = false; $('wu-error').textContent = errorText(err); });
        }}, 'Show'));
    }
    box.appendChild(line);
  }
  wuProgress();
}

function wuDrawHistory() {
  const rows = (sheet && sheet.history) || [];
  const past = rows.filter((r) => r.day !== (sheet && sheet.day) && r.answered);
  $('wu-history-toggle').hidden = past.length === 0;
  if (!past.length) return;
  $('wu-history').replaceChildren(...past.map((r) =>
    h('div', {class: 'diag-row'},
      h('span', {class: 'muted'}, r.day),
      h('span', {}, `${r.right} of ${r.total} right`
                    + (r.shown ? ` · ${r.shown} looked up` : '')))));
}

loaders.warmup = async () => {
  $('wu-error').hidden = true;
  if (!sheet) $('wu-sheet').replaceChildren(h('div', {class: 'muted small'}, 'Building today’s sheet…'));
  try {
    sheet = await api('/api/warmup');
  } catch (err) {
    $('wu-sheet').replaceChildren();
    $('wu-error').hidden = false;
    $('wu-error').textContent = errorText(err);
    return;
  }
  wuDraw();
  wuDrawHistory();
  const left = sheet.items.length - Object.keys(sheet.answers).length;
  const badge = $('n-warmup');
  badge.textContent = left || '';
  badge.hidden = !left;
};

$('wu-new').onclick = async () => {
  $('wu-new').disabled = true;
  try {
    sheet = await api('/api/warmup', {body: {}});
    wuDraw(); wuDrawHistory();
  } catch (err) {
    $('wu-error').hidden = false;
    $('wu-error').textContent = errorText(err);
  }
  $('wu-new').disabled = false;
};

$('wu-history-toggle').onclick = () => {
  const open = $('wu-history').hidden;
  $('wu-history').hidden = !open;
  $('wu-history-toggle').setAttribute('aria-expanded', open ? 'true' : 'false');
};
