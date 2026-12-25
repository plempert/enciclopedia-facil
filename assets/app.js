// Search, random page, and playback of recorded audio. Pages stay readable without this script.
const $ = (s) => document.querySelector(s);
const root = document.body.dataset.root;
const fold = (s) => s.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').trim();
const url = (page) => `${root}wiki/${page[1]}/`;

// ----- Pages you have visited (kept in this browser only) -----
const readSeen = () => { try { return new Set(JSON.parse(localStorage.getItem('seen')) || []); } catch { return new Set(); } };
const pageOf = (a) => decodeURIComponent(a.pathname.match(/\/wiki\/([^/]+)\/$/)?.[1] || '');

function paintSeen() {
  const seen = readSeen(), here = document.body.dataset.page;
  if (here && !seen.has(here)) {
    seen.add(here);
    try { localStorage.setItem('seen', JSON.stringify([...seen])); } catch { /* storage is off: nothing is remembered */ }
  }
  document.querySelectorAll('a[href*="wiki/"]:not(.new)').forEach((a) => {
    const been = seen.has(pageOf(a));
    a.classList.toggle('seen', been);
    a.title = been ? 'Ya visitaste esta página' : '';
  });
  const line = $('#progress'), count = PAGES.filter((p) => seen.has(decodeURIComponent(p[1]))).length;
  if (line) {
    line.textContent = `Has visitado ${count} de ${PAGES.length} páginas.`;
    line.hidden = !count;
  }
  document.querySelectorAll('[data-topic]').forEach((el) => {
    const all = PAGES.filter((p) => p[3] === el.dataset.topic);
    const been = all.filter((p) => seen.has(decodeURIComponent(p[1]))).length;
    if (been) el.textContent = `${been} de ${all.length} ${all.length === 1 ? 'visitada' : 'visitadas'}`;
  });
}
paintSeen();
addEventListener('pageshow', (e) => { if (e.persisted) paintSeen(); }); // coming back with the Back button
addEventListener('storage', paintSeen); // another tab visited a page

// ----- Search -----
const q = $('#q'), hits = $('#hits');

function find(text) {
  const t = fold(text);
  if (!t) return [];
  const score = ([title, , words]) => (fold(title) === t ? 0 : words.includes(t) ? 1 : words.some((w) => w.startsWith(t)) ? 2 : 9);
  return PAGES.map((p) => [score(p), p]).filter(([s]) => s < 9).sort((a, b) => a[0] - b[0]).slice(0, 7).map(([, p]) => p);
}

function showHits() {
  const found = find(q.value);
  hits.replaceChildren(...found.map((p) => Object.assign(document.createElement('a'), { href: url(p), textContent: p[0] })));
  if (!found.length) hits.append(Object.assign(document.createElement('p'), { textContent: 'No hay páginas con esa palabra.' }));
  hits.hidden = !q.value.trim();
  paintSeen();
}

q.addEventListener('input', showHits);
q.addEventListener('focus', showHits);
$('#search').addEventListener('submit', (e) => {
  e.preventDefault();
  const [first] = find(q.value);
  if (first) location.href = url(first);
});
$('#search').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { hits.hidden = true; q.focus(); hits.hidden = true; return; }
  const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
  if (!step || hits.hidden) return;
  e.preventDefault();
  const stops = [q, ...hits.querySelectorAll('a')];
  stops[(stops.indexOf(document.activeElement) + step + stops.length) % stops.length].focus();
});
document.addEventListener('click', (e) => { if (!e.target.closest('#search')) hits.hidden = true; });

// ----- Random page -----
$('#random').addEventListener('click', (e) => {
  const others = PAGES.filter((p) => !location.pathname.endsWith(`/wiki/${p[1]}/`));
  if (!others.length) return;
  e.preventDefault();
  const seen = readSeen(), fresh = others.filter((p) => !seen.has(decodeURIComponent(p[1])));
  const from = fresh.length ? fresh : others; // new pages first
  location.href = url(from[Math.floor(Math.random() * from.length)]);
});

// ----- Recorded audio (only on pages that have it) -----
const player = $('#player');
if (player) {
  const clips = JSON.parse(player.dataset.clips), last = clips.normal.length - 1;
  const audio = new Audio();
  let now = 0, end = last, speed = 'normal';

  const button = (name) => player.querySelector(`[data-do=${name}]`);
  const label = () => { button('toggle').textContent = audio.paused ? 'Escuchar' : 'Pausa'; };
  const mark = (n) => {
    document.querySelectorAll('.on').forEach((s) => s.classList.remove('on'));
    if (n) $(`[data-s="${n}"]`).classList.add('on');
    $('#place').textContent = n ? `Frase ${n} de ${last}` : '';
  };
  const start = () => audio.play().catch((e) => { if (e.name !== 'AbortError') { player.hidden = false; $('#problem').hidden = false; } });
  const play = (n, to = last) => {
    now = n; end = to;
    $('#problem').hidden = true;
    if (n) player.hidden = false;
    mark(n);
    audio.src = clips[speed][n];
    start();
  };

  audio.addEventListener('play', label);
  audio.addEventListener('pause', label);
  audio.addEventListener('ended', () => { if (now && now < end) play(now + 1, end); else { mark(0); now = 0; label(); } });

  $('#say').addEventListener('click', () => play(0));
  $('#listen').addEventListener('click', () => play(1));
  document.querySelectorAll('[data-section]').forEach((b) => b.addEventListener('click', () => {
    const lines = [...b.closest('section').querySelectorAll('[data-s]')].map((s) => Number(s.dataset.s));
    play(lines[0], lines.at(-1));
  }));
  player.addEventListener('click', (e) => {
    const act = e.target.dataset.do;
    if (act === 'toggle') { if (!audio.paused) audio.pause(); else if (now) start(); else play(1); }
    if (act === 'prev') play(Math.max(now - 1, 1));
    if (act === 'next') play(Math.min(now + 1, last));
    if (act === 'close') { audio.pause(); now = 0; mark(0); player.hidden = true; }
    if (act === 'slow') {
      const wasPlaying = !audio.paused;
      speed = speed === 'slow' ? 'normal' : 'slow';
      button('slow').setAttribute('aria-pressed', speed === 'slow');
      if (now && wasPlaying) play(now, end); else if (now) audio.src = clips[speed][now];
    }
  });
}
