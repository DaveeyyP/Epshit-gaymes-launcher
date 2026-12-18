"""The small Spicetify extension that runs inside the Spotify app and talks to the launcher.

The launcher writes it into Spicetify's Extensions folder (with the port and a private key filled in).
It connects to ws://127.0.0.1:<port>, sends what is playing, and answers the launcher's requests
(playlists, search, play this). It uses Spicetify's APIs from inside the client, the same way other
Spicetify extensions do, and only for what the Spotify app itself already allows for the signed-in
account. Spicetify's APIs aren't a stable public API, so every call is tried carefully, with fallbacks.
"""

EXTENSION_NAME = "epshit-launcher.js"
EXTENSION_VERSION = 3

EXTENSION_JS = r"""// Epshit Gaymes Launcher <-> Spotify bridge (made by the launcher; it rewrites this file).
// Sends what is playing to the launcher on this PC and lets it control playback.
(function EpshitLauncherBridge() {
  const PORT = __PORT__, KEY = "__KEY__", VERSION = __VERSION__;
  if (!(window.Spicetify && Spicetify.Player && Spicetify.Platform)) { setTimeout(EpshitLauncherBridge, 400); return; }
  const P = Spicetify.Player;
  let ws = null, retry = 2000, lastSent = "", account = null;

  const img = (u) => {
    if (!u || typeof u !== "string") return null;
    if (u.startsWith("spotify:image:")) return "https://i.scdn.co/image/" + u.slice(14);
    if (u.startsWith("spotify:mosaic:")) return "https://i.scdn.co/image/" + u.slice(15).split(/[:,]/)[0];
    return u.startsWith("https://") ? u : null;
  };
  const biggest = (list) => {
    if (!Array.isArray(list) || !list.length) return null;
    const order = { xlarge: 4, large: 3, standard: 2, default: 2, small: 1 };
    const s = [...list].sort((a, b) => ((b.width || order[b.label] || 0) - (a.width || order[a.label] || 0)));
    return img(s[0].url);
  };
  const safe = (f, d = null) => { try { const v = f(); return v === undefined ? d : v; } catch (e) { return d; } };

  async function loadAccount() {
    let name = null, product = null;
    try { const u = await Spicetify.Platform.UserAPI.getUser(); name = u.displayName || u.username || null; } catch (e) {}
    try { const v = await Spicetify.Platform.ProductStateAPI.getValues(); product = v.type || v.catalogue || null; } catch (e) {}
    if (!product) try { const v = await Spicetify.CosmosAsync.get("sp://product-state/v1/values"); product = v.type || null; } catch (e) {}
    account = { name, product };
  }

  // Spotify's own player state: Spicetify.Player.data can stay empty (e.g. when this loads while a song
  // already plays), so the song is read from whichever has it
  const playerState = () => safe(() => Spicetify.Platform.PlayerAPI._state) || safe(() => Spicetify.Platform.PlayerAPI.getState()) || {};

  function snapshot() {
    const d = safe(() => P.data) || {};
    const ps = playerState();
    const it = d.item || d.track || ps.item || null;
    const m = (it && it.metadata) || {};
    let track = null;
    if (it && (it.uri || it.name || m.title)) {
      const dur = safe(() => P.getDuration(), 0) || safe(() => it.duration.milliseconds, 0) || +m.duration || ps.duration || 0;
      track = {
        uri: it.uri || null,
        title: it.name || m.title || "",
        artist: (Array.isArray(it.artists) && it.artists.map((a) => a.name).join(", ")) || m.artist_name || "",
        album: (it.album && it.album.name) || m.album_title || "",
        cover: biggest(it.album && it.album.images) || biggest(it.images)
          || img(m.image_xlarge_url || m.image_large_url || m.image_url),
        duration: dur,
        isAd: it.type === "ad" || m.is_advertisement === "true",
      };
    }
    const paused = ps.isPaused !== undefined ? ps.isPaused : null;
    let position = safe(() => P.getProgress(), 0);
    if (!position && ps.positionAsOfTimestamp !== undefined) {
      position = ps.positionAsOfTimestamp + (paused === false && ps.timestamp ? Date.now() - ps.timestamp : 0);
    }
    return {
      type: "state", account, track,
      playing: safe(() => P.isPlaying(), paused === null ? false : !paused),
      position: Math.round(position || 0),
      shuffle: safe(() => P.getShuffle(), null),
      repeat: safe(() => P.getRepeat(), null),
      volume: safe(() => P.getVolume(), null),
      context: safe(() => d.context.uri, null) || safe(() => d.context_uri, null) || safe(() => ps.context.uri, null),
    };
  }

  function send(obj) { if (ws && ws.readyState === 1) ws.send(JSON.stringify(obj)); }
  let expect = null;  // [position, time]: to notice seeks
  function pushState(force) {
    const s = snapshot();
    const key = JSON.stringify({ ...s, position: 0 });
    const now = Date.now();
    const predicted = expect ? expect[0] + (s.playing ? now - expect[1] : 0) : -1e9;
    if (force || key !== lastSent || Math.abs(predicted - s.position) > 1500) {
      lastSent = key; expect = [s.position, now];
      send(s);
    }
  }

  async function playlists() {
    // your library: Liked Songs, playlists and saved albums. (Where Spotify keeps them differs between
    // versions: every known place is tried, and what each gave is reported to the launcher's log.)
    const out = [], seen = new Set(), notes = [];
    const add = (x, kindHint) => {
      const uri = x && (x.uri || x.link);
      if (typeof uri !== "string" || seen.has(uri)) return;
      const kind = uri.startsWith("spotify:playlist:") ? "playlist" : uri.startsWith("spotify:album:") ? "album" : null;
      if (!kind) return;
      seen.add(uri);
      out.push({ uri, kind, name: x.name || "",
                 owner: kind === "album" ? (safe(() => x.artists.map((a) => a.name).join(", "), "") || "")
                                         : (safe(() => x.owner.name || x.owner.displayName, "") || ""),
                 image: biggest(x.images) || img(x.picture) || img(safe(() => x.image.url)) });
    };
    const walk = (items) => { for (const x of items || []) { add(x); if (x && Array.isArray(x.items)) walk(x.items); } };
    const tries = {
      rootlist: () => Spicetify.Platform.RootlistAPI.getContents({ limit: 1000 }),
      rootlist2: () => Spicetify.Platform.RootlistAPI.getContents(),
      library: () => Spicetify.Platform.LibraryAPI.getContents({ limit: 1000, offset: 0 }),
      libraryPlaylists: () => Spicetify.Platform.LibraryAPI.getContents({ filters: ["Playlists"], limit: 1000, offset: 0 }),
      cosmos: () => Spicetify.CosmosAsync.get("sp://core-playlist/v1/rootlist", {
        policy: { folder: { rows: true, link: true }, playlist: { name: true, link: true, picture: true, owner: { name: true } } },
      }),
    };
    for (const [name, attempt] of Object.entries(tries)) {
      const before = out.length;
      try {
        const r = await attempt();
        const items = r && (r.items || r.rows);
        walk(items);
        notes.push(`${name}: ${Array.isArray(items) ? items.length : "no list"} -> +${out.length - before}`);
      } catch (e) { notes.push(`${name}: ${String((e && e.message) || e).slice(0, 60)}`); }
    }
    let user = null;
    try { user = await Spicetify.Platform.UserAPI.getUser(); } catch (e) {}
    const name = user && (user.username || user.id);
    if (name) out.unshift({ uri: `spotify:user:${name}:collection`, kind: "liked", name: "Liked Songs", owner: "", image: null });
    send({ type: "log", text: "library: " + notes.join(", ") });
    return out;
  }

  async function search(q) {
    const G = Spicetify.GraphQL;
    const def = G && G.Definitions && (G.Definitions.searchDesktop || G.Definitions.searchModalResults);
    if (def) {
      try {
        const r = await G.Request(def, {
          searchTerm: q, offset: 0, limit: 10, numberOfTopResults: 5, includeAudiobooks: false,
          includeArtistHasConcertsField: false, includePreReleases: false, includeLocalConcertsField: false, includeAuthors: false,
        });
        const s = r.data.searchV2;
        const sources = (o) => biggest(safe(() => o.sources, []).map((x) => ({ url: x.url, width: x.width })));
        return {
          tracks: safe(() => s.tracksV2.items, []).map((x) => safe(() => x.item.data)).filter((t) => t && t.uri).map((t) => ({
            uri: t.uri, name: t.name, artist: safe(() => t.artists.items.map((a) => a.profile.name).join(", "), ""),
            image: sources(safe(() => t.albumOfTrack.coverArt)), duration: safe(() => t.duration.totalMilliseconds, 0),
          })),
          artists: safe(() => s.artists.items, []).map((x) => x.data).filter((a) => a && a.uri).map((a) => ({
            uri: a.uri, name: safe(() => a.profile.name, ""), image: sources(safe(() => a.visuals.avatarImage)),
          })),
          playlists: safe(() => s.playlists.items, []).map((x) => x.data).filter((p) => p && p.uri).map((p) => ({
            uri: p.uri, name: p.name, owner: safe(() => p.ownerV2.data.name, ""), image: sources(safe(() => p.images.items[0])),
          })),
        };
      } catch (e) { /* falls back below */ }
    }
    const r = await Spicetify.CosmosAsync.get("https://api.spotify.com/v1/search?type=track,artist,playlist&limit=10&q=" + encodeURIComponent(q));
    return {
      tracks: safe(() => r.tracks.items, []).map((t) => ({ uri: t.uri, name: t.name, artist: t.artists.map((a) => a.name).join(", "), image: biggest(safe(() => t.album.images, [])), duration: t.duration_ms })),
      artists: safe(() => r.artists.items, []).map((a) => ({ uri: a.uri, name: a.name, image: biggest(a.images) })),
      playlists: safe(() => r.playlists.items, []).filter(Boolean).map((p) => ({ uri: p.uri, name: p.name, owner: safe(() => p.owner.display_name, ""), image: biggest(p.images) })),
    };
  }

  async function play(uri) {
    if (typeof uri !== "string" || !/^spotify:(track|album|artist|playlist|user):/.test(uri)) throw new Error("bad uri");
    try { await P.playUri(uri); }
    catch (e) { await Spicetify.Platform.PlayerAPI.play({ uri }, {}, {}); }
  }

  const COMMANDS = {
    toggle: () => P.togglePlay(),
    next: () => P.next(),
    previous: () => P.back(),
    seek: (ms) => P.seek(ms > 1 ? Math.round(ms) : 0),
    shuffle: (on) => P.setShuffle(!!on),
    repeat: (n) => P.setRepeat(Math.max(0, Math.min(2, n | 0))),
    volume: (v) => P.setVolume(Math.max(0, Math.min(1, +v))),
    play: (uri) => play(uri),
    playlists: () => playlists(),
    search: (q) => search(String(q).slice(0, 200)),
    state: () => snapshot(),
  };

  function connect() {
    try { ws = new WebSocket("ws://127.0.0.1:" + PORT + "/"); } catch (e) { return later(); }
    ws.onopen = async () => {
      retry = 2000;
      if (!account) await loadAccount();
      send({ type: "hello", key: KEY, version: VERSION });
      pushState(true);
    };
    ws.onmessage = async (ev) => {
      let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
      const f = COMMANDS[msg.cmd];
      if (!f) return send({ id: msg.id, error: "unknown command" });
      try {
        const result = await f(...(msg.args || []));
        send({ id: msg.id, result: result === undefined ? null : result });
      } catch (e) { send({ id: msg.id, error: String((e && e.message) || e) }); }
      setTimeout(() => pushState(false), 250);
    };
    ws.onclose = () => { ws = null; later(); };
    ws.onerror = () => {};
  }
  function later() { setTimeout(connect, retry); retry = Math.min(retry * 2, 30000); }

  P.addEventListener("songchange", () => setTimeout(() => pushState(true), 150));
  P.addEventListener("onplaypause", () => pushState(true));
  setInterval(() => pushState(false), 1000);
  connect();
})();
"""


def extension_source(port, key):
    return (EXTENSION_JS.replace("__PORT__", str(int(port)))
            .replace("__KEY__", key).replace("__VERSION__", str(EXTENSION_VERSION)))
