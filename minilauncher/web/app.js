/* Epshit Gaymes Launcher — the page. Python (app.py) sends the library's state; this draws it,
   filters / searches / sorts it, and sends clicks back. */
"use strict";

const T = new URLSearchParams(location.search).get("t") || "";
const $ = (id) => document.getElementById(id);

// errors in the page go to errors.log (in the launcher's data folder), so problems can be found
let pageErrors = 0;
const reportError = (text) => { if (pageErrors++ < 30) api("page_error", String(text).slice(0, 2000)).catch(() => {}); };
addEventListener("error", (e) => reportError(`${e.message} @ ${(e.filename || "").split("/").pop()}:${e.lineno}:${e.colno}`));
addEventListener("unhandledrejection", (e) => reportError("promise: " + (e.reason?.stack || e.reason)));

// saved settings (theme, sound, ...): kept by Python in a file, so they survive restarts
const Prefs = {
  data: window.PREFS || {},
  getItem(k) { return Object.prototype.hasOwnProperty.call(this.data, k) ? this.data[k] : null; },
  setItem(k, v) {
    v = String(v);
    if (this.data[k] === v) return;
    this.data[k] = v;
    api("pref_set", k, v).catch(() => {});
  },
};
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const STORE = { epic: "Epic Games", steam: "Steam", riot: "Riot Games", rockstar: "Rockstar", custom: "Non-launcher" };
const ICONS = {
  play: '<svg viewBox="0 0 24 24"><path d="M8 5.5v13l11-6.5z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><path d="M7 5h4v14H7zM13 5h4v14h-4z"/></svg>',
  download: '<svg viewBox="0 0 24 24"><path d="M11 4h2v9l3.5-3.5 1.4 1.4L12 16.8 6.1 10.9l1.4-1.4L11 13zM5 18h14v2H5z"/></svg>',
};

// ---------------------------------------------------------------- talking to Python
async function api(name, ...args) {
  const r = await fetch(`/api/${name}`, {
    method: "POST", headers: { "X-Token": T, "Content-Type": "application/json" }, body: JSON.stringify(args),
  });
  const d = await r.json();
  if (d.error) throw new Error(d.error);
  return d.result;
}

async function pump() {  // waits for news from Python: the library's state, dialogs
  let v = -1, last = -1;  // (-1: a page that just opened starts from now, without old messages)
  for (;;) {
    try {
      const r = await fetch(`/api/events?after=${last}&v=${v}`, { headers: { "X-Token": T } });
      const d = await r.json();
      v = d.v; last = d.last;
      if (d.state) setState(d.state);
      for (const e of d.events) {
        if (e.kind === "dialog") queueDialog(e);
        else if (e.kind === "toast") toast(e.text, 3500);
        else if (e.kind === "spotify") Player.set(e.state);
        else if (e.kind === "update") UpdateScreen.show(e.info);
      }
      if (d.closing) return;
    } catch (err) {
      await sleep(800);
    }
  }
}

// ---------------------------------------------------------------- state, filters, sorting
let state = { games: [] };
const filters = { install: null, store: null };
const GROUPS = [
  [null, [[null, "All"]]],
  ["install", [["installed", "Installed"], ["not_installed", "Not installed"]]],
  ["store", [["epic", "Epic Games"], ["steam", "Steam"], ["riot", "Riot Games"], ["rockstar", "Rockstar"], ["custom", "Non-launcher games"]]],
];
const chips = [];

function passes(g, skip) {
  if (skip !== "install" && filters.install && g.installed !== (filters.install === "installed")) return false;
  if (skip !== "store" && filters.store && !(g.sources || [g.source]).includes(filters.store)) return false;
  return true;
}

function buildChips() {
  const box = $("chips");
  GROUPS.forEach(([group, items], i) => {
    if (i) box.append(Object.assign(document.createElement("span"), { className: "chip-sep" }));
    for (const [key, label] of items) {
      const b = document.createElement("button");
      b.className = "chip";
      b.onclick = () => {
        if (group === null) { filters.install = filters.store = null; }
        else filters[group] = filters[group] === key ? null : key;
        $("main").scrollTop = 0;
        render(true);
      };
      box.append(b);
      chips.push({ b, group, key, label });
    }
  });
}

function setState(s) {
  if (s.updating !== undefined && $("upd").hidden === !!s.updating) UpdateScreen.show(s.updating);  // (after a page reload)
  state = s;
  render();
}

function sortKey(a, b) {
  return (b.running - a.running) || (b.installed - a.installed) || (b.lastPlayed - a.lastPlayed)
    || a.name.localeCompare(b.name, undefined, { sensitivity: "base" });
}

let shownIds = "";
let firstRender = true;
function render(animate) {
  const games = state.games || [];
  const q = $("search").value.trim().toLowerCase();

  // sidebar
  $("total").textContent = state.total || "0m";
  $("counts").textContent = `${state.installedCount || 0} installed · ${games.length} in library`;
  $("status").replaceChildren(...(state.status || []).map((t) => Object.assign(document.createElement("div"), { textContent: t })));
  $("discordBox").hidden = !state.discord;
  $("discordText").textContent = state.discord || "";
  if (state.epic) {
    $("epicText").textContent = state.epic.text;
    $("epicBtn").hidden = !state.epic.signIn;
  }

  // filter buttons with how many games each would show
  for (const c of chips) {
    let count, on;
    if (c.group === null) { count = games.length; on = !filters.install && !filters.store; }
    else {
      count = games.filter((g) => passes(g, c.group) && (c.group === "store" ? (g.sources || [g.source]).includes(c.key) : g.installed === (c.key === "installed"))).length;
      on = filters[c.group] === c.key;
    }
    c.b.innerHTML = `${c.label}<b>${count}</b>`;
    c.b.classList.toggle("on", on);
    c.b.classList.toggle("zero", !count && !on);
  }

  // the grid
  const shown = games.filter((g) => passes(g) && g.name.toLowerCase().includes(q)).sort(sortKey);
  for (const g of games) updateCard(card(g.id), g);
  const ids = shown.map((g) => g.id).join("\n");
  if (ids !== shownIds || animate) {
    shownIds = ids;
    const els = shown.map((g, i) => {
      const c = card(g.id);
      c.el.classList.toggle("anim", i < 30 && !Calm.on);  // only the first cards slide in (not during a game)
      c.el.style.setProperty("--d", `${i * (firstRender ? 22 : 12)}ms`);
      return c.el;
    });
    $("grid").replaceChildren(...els);
    firstRender = false;
  }
  if (Calm.on || Idle.on) syncLoops();  // (new cards' looping effects rest right away too)
  const alive = new Set(games.map((g) => g.id));
  for (const [id, c] of cards) if (!alive.has(id)) { Covers.watch.unobserve(c.el); cards.delete(id); }
  const empty = !shown.length;
  $("empty").hidden = !empty;
  $("empty").textContent = q ? "No games match your search." : (filters.install || filters.store)
    ? "No games here." : "No games yet. Click “Scan for games” or “Add game…”.";

  renderHero(games, q);
  renderFree(q);
  renderDownloads();
  Calm.update(games.some((g) => g.running));
}

// ---------------------------------------------------------------- themes
const Theme = {
  NAMES: ["neon", "minimal", "pink", "ocean", "toxic", "blood", "gold", "ice", "vapor"],
  load() {
    let saved = {};
    try { saved = JSON.parse(Prefs.getItem("ml-theme") || "{}"); } catch (e) {}
    this.apply(saved.name);
  },
  apply(name) {
    if (!this.NAMES.includes(name)) name = "neon";
    document.documentElement.dataset.theme = name;
    this.name = name;
    try { Scene.recolor(); } catch (e) {}  // (Scene doesn't exist yet while the page first loads)
    Prefs.setItem("ml-theme", JSON.stringify({ name }));
  },
  css(v) { return getComputedStyle(document.documentElement).getPropertyValue(v).trim(); },
  rgb(v) { return `rgb(${this.css(v)})`; },
  rgba(v, a) { return `rgba(${this.css(v)}, ${a})`; },
  palette() {  // sparkle colors in the theme's colors
    return ["#ffffff", this.rgb("--p2"), this.rgb("--c"), this.rgb("--a"), this.rgb("--p")];
  },
};
Theme.load();

// ---------------------------------------------------------------- background scenes
// Lite mode: no intro and no animated background (less memory and CPU)
const Lite = { on: () => Prefs.getItem("ml-lite") === "on" };

const Scene = {
  NAMES: ["synthwave", "garden", "space", "beach", "city", "snow", "none"],
  init() {
    this.original = $("world").innerHTML;  // the synthwave scene, as written in the page
    this.apply(Lite.on() ? "none" : Prefs.getItem("ml-scene") || "synthwave", false);
  },
  apply(name, save = true) {
    if (!this.NAMES.includes(name)) name = "synthwave";
    this.name = name;
    if (save) Prefs.setItem("ml-scene", name);
    const w = $("world");
    this.renderer?.stop();
    this.renderer = null;
    w.hidden = name === "none";
    w.classList.remove("gl");
    if (name === "none") return void (w.innerHTML = "");
    if (typeof SceneGL !== "undefined") {  // painted on the graphics card
      w.innerHTML = '<canvas class="world-gl"></canvas>';
      w.classList.add("gl");
      this.renderer = SceneGL.create(w.firstChild, name, { scale: 0.42, maxPixels: 700000,
        fps: () => (performance.now() - Idle.lastInput < 30000 ? 24 : 12),  // half speed after 30 s without input
        skip: () => Calm.on || Idle.on || !!$("intro"),
        onLost: () => setTimeout(() => { if (!Calm.on && this.name === name) this.apply(name); }, 2000) });
      if (this.renderer) return;
      w.classList.remove("gl");
    }
    w.innerHTML = name === "synthwave" ? this.original : `<div class="sc ${name}">${this[name]()}</div>`;  // simple fallback
  },
  recolor() { this.renderer?.recolor(); },
  // while a game runs: give the graphics card's memory back to the game (the scene is rebuilt after)
  suspend() {
    if (!this.renderer) return;
    this.renderer.stop();
    this.renderer = null;
    this.suspended = true;
    $("world").innerHTML = "";
  },
  resume() {
    if (!this.suspended) return;
    this.suspended = false;
    this.apply(this.name);
  },
  rnd(seed) { return () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646; },
  many(n, seed, f) { const r = this.rnd(seed); return Array.from({ length: n }, (_, i) => f(r, i)).join(""); },
  band(r) { const a = (r() * 60) | 0; return `--m1:${a}%;--m2:${a + 15 + ((r() * 35) | 0)}%`; },
  colors: ["rgb(var(--a))", "rgb(var(--p))", "rgb(var(--p2))", "rgb(var(--c))", "#fde68a"],
  garden() {
    const flowers = this.many(46, 7, (r) => `<i class="flower" style="--x:${(r() * 100).toFixed(1)}%;--b:${(2 + r() * 16).toFixed(1)}%;--h:${(14 + r() * 26) | 0}px;--s:${(7 + r() * 7) | 0}px;--c:${this.colors[(r() * 5) | 0]};--t:${(2.5 + r() * 2.5).toFixed(1)}s;--d:-${(r() * 4).toFixed(1)}s"></i>`);
    const flies = this.many(16, 3, (r) => `<b class="firefly" style="--x:${(r() * 100).toFixed(1)}%;--y:${(25 + r() * 60).toFixed(1)}%;--t:${(5 + r() * 6).toFixed(1)}s;--d:-${(r() * 6).toFixed(1)}s"></b>`);
    return `<div class="sc-glow"></div><div class="sc-moon"></div>
      <svg viewBox="0 0 1600 300" preserveAspectRatio="none" style="height:78%"><path class="hill" d="M0 300 L0 150 Q220 70 460 130 T900 110 T1320 90 T1600 130 L1600 300Z"/></svg>
      <svg viewBox="0 0 1600 300" preserveAspectRatio="none" style="height:58%"><path class="hill mid" d="M0 300 L0 170 Q300 100 620 160 T1180 150 T1600 120 L1600 300Z"/>
        <g class="tree"><rect x="1255" y="70" width="14" height="80"/><circle cx="1262" cy="60" r="42"/><circle cx="1230" cy="82" r="30"/><circle cx="1296" cy="80" r="32"/></g></svg>
      <svg viewBox="0 0 1600 300" preserveAspectRatio="none" style="height:30%"><path class="hill front" d="M0 300 L0 120 Q400 60 800 110 T1600 90 L1600 300Z"/></svg>
      ${flowers}${flies}<div class="sc-fade"></div>`;
  },
  space() {
    const stars = this.many(80, 11, (r) => `<i class="star" style="--x:${(r() * 100).toFixed(1)}%;--y:${(r() * 100).toFixed(1)}%;--s:${(1 + r() * 2.2).toFixed(1)}px;--t:${(2 + r() * 4).toFixed(1)}s;--d:-${(r() * 5).toFixed(1)}s"></i>`);
    return `<div class="nebula"></div>${stars}<div class="moonlet"></div><div class="planet"></div><div class="pring"></div>
      <div class="shooting"></div><div class="shooting" style="left:40%;top:30%;--d:6s"></div><div class="sc-fade"></div>`;
  },
  beach() {
    const wave = (h, b, t, fill, d) => `<div class="wave" style="--h:${h};--b:${b};--t:${t}"><svg viewBox="0 0 1600 100" preserveAspectRatio="none"><path fill="${fill}" d="${d}"/></svg></div>`;
    const path = (y, a) => `M0 100 L0 ${y} Q100 ${y - a} 200 ${y} T400 ${y} T600 ${y} T800 ${y} T1000 ${y} T1200 ${y} T1400 ${y} T1600 ${y} L1600 100Z`;
    return `<div class="sky"></div><div class="sc-moon"></div><div class="glint"></div>
      ${wave("44%", "6%", "26s", "rgba(var(--c), .16)", path(40, 14))}
      ${wave("34%", "5%", "18s", "color-mix(in srgb, rgb(var(--c)) 18%, #04101c)", path(45, 18))}
      ${wave("22%", "4%", "12s", "color-mix(in srgb, rgb(var(--a)) 14%, #030a14)", path(50, 22))}
      <div class="sand"></div><div class="sc-fade"></div>`;
  },
  city() {
    const lit = ["rgba(var(--c), .9)", "rgba(var(--p2), .9)", "rgba(253, 230, 138, .85)"];
    const far = this.many(24, 5, (r, i) => `<div class="bld far" style="--x:${(i * 4.3 - 2).toFixed(1)}%;--w:${(3 + r() * 3).toFixed(1)}%;--h:${(40 + r() * 40) | 0}%;--lit:${lit[(r() * 3) | 0]};${this.band(r)}"></div>`);
    const near = this.many(14, 9, (r, i) => `<div class="bld" style="--x:${(i * 7.5 - 3 + r() * 2).toFixed(1)}%;--w:${(5 + r() * 4).toFixed(1)}%;--h:${(22 + r() * 38) | 0}%;--lit:${lit[(r() * 3) | 0]};${this.band(r)}"></div>`);
    const rain = this.many(70, 13, (r) => `<i class="drop" style="--x:${(r() * 104).toFixed(1)}%;--t:${(0.7 + r() * 0.5).toFixed(2)}s;--d:-${(r() * 2).toFixed(2)}s"></i>`);
    return `<div class="haze"></div>${far}${near}<div class="wet"></div>${rain}<div class="sc-fade"></div>`;
  },
  snow() {
    const flakes = this.many(60, 17, (r) => `<i class="flake" style="--x:${(r() * 100).toFixed(1)}%;--s:${(2 + r() * 3).toFixed(1)}px;--dx:${((r() - 0.5) * 80) | 0}px;--t:${(8 + r() * 10).toFixed(1)}s;--d:-${(r() * 18).toFixed(1)}s"></i>`);
    const pines = this.many(40, 19, (r, i) => { const x = i * 41 + r() * 20, h = 40 + r() * 50; return `<path d="M${x} 200 L${x + 16} ${200 - h} L${x + 32} 200Z"/>`; });
    return `<div class="sc-glow"></div>
      <svg viewBox="0 0 1600 300" preserveAspectRatio="none" style="height:85%"><path class="peak" d="M0 300 L0 200 L180 90 L330 170 L520 40 L700 160 L860 70 L1040 180 L1220 60 L1400 170 L1600 100 L1600 300Z"/>
        <path class="cap" d="M480 70 L520 40 L560 75 L540 68 L522 80 L500 66Z M1180 90 L1220 60 L1262 95 L1240 88 L1222 100 L1200 86Z M830 92 L860 70 L892 98 L872 92 L858 102Z"/></svg>
      <svg viewBox="0 0 1600 300" preserveAspectRatio="none" style="height:55%"><path class="peak near" d="M0 300 L0 210 L260 110 L470 220 L760 90 L1010 230 L1300 120 L1600 220 L1600 300Z"/>
        <path class="cap" d="M220 126 L260 110 L300 132 L280 128 L262 140 L240 128Z M720 108 L760 90 L802 112 L782 108 L762 120 L740 110Z M1262 136 L1300 120 L1338 140 L1318 136 L1300 148 L1282 138Z"/></svg>
      <svg viewBox="0 0 1600 200" preserveAspectRatio="none" style="height:22%"><g class="pines">${pines}</g></svg>
      ${flakes}<div class="sc-fade"></div>`;
  },
};
Scene.init();

// ---------------------------------------------------------------- resting when you're not using the launcher
// When the launcher isn't the window in front (you're in a game or another app), or nobody touched it
// for 2 minutes, the background scene stops drawing and looping animations pause: almost no CPU/GPU.
// Everything continues on return / the next mouse move.
const Idle = {
  on: false,
  lastInput: performance.now(),
  update() {
    const on = document.hidden || !document.hasFocus() || performance.now() - this.lastInput > 120000;
    if (on === this.on) return;
    this.on = on;
    syncLoops();
  },
};
function syncLoops() {  // looping animations: paused while idle or while a game runs
  const rest = Idle.on || Calm.on;
  Slim.update();
  for (const a of document.getAnimations()) {
    if (a.effect?.getTiming?.().iterations !== Infinity) continue;
    if (rest) a.pause(); else if (a.playState === "paused") a.play();
  }
}
for (const ev of ["pointermove", "pointerdown", "keydown", "wheel"]) addEventListener(ev, () => {
  Idle.lastInput = performance.now();
  if (Idle.on) Idle.update();
}, { passive: true, capture: true });
addEventListener("blur", () => Idle.update());
addEventListener("focus", () => Idle.update());
document.addEventListener("visibilitychange", () => Idle.update());
setInterval(() => { Idle.update(); if (Idle.on || Calm.on) syncLoops(); }, 5000);  // also catches newly started loops

// The window slims down while you're away from it: in a game (a game runs and the launcher isn't in
// front), or minimized for 20 seconds. Windows: WebView2 drops to its low-memory level (frees caches
// and graphics memory). Linux (Qt): a minimized window's page sleeps (its renderer process ends, about
// 250 MB) and loads again, without the intro, when you bring the window back.
const Slim = {
  on: false,
  wanted: false,
  update() {
    const away = document.hidden || !document.hasFocus();
    const want = away && (Calm.playing || document.hidden);
    if (want === this.wanted) return;  // (called often: only a change starts or stops the wait)
    this.wanted = want;
    clearTimeout(this.timer);
    if (!want) return this.on && this.set(false);
    this.timer = setTimeout(() => this.set(true), Calm.playing ? 0 : 20000);
  },
  set(on) {
    this.on = on;
    api("window_memory", on ? "low" : "normal").catch(() => {});
  },
};

// ---------------------------------------------------------------- FPS-friendly mode
const Calm = {
  on: false,
  enabled() { try { return Prefs.getItem("ml-fps") !== "off"; } catch (e) { return true; } },
  playing: false,
  update(playing) {
    this.playing = playing;
    const on = playing && this.enabled();
    if (on === this.on) return;
    this.on = on;
    document.body.classList.toggle("calm", on);
    if (on) Scene.suspend(); else Scene.resume();
    syncLoops();
    if (on) toast("🎮 FPS-friendly mode: launcher effects paused while you play", 3500);
  },
};

// ---------------------------------------------------------------- the Appearance window
const Look = {
  init() {
    $("lookBtn").onclick = () => this.open();
    $("lookClose").onclick = () => { $("look").hidden = true; };
    $("updateBtn").onclick = () => { api("check_update_now"); toast("Checking for updates…", 2000); };
    for (const b of document.querySelectorAll(".theme")) b.onclick = () => { Theme.apply(b.dataset.theme); this.mark(); };
    for (const b of document.querySelectorAll(".scene")) b.onclick = () => {
      if (Lite.on()) { Prefs.setItem("ml-lite", "off"); $("liteMode").checked = false; }  // (picking a scene ends Lite mode)
      Scene.apply(b.dataset.scene); this.mark();
    };
    $("liteMode").onchange = () => {
      Prefs.setItem("ml-lite", $("liteMode").checked ? "on" : "off");
      Scene.apply(Lite.on() ? "none" : Prefs.getItem("ml-scene") || "synthwave", false);
      this.mark();
    };
    $("trayMode").onchange = () => Prefs.setItem("ml-tray", $("trayMode").checked ? "on" : "off");
    $("quitBtn").onclick = () => api("quit_app");
    $("fpsMode").onchange = () => {
      Prefs.setItem("ml-fps", $("fpsMode").checked ? "on" : "off");
      Calm.update(Calm.playing);
    };
  },
  open() {
    $("fpsMode").checked = Calm.enabled();
    $("liteMode").checked = Lite.on();
    $("trayMode").checked = Prefs.getItem("ml-tray") !== "off";
    $("trayRow").hidden = !state.tray;
    $("versionText").textContent = state.version === "dev" ? "Version: dev (running from the source files)" : `Version ${state.version}`;
    $("updateBtn").hidden = !state.canUpdate;
    $("updateBtn").disabled = !!state.updating;
    this.mark();
    $("look").hidden = false;
  },
  mark() {
    for (const b of document.querySelectorAll(".theme")) b.classList.toggle("on", b.dataset.theme === Theme.name);
    for (const b of document.querySelectorAll(".scene")) b.classList.toggle("on", b.dataset.scene === Scene.name);
  },
};

// ---------------------------------------------------------------- music player (Spotify; see spotify.py)
const MU = {
  prev: '<svg viewBox="0 0 24 24"><path d="M6 5h2v14H6zM20 5v14L9 12z"/></svg>',
  next: '<svg viewBox="0 0 24 24"><path d="M16 5h2v14h-2zM4 5v14l11-7z"/></svg>',
  shuffle: '<svg viewBox="0 0 24 24"><path d="M17 4l4 3.5-4 3.5V9h-2.2l-3 3.6-1.3-1.6L13.9 7H17zM3 7h4.1l9.7 10H17v-2l4 3.5-4 3.5v-2h-1.1L6.2 9H3zm0 10h3.2l2.6-3 1.3 1.6L7.1 19H3z"/></svg>',
  repeat: '<svg viewBox="0 0 24 24"><path d="M7 7h10V4l4 4-4 4V9H7a3 3 0 0 0-3 3H2a5 5 0 0 1 5-5zm10 10H7v3l-4-4 4-4v3h10a3 3 0 0 0 3-3h2a5 5 0 0 1-5 5z"/></svg>',
  vol: '<svg viewBox="0 0 24 24"><path d="M4 9h4l5-4v14l-5-4H4zM16 8.5a5 5 0 0 1 0 7l-1.4-1.4a3 3 0 0 0 0-4.2zM18.5 6a8.5 8.5 0 0 1 0 12l-1.4-1.4a6.5 6.5 0 0 0 0-9.2z"/></svg>',
};
const fmtMs = (ms) => {
  const t = Math.max(0, Math.floor((ms || 0) / 1000));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
};
const el = (tag, cls, text) => {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
};

const Player = {
  s: null, tab: "playlists", lists: null, listsError: null, results: null, query: "", loading: false, wasLinked: false,
  init() {
    for (const b of document.querySelectorAll("[data-sp]")) {
      const k = b.dataset.sp;
      if (k !== "toggle") b.innerHTML = MU[k === "previous" ? "prev" : "next"];
      b.onclick = () => this.cmd(k);
    }
    $("muShuffle").innerHTML = MU.shuffle;
    $("muRepeat").innerHTML = MU.repeat;
    $("muVolIco").innerHTML = MU.vol;
    // a cover that can't load: the note symbol / the logo instead of a broken picture
    $("muCover").onerror = () => { $("muCover").hidden = true; $("muNoArt").hidden = false; };
    $("miniCover").onerror = () => { if (!$("miniCover").src.endsWith("logo.png")) $("miniCover").src = "logo.png"; };
    $("musicBtn").onclick = () => this.open();
    $("miniOpen").onclick = () => this.open();
    $("muClose").onclick = () => this.close();
    $("music").onclick = (e) => { if (e.target === $("music")) this.close(); };
    $("muShuffle").onclick = () => this.s && this.s.shuffle !== null && this.cmd("shuffle", !this.s.shuffle);
    $("muRepeat").onclick = () => this.s && this.s.repeat !== null && this.cmd("repeat", ((this.s.repeat || 0) + 1) % 3);
    $("muVol").oninput = () => {
      clearTimeout(this.volTimer);
      this.volTimer = setTimeout(() => this.cmd("volume", $("muVol").value / 100), 150);
    };
    $("muBar").onclick = (e) => {
      const d = this.s && this.s.track && this.s.track.duration;
      if (!d) return;
      const r = $("muBar").getBoundingClientRect();
      const ms = Math.round(Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * d);
      Object.assign(this.s, { position: ms, at: Date.now() });
      this.tick();
      this.cmd("seek", ms);
    };
    for (const b of document.querySelectorAll(".mu-tab")) b.onclick = () => this.showTab(b.dataset.tab);
    $("muSearch").oninput = () => {
      clearTimeout(this.searchTimer);
      this.searchTimer = setTimeout(() => this.search($("muSearch").value.trim()), 350);
    };
    api("spotify_state").then((s) => s && this.set(s)).catch(() => {});
    setInterval(() => this.tick(), 500);
  },
  isOpen() { return !$("music").hidden; },
  open() {
    $("music").hidden = false;
    this.render();
    if (this.s && this.s.full && !this.lists && !this.loading) this.loadPlaylists();
  },
  close() { $("music").hidden = true; },
  set(s) {
    if (!s.full) { this.lists = null; this.results = null; }
    const linkedNow = !!s.full && !this.wasLinked;
    this.wasLinked = !!s.full;
    this.s = s;
    this.render();
    if (linkedNow && this.isOpen()) this.loadPlaylists();
  },
  pos() {
    const s = this.s;
    if (!s) return 0;
    const p = s.position + (s.playing ? Date.now() - s.at : 0);
    const d = s.track && s.track.duration;
    return d ? Math.min(p, d) : p;
  },
  tick() {
    if (document.hidden || !this.s || !this.s.track) return;
    const p = this.pos(), d = this.s.track.duration || 0;
    const w = d ? `${(p / d) * 100}%` : "0%";
    $("miniFill").style.width = w;
    if (this.isOpen()) {
      $("muFill").style.width = w;
      $("muPos").textContent = fmtMs(p);
      $("muDur").textContent = fmtMs(d);
    }
  },
  cover(t) {
    if (!t || !t.cover) return "";
    return t.cover.startsWith("local:") ? `/cover/spotify-local-${t.cover.slice(6)}?t=${T}` : t.cover;
  },
  async cmd(c, arg) {
    if (c === "toggle" && this.s) {  // show it right away; Spotify confirms a moment later
      Object.assign(this.s, { position: this.pos(), at: Date.now(), playing: !this.s.playing });
      this.render();
    }
    try { await api("spotify_cmd", c, arg === undefined ? null : arg); }
    catch (e) { toast(`Player: ${e.message}`, 3500); }
  },
  render() {
    const s = this.s || {};
    const t = s.track;
    const linked = !!s.full;  // (Spicetify or your Spotify account: playlists, search, shuffle, repeat, volume)
    const playIco = s.playing ? ICONS.pause : ICONS.play;
    for (const b of document.querySelectorAll(".mu-b.play")) b.innerHTML = playIco;
    $("musicEq").hidden = !(s.playing && t);
    // the sidebar
    $("mini").hidden = !(s.running && t);
    if (t) {
      const src = this.cover(t);
      if ($("miniCover").getAttribute("src") !== src) $("miniCover").src = src || "logo.png";
      $("miniTitle").textContent = t.isAd ? "Advertisement" : t.title;
      $("miniArtist").textContent = t.isAd ? "Spotify" : t.artist;
    }
    if (!this.isOpen()) return this.tick();
    // the player
    $("muBadge").textContent = { spicetify: "SPICETIFY", api: "SPOTIFY ACCOUNT", system: "BASIC MODE" }[s.source] || "";
    $("muBadge").className = "mu-badge" + (linked ? " full" : "");
    const acc = s.account;
    $("muAcct").textContent = acc && acc.name ? `${acc.name}${acc.product ? " · " + (acc.product === "premium" ? "Premium" : acc.product === "free" ? "Free" : acc.product) : ""}` : "";
    const src = this.cover(t);
    if ($("muCover").getAttribute("src") !== src) {
      $("muCover").hidden = !src;
      $("muNoArt").hidden = !!src;
      if (src) $("muCover").src = src; else $("muCover").removeAttribute("src");
    }
    $("muTitle").textContent = t ? (t.isAd ? "Advertisement" : t.title) : (s.running ? "Nothing playing" : "Spotify isn't open");
    $("muArtist").textContent = t ? (t.isAd ? "Spotify Free plays ads; they can't be skipped" : [t.artist, t.album].filter(Boolean).join(" — ")) : "";
    for (const b of document.querySelectorAll("#music .mu-ctl .mu-b")) b.disabled = !t;
    $("muShuffle").hidden = $("muRepeat").hidden = !linked;
    $("muShuffle").classList.toggle("on", !!s.shuffle);
    $("muRepeat").classList.toggle("on", !!s.repeat);
    $("muRepeat").classList.toggle("one", s.repeat === 2);
    $("muVolRow").hidden = !linked || s.volume === null || s.volume === undefined;
    if (linked && typeof s.volume === "number" && document.activeElement !== $("muVol")) $("muVol").value = Math.round(s.volume * 100);
    this.renderMessage(s);
    this.renderLibrary();
    this.tick();
  },
  button(text, onclick, primary) {
    const b = el("button", "btn small" + (primary ? " primary" : ""), text);
    b.onclick = onclick;
    return b;
  },
  renderMessage(s) {
    const st = s.setup || {};
    const box = $("muMsg");
    const parts = [];
    if (!s.running) {
      parts.push(el("div", "", "Start Spotify and sign in; the player follows it automatically."), this.button("Open Spotify", () => api("spotify_open"), true));
    } else if (!s.full && !st.mediaOk) {
      if (st.os === "linux") parts.push(el("div", "", "To see what's playing, install playerctl (for example: sudo apt install playerctl)."));
      else if (st.canInstallMedia) parts.push(el("div", "", "Windows media support isn't installed for this Python yet."), this.button("Install it", () => api("spotify_setup", "media"), true));
      else parts.push(el("div", "", "Windows' media controls aren't available: " + (st.mediaError || "")));
    } else if (!s.track) {
      parts.push(el("div", "", "Spotify is open. Play something there, or sign in if you haven't yet."));
    } else if (s.source === "system") {
      parts.push(el("div", "dim", `Basic mode uses ${st.os === "linux" ? "the system's" : "Windows'"} media controls: works with Free and Premium.`));
    }
    box.replaceChildren(...parts);
  },
  showTab(tab) {
    this.tab = tab;
    for (const b of document.querySelectorAll(".mu-tab")) b.classList.toggle("on", b.dataset.tab === tab);
    this.renderLibrary();
    if (tab === "search") $("muSearch").focus();
    else if (!this.lists && this.s && this.s.full) this.loadPlaylists();
  },
  async loadPlaylists() {
    this.loading = true; this.listsError = null;
    this.renderLibrary();
    try { this.lists = (await api("spotify_playlists")) || []; }
    catch (e) { this.listsError = e.message; }
    this.loading = false;
    this.renderLibrary();
  },
  async search(q) {
    this.query = q;
    if (!q) { this.results = null; return this.renderLibrary(); }
    this.loading = true;
    this.renderLibrary();
    try {
      const r = await api("spotify_search", q);
      if (this.query === q) this.results = r;
    } catch (e) {
      if (this.query === q) this.results = { error: e.message };
    }
    this.loading = false;
    this.renderLibrary();
  },
  item(x, sub, round, liked) {
    const row = el("button", "mu-item" + (this.s && this.s.context === x.uri ? " on" : ""));
    const img = el("span", "mu-art" + (round ? " round" : "") + (liked ? " liked" : ""));
    if (x.image) img.style.backgroundImage = `url("${x.image.replace(/"/g, "")}")`;
    else img.textContent = liked ? "♥" : "♫";
    const txt = el("span", "mu-txt");
    txt.append(el("b", "", x.name || ""), el("span", "", sub || ""));
    row.append(img, txt);
    if (x.duration) row.append(el("span", "mu-time", fmtMs(x.duration)));
    row.onclick = async () => {
      row.classList.add("busy");
      try { await api("spotify_cmd", "play", x.uri); toast(`Playing ${x.name}`, 1800); }
      catch (e) { toast(`Spotify couldn't play that: ${e.message}`, 4000); }
      row.classList.remove("busy");
    };
    return row;
  },
  accountCard(s) {
    const a = s.api || {};
    const card = el("div", "mu-setup");
    card.append(el("div", "mu-setup-title", "Your Spotify account"));
    const say = (t, cls = "") => card.append(el("p", cls, t));
    const btns = el("div", "mu-setup-btns");
    say("Spotify's official connection: works with any Spotify app (also the Microsoft Store one). Needs Spotify Premium.");
    if (!a.clientId) {
      const ol = el("ol");
      const step = (...parts) => { const li = el("li"); li.append(...parts); ol.append(li); return li; };
      step("Open Spotify's developer dashboard and sign in. ", this.button("Open dashboard", () => api("spotify_account", "dashboard")));
      const uri = el("code", "mu-code", a.redirect || "");
      step("Create an app (any name). Redirect URI: ", uri, " ",
           this.button("Copy", () => navigator.clipboard.writeText(a.redirect).then(() => toast("Copied", 1200)).catch(() => {})),
           el("span", "", " Tick “Web API”, then Save."));
      const input = el("input", "modal-input mu-cid");
      input.placeholder = "Client ID (from your app's page)";
      input.spellcheck = false;
      const save = this.button("Save", async () => {
        try { await api("spotify_account", "client_id", input.value); }
        catch (e) { toast(e.message, 4000); }
      }, true);
      input.onkeydown = (e) => { if (e.key === "Enter") save.click(); };
      step("Copy the app's Client ID here: ", input, save);
      card.append(ol);
    } else {
      if (a.signingIn) say("Waiting for you in the browser… allow the launcher on Spotify's page.");
      else btns.append(this.button("Sign in with Spotify", () => api("spotify_account", "sign_in"), true));
      btns.append(this.button("Change Client ID", () => api("spotify_account", "reset")));
      card.append(btns);
    }
    if (a.error) say(a.error, "mu-err");
    return card;
  },
  setupCard(s) {
    const st = s.setup || {};
    const wrap = el("div");
    const account = this.accountCard(s);
    const card = el("div", "mu-setup");
    card.append(el("div", "mu-setup-title", "Spicetify"));
    const say = (t) => card.append(el("p", "", t));
    const btns = el("div", "mu-setup-btns");
    if (st.spotify === "store") {
      say("These come from Spicetify, which runs inside the Spotify app. Your Spotify is the Microsoft Store version, and Spicetify can't work with that one.");
      const ol = el("ol");
      for (const step of ["Uninstall Spotify (Windows Settings → Apps).", "Install Spotify from spotify.com and sign in.", "Come back here and click Connect."]) ol.append(el("li", "", step));
      card.append(ol);
      btns.append(this.button("Get Spotify from spotify.com", () => api("spotify_link", "download"), true));
    } else if (!st.installed) {
      say("These come from Spicetify, a free tool that runs inside the Spotify app. Install it (one command from spicetify.app), then click Connect here.");
      btns.append(this.button("Open spicetify.app", () => api("spotify_link", "spicetify"), true));
    } else if (!st.bridge) {
      say("Spicetify is installed. Connect adds the launcher's small extension to it, so the launcher can show your playlists, search, and control shuffle, repeat and volume.");
      btns.append(this.button("Connect", () => api("spotify_setup", "connect"), true));
    } else {
      say(s.running ? "Waiting for Spotify to connect… If Spotify updated itself, Spicetify has to be applied again: click Reconnect."
                    : "Connected through Spicetify. Open Spotify and your playlists show up here.");
      if (!s.running) btns.append(this.button("Open Spotify", () => api("spotify_open"), true));
      btns.append(this.button("Reconnect", () => api("spotify_setup", "connect"), s.running), this.button("Remove", () => api("spotify_setup", "disconnect")));
    }
    if (st.linkError) say("The launcher couldn't open its local port (is another copy running?): " + st.linkError);
    card.append(btns);
    // (Microsoft Store Spotify or Windows: the account first; elsewhere Spicetify first: it needs no Premium)
    const accountFirst = st.spotify === "store" || st.os === "windows";
    wrap.append(el("div", "mu-setup-title mu-setup-head", "Playlists and search: connect one of these"));
    wrap.append(...(accountFirst ? [account, card] : [card, account]));
    wrap.append(el("p", "dim mu-setup-note", "Play/pause, next, previous and seeking work without either."));
    return wrap;
  },
  renderLibrary() {
    if (!this.isOpen()) return;
    const s = this.s || {};
    const list = $("muList");
    $("muTabs").hidden = !s.full;
    $("muSearch").hidden = !s.full || this.tab !== "search";
    if (!s.full) return list.replaceChildren(this.setupCard(s));
    const out = [];
    if (s.linked && (s.setup || {}).extOld) {  // (the launcher has a newer Spicetify extension)
      const note = el("div", "mu-update");
      note.append(el("span", "", "The launcher's part inside Spotify has an update (fixes songs and playlists not showing)."),
                  this.button("Reconnect", () => api("spotify_setup", "connect"), true));
      out.push(note);
    }
    if (this.tab === "playlists") {
      if (this.loading && !this.lists) out.push(el("div", "mu-empty", "Loading your library…"));
      else if (this.listsError) out.push(el("div", "mu-empty", `Couldn't load your library: ${this.listsError}`), this.button("Try again", () => this.loadPlaylists()));
      else if (this.lists && !this.lists.length) out.push(el("div", "mu-empty", "Nothing in your library yet."));
      else for (const p of this.lists || []) {
        const sub = p.kind === "liked" ? (p.owner || "Your liked songs") : p.kind === "album" ? `Album · ${p.owner}`
                  : p.owner ? `Playlist · ${p.owner}` : "Playlist";
        out.push(this.item(p, sub, false, p.kind === "liked"));
      }
    } else {
      const r = this.results;
      if (this.loading) out.push(el("div", "mu-empty", "Searching…"));
      else if (!r) out.push(el("div", "mu-empty", "Type to search Spotify."));
      else if (r.error) out.push(el("div", "mu-empty", `Search didn't work: ${r.error}`));
      else {
        const group = (title, items, sub, round) => {
          if (!items || !items.length) return;
          out.push(el("div", "mu-group", title));
          for (const x of items.slice(0, 8)) out.push(this.item(x, sub(x), round));
        };
        group("Songs", r.tracks, (x) => x.artist);
        group("Artists", r.artists, () => "Artist", true);
        group("Playlists", r.playlists, (x) => (x.owner ? `by ${x.owner}` : "Playlist"));
        if (!out.length) out.push(el("div", "mu-empty", "Nothing found."));
      }
    }
    const foot = el("div", "mu-foot");
    if (s.linked) foot.append(el("span", "", "Connected through Spicetify"), this.button("Disconnect", () => api("spotify_setup", "disconnect")));
    else foot.append(el("span", "", `Connected to your Spotify account${s.account && s.account.name ? " (" + s.account.name + ")" : ""}`),
                     this.button("Sign out", () => api("spotify_account", "sign_out")));
    out.push(foot);
    list.replaceChildren(...out);
  },
};

// ---------------------------------------------------------------- the update screen (see app.py set_update)
const UpdateScreen = {
  show(u) {
    $("upd").hidden = !u;
    if (!u) return;
    $("updTitle").textContent = `Updating to version ${u.version}`;
    const installing = u.stage === "install";
    $("updBar").classList.toggle("busy", installing);
    $("updFill").style.width = installing ? "" : `${Math.round((u.progress || 0) * 100)}%`;
    $("updSub").textContent = installing ? "Installing… the launcher opens again when it's done."
                                         : `Downloading… ${Math.round((u.progress || 0) * 100)}%`;
  },
};

// ---------------------------------------------------------------- downloads panel
function renderDownloads() {
  const list = state.downloads || [];
  $("dlBadge").hidden = !list.length;
  $("dlBadge").textContent = list.length;
  if ($("drawer").hidden) return;
  const active = list.filter((d) => d.speed > 0).length;
  $("dlSpeed").textContent = list.length ? `${list.length} in the list · ${active ? "↓ " + state.downloadSpeed + " total" : "nothing downloading right now"}` : "";
  const key = JSON.stringify(list);
  if (key === renderDownloads.key) return;
  renderDownloads.key = key;
  if (!list.length) {
    $("dlList").innerHTML = '<div class="dl-empty">No downloads right now.<br>Installs and updates from Steam and Epic show up here.</div>';
    return;
  }
  $("dlList").replaceChildren(...list.map((d) => {
    const row = document.createElement("div");
    row.className = "dl-row";
    row.innerHTML = `<img alt=""><div class="dl-info"><div class="dl-name"></div><div class="dl-store"></div><div class="dl-label"></div>
      <div class="bar"><i></i></div><div class="dl-detail"></div><div class="dl-ctrls"></div></div>`;
    if (d.cover) row.querySelector("img").src = `${d.cover}&t=${T}`;
    else row.querySelector("img").replaceWith(Object.assign(document.createElement("div"), { className: "dl-ph", textContent: "⚙" }));
    row.querySelector(".dl-name").textContent = d.name;
    row.querySelector(".dl-store").textContent = (STORE[d.source] || d.source).toUpperCase();
    row.querySelector(".dl-label").textContent = d.label;
    row.querySelector(".dl-detail").textContent = d.detail || "";
    const bar = row.querySelector(".bar");
    bar.classList.toggle("busy", d.bar === "busy");
    if (typeof d.bar === "number") bar.firstChild.style.width = `${Math.max(0, Math.min(1, d.bar)) * 100}%`;
    row.querySelector(".dl-ctrls").replaceChildren(...d.controls.map(([text, k]) =>
      Object.assign(document.createElement("button"), { className: "ctrl", textContent: text, onclick: () => api("control_click", d.id, k) })));
    return row;
  }));
}

// ---------------------------------------------------------------- the same game on several stores
function needsStorePick(g) {
  return g.alts && g.icon === "play" && !g.preferred && g.alts.filter((a) => a.installed).length > 1;
}
function pickStore(g) {
  $("storePickText").textContent = `You have ${g.name} on more than one store. Where do you want to play it?`;
  $("storeRemember").checked = false;
  $("storeBtns").replaceChildren(...g.alts.filter((a) => a.installed).map((a) => {
    const b = Object.assign(document.createElement("button"), { className: "btn", textContent: `▶  Play on ${STORE[a.source] || a.source}` });
    b.onclick = () => {
      $("storePick").hidden = true;
      if ($("storeRemember").checked) api("prefer", a.id);
      Launch.play(g);
      api("play", a.id);
    };
    return b;
  }));
  $("storeBtns").firstChild.classList.add("primary");
  $("storePick").hidden = false;
}

// ---------------------------------------------------------------- "Add games" (setup file, installed game, ROMs)
const AddGames = {
  init() {
    $("addBtn").onclick = () => { $("addPick").hidden = false; };
    $("addCancel").onclick = () => { $("addPick").hidden = true; };
    for (const b of document.querySelectorAll("[data-add]")) b.onclick = () => {
      $("addPick").hidden = true;
      if (b.dataset.add === "setup") this.openSetup();
      else api(b.dataset.add);
    };
    $("setupBack").onclick = () => { $("setupForm").hidden = true; $("addPick").hidden = false; };
    $("setupFileBtn").onclick = async () => {
      const r = await api("browse_setup");
      if (!r) return;
      $("setupFile").value = r.path;
      if (!$("setupName").value.trim() && r.name) { $("setupName").value = r.name; this.nameChanged(); }
    };
    $("setupFolderBtn").onclick = async () => {
      const f = await api("browse_folder", $("setupFolder").value);
      if (f) { $("setupFolder").value = f; this.nameChanged(); }
    };
    $("setupName").oninput = () => this.nameChanged();
    $("setupFolder").oninput = () => this.nameChanged();
    $("setupGo").onclick = () => {
      const opts = { name: $("setupName").value.trim(), setup: $("setupFile").value.trim(), folder: $("setupFolder").value.trim(),
        desktop: $("setupDesktop").checked, startmenu: $("setupStart").checked, background: $("setupBg").checked, mute: $("setupMute").checked };
      if (!opts.setup) return this.nudge("setupFile");
      if (!opts.name) return this.nudge("setupName");
      $("setupForm").hidden = true;
      api("install_setup", opts);
    };
  },
  async openSetup() {
    if (!this.defaults) {
      this.defaults = await api("setup_defaults");
      if (this.defaults.linux) document.querySelector("#setupForm .form-note").textContent =
        "The game's Windows setup runs with Wine, quietly in the background, and its % shows in ⬇ Downloads. " +
        "When it's done, the game is added to your library and starts with Wine too. (A few setups can't install quietly; their own window opens instead.)";
    }
    for (const id of ["setupFile", "setupName", "setupFolder"]) $(id).value = "";
    $("setupDesktop").checked = $("setupStart").checked = false;
    $("setupBg").checked = $("setupMute").checked = true;
    $("setupFolder").value = this.defaults.root;
    this.nameChanged();
    $("setupForm").hidden = false;
  },
  nameChanged() {  // shows where the game goes: the location + a new folder named after the game
    if (!this.defaults) return;
    const safe = $("setupName").value.replace(/[<>:"/\\|?*]/g, " ").trim().replace(/[ .]+$/, "");
    const base = ($("setupFolder").value.trim() || this.defaults.root).replace(/[\\/]+$/, "");
    const last = base.split(/[\\/]/).pop().toLowerCase();
    $("setupWhere").textContent = safe ? `📂 Installs to: ${last === safe.toLowerCase() ? base : base + this.defaults.sep + safe}` : "";
  },
  nudge(id) {
    const el = $(id);
    el.focus();
    el.animate([{ borderColor: "#f43f5e" }, { borderColor: "#f43f5e" }, { borderColor: "" }], 900);
  },
  open() { return !$("addPick").hidden || !$("setupForm").hidden; },
  close() { $("addPick").hidden = $("setupForm").hidden = true; },
};

// ---------------------------------------------------------------- Epic's free games row
function left(sec) {  // "2d 5h", "5h 12m", "12m"
  const m = Math.max(0, Math.round(sec / 60)), d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m % 60}m` : `${m}m`;
}
const DATE = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });
let freeKey = "";
function renderFree(q) {
  const box = $("free"), list = state.free || [];
  box.hidden = !list.length || !!q || !!filters.install || !!filters.store;
  if (box.hidden) return;
  const now = Date.now() / 1000;
  const key = JSON.stringify(list.map((f) => [f.title, f.owned, f.start, f.now]));
  if (key !== freeKey) {  // rebuild the cards only when the list changes
    freeKey = key;
    $("freeRow").replaceChildren(...list.map((f) => {
      const live = f.start <= now;
      const el = document.createElement("div");
      el.className = `fcard ${live ? "now" : "soon"}`;
      if (f.image) el.style.backgroundImage = `url("${f.image}")`;
      el.innerHTML = `<div class="fcard-badge">${live ? "FREE NOW" : "NEXT UP"}</div>
        <div class="fcard-info"><div class="fcard-text"><div class="fcard-name"></div><div class="fcard-time"></div></div></div>`;
      el.querySelector(".fcard-name").textContent = f.title;
      el.querySelector(".fcard-name").title = f.title;
      const b = document.createElement("button");
      if (f.owned) { b.className = "btn owned"; b.textContent = "✓ OWNED"; b.disabled = true; }
      else if (live) { b.className = "btn claim"; b.textContent = "CLAIM"; b.onclick = () => { api("open_store", f.url); Pet.say("Go grab it! 🎁"); }; }
      else { b.className = "btn"; b.textContent = "SOON"; b.disabled = true; }
      el.querySelector(".fcard-info").append(b);
      el.dataset.start = f.start; el.dataset.end = f.end;
      return el;
    }));
    // tell the pet about free games it hasn't seen yet
    const fresh = list.filter((f) => f.start <= now && !f.owned).map((f) => f.title).sort().join("|");
    let seen = "";
    try { seen = Prefs.getItem("ml-free-seen") || ""; } catch (e) {}
    if (fresh && fresh !== seen) {
      try { Prefs.setItem("ml-free-seen", fresh); } catch (e) {}
      setTimeout(() => Pet.say("New free games on Epic! 🎁 Grab them before they're gone."), 4000);
    }
  }
  for (const el of $("freeRow").children) {  // countdowns
    const start = +el.dataset.start, end = +el.dataset.end;
    el.querySelector(".fcard-time").textContent = start <= now
      ? (end ? `Free for ${left(end - now)} more` : "Free now")
      : `Free from ${DATE.format(new Date(start * 1000))} · in ${left(start - now)}`;
  }
}

function renderHero(games, q) {
  const hero = $("hero");
  const candidates = games.filter((g) => g.running || (g.installed && g.lastPlayed));
  const g = candidates.sort((a, b) => (b.running - a.running) || (b.lastPlayed - a.lastPlayed))[0];
  if (!g || q || filters.install || filters.store) { hero.hidden = true; return; }
  hero.hidden = false;
  hero.dataset.id = g.id;
  const url = `${g.cover}&t=${T}`;
  if ($("heroCover").getAttribute("src") !== url) {
    $("heroCover").src = url;
    $("heroBg").style.backgroundImage = `url("${url}")`;
  }
  $("heroName").textContent = g.name;
  $("heroMeta").textContent = `${g.running ? g.action : g.meta}  ·  ${STORE[g.source] || ""}`;
  $("heroTag").textContent = g.running ? "● PLAYING NOW" : "CONTINUE PLAYING";
  $("heroTag").classList.toggle("now", g.running);
  const btn = $("heroPlay");
  btn.disabled = g.running || g.dim;
  btn.innerHTML = g.running ? "● PLAYING" : g.icon === "download" ? "⬇&nbsp; " + (g.action.replace(/^\W+/, "") || "UPDATE").toUpperCase() : "▶&nbsp; PLAY";
}

// ---------------------------------------------------------------- cards
const cards = new Map();

// Only covers near the screen keep their picture; far-away ones let it go (it comes back from the cache
// before you scroll to it). Without this, some engines (Linux's WebKit) keep every cover ever shown in
// memory as a full picture: ~0.8 MB each, so ~450 MB for a big library.
const Covers = {
  near: new WeakSet(),
  // measured against the library's own scroll area (#main): ~2 screens above and below it load ahead
  watch: new IntersectionObserver((entries) => {
    for (const e of entries) {
      const c = cards.get(e.target.dataset.id);
      if (!c) continue;
      if (e.isIntersecting) Covers.near.add(c); else Covers.near.delete(c);
      Covers.show(c);
    }
  }, { root: document.getElementById("main"), rootMargin: "1600px 0px" }),
  show(c) {
    const want = Covers.near.has(c) ? c.src : null;
    if (want && c.img.getAttribute("src") !== want) c.img.src = want;
    else if (!want && c.img.hasAttribute("src")) c.img.removeAttribute("src");
  },
};

function card(id) {
  let c = cards.get(id);
  if (c) return c;
  const el = document.createElement("div");
  el.className = "card";
  el.dataset.id = id;
  el.innerHTML = `<div class="wrap"><img class="cover" loading="lazy" decoding="async" draggable="false" alt="">
    <div class="shine"></div><div class="over"><i></i></div><div class="tag"></div><div class="ctrls"></div></div>
    <div class="bar" hidden><i></i></div>
    <div class="row"><div class="name"></div><button class="dots" title="More options">•••</button></div>
    <div class="meta"></div><div class="action"></div>`;
  const q = (s) => el.querySelector(s);
  c = { el, wrap: q(".wrap"), img: q(".cover"), over: q(".over"), icon: q(".over i"), tag: q(".tag"), ctrls: q(".ctrls"),
        bar: q(".bar"), barFill: q(".bar i"), name: q(".name"), meta: q(".meta"), action: q(".action"), d: {} };
  cards.set(id, c);
  Covers.watch.observe(el);
  return c;
}

function updateCard(c, g) {
  const d = c.d;
  if (d.cover !== g.cover) { c.src = `${g.cover}&t=${T}`; Covers.show(c); }
  if (d.name !== g.name) { c.name.textContent = g.name; c.name.title = g.name; }
  if (d.meta !== g.meta || d.metaColor !== g.metaColor) { c.meta.textContent = g.meta; c.meta.className = `meta c-${g.metaColor}`; }
  if (d.action !== g.action || d.actionColor !== g.actionColor || d.clickable !== g.clickable) {
    c.action.textContent = g.action;
    c.action.className = `action c-${g.actionColor}${g.clickable ? " click" : ""}`;
    c.action.hidden = !g.action;
  }
  const stores = (g.sources || [g.source]).map((s) => (STORE[s] || s).replace(" Games", "").toUpperCase()).join(" + ");
  if (c.tag.textContent !== stores) c.tag.textContent = stores;
  c.el.classList.toggle("dim", !!g.dim);
  if (d.running !== g.running) {
    c.el.classList.toggle("playing", g.running);
    c.wrap.querySelector(".live")?.remove();
    if (g.running) c.wrap.insertAdjacentHTML("beforeend", '<div class="live">PLAYING</div>');
  }
  if (d.icon !== g.icon) {
    c.icon.innerHTML = ICONS[g.icon] || "";
    c.over.classList.toggle("has-icon", !!g.icon);
    c.wrap.style.cursor = g.icon ? "pointer" : "default";
  }
  if (d.bar !== g.bar) {
    c.bar.hidden = g.bar === null;
    c.bar.classList.toggle("busy", g.bar === "busy");
    if (typeof g.bar === "number") c.barFill.style.width = `${Math.max(0, Math.min(1, g.bar)) * 100}%`;
  }
  const ctrl = JSON.stringify(g.controls);
  if (d.ctrl !== ctrl) {
    c.ctrls.replaceChildren(...g.controls.map(([text, key]) =>
      Object.assign(document.createElement("button"), { className: "ctrl", textContent: text, onclick: (e) => { e.stopPropagation(); api("control_click", g.id, key); } })));
  }
  c.d = { ...g, ctrl };
}

function setupGrid() {
  const grid = $("grid");
  grid.addEventListener("click", (e) => {
    const el = e.target.closest(".card");
    if (!el) return;
    const id = el.dataset.id, c = cards.get(id);
    if (e.target.closest(".dots")) return openMenu(id, e.clientX, e.clientY);
    if (e.target.closest(".action.click")) return api("card_action", id);
    if (e.target.closest(".wrap") && c.d.icon) {
      if (needsStorePick(c.d)) return pickStore(c.d);
      if (c.d.icon === "play" && c.d.installed) Launch.play(c.d);
      c.wrap.animate([{ transform: c.wrap.style.transform + " scale(.95)" }, { transform: c.wrap.style.transform }], { duration: 220, easing: "ease-out" });
      api("cover_click", id);
    }
  });
  grid.addEventListener("contextmenu", (e) => {
    const el = e.target.closest(".card");
    if (el) { e.preventDefault(); openMenu(el.dataset.id, e.clientX, e.clientY); }
  });
  // 3D tilt + glare that follows the mouse
  let tilt = null;
  grid.addEventListener("mousemove", (e) => {
    const wrap = e.target.closest(".wrap");
    if (!wrap || wrap.closest(".spot")) return;
    if (!tilt) requestAnimationFrame(() => {
      if (!tilt) return;  // the mouse already left the card
      const { wrap, x: cx, y: cy } = tilt;
      tilt = null;
      const r = wrap.getBoundingClientRect();
      const x = (cx - r.left) / r.width, y = (cy - r.top) / r.height;
      wrap.classList.add("tilting");
      wrap.style.transform = `perspective(700px) rotateX(${(0.5 - y) * 14}deg) rotateY(${(x - 0.5) * 16}deg) scale(1.05)`;
      wrap.style.setProperty("--mx", `${x * 100}%`);
      wrap.style.setProperty("--my", `${y * 100}%`);
    });
    tilt = { wrap, x: e.clientX, y: e.clientY };
  });
  grid.addEventListener("mouseout", (e) => {
    const wrap = e.target.closest(".wrap");
    if (wrap && !wrap.contains(e.relatedTarget)) { tilt = null; wrap.classList.remove("tilting"); wrap.style.transform = ""; }
  });
}

function spotlight(id) {
  const c = cards.get(id);
  if (!c || !c.el.isConnected) return;
  c.wrap.style.transform = "";
  c.el.scrollIntoView({ block: "center", behavior: "smooth" });
  c.el.classList.remove("spot");
  void c.el.offsetWidth;
  c.el.classList.add("spot");
  setTimeout(() => c.el.classList.remove("spot"), 3700);
}

// ---------------------------------------------------------------- launch warp (while a game starts)
const Launch = {
  open: false,
  play(g) {
    if (this.open || !g) return;
    this.open = true;
    const el = $("launch"), cv = $("launchFx"), ctx = cv.getContext("2d");
    $("launchImg").src = `${g.cover}&t=${T}`;
    $("launchName").textContent = g.name.toUpperCase();
    $("launchTip").textContent = Tips.pick(g);
    Pet.cheer();
    el.hidden = false; el.classList.remove("out");
    for (const a of el.querySelectorAll(".launch-card, .launch-text, .launch-flash")) { a.style.animation = "none"; void a.offsetWidth; a.style.animation = ""; }
    Sfx.init(); Sfx.launch();
    const ratio = Math.min(devicePixelRatio || 1, 1.25);
    cv.width = innerWidth * ratio; cv.height = innerHeight * ratio;
    const stars = Array.from({ length: 220 }, () => ({ x: (Math.random() - 0.5) * 2, y: (Math.random() - 0.5) * 2, z: Math.random() }));
    const colors = Theme.palette();
    const t0 = performance.now();
    let last = t0;
    const frame = (now) => {
      if (!this.open) return;
      const t = Math.max(0, (now - t0) / 1000), dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
      last = Math.max(last, now);
      const W = innerWidth, H = innerHeight, f = Math.max(W, H) * 0.6, v = 0.3 + Math.pow(t * 0.64, 2.2) * 6;
      ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.lineCap = "round"; ctx.globalCompositeOperation = "lighter";
      stars.forEach((s, i) => {
        const zp = s.z;
        s.z -= v * dt * 0.5;
        if (s.z <= 0.02) { s.x = (Math.random() - 0.5) * 2; s.y = (Math.random() - 0.5) * 2; s.z = 1; return; }
        const zt = Math.min(1, zp + v * 0.04);
        ctx.globalAlpha = Math.min(1, (1 - s.z) * 1.7);
        ctx.strokeStyle = colors[i % 5]; ctx.lineWidth = (1 - s.z) * 2.6 + 0.4;
        ctx.beginPath(); ctx.moveTo(W / 2 + (s.x / zt) * f, H / 2 + (s.y / zt) * f); ctx.lineTo(W / 2 + (s.x / s.z) * f, H / 2 + (s.y / s.z) * f); ctx.stroke();
      });
      ctx.globalAlpha = 1;
      this.raf = requestAnimationFrame(frame);
    };
    this.raf = requestAnimationFrame(frame);
    this.timer = setTimeout(() => this.close(), 2550);
    el.onclick = () => this.close();
  },
  close() {
    if (!this.open) return;
    this.open = false;
    clearTimeout(this.timer);
    cancelAnimationFrame(this.raf);
    const el = $("launch");
    el.classList.add("out");
    setTimeout(() => { if (!this.open) el.hidden = true; }, 300);
  },
};

// ---------------------------------------------------------------- fake loading tips
const Tips = {
  LINES: [
    "Tip: touching grass is not a DLC.",
    "Tip: your backlog is now visible from space.",
    "Tip: “one more game” is a lie you tell yourself.",
    "Tip: this loading screen is the most stable part of the launcher.",
    "Tip: if you die, try not dying.",
    "Tip: hydrate. Your keyboard can't.",
    "Tip: rage quitting counts as cardio.",
    "Tip: the fly is not a bug. Okay, it is.",
    "Tip: blinking is optional but recommended.",
    "Tip: lag is just the game thinking about its life choices.",
    "Tip: a sale is not a reason to buy another game you won't play.",
    "Tip: sleep is the original pause button.",
    "Tip: pressing the buttons harder does not make them work better.",
    "Tip: the poop believes in you.",
    "Tip: Alt+F4 is not a cheat code. We checked.",
    "Tip: patch notes are just bug fan fiction.",
    "Tip: you can't lose if you never start. (Please start.)",
    "Tip: take breaks. Your eyes don't have a respawn button.",
    "Tip: the tutorial was the friends we skipped along the way.",
    "Tip: loading faster by staring at the screen has not been proven.",
    "Tip: your teammates can hear you breathing.",
    "Tip: “git gud” is not a valid strategy guide.",
  ],
  pick(g) {
    const games = state.games || [];
    const unplayed = games.filter((x) => !x.lastPlayed).length;
    const extra = [];
    if (g.playtime > 36000) extra.push(`Tip: ${Math.round(g.playtime / 3600)} hours in ${g.name}. It's a relationship now.`);
    if (!g.lastPlayed) extra.push(`Tip: first time? Be gentle, ${g.name} is nervous too.`);
    if (unplayed > 20) extra.push(`Tip: you still have ${unplayed} games you've never opened. No pressure.`);
    if (games.length > 100) extra.push(`Tip: you own ${games.length} games. You are a collector, not a gamer.`);
    const pool = [...this.LINES, ...extra, ...extra];  // your own stats come up a bit more often
    return pool[(Math.random() * pool.length) | 0];
  },
};

// ---------------------------------------------------------------- the poop pet (sidebar)
// awake (blinks, bobs) · sleep after 45 s without you touching anything · cheer when a game starts
// · hops while a game runs · dusty (cobwebs) if nothing was played for 3 days · click to poke it
const Pet = {
  state: "awake", lastActive: Date.now(), cheerUntil: 0, wasRunning: false, sayTimer: 0, nextChat: Date.now() + 40000,
  LINES: {
    awake: ["Pick a game already 👀", "I smell a backlog.", "Have you tried… playing your games?", "I'm not just a pile of— okay, I am.",
            "Hydrate. Then play.", "Random game button. Do it. Coward.", "The fly keeps looking at me."],
    poke: ["Hey! That tickles.", "Don't poke the poop.", "Squish!", "I would bite, but no teeth.", "Rude.", "Again? Really?", "I'm delicate!"],
    cheer: ["LET'S GOOO!", "Good luck, have fun!", "Finally!!", "Go get 'em!", "Show them who's boss!"],
    wake: ["Huh?! I'm up! I'm up!", "I wasn't sleeping. I was resting my eyes.", "Five more minutes…"],
    playing: ["Don't forget to blink.", "I'm watching. Silently. Judging.", "Win one for me!"],
  },
  el: null,
  init() {
    this.el = $("pet");
    const wake = () => {
      const was = this.state === "sleep";
      this.lastActive = Date.now();
      if (was) { this.update(); this.say(this.pick("wake")); }
    };
    for (const ev of ["mousemove", "keydown", "wheel", "mousedown"]) addEventListener(ev, wake, { passive: true });
    this.el.addEventListener("click", () => {
      this.el.classList.remove("poked"); void this.el.offsetWidth; this.el.classList.add("poked");
      setTimeout(() => this.el.classList.remove("poked"), 500);
      Sfx.init(); Sfx.tone(520, 0, 0.12, "sine", 0.2, 300);
      this.say(this.dusty() ? `It's been ${this.daysIdle()} days… I'm collecting dust here.` : this.pick("poke"));
    });
    setInterval(() => this.update(), 1000);
    this.update();
  },
  pick(kind) { const l = this.LINES[kind]; return l[(Math.random() * l.length) | 0]; },
  daysIdle() {
    const last = Math.max(0, ...(state.games || []).map((g) => g.lastPlayed || 0));
    return last ? Math.floor((Date.now() / 1000 - last) / 86400) : 99;
  },
  dusty() { return this.daysIdle() >= 3; },
  cheer() { this.cheerUntil = Date.now() + 4000; this.update(); this.say(this.pick("cheer")); },
  say(text, ms = 3800) {
    const b = $("petSay");
    b.textContent = text; b.classList.add("on");
    clearTimeout(this.sayTimer);
    this.sayTimer = setTimeout(() => b.classList.remove("on"), ms);
  },
  update() {
    const running = (state.games || []).some((g) => g.running), now = Date.now();
    if (running && !this.wasRunning && now > this.cheerUntil) this.cheer();
    this.wasRunning = running;
    const s = now < this.cheerUntil ? "cheer" : running ? "playing" : now - this.lastActive > 45000 ? "sleep" : "awake";
    if (s !== this.state) this.state = s;
    this.el.className = `pet ${s}${!running && this.dusty() ? " dusty" : ""}${this.el.classList.contains("poked") ? " poked" : ""}`;
    if (now > this.nextChat && (s === "awake" || s === "playing") && !show.open && !Launch.open) {  // says something now and then
      this.nextChat = now + 50000 + Math.random() * 50000;
      const g = (state.games || []).filter((x) => x.lastPlayed).sort((a, b) => b.lastPlayed - a.lastPlayed)[0];
      const extra = s === "playing" ? [] : [g && `${g.name} again? Bold choice.`, this.dusty() && `${this.daysIdle()} days without a game. I'm getting dusty.`].filter(Boolean);
      const pool = [...this.LINES[s === "playing" ? "playing" : "awake"], ...extra];
      this.say(pool[(Math.random() * pool.length) | 0]);
    }
  },
};

// ---------------------------------------------------------------- the fly
// Every minute or so it buzzes across the screen; sometimes it lands on a cover for a bit. Click to swat it.
const Fly = {
  busy: false,
  init() {
    this.el = $("fly");
    this.el.addEventListener("click", (e) => { e.stopPropagation(); this.swat(); });
    setTimeout(() => this.schedule(), 25000 + Math.random() * 20000);
  },
  schedule() { setTimeout(() => this.go(), 45000 + Math.random() * 60000); },
  blocked() { return $("intro") || show.open || Launch.open || !$("modal").hidden || document.hidden || Calm.on; },
  go() {
    if (this.busy || this.blocked()) return this.schedule();
    this.busy = true; this.swatted = false;
    const W = innerWidth, H = innerHeight, side = Math.random() < 0.5;
    const start = [side ? -40 : W + 40, H * (0.15 + Math.random() * 0.6)];
    const end = [side ? W + 40 : -40, H * (0.1 + Math.random() * 0.7)];
    const covers = [...document.querySelectorAll("#grid .wrap")].filter((w) => { const r = w.getBoundingClientRect(); return r.top > 60 && r.bottom < H - 20; });
    let land = null;
    if (covers.length && Math.random() < 0.45) {
      const r = covers[(Math.random() * covers.length) | 0].getBoundingClientRect();
      land = [r.left + r.width * (0.25 + Math.random() * 0.5), r.top + r.height * (0.15 + Math.random() * 0.5)];
    }
    const legs = land ? [[start, land], [land, end]] : [[start, end]];
    this.el.hidden = false; this.el.className = "fly";
    this.stopBuzz = () => {};  // the fly is silent
    let leg = 0, t0 = performance.now(), pauseUntil = 0;
    const c1 = [W * Math.random(), H * Math.random()], c2 = [W * Math.random(), H * Math.random()];
    let lastX = start[0], lastY = start[1];
    const step = (now) => {
      if (this.swatted) return;
      if (pauseUntil) {
        if (now < pauseUntil) return (this.raf = requestAnimationFrame(step));
        pauseUntil = 0; t0 = now; leg++; this.el.classList.remove("landed");
      }
      const [a, b] = legs[leg], dur = 2600 + Math.hypot(b[0] - a[0], b[1] - a[1]) * 2.2, k = Math.min(1, (now - t0) / dur);
      const u = 1 - k, ctrl1 = leg === 0 ? c1 : c2, ctrl2 = leg === 0 ? c2 : c1;
      let x = u * u * u * a[0] + 3 * u * u * k * ctrl1[0] + 3 * u * k * k * ctrl2[0] + k * k * k * b[0];
      let y = u * u * u * a[1] + 3 * u * u * k * ctrl1[1] + 3 * u * k * k * ctrl2[1] + k * k * k * b[1];
      x += Math.sin(now / 90) * 9 * Math.sin(k * Math.PI); y += Math.cos(now / 70) * 7 * Math.sin(k * Math.PI);
      const ang = Math.atan2(y - lastY, x - lastX) * 180 / Math.PI + 90;
      lastX = x; lastY = y;
      this.el.style.transform = `translate(${x}px, ${y}px) rotate(${ang}deg)`;
      if (k >= 1) {
        if (leg < legs.length - 1) {  // landed on a cover: sits there for a bit
          pauseUntil = now + 2200 + Math.random() * 2000; this.el.classList.add("landed"); this.stopBuzz();
          this.el.style.transform = `translate(${x}px, ${y}px) rotate(${(Math.random() - 0.5) * 60}deg)`;
        } else return this.done();
      }
      this.raf = requestAnimationFrame(step);
    };
    this.raf = requestAnimationFrame(step);
  },
  done() { this.stopBuzz(); this.el.hidden = true; this.busy = false; this.schedule(); },
  swat() {
    if (this.swatted) return;
    this.swatted = true;
    cancelAnimationFrame(this.raf); this.stopBuzz();
    Sfx.init(); Sfx.splat();
    this.el.classList.add("swatted");
    this.el.style.transform += " scale(1.4, .25)";
    let n = 1;
    try { n = Number(Prefs.getItem("ml-flies") || 0) + 1; Prefs.setItem("ml-flies", n); } catch (e) {}
    toast(`💥 Fly swatted! (${n} total)`);
    Pet.say(n === 1 ? "You killed Gary!! 😭" : "Another one bites the dust.");
    setTimeout(() => { this.el.hidden = true; this.el.className = "fly"; this.busy = false; this.schedule(); }, 1300);
  },
};

function toast(text, ms = 2600) {
  const t = $("toast");
  t.textContent = text; t.hidden = false;
  t.style.animation = "none"; void t.offsetWidth; t.style.animation = "";
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { t.hidden = true; }, ms);
}

// ---------------------------------------------------------------- the ••• menu
async function openMenu(id, x, y) {
  const items = await api("menu", id);
  const m = $("menu");
  m.replaceChildren(...items.map((it) => {
    if (it.sep) return document.createElement("hr");
    const b = document.createElement("button");
    b.textContent = it.label;
    if (it.danger) b.className = "danger";
    b.onclick = () => { closeMenu(); api("menu_pick", it.id); };
    return b;
  }));
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = `${Math.min(x, innerWidth - r.width - 8)}px`;
  m.style.top = `${Math.min(y, innerHeight - r.height - 8)}px`;
}
function closeMenu() { $("menu").hidden = true; }

// ---------------------------------------------------------------- dialogs (asked by Python)
const dialogs = [];
let dialogOpen = false;
function queueDialog(e) { dialogs.push(e); if (!dialogOpen) nextDialog(); }

function nextDialog() {
  const e = dialogs.shift();
  const modal = $("modal");
  if (!e) { dialogOpen = false; modal.hidden = true; return; }
  dialogOpen = true;
  const kinds = { info: ["i", ""], warning: ["!", "warning"], error: ["✕", "error"], confirm: ["?", ""], prompt: ["✎", ""] };
  const [sym, cls] = kinds[e.type] || kinds.info;
  $("modalIcon").textContent = sym;
  $("modalIcon").className = `modal-icon ${cls}`;
  $("modalText").textContent = e.text;
  const input = $("modalInput");
  input.hidden = e.type !== "prompt";
  input.value = e.value || "";
  const answer = (value) => { api("answer", e.id, value); document.onkeydown = keys; nextDialog(); };
  const buttons = e.type === "confirm" ? [["No", false, ""], ["Yes", true, "primary"]]
    : e.type === "prompt" ? [["Cancel", null, ""], ["OK", "input", "primary"]] : [["OK", null, "primary"]];
  $("modalBtns").replaceChildren(...buttons.map(([label, value, cls]) => {
    const b = Object.assign(document.createElement("button"), { className: `btn ${cls}`, textContent: label });
    b.onclick = () => answer(value === "input" ? input.value : value);
    return b;
  }));
  modal.hidden = false;
  const main = $("modalBtns").lastChild;
  (e.type === "prompt" ? input : main).focus();
  if (e.type === "prompt") input.select();
  document.onkeydown = (k) => {
    if (k.key === "Enter") { k.preventDefault(); main.click(); }
    if (k.key === "Escape") { k.preventDefault(); $("modalBtns").firstChild.click(); }
  };
}

// ---------------------------------------------------------------- sound (made on the fly, no files)
const Sfx = {
  on: Prefs.getItem("ml-sound") !== "off",
  init() {
    if (!this.ctx) {
      this.ctx = new AudioContext();
      this.master = this.ctx.createGain();
      this.master.gain.value = 0.22;
      this.master.connect(this.ctx.destination);
      const n = this.ctx.sampleRate;
      this.noise = this.ctx.createBuffer(1, n, n);
      const data = this.noise.getChannelData(0);
      for (let i = 0; i < n; i++) data[i] = Math.random() * 2 - 1;
    }
    if (this.ctx.state === "suspended") this.ctx.resume();
    this.rest();
  },
  // a running AudioContext keeps a live audio stream (and an audio process) open the whole time;
  // it rests a few seconds after the last sound (not while the intro's music plays)
  rest() {
    clearTimeout(this.restTimer);
    this.restTimer = setTimeout(() => {
      if (Music.ctx) return this.rest();
      if (this.ctx && this.ctx.state === "running") this.ctx.suspend();
    }, 4000);
  },
  wake() {
    if (this.ctx.state === "suspended") this.ctx.resume();
    this.rest();
  },
  tone(freq, at, dur, type = "sine", vol = 0.4, slide = null) {
    if (!this.on || !this.ctx) return;
    this.wake();
    const t = this.ctx.currentTime + at, o = this.ctx.createOscillator(), g = this.ctx.createGain();
    o.type = type; o.frequency.setValueAtTime(freq, t);
    if (slide) o.frequency.exponentialRampToValueAtTime(slide, t + dur);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + 0.01); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    o.connect(g).connect(this.master); o.start(t); o.stop(t + dur + 0.05);
  },
  hiss(at, dur, vol, freq, sweep = null, q = 1) {
    if (!this.on || !this.ctx) return;
    this.wake();
    const t = this.ctx.currentTime + at, s = this.ctx.createBufferSource(), f = this.ctx.createBiquadFilter(), g = this.ctx.createGain();
    s.buffer = this.noise; f.type = "bandpass"; f.Q.value = q; f.frequency.setValueAtTime(freq, t);
    if (sweep) f.frequency.exponentialRampToValueAtTime(sweep, t + dur);
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(vol, t + 0.008); g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
    s.connect(f).connect(g).connect(this.master); s.start(t, Math.random() * 0.5); s.stop(t + dur + 0.05);
  },
  drumroll(dur) { for (let t = 0; t < dur; t += 0.05) this.hiss(t, 0.045, 0.15 + 0.6 * (t / dur), 220 + 260 * (t / dur), null, 2); },
  pop() { this.tone(620, 0, 0.22, "sine", 0.6, 140); this.hiss(0, 0.16, 0.6, 2400, 600); },
  whoosh() { this.hiss(0, 0.32, 0.16, 500, 2800, 1.4); },
  launch() {  // rising warp for starting a game
    this.hiss(0.6, 1.6, 0.4, 250, 6500, 2.5);
    this.tone(120, 0.6, 1.6, "sawtooth", 0.08, 1400);
    this.tone(240, 0.65, 1.55, "sine", 0.15, 2400);
    this.tone(70, 2.2, 0.7, "sine", 0.7, 35);
    this.hiss(2.2, 0.6, 0.35, 3000, 400);
  },
  splat() { this.hiss(0, 0.12, 0.6, 900, 200, 1); this.tone(160, 0, 0.12, "square", 0.12, 60); },
  reveal(gold) {
    this.tone(70, 0, 0.9, "sine", 0.8, 40);
    this.hiss(0, 0.7, 0.35, 5000, 800);
    const notes = gold ? [523.25, 659.25, 783.99, 1046.5, 1318.5, 1568] : [440, 554.37, 659.25, 880, 1108.7];
    notes.forEach((f, i) => { this.tone(f, 0.05 + i * 0.075, 1.4, "triangle", 0.28); this.tone(f * 2, 0.05 + i * 0.075, 0.6, "sine", 0.06); });
    for (let i = 0; i < 10; i++) this.tone(2200 + Math.random() * 2600, 0.4 + i * 0.09, 0.25, "sine", 0.07);
  },
};

// ---------------------------------------------------------------- particles (sparks + confetti)
const FX = {
  parts: [],
  init() { this.cv = $("fx"); this.g = this.cv.getContext("2d"); this.resize(); },
  resize() {  // at most 1.25x the screen's pixels: sparks don't need to be sharper, and it's much faster
    this.ratio = Math.min(devicePixelRatio || 1, 1.25);
    this.cv.width = innerWidth * this.ratio; this.cv.height = innerHeight * this.ratio;
  },
  sparks(x, y, n, speed = [200, 700], size = [3, 9], colors = Theme.palette()) {
    for (let i = 0; i < n; i++) {
      const a = Math.random() * Math.PI * 2, v = speed[0] + Math.random() * (speed[1] - speed[0]);
      this.parts.push({ k: "s", x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, decay: 0.6 + Math.random() * 0.8,
                        r: size[0] + Math.random() * (size[1] - size[0]), c: colors[(Math.random() * colors.length) | 0], rot: Math.random() * 3 });
    }
  },
  confetti(x, y, n, colors) {
    for (let i = 0; i < n; i++) {
      const a = -Math.PI / 2 + (Math.random() - 0.5) * 2.4, v = 500 + Math.random() * 900;
      this.parts.push({ k: "c", x, y, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1, decay: 0.22 + Math.random() * 0.2,
                        w: 6 + Math.random() * 6, h: 3 + Math.random() * 4, c: colors[(Math.random() * colors.length) | 0],
                        rot: Math.random() * 6, vr: (Math.random() - 0.5) * 16, flip: Math.random() * 6 });
    }
  },
  step(dt) {
    // drawn in two passes (confetti, then glowing sparks) with setTransform instead of
    // save/rotate/restore per piece: much cheaper when hundreds are flying
    const g = this.g, R = this.ratio;
    g.setTransform(R, 0, 0, R, 0, 0);
    g.clearRect(0, 0, innerWidth, innerHeight);
    const keep = [];
    for (const p of this.parts) {
      p.life -= p.decay * dt;
      if (p.life <= 0 || p.y > innerHeight + 40) continue;
      keep.push(p);
      if (p.k === "s") {
        const drag = Math.pow(0.1, dt);
        p.vx *= drag; p.vy = p.vy * drag + 140 * dt;
        p.x += p.vx * dt; p.y += p.vy * dt;
      } else {
        const drag = Math.pow(0.45, dt);
        p.vx *= drag; p.vy = p.vy * drag + 520 * dt;
        p.x += (p.vx + Math.sin(p.flip * 3) * 40) * dt; p.y += p.vy * dt;
        p.rot += p.vr * dt; p.flip += dt * 5;
      }
    }
    this.parts = keep;
    g.globalCompositeOperation = "source-over";
    for (const p of keep) {
      if (p.k !== "c") continue;
      const c = Math.cos(p.rot) * R, s = Math.sin(p.rot) * R, f = Math.cos(p.flip);
      g.setTransform(c, s, -s * f, c * f, p.x * R, p.y * R);
      g.globalAlpha = Math.min(1, p.life * 2);
      g.fillStyle = p.c;
      g.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
    }
    g.globalCompositeOperation = "lighter";
    for (const p of keep) {
      if (p.k !== "s") continue;
      const r = p.r * (0.35 + 0.65 * p.life), k = r * 0.26;
      g.setTransform(R, 0, 0, R, p.x * R, p.y * R);
      g.globalAlpha = Math.min(1, p.life * 1.4);
      g.fillStyle = p.c;
      g.beginPath();
      g.moveTo(0, -r); g.lineTo(k, -k); g.lineTo(r, 0); g.lineTo(k, k);
      g.lineTo(0, r); g.lineTo(-k, k); g.lineTo(-r, 0); g.lineTo(-k, -k);
      g.fill();
    }
    g.globalAlpha = 1;
  },
};

// ---------------------------------------------------------------- the Random game show
const TL = { drop: 0.45, shakeEnd: 1.3, spawnEnd: 2.85, reveal: 3.0, rise: 0.9 };
const show = { open: false };
let lastPick = null;

function pickPool() {
  // the games on screen (filters and search count), installed or not; not busy or running ones
  return [...$("grid").children].map((el) => cards.get(el.dataset.id)?.d).filter((g) => g && !g.dim && !g.running);
}

function startShow() {
  const pool = pickPool();
  if (!pool.length) {
    queueDialog({ id: -1, type: "info", text: "No games to pick from here.\n\nTry the “All” filter or clear the search." });
    return;
  }
  const others = pool.filter((g) => g.id !== lastPick);  // not the same game twice in a row
  const list = others.length ? others : pool;
  const pick = list[(Math.random() * list.length) | 0];
  lastPick = pick.id;
  const played = (state.games || []).filter((g) => g.playtime > 0).sort((a, b) => b.playtime - a.playtime).slice(0, 3);
  const gold = pick.installed && played.some((g) => g.id === pick.id);
  const tag = gold ? "★  ALL-TIME FAVORITE  ★" : !pick.installed ? "✦  HIDDEN GEM  ✦"
    : !pick.lastPlayed ? "✧  NEW ADVENTURE  ✧" : "◆  RANDOM PICK  ◆";

  Sfx.init();
  const el = $("show");
  const H = innerHeight, W = innerWidth;
  const ph = Math.max(220, Math.min(360, H - 380)), pw = Math.round(ph * 2 / 3);
  const cy = (H - (ph + 240)) / 2 + 70 + ph / 2;
  const boxTop = H - 190;
  Object.assign(show, { open: true, pick, pool, gold, W, H, cy, boxTop, ph, pw, t0: performance.now(), last: performance.now(),
                        lid: null, flyers: [], nextSpawn: TL.shakeEnd + 0.05, spawned: 0, revealed: false, landed: false, mouse: [0, 0] });
  el.style.setProperty("--cy", `${cy}px`);
  el.style.setProperty("--box-top", `${boxTop}px`);
  el.style.setProperty("--pw", `${pw}px`);
  el.style.setProperty("--ph", `${ph}px`);
  el.className = `show${gold ? " gold" : ""}`;
  el.hidden = false;
  $("flyers").replaceChildren();
  $("gift").style.cssText = "";
  $("lid").style.cssText = "";
  $("pickCard").style.cssText = "";
  $("pickImg").src = `${pick.cover}&t=${T}`;
  $("pickTag").textContent = tag;
  $("pickName").textContent = pick.name;
  $("pickMeta").textContent = `${pick.meta}  ·  ${STORE[pick.source] || ""}`;
  $("pickMain").innerHTML = pick.installed ? "▶&nbsp; PLAY" : "⬇&nbsp; INSTALL";
  $("soundBtn").textContent = Sfx.on ? "🔊" : "🔇";
  FX.resize();
  FX.parts = [];
  Sfx.drumroll(TL.shakeEnd - 0.1);
  cancelAnimationFrame(show.raf);
  show.raf = requestAnimationFrame(frame);
}

const easeOutBack = (k) => 1 + 2.7 * Math.pow(k - 1, 3) + 1.7 * Math.pow(k - 1, 2);
const easeOutCubic = (k) => 1 - Math.pow(1 - k, 3);

function frame(now) {
  if (!show.open) return;
  const t = (now - show.t0) / 1000, dt = Math.min(0.05, (now - show.last) / 1000);
  show.last = now;
  const gift = $("gift"), lid = $("lid"), el = $("show");

  // the box drops in, then shakes harder and harder
  if (t < TL.shakeEnd) {
    let y = 0, r = 0, x = 0;
    if (t < TL.drop) y = -(show.H) * (1 - easeOutBack(t / TL.drop));
    else {
      const k = (t - TL.drop) / (TL.shakeEnd - TL.drop);
      r = Math.sin(t * 52) * 6 * k; x = Math.sin(t * 39) * 6 * k;
      lid.style.transform = `translateY(${-Math.abs(Math.sin(t * 26)) * 8 * k}px)`;
    }
    gift.style.transform = `translate(${x}px, ${y}px) rotate(${r}deg)`;
  } else if (!show.lid) {  // pop!
    show.lid = { x: 0, y: 0, r: 0, vx: (Math.random() < 0.5 ? -1 : 1) * (260 + Math.random() * 140), vy: -1150, vr: (Math.random() < 0.5 ? -1 : 1) * 560 };
    gift.style.transform = "";
    el.classList.add("open");
    ring(show.W / 2, show.boxTop, 10);
    FX.sparks(show.W / 2, show.boxTop, 40, [250, 750]);
    Sfx.pop();
  }
  if (show.lid && !show.revealed) {
    const L = show.lid;
    L.vy += 2300 * dt; L.x += L.vx * dt; L.y += L.vy * dt; L.r += L.vr * dt;
    lid.style.transform = `translate(${L.x}px, ${L.y}px) rotate(${L.r}deg)`;
  }

  // covers jump out of the box
  while (t >= show.nextSpawn && t < TL.spawnEnd) {
    show.nextSpawn += 0.095;
    const g = show.pool[(Math.random() * show.pool.length) | 0];
    const img = Object.assign(document.createElement("img"), { className: "flyer", src: `${g.cover}&t=${T}`, draggable: false });
    $("flyers").append(img);
    show.flyers.push({ el: img, x: show.W / 2 + (Math.random() - 0.5) * 90, y: show.boxTop + 80, vx: (Math.random() - 0.5) * 1000,
                       vy: -(1150 + Math.random() * 450), r: (Math.random() - 0.5) * 40, vr: (Math.random() - 0.5) * 900, ry: 0, vry: (Math.random() - 0.5) * 700 });
    if (show.spawned++ % 3 === 0) Sfx.whoosh();
  }
  show.flyers = show.flyers.filter((f) => {
    f.vy += 2100 * dt; f.x += f.vx * dt; f.y += f.vy * dt; f.r += f.vr * dt; f.ry += f.vry * dt;
    if (f.y > show.H + 200) { f.el.remove(); return false; }
    f.el.style.transform = `translate(${f.x}px, ${f.y}px) rotate(${f.r}deg) rotateY(${f.ry}deg)`;
    return true;
  });

  // the picked game rises out of the box, spinning, into the middle
  if (t >= TL.reveal) {
    if (!show.revealed) {
      show.revealed = true;
      el.classList.add("revealed");
      ring(show.W / 2, show.boxTop, 16);
      const flash = Object.assign(document.createElement("div"), { className: "flash" });
      el.append(flash); setTimeout(() => flash.remove(), 800);
      lid.style.opacity = "0";
    }
    const k = Math.min(1, (t - TL.reveal) / TL.rise);
    const y = show.boxTop - show.cy;
    const fall = (t - TL.reveal) * 900;
    gift.style.transform = `translateY(${fall}px)`;
    gift.style.opacity = String(Math.max(0, 1 - (t - TL.reveal) * 2.5));
    const card = $("pickCard");
    card.style.opacity = "1";
    if (k < 1) {
      card.style.transform = `translateY(${y * (1 - easeOutBack(k))}px) scale(${0.15 + 0.85 * easeOutBack(k)}) rotateY(${-720 * (1 - easeOutCubic(k))}deg)`;
    } else {
      if (!show.landed) {
        show.landed = true;
        el.classList.add("ui");
        ring(show.W / 2, show.cy, 22, true);
        const colors = show.gold ? ["#fbbf24", "#fde68a", "#f472b6", "#ffffff"] : [...Theme.palette(), "#2bff88"];
        FX.sparks(show.W / 2, show.cy, 70, [300, 1100], [4, 11], show.gold ? ["#ffffff", "#fde68a", "#fbbf24", "#f472b6"] : undefined);
        FX.confetti(show.W / 2 - 160, show.cy + 40, 55, colors);
        FX.confetti(show.W / 2 + 160, show.cy + 40, 55, colors);
        Sfx.reveal(show.gold);
      }
      // floats gently and leans toward the mouse
      const [mx, my] = show.mouse;
      card.style.transform = `translateY(${Math.sin(t * 2) * 6}px) rotateX(${-my * 12}deg) rotateY(${mx * 16}deg)`;
      if (Math.random() < 0.3) {
        const side = Math.random() < 0.5 ? -1 : 1;
        FX.sparks(show.W / 2 + side * (show.pw * (0.35 + Math.random() * 0.45)), show.cy + (Math.random() - 0.5) * show.ph * 1.1, 1, [5, 40], [3, 8],
                  show.gold ? ["#fde68a", "#ffffff"] : [Theme.rgb("--c"), Theme.rgb("--p2"), "#ffffff"]);
      }
    }
  }
  FX.step(dt);
  show.raf = requestAnimationFrame(frame);
}

function ring(x, y, scale, big) {
  const r = Object.assign(document.createElement("div"), { className: `ring${big ? " big" : ""}` });
  r.style.cssText = `--x:${x}px;--y:${y}px;--r:${scale * 40}px`;
  $("show").append(r);
  setTimeout(() => r.remove(), 1200);
}

function skipShow() {
  const t = (performance.now() - show.t0) / 1000;
  if (t >= TL.reveal) return;
  show.t0 = performance.now() - TL.reveal * 1000;
  show.nextSpawn = TL.spawnEnd;
  if (!show.lid) { show.lid = { x: 0, y: 0, r: 0, vx: 0, vy: 0, vr: 0 }; $("show").classList.add("open"); }
}

function closeShow(spot = true) {
  if (!show.open) return;
  show.open = false;
  cancelAnimationFrame(show.raf);
  const el = $("show");
  el.classList.add("out");
  setTimeout(() => { el.hidden = true; el.className = "show"; $("flyers").replaceChildren(); }, 350);
  if (spot) setTimeout(() => spotlight(show.pick.id), 200);
}

function setupShow() {
  FX.init();
  addEventListener("resize", () => FX.resize());
  $("randomBtn").onclick = startShow;
  $("show").addEventListener("click", (e) => { if (!e.target.closest("button")) skipShow(); });
  $("show").addEventListener("mousemove", (e) => { show.mouse = [e.clientX / innerWidth - 0.5, e.clientY / innerHeight - 0.5]; });
  $("pickMain").onclick = () => {
    api(show.pick.installed ? "play" : "install_game", show.pick.id);
    closeShow(false);
    if (show.pick.installed) Launch.play(show.pick);
  };
  $("pickAgain").onclick = () => startShow();
  $("pickClose").onclick = () => closeShow();
  $("soundBtn").onclick = () => {
    Sfx.on = !Sfx.on;
    Prefs.setItem("ml-sound", Sfx.on ? "on" : "off");
    $("soundBtn").textContent = Sfx.on ? "🔊" : "🔇";
  };
}

// ---------------------------------------------------------------- keys, buttons, start
function keys(e) {
  if (!$("upd").hidden) return;  // (an update is running)
  if (!$("menu").hidden && e.key === "Escape") return closeMenu();
  if (e.key === "Escape" && !$("storePick").hidden) return ($("storePick").hidden = true);
  if (!$("look").hidden) { if (e.key === "Escape") $("look").hidden = true; return; }
  if (Player.isOpen()) {
    if (e.key === "Escape") { if (document.activeElement === $("muSearch") && $("muSearch").value) { $("muSearch").value = ""; Player.search(""); } else Player.close(); }
    return;
  }
  if (AddGames.open()) { if (e.key === "Escape") AddGames.close(); return; }
  if (e.key === "Escape" && !$("drawer").hidden) return ($("drawer").hidden = true);
  if (show.open) {
    if (e.key === "Escape") closeShow();
    else if (e.key === "Enter" && $("show").classList.contains("ui")) $("pickMain").click();
    else if (e.key === " ") { e.preventDefault(); skipShow(); }
    return;
  }
  const search = $("search");
  if (e.key === "/" && document.activeElement !== search) { e.preventDefault(); search.focus(); }
  else if (e.key === "Escape" && document.activeElement === search) { search.value = ""; search.blur(); render(true); }
}

// ---------------------------------------------------------------- intro music (synthesized live, no files)
// 100 BPM synthwave: Am - F - C - G. A riser builds while the energy charges, everything hits
// at the logo's impact, then the groove loops (with a lead melody from the 2nd round) until you continue.
const Music = {
  BPM: 100,
  CHORDS: [[220, 261.63, 329.63], [174.61, 220, 261.63], [196, 261.63, 329.63], [196, 246.94, 293.66]],
  BASS: [110, 87.31, 130.81, 98],
  // lead melody per bar: [eighth, frequency, length in eighths]
  LEAD: [[[0, 659.25, 2], [2, 587.33, 1], [3, 659.25, 3], [6, 783.99, 2]],
         [[0, 698.46, 3], [3, 659.25, 1], [4, 587.33, 2], [6, 523.25, 2]],
         [[0, 523.25, 2], [2, 587.33, 2], [4, 659.25, 3], [7, 783.99, 1]],
         [[0, 587.33, 3], [3, 493.88, 1], [4, 587.33, 2], [6, 659.25, 2]]],

  start(impactIn) {
    if (!Sfx.on) return;
    Sfx.init();
    const ctx = this.ctx = Sfx.ctx;
    this.out = ctx.createGain(); this.out.gain.value = 0.9;
    const comp = ctx.createDynamicsCompressor(); comp.threshold.value = -14; comp.ratio.value = 4;
    this.out.connect(comp).connect(Sfx.master);
    // reverb (a made-up "room") and an echo for the arpeggio and lead
    this.verb = ctx.createConvolver();
    const len = ctx.sampleRate * 2.4, ir = ctx.createBuffer(2, len, ctx.sampleRate);
    for (let ch = 0; ch < 2; ch++) { const d = ir.getChannelData(ch); for (let i = 0; i < len; i++) d[i] = (Math.random() * 2 - 1) * Math.pow(1 - i / len, 3); }
    this.verb.buffer = ir;
    const verbGain = ctx.createGain(); verbGain.gain.value = 0.35;
    this.verb.connect(verbGain).connect(this.out);
    this.echo = ctx.createDelay(1); this.echo.delayTime.value = 60 / this.BPM * 0.75;
    const fb = ctx.createGain(); fb.gain.value = 0.35;
    this.echo.connect(fb).connect(this.echo); this.echo.connect(this.out);
    this.t0 = ctx.currentTime + 0.05;
    this.impact = this.t0 + impactIn;
    this.beat = 60 / this.BPM;
    this.next = this.impact;     // the groove starts at the impact
    this.step = 0;               // 16th notes since the impact
    this.intro();
    this.timer = setInterval(() => this.schedule(), 25);
  },

  // ---- instruments
  env(g, t, a, peak, d, end = 0.0001) {
    g.gain.setValueAtTime(0.0001, t); g.gain.exponentialRampToValueAtTime(peak, t + a); g.gain.exponentialRampToValueAtTime(end, t + a + d);
  },
  osc(type, f, t, dur, peak, { a = 0.005, cutoff = 0, dest = this.out, verb = 0, echo = 0, detune = 0, slide = 0 } = {}) {
    const ctx = this.ctx, o = ctx.createOscillator(), g = ctx.createGain();
    o.type = type; o.frequency.setValueAtTime(f, t); o.detune.value = detune;
    if (slide) o.frequency.exponentialRampToValueAtTime(slide, t + dur);
    let node = o;
    if (cutoff) { const lp = ctx.createBiquadFilter(); lp.type = "lowpass"; lp.frequency.value = cutoff; lp.Q.value = 2; node.connect(lp); node = lp; }
    node.connect(g); this.env(g, t, a, peak, dur);
    g.connect(dest);
    if (verb) { const s = ctx.createGain(); s.gain.value = verb; g.connect(s).connect(this.verb); }
    if (echo) { const s = ctx.createGain(); s.gain.value = echo; g.connect(s).connect(this.echo); }
    o.start(t); o.stop(t + a + dur + 0.05);
  },
  noise(t, dur, peak, type, freq, { q = 1, sweep = 0, verb = 0, a = 0.002 } = {}) {
    const ctx = this.ctx, s = ctx.createBufferSource(), f = ctx.createBiquadFilter(), g = ctx.createGain();
    s.buffer = Sfx.noise; f.type = type; f.frequency.setValueAtTime(freq, t); f.Q.value = q;
    if (sweep) f.frequency.exponentialRampToValueAtTime(sweep, t + a + dur);
    s.connect(f).connect(g); this.env(g, t, a, peak, dur); g.connect(this.out);
    if (verb) { const v = ctx.createGain(); v.gain.value = verb; g.connect(v).connect(this.verb); }
    s.start(t, Math.random() * 0.4); s.stop(t + a + dur + 0.05);
  },
  kick(t) { this.osc("sine", 160, t, 0.42, 0.9, { slide: 42 }); },
  snare(t) { this.noise(t, 0.22, 0.5, "bandpass", 1900, { q: 0.8, verb: 0.9 }); this.osc("triangle", 210, t, 0.1, 0.25); },
  hat(t, open) { this.noise(t, open ? 0.2 : 0.045, open ? 0.13 : 0.09, "highpass", 8500); },
  pad(t, chord, dur, peak = 0.045) {
    for (const f of chord) for (const d of [-9, 9]) this.osc("sawtooth", f, t, dur, peak, { a: 0.35, cutoff: 1300, verb: 0.8, detune: d });
  },

  intro() {  // before the impact: a pad swell and a riser; then the hit
    const t = this.t0, I = this.impact;
    this.pad(t, this.CHORDS[0].map((f) => f / 2), I - t, 0.035);
    this.noise(t + 0.2, I - t - 0.2, 0.22, "bandpass", 250, { sweep: 7000, q: 3, a: I - t - 0.25 });
    this.osc("sine", 90, t + 0.25, I - t - 0.25, 0.18, { a: I - t - 0.3, slide: 880 });
    // the hit
    this.kick(I); this.osc("sine", 55, I, 1.2, 0.8, { slide: 35 });
    this.noise(I, 2.2, 0.35, "highpass", 3500, { verb: 1.2 });
    this.pad(I, this.CHORDS[0], 1.6, 0.06);
  },

  schedule() {  // puts the next ~0.15 s of the groove on the audio clock
    const ahead = this.ctx.currentTime + 0.15, s16 = this.beat / 4;
    while (this.next < ahead) {
      const t = this.next, step = this.step, bar = Math.floor(step / 16), b = bar % 4, s = step % 16;
      const chord = this.CHORDS[b], round = Math.floor(bar / 4);
      if (s % 4 === 0) this.kick(t);
      if (s === 4 || s === 12) this.snare(t);
      if (s % 2 === 0) this.hat(t, s % 8 === 6);
      if (s % 2 === 0) this.osc("sawtooth", this.BASS[b] / (s % 4 ? 1 : 2), t, s16 * 1.7, 0.32, { cutoff: 500 + 200 * Math.sin(step / 6) });
      const arp = [0, 1, 2, 1][s % 4], oct = s % 8 < 4 ? 2 : 4;
      this.osc("square", chord[arp] * oct, t, s16 * 0.9, 0.05, { cutoff: 2600, echo: 0.5 });
      if (s === 0 && step > 0) this.pad(t, chord, this.beat * 4, 0.03);
      if (round >= 1 && s % 2 === 0) {
        for (const [e, f, l] of this.LEAD[b]) if (e * 2 === s) {
          this.osc("sawtooth", f, t, l * s16 * 2 * 0.95, 0.07, { a: 0.02, cutoff: 3200, verb: 0.6, echo: 0.35, detune: -6 });
          this.osc("square", f, t, l * s16 * 2 * 0.95, 0.035, { a: 0.02, cutoff: 2400, detune: 7 });
        }
      }
      this.step++; this.next += s16;
    }
  },

  stop(whoosh = true) {
    if (!this.ctx) return;
    clearInterval(this.timer);
    const t = this.ctx.currentTime;
    if (whoosh && Sfx.on) {
      this.noise(t, 1.0, 0.5, "bandpass", 300, { sweep: 6000, q: 2, a: 0.35 });
      this.osc("sine", 200, t, 0.6, 0.25, { slide: 1600 });
    }
    this.out.gain.setTargetAtTime(0.0001, t + (whoosh ? 0.35 : 0), 0.25);
    const out = this.out;
    setTimeout(() => out.disconnect(), 2500);
    this.ctx = null;
    Sfx.rest();  // (the whoosh plays out first)
  },
};

// ---------------------------------------------------------------- startup intro
function playIntro() {
  const el = $("intro"), cv = $("introFx"), g = cv.getContext("2d");
  // the background: the same scene as the library's, fading up while the logo flies in
  let introScene = null;
  if (Scene.name !== "none" && typeof SceneGL !== "undefined") {
    const sc = Object.assign(document.createElement("canvas"), { className: "intro-scene" });
    el.prepend(sc);
    introScene = SceneGL.create(sc, Scene.name, { scale: 0.6, fps: 60, maxPixels: 1600000, reveal: (t) => Math.min(1, t / 1.5) ** 1.5 });
    if (!introScene) sc.remove();
  }
  const glIntro = Scene.name === "none" || !!introScene;  // false: the old drawn synthwave scene
  if (glIntro) el.classList.add("gl");
  const ratio = Math.min(devicePixelRatio || 1, 1.25);
  const size = () => { cv.width = innerWidth * ratio; cv.height = innerHeight * ratio; };
  size();

  // the logo, cut into 12 slices that fly in from alternating sides
  const logo = $("introLogo"), N = 12, sliceH = 250 / N, slices = [];
  for (let k = 0; k < N; k++) {
    const s = document.createElement("i");
    s.style.cssText = `top:${k * sliceH}px;height:${sliceH + 0.6}px;background-position:0 ${-k * sliceH}px;--k:${(k * 5) % N};--dir:${k % 2 ? 1 : -1}`;
    logo.append(s);
    slices.push(s);
  }
  // the light rays: drawn once into a picture (with the fade built in), then only spun by CSS
  const rc = Object.assign(document.createElement("canvas"), { width: 380, height: 380 }), rg = rc.getContext("2d");
  for (let i = 0; i < 24; i++) {
    const a = (i / 24) * Math.PI * 2, w = Math.PI / 24 * 0.55;
    rg.fillStyle = i % 2 ? Theme.rgba("--p", .5) : Theme.rgba("--a", .7);
    rg.beginPath(); rg.moveTo(190, 190); rg.arc(190, 190, 190, a - w, a + w); rg.closePath(); rg.fill();
  }
  rg.globalCompositeOperation = "destination-in";
  const fade = rg.createRadialGradient(190, 190, 10, 190, 190, 190);
  fade.addColorStop(0, "rgba(0,0,0,1)"); fade.addColorStop(0.55, "rgba(0,0,0,.45)"); fade.addColorStop(1, "rgba(0,0,0,0)");
  rg.fillStyle = fade; rg.fillRect(0, 0, 380, 380);
  el.querySelector(".intro-rays").style.backgroundImage = `url(${rc.toDataURL()})`;

  Music.start(1.33);
  if (Sfx.ctx && Sfx.ctx.state !== "running") {  // sound blocked until a click: start on the first one
    el.addEventListener("pointerdown", () => Sfx.ctx.resume(), { once: true, capture: true });
  }
  const soundBtn = $("introSound");
  soundBtn.textContent = Sfx.on ? "🔊" : "🔇";
  soundBtn.addEventListener("click", (e) => {
    e.stopPropagation();  // muting doesn't close the intro
    Sfx.on = !Sfx.on;
    Prefs.setItem("ml-sound", Sfx.on ? "on" : "off");
    soundBtn.textContent = Sfx.on ? "🔊" : "🔇";
    if (!Sfx.on) Music.stop(false);
    else { Music.start(0.05); }
  });

  // scenery drawn once: the city skyline (with lit windows) and palm trees with a pink rim light
  const scenery = () => {
    const sky = el.querySelector(".intro-sky"), w = sky.clientWidth, h = sky.clientHeight;
    const city = $("introCity"), palms = $("introPalms");
    for (const c of [city, palms]) { c.width = w * ratio; c.height = h * ratio; c.getContext("2d").setTransform(ratio, 0, 0, ratio, 0, 0); }
    let g2 = city.getContext("2d"), x = -10, seed = 7;
    const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;  // same skyline every time
    const lights = [];
    while (x < w + 10) {
      const bw = 18 + rnd() * 46, mid = Math.abs(x + bw / 2 - w / 2) / (w / 2);
      const bh = h * (0.03 + rnd() * 0.09 + (mid > 0.25 ? 0.04 : 0));
      const top = h - bh;
      g2.fillStyle = Theme.css("--city"); g2.fillRect(x, top, bw, bh);
      g2.fillStyle = rnd() < 0.5 ? "rgba(168, 85, 247, .8)" : "rgba(34, 211, 238, .7)"; g2.fillRect(x, top, bw, 1.5);
      for (let wy = top + 6; wy < h - 4; wy += 7) for (let wx = x + 4; wx < x + bw - 4; wx += 6) {
        if (rnd() < 0.22) { g2.fillStyle = [Theme.css("--sun1"), Theme.rgb("--c"), Theme.rgb("--p2")][(rnd() * 3) | 0]; g2.globalAlpha = 0.5 + rnd() * 0.5; g2.fillRect(wx, wy, 2.5, 3); g2.globalAlpha = 1; }
      }
      if (rnd() < 0.18) { g2.fillStyle = Theme.css("--city"); g2.fillRect(x + bw / 2 - 1, top - 14, 2, 14); lights.push([x + bw / 2, top - 15]); }
      x += bw + rnd() * 4;
    }
    introLights = lights;
    // palm trees: a curved trunk and drooping fronds, two on each side
    g2 = palms.getContext("2d");
    const palm = (bx, height, lean) => {
      const tx = bx + lean, ty = h - height;
      g2.strokeStyle = "#06020b"; g2.lineCap = "round";
      g2.lineWidth = 9; g2.beginPath(); g2.moveTo(bx, h + 4); g2.quadraticCurveTo(bx + lean * 0.2, h - height * 0.5, tx, ty); g2.stroke();
      g2.strokeStyle = Theme.rgba("--p", .55); g2.lineWidth = 1.5; g2.beginPath(); g2.moveTo(bx + 4, h + 4); g2.quadraticCurveTo(bx + 4 + lean * 0.2, h - height * 0.5, tx + 4, ty); g2.stroke();
      for (let k = 0; k < 8; k++) {
        const a = -Math.PI / 2 + (k - 3.5) * 0.42, len = height * (0.42 + (k % 2) * 0.08);
        const ex = tx + Math.cos(a) * len, ey = ty + Math.sin(a) * len * 0.45 + len * 0.42;
        const cx = tx + Math.cos(a) * len * 0.55, cy = ty + Math.sin(a) * len * 0.7 - len * 0.1;
        g2.fillStyle = "#06020b"; g2.strokeStyle = Theme.rgba("--p", .5); g2.lineWidth = 1.2;
        g2.beginPath(); g2.moveTo(tx, ty); g2.quadraticCurveTo(cx, cy - 7, ex, ey); g2.quadraticCurveTo(cx, cy + 7, tx, ty); g2.fill(); g2.stroke();
      }
    };
    const ph = h * 0.62;
    palm(w * 0.05, ph, 30); palm(w * 0.12, ph * 0.78, -26); palm(w * 0.95, ph * 0.95, -32); palm(w * 0.87, ph * 0.72, 24);
  };
  let introLights = [];
  if (!glIntro) {
    scenery();
    addEventListener("resize", scenery);
  }
  // twinkling stars in the sky and the odd shooting star (drawn in the canvas loop below)
  const sky = Array.from({ length: 170 }, () => ({ x: Math.random(), y: Math.random() * 0.62, r: Math.random() * 1.3 + 0.3, p: Math.random() * 6.28, s: 0.6 + Math.random() * 2.2 }));
  let shooting = null, nextShoot = 2.2;

  const center = () => { const r = logo.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };

  // canvas: hyperspace stars, energy spiralling in, the impact burst, then rising embers
  const stars = Array.from({ length: 240 }, () => ({ x: (Math.random() - 0.5) * 2, y: (Math.random() - 0.5) * 2, z: Math.random() }));
  const starColors = Theme.palette(), emberA = Theme.rgb("--p2"), emberB = Theme.rgb("--c");
  const energy = Array.from({ length: 140 }, () => ({ a: Math.random() * Math.PI * 2, r: 380 + Math.random() * 520, delay: Math.random() * 0.35,
                                                     c: starColors[(Math.random() * 5) | 0], spin: 2.2 + Math.random() * 2 }));
  let sparks = [], embers = [];
  const t0 = performance.now();
  let done = false, warpAt = 0, raf, last = t0, burst = false;

  function speed(t) {
    if (warpAt) return 0.25 + Math.pow((performance.now() - warpAt) / 1000, 1.6) * 9;
    if (t < 1.0) return 2.4 - 2.15 * (t / 1.0) ** 0.6;
    return 0.2;
  }

  function frame(now) {
    const t = Math.max(0, (now - t0) / 1000), dt = Math.min(0.05, Math.max(0, (now - last) / 1000));
    last = Math.max(last, now);
    const W = innerWidth, H = innerHeight, f = Math.max(W, H) * 0.6;
    const [lx, ly] = center();
    g.setTransform(ratio, 0, 0, ratio, 0, 0);
    g.clearRect(0, 0, W, H);
    g.lineCap = "round";
    g.globalCompositeOperation = "lighter";

    // twinkling sky, antenna lights, shooting stars (the painted scenes have their own)
    if (!glIntro) {
    const skyFade = Math.min(1, t / 1.2) * (warpAt ? Math.max(0, 1 - (performance.now() - warpAt) / 400) : 1);
    g.fillStyle = "#fff";
    for (const s of sky) {
      g.globalAlpha = skyFade * (0.35 + 0.65 * (0.5 + 0.5 * Math.sin(t * s.s + s.p)));
      g.fillRect(s.x * W, s.y * H, s.r, s.r);
    }
    const blink = 0.5 + 0.5 * Math.sin(t * 3);
    for (const [lx2, ly2] of introLights) {
      g.globalAlpha = skyFade * blink; g.fillStyle = "#ff3355";
      g.beginPath(); g.arc(lx2, ly2, 2.2, 0, Math.PI * 2); g.fill();
    }
    if (!shooting && t > nextShoot && !warpAt) {
      shooting = { x: W * (0.15 + Math.random() * 0.7), y: H * (0.04 + Math.random() * 0.2), vx: (Math.random() < 0.5 ? -1 : 1) * (700 + Math.random() * 400), vy: 260 + Math.random() * 160, life: 1 };
      nextShoot = t + 2.5 + Math.random() * 3.5;
    }
    if (shooting) {
      const s = shooting;
      s.x += s.vx * dt; s.y += s.vy * dt; s.life -= dt * 1.4;
      g.globalAlpha = Math.max(0, s.life) * skyFade; g.strokeStyle = "#e0fbff"; g.lineWidth = 2;
      g.beginPath(); g.moveTo(s.x, s.y); g.lineTo(s.x - s.vx * 0.12, s.y - s.vy * 0.12); g.stroke();
      if (s.life <= 0) shooting = null;
    }

    }

    // stars
    const v = speed(t);
    for (let i = 0; i < stars.length; i++) {
      const s = stars[i], zPrev = s.z;
      s.z -= v * dt * 0.5;
      if (s.z <= 0.02) { s.x = (Math.random() - 0.5) * 2; s.y = (Math.random() - 0.5) * 2; s.z = 1; continue; }
      const x1 = W / 2 + (s.x / s.z) * f, y1 = H * 0.34 + (s.y / s.z) * f;
      const zt = Math.min(1, zPrev + v * 0.035), x0 = W / 2 + (s.x / zt) * f, y0 = H * 0.34 + (s.y / zt) * f;
      g.globalAlpha = Math.min(1, (1 - s.z) * 1.6) * Math.min(1, t * 2.5) * 0.9;
      g.strokeStyle = starColors[i % starColors.length];
      g.lineWidth = (1 - s.z) * 2.4 + 0.4;
      g.beginPath(); g.moveTo(x0, y0); g.lineTo(x1, y1); g.stroke();
    }

    // energy spiralling into the logo's middle (0.3s - 1.3s)
    if (t > 0.3 && t < 1.35) {
      for (const p of energy) {
        const k = Math.min(1, Math.max(0, (t - 0.3 - p.delay) / (1.0 - p.delay)));
        if (k <= 0) continue;
        const e = k * k * k, r = p.r * (1 - e), a = p.a + e * p.spin;
        const x = lx + Math.cos(a) * r, y = ly + Math.sin(a) * r * 0.8;
        const tail = 0.06 * p.spin, r2 = p.r * (1 - Math.max(0, e - 0.05)), x2 = lx + Math.cos(a - tail) * r2, y2 = ly + Math.sin(a - tail) * r2 * 0.8;
        g.globalAlpha = Math.min(1, k * 3);
        g.strokeStyle = p.c; g.lineWidth = 2.2;
        g.beginPath(); g.moveTo(x2, y2); g.lineTo(x, y); g.stroke();
      }
    }

    // impact at 1.35s: sparks fly out of the logo
    if (!burst && t >= 1.35) {
      burst = true;
      for (let i = 0; i < 110; i++) {
        const a = Math.random() * Math.PI * 2, sp = 300 + Math.random() * 1100;
        sparks.push({ x: lx, y: ly, vx: Math.cos(a) * sp, vy: Math.sin(a) * sp, life: 1, c: starColors[(Math.random() * 5) | 0] });
      }
    }
    sparks = sparks.filter((p) => (p.life -= dt * 1.3) > 0);
    for (const p of sparks) {
      p.vx *= Math.pow(0.08, dt); p.vy = p.vy * Math.pow(0.08, dt) + 200 * dt;
      const x0 = p.x, y0 = p.y;
      p.x += p.vx * dt; p.y += p.vy * dt;
      g.globalAlpha = p.life; g.strokeStyle = p.c; g.lineWidth = 2.5 * p.life + 0.5;
      g.beginPath(); g.moveTo(x0 - p.vx * 0.02, y0 - p.vy * 0.02); g.lineTo(p.x, p.y); g.stroke();
    }

    // embers drifting up while it waits
    if (t > 1.6 && embers.length < 45 && Math.random() < 0.5)
      embers.push({ x: Math.random() * W, y: H + 10, vy: -(30 + Math.random() * 70), w: Math.random() * 6, r: 1 + Math.random() * 2.2,
                    c: Math.random() < 0.5 ? emberA : emberB, life: 1 });
    embers = embers.filter((p) => p.y > -20 && (p.life -= dt * 0.12) > 0);
    for (const p of embers) {
      p.y += p.vy * dt; p.w += dt * 2;
      g.globalAlpha = Math.min(1, p.life) * (0.5 + 0.5 * Math.sin(p.w * 3));
      g.fillStyle = p.c;
      g.beginPath(); g.arc(p.x + Math.sin(p.w) * 12, p.y, p.r, 0, Math.PI * 2); g.fill();
    }
    g.globalAlpha = 1;
    g.globalCompositeOperation = "source-over";
    raf = requestAnimationFrame(frame);
  }
  raf = requestAnimationFrame(frame);

  // while waiting: the logo tilts toward the mouse and glitches every few seconds
  const tilt = $("introTilt");
  const onMove = (e) => {
    const x = e.clientX / innerWidth - 0.5, y = e.clientY / innerHeight - 0.5;
    tilt.style.transform = `rotateX(${-y * 18}deg) rotateY(${x * 24}deg)`;
  };
  el.addEventListener("mousemove", onMove);
  let glitchTimer;
  const glitch = () => {
    const picked = slices.filter(() => Math.random() < 0.3);
    for (const s of picked) { s.style.setProperty("--gx", `${(Math.random() - 0.5) * 26}px`); s.classList.add("glitch"); }
    setTimeout(() => picked.forEach((s) => s.classList.remove("glitch")), 90 + Math.random() * 90);
    glitchTimer = setTimeout(glitch, 1800 + Math.random() * 2600);
  };
  glitchTimer = setTimeout(glitch, 3000);

  const end = () => {
    if (done) return;
    done = true;
    clearTimeout(glitchTimer);
    Music.stop();
    warpAt = performance.now();
    el.classList.add("warp");                          // stars accelerate, logo flies at you
    setTimeout(() => {
      el.classList.add("out");
      document.body.classList.remove("intro-on");      // the library's cards start rising in
    }, 420);
    setTimeout(() => { cancelAnimationFrame(raf); el.remove(); }, 1000);
    removeEventListener("keydown", end, true);
  };
  el.addEventListener("click", end);  // it waits for you: a click or any key continues
  addEventListener("keydown", end, true);
  addEventListener("resize", size);
}

function setup() {
  // the intro plays when the launcher starts, not when its window opens again (or in Lite mode)
  if (new URLSearchParams(location.search).has("reopen") || Lite.on()) {
    $("intro").remove();
    document.body.classList.remove("intro-on");
  } else playIntro();
  // (if this page is reloaded, e.g. woken from sleep, it skips the intro too)
  if (!new URLSearchParams(location.search).has("reopen")) history.replaceState(null, "", location.search + "&reopen=1");
  Pet.init();
  Fly.init();
  buildChips();
  setupGrid();
  setupShow();
  document.onkeydown = keys;
  document.addEventListener("contextmenu", (e) => { if (!e.target.closest("input")) e.preventDefault(); });
  document.addEventListener("mousedown", (e) => { if (!e.target.closest(".menu")) closeMenu(); });
  $("main").addEventListener("scroll", closeMenu);
  addEventListener("blur", closeMenu);
  $("search").addEventListener("input", () => { $("main").scrollTop = 0; render(); });
  for (const b of document.querySelectorAll("[data-act]")) b.onclick = () => api(b.dataset.act);
  $("heroPlay").onclick = () => {
    const c = cards.get($("hero").dataset.id);
    if (c && needsStorePick(c.d)) return pickStore(c.d);
    if (c && c.d.icon === "play" && c.d.installed) Launch.play(c.d);
    api("cover_click", $("hero").dataset.id);
  };
  $("heroCover").onclick = () => spotlight($("hero").dataset.id);
  setInterval(() => renderFree($("search").value.trim().toLowerCase()), 30000);  // keeps the countdowns ticking
  $("dlBtn").onclick = () => { $("drawer").hidden = !$("drawer").hidden; renderDownloads.key = ""; renderDownloads(); };
  $("drawerClose").onclick = () => { $("drawer").hidden = true; };
  $("storePickCancel").onclick = () => { $("storePick").hidden = true; };
  AddGames.init();
  Look.init();
  Player.init();
  for (const el of document.querySelectorAll("input")) el.autocomplete = "off";  // no "last typed" suggestions
  pump();
}

setup();
