"""Everything the launcher does: finding games, downloads, playing, menus and dialogs.
What you see is a web page (web/); ui.py connects the two."""

import os
import queue
import re
import shutil
import subprocess
import threading
import time

import psutil
from PIL import Image

from .config import APP_NAME, COVER_DIR
from . import crashlog
from . import updater
from .version import VERSION
from .utils import fmt_time, fmt_ago, fmt_size, fmt_eta, norm_name
from .store import Store
from .epic import scan_epic, epic_cover_urls
from .epic_free import free_games, base_title, namespace_of
from .legendary_epic import (NO_WINDOW, NEW_CONSOLE, legendary_available, legendary_cmd, legendary_playtimes,
                             USES_HEROIC, heroic_available, heroic_launch_uri, linux_launch_cmd, scan_legendary,
                             legendary_account, legendary_installed, legendary_owned,
                             legendary_resume_file, legendary_uninstall, legendary_run, EpicUpdateJob)
from .steam import scan_steam, SteamProgress, steam_owned_appids, load_steam_details, steam_cmd, steam_playtimes
from .system import IS_WIN, BIN_NAME, open_uri, run_program, run_in_terminal, desktop_dir, make_desktop_entry
from .covers import cover_path, save_cover, CoverFetcher, cover_jpeg, main_title
from .riot import scan_riot
from .rockstar import scan_rockstar
from .tracker import Tracker
from . import installer
from . import disksize
from . import backgrounds
from .discord import DiscordPresence, activity_for, browsing_activity, LOGO
from .ui import Loop, bridge, messagebox, filedialog, simpledialog
from .spotify import Spotify, install_bridge, remove_bridge, start_hidden
from .spotify_api import DASHBOARD
from .background import remember_instance, forget_instance, start_window, make_tray, song_line


class App:
    def __init__(self):
        self.loop = Loop()
        self.after = self.loop.after     # like tkinter's after(ms, fn)
        self.store = Store()
        self.tracker = Tracker(self.store)
        self.covers = CoverFetcher(self.borrow_cover)
        self.steam_progress = SteamProgress()
        self.legendary_ok = legendary_available()
        self.epic_account = None
        self.inbox = queue.Queue()       # results from background threads, handled in poll()
        self.jobs = {}                   # Epic AppName -> EpicUpdateJob (running or paused)
        self.login_polls = 0
        self.library_status = {}         # "steam"/"epic" -> loading text shown in the sidebar
        self.steam_loading = False
        self.uninstalling = set()        # ids of games being uninstalled right now
        self.cover_failed = set()
        self.cover_ver = {}              # gid -> number, raised when its cover changes
        self.cover_cache = {}            # (gid, version, name) -> JPEG bytes
        self.menu_actions = {}           # menu item id -> function (the last opened menu)
        self.discord = DiscordPresence()
        self.session_start = {}          # gid -> when the game started running (for Discord's timer)
        self.discord_images = {}         # gid -> cover URL Discord can show
        self.opened_at = time.time()     # Discord shows how long the launcher has been open
        self.free = []                   # Epic's free games right now / next (epic_free.py)
        self.groups = {}                 # card id -> ids of the same game on other stores (merged cards)
        self.prev_running = set()        # to notice when a game closes (cloud saves upload then)
        self.syncing = {}                # gid -> "Downloading saves…" while Legendary syncs them
        self.sizing = False              # measuring games' sizes on disk (disksize.py)

        bridge.loop = self.loop
        bridge.cover_source = self.cover_bytes
        for name in ("scan", "add_custom", "epic_sign_in", "cover_click", "card_action", "control_click",
                     "play", "install_game", "menu_pick", "open_store", "prefer", "install_setup", "add_roms"):
            bridge.api(name, getattr(self, name))
        for name in ("menu", "setup_defaults", "browse_setup", "browse_folder"):
            bridge.api(name, getattr(self, name), wait=True)
        self.setups = {}                 # game name -> "Setup is running…" while its installer is open
        self.updating = None             # while updating: {version, stage: download/install, progress}
        self.declined_updates = set()
        bridge.api("check_update_now", lambda: self.check_update(by_hand=True))
        bridge.api("bg_list", backgrounds.listing, wait=True)
        bridge.api("bg_add", self.bg_add)
        bridge.api("bg_remove", self.bg_remove, wait=True)
        # the music player (spotify.py): its news goes to the page as "spotify" events
        self.spotify = Spotify(self.music_changed)
        self.tray_song = None
        bridge.api("spotify_state", self.spotify.snapshot, direct=True)
        bridge.api("spotify_cmd", self.spotify.command, direct=True)
        bridge.api("spotify_playlists", self.spotify.playlists, direct=True)
        bridge.api("spotify_search", self.spotify.search, direct=True)
        bridge.api("spotify_account", self.spotify_account, direct=True)
        bridge.api("spotify_open", lambda: start_hidden() or open_uri("spotify:"))  # (minimized when it isn't open yet)
        bridge.api("spotify_link", lambda which: open_uri({
            "download": "https://www.spotify.com/download/", "spicetify": "https://spicetify.app/"}[which]))
        bridge.api("spotify_setup", self.spotify_setup)
        bridge.api("spotify_player", self.spotify_player, direct=True)
        # the window is its own process (window.py): closing it frees the web engine's memory
        self.url = None
        self.win_proc = None
        self.win_lock = threading.Lock()
        self.win_crashes = []            # when the window process died (it's reopened, a few times)
        self.auto_closed = False         # closed while a game ran (no tray): it opens again when the game ends
        self.quitting = False
        self.quit_event = threading.Event()
        self.tray = None                 # Windows' tray icon (background.py)
        self.told_tray = False
        bridge.need_window = lambda: self.open_window(reopen=True)
        bridge.api("show_window", self.open_window)  # (the launcher was started again)
        bridge.api("quit_app", self.quit)
        bridge.api("store_closed", self.store_closed)
        bridge.api("window_memory", lambda level: bridge.window_call("memory", wait=False, level=level))

    def run(self):
        """Starts everything and opens the window. Returns when the launcher quits (from the tray, or by
        closing the window when there's no tray and no game running)."""
        crashlog.setup()
        for t in (self.tracker, self.covers, self.steam_progress, self.discord, self.spotify):
            t.start()
        self.loop.start()
        self.loop.call(self.start)
        self.url = bridge.serve()
        remember_instance(self.url)
        self.tray = make_tray(self.open_window, lambda: self.loop.call_soon(self.quit), self.spotify)
        self.open_window()
        if self.tray:
            try:
                self.tray.run()  # (until quit() stops it)
            except Exception:
                crashlog.error("tray icon")
                self.tray = None
        self.quit_event.wait()
        self.loop.stop()

    # ---------- the window (window.py, its own process)
    def open_window(self, reopen=False):
        """Opens the window, or brings it to the front if it's open. reopen: skip the intro."""
        with self.win_lock:
            if self.quitting or not self.url:
                return
            self.auto_closed = False
            if self.win_proc and self.win_proc.poll() is None:
                bridge.window_call("focus", wait=False)
                return
            bridge.window_opened()
            try:
                proc = self.win_proc = start_window(self.url + ("&reopen=1" if reopen else ""))
            except Exception:
                crashlog.error("opening the window")
                bridge.window_gone()
                return
        threading.Thread(target=lambda: (proc.wait(), self.loop.call_soon(self.window_closed, proc)),
                         daemon=True, name="window-watch").start()

    def window_closed(self, proc):
        with self.win_lock:
            if proc is not self.win_proc:
                return
            self.win_proc = None
            bridge.window_gone()
        if self.quitting or self.auto_closed:
            return
        if proc.returncode not in (0, None, 120):  # it died (not closed by you): open it again, a few times
            # (120: Python couldn't flush a console that a windowed .exe doesn't have: a normal close)
            crashlog.log(f"window process ended unexpectedly (code {proc.returncode})")
            now = time.time()
            self.win_crashes = [t for t in self.win_crashes if now - t < 120] + [now]
            if len(self.win_crashes) <= 3:
                return self.open_window(reopen=True)
        if self.tray and bridge.page_settings.get("ml-tray") != "off":  # keeps running in the tray
            if not self.told_tray:
                self.told_tray = True
                try:
                    self.tray.notify("Still running in the tray: playtime, Discord and music keep working. "
                                     "Right-click the icon to quit.", APP_NAME)
                except Exception:
                    pass
            return
        if self.tracker.running:  # a game is running: keep tracking it, and come back when it closes
            self.auto_closed = True
            return
        self.quit()

    def quit(self):
        """Closes the window and the launcher (downloads pause; Resume continues them next time)."""
        if self.quitting:
            return
        with self.win_lock:
            self.quitting = True
            proc = self.win_proc
        if proc and proc.poll() is None:
            bridge.window_call("close", wait=False)
            try:
                proc.wait(8)
            except subprocess.TimeoutExpired:
                proc.kill()
        self.on_close()
        forget_instance()
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.quit_event.set()

    def music_changed(self, state):
        """Spotify's news: to the page, and to the tray icon (its menu and hover text show the song)."""
        bridge.emit("spotify", state=state)
        t = state.get("track") or {}
        key = (t.get("title"), t.get("artist"), state.get("playing"))
        if self.tray and key != self.tray_song:
            self.tray_song = key
            try:
                line = song_line(state.get("track"), 100)
                self.tray.title = APP_NAME + (f"\n{line}" if line else "")
                self.tray.update_menu()
            except Exception:
                pass

    def store_closed(self):
        self.epic_sync(True)  # a game claimed in the store window shows up in the library
        self.load_free_games_once()

    def start(self):
        self.refresh_riot_covers()
        self.restore_paused_jobs()
        try:
            self.sync_installs()
        except Exception:
            pass
        self.refresh()
        self.after(2000, self.tick)
        self.after(200, self.poll)
        self.after(30000, self.watch_installs)
        self.epic_sync(check_updates=True)
        self.load_steam_library()
        self.load_free_games()
        self.load_steam_playtime()
        self.after(15000, self.load_epic_playtime)
        self.after(10000, self.check_update)
        self.after(60000, self.measure_sizes)

    # ---------- what the page shows
    @staticmethod
    def is_visible(g):
        return g.get("kind") in (None, "game", "unknown")

    def library_games(self):
        """The games shown in the library. A Rockstar game that isn't installed is left out when
        you also own it on another store (e.g. GTA V on Steam), so it isn't listed twice."""
        games = [g for g in self.store.games if self.is_visible(g)]
        others = [norm_name(g["name"]) for g in games if g["source"] in ("epic", "steam")]
        return [g for g in games if g["source"] != "rockstar" or g.get("installed", True)
                or not any(o.startswith(norm_name(g["name"])) for o in others)]

    def refresh(self):
        """Sends the library to the page (only if something changed). The page itself filters,
        searches and sorts, so this is cheap."""
        games = self.library_games()
        running = self.tracker.running
        order = {g["id"]: i for i, g in enumerate(self.store.games)}  # (games added before dates were saved)
        cards, downloads, total_speed = [], [], 0
        self.groups = {}
        for members in self.merged(games):
            g = self.pick_primary(members, running)
            v = self.card_view(g, g["id"] in running)
            playtime = sum(m.get("playtime", 0) for m in members)
            status = next((m["status"] for m in [g] + members if m.get("status")), None)
            last = max((m.get("last_played") or 0) for m in members)
            v.update(id=g["id"], source=g["source"], sources=sorted({m["source"] for m in members}),
                     installed=any(m.get("installed", True) for m in members),
                     running=g["id"] in running, lastPlayed=last, playtime=playtime,
                     size=sum(m.get("size", 0) for m in members if m.get("installed", True)), status=status,
                     added=max(m.get("added") or order.get(m["id"], 0) for m in members),
                     cover=f"/cover/{g['id']}?v={self.cover_ver.get(g['id'], 0)}")
            if len(members) > 1:
                self.groups[g["id"]] = [m["id"] for m in members]
                v["alts"] = [dict(id=m["id"], source=m["source"], installed=m.get("installed", True)) for m in members]
                v["preferred"] = any(m.get("preferred") for m in members)
                if g["id"] not in running and not self.game_status(g):  # the "played" line covers every store
                    v["meta"] = f"{fmt_time(playtime)} played · {fmt_ago(last)}" if last else "Not played yet"
            if g["id"] in self.syncing:
                v.update(meta=self.syncing[g["id"]], metaColor="cyan")
            cards.append(v)
            for m in members:  # the Downloads page
                speed = self.download_speed(m)
                mv = v if m is g else self.card_view(m, False)
                if mv["bar"] is not None and m["id"] not in self.uninstalling:
                    downloads.append(dict(id=m["id"], name=m["name"], source=m["source"], label=mv["meta"],
                                          detail=mv["action"], bar=mv["bar"], controls=mv["controls"], speed=speed,
                                          cover=f"/cover/{m['id']}?v={self.cover_ver.get(m['id'], 0)}"))
                    total_speed += speed
        for name, s in self.setups.items():  # games installing from their own setup file
            p = s.get("progress")
            if s.get("wizard"):
                label, detail, bar = "Setup window open", "Finish the setup in its own window", "busy"
            elif not p or not p.written:
                label, detail, bar = "Starting setup…", "If Windows asks for admin rights, click Yes", "busy"
            else:
                eta = p.eta()
                label = f"Installing {p.fraction() * 100:.0f}%"
                detail = " · ".join(x for x in (
                    f"{fmt_size(p.written)} of {'' if p.exact else '~'}{fmt_size(p.total)}",
                    f"{fmt_size(p.speed)}/s" if p.speed > 1024 else "", fmt_eta(eta) if eta else "") if x)
                bar = p.fraction()
            if s.get("cancelling"):
                label, bar = "Cancelling…", "busy"
            speed = int(p.speed) if p and not s.get("wizard") else 0
            downloads.append(dict(id="setup:" + name, name=name, source="custom", label=label, detail=detail,
                                  bar=bar, speed=speed, cover=None,
                                  controls=[] if s.get("wizard") or s.get("cancelling") else [["✕ Cancel", "cancel"]]))
            total_speed += speed
        if self.legendary_ok:
            epic = dict(text=f"Signed in as {self.epic_account}" if self.epic_account else "Not signed in",
                        signIn=not self.epic_account)
        else:
            epic = dict(text="Run  pip install legendary-gl  to update Epic games here", signIn=False)
        # a free game is owned if your library has the same Epic game ID (namespace), or the same name
        # without its edition ("Skull and Bones Deluxe Edition" = "Skull and Bones")
        epic_games = [g for g in games if g["source"] == "epic"]
        own_ns = {namespace_of(g.get("launch")) for g in epic_games} - {""}
        own_names = {norm_name(base_title(g["name"])) for g in epic_games}
        free = [dict(f, owned=(f.get("namespace") in own_ns) or norm_name(base_title(f["title"])) in own_names)
                for f in self.free]
        bridge.set_state(dict(
            free=free, games=cards, epic=epic, downloads=downloads, downloadSpeed=fmt_size(total_speed) + "/s", status=list(self.library_status.values()), discord=self.discord.status,
            total=fmt_time(sum(g.get("playtime", 0) for g in games)),
            installedCount=sum(1 for g in games if g.get("installed", True)),
            version=VERSION, canUpdate=updater.can_update(), updating=self.updating,
            tray=bool(self.tray)))

    def card_view(self, g, running):
        """What a game's card should show right now."""
        pt = g.get("playtime", 0)
        st = None if running else self.game_status(g)
        view = dict(name=g["name"], bar=None, dim=False, controls=[], clickable=True,
                    metaColor="muted", action="", actionColor="cyan",  # no "Play" line: click the cover
                    icon=self.cover_action(g, running, st)[1])
        if running:
            view.update(meta="●  Playing now", metaColor="green", action=f"{fmt_time(pt)} played",
                        actionColor="muted", clickable=False)
        elif st:
            clickable = bool(st["action"])
            view.update(meta=st["label"], metaColor="muted" if st["label"] == "Not installed" else "accent",
                        action=st["detail"], actionColor="text" if clickable else "muted",
                        clickable=clickable, bar=st["bar"], dim=st["dim"],
                        controls=[list(c) for c in st.get("controls") or ()])
        elif g.get("last_played"):
            view["meta"] = f"{fmt_time(pt)} played · {fmt_ago(g['last_played'])}"
        else:
            view["meta"] = "Not played yet"
        return view

    @staticmethod
    def merged(games):
        """Groups the same game owned on different stores (Steam + Epic, ...) into one card.
        Games are the same when their names match without edition words; only one per store."""
        groups, out = {}, []
        for g in games:
            if g["source"] in ("epic", "steam", "rockstar"):
                key = norm_name(base_title(g["name"]))
                group = groups.get(key)
                if key and group is not None and all(m["source"] != g["source"] for m in group):
                    group.append(g)
                    continue
                if key and group is None:
                    groups[key] = [g]
                    out.append(groups[key])
                    continue
            out.append([g])
        return out

    def pick_primary(self, members, running):
        """Which store's version a merged card shows and plays: the running one, then one that's
        downloading, then the one you chose, then the installed one you played last."""
        if len(members) == 1:
            return members[0]
        def score(m):
            st = None if m["id"] in running else self.game_status(m)
            return (m["id"] in running, bool(st and st["bar"] is not None), bool(m.get("preferred")),
                    m.get("installed", True), m.get("last_played") or 0, m.get("playtime", 0))
        return max(members, key=score)

    def prefer(self, gid):
        """Always play a merged game on this store (gid), without asking."""
        group = next((ids for ids in self.groups.values() if gid in ids), [gid])
        for i in group:
            g = self.store.get(i)
            if g:
                g["preferred"] = i == gid
        self.store.save()
        self.refresh()

    def forget_preference(self, gid):
        for i in self.groups.get(gid, [gid]):
            g = self.store.get(i)
            if g:
                g.pop("preferred", None)
        self.store.save()
        self.refresh()

    def download_speed(self, g):
        """Bytes per second this game is downloading at right now (0 if it isn't)."""
        if g["source"] == "epic":
            job = self.jobs.get(g.get("source_id"))
            return (job.speed or 0) if job and job.is_alive() and job.state == "downloading" else 0
        if g["source"] == "steam":
            p = self.steam_progress.progress.get(g.get("source_id"))
            return p["speed"] if p and p["running"] and p["phase"] == "Downloading" else 0
        return 0

    # ---------- Steam playtime
    # ---------- your own background videos and pictures (backgrounds.py)
    def bg_add(self):
        path = filedialog.askopenfilename(title="Pick a video or picture for the background",
                                          filetypes=backgrounds.FILE_TYPES)
        if not path:
            return
        try:
            big = os.path.getsize(path) > 50 * 1024 * 1024
        except OSError:
            big = False
        if backgrounds.needs_converting(path):
            bridge.emit("toast", text="Converting the video to WebM so Linux can play it… (about as long as the video)")
        elif big:
            bridge.emit("toast", text="Adding the video… (it's big, this takes a moment)")

        def work():
            try:
                file = backgrounds.add(path)
            except Exception as e:
                crashlog.log(f"adding background failed: {e}")
                bridge.emit("toast", text=f"Couldn't add it: {e}")
                return
            bridge.emit("backgrounds", list=backgrounds.listing(), pick=file)
        threading.Thread(target=work, daemon=True).start()

    def bg_remove(self, file):
        try:
            backgrounds.remove(file)
        except OSError as e:
            bridge.emit("toast", text=f"Couldn't remove it: {e}")
        return backgrounds.listing()

    def measure_sizes(self):
        """Measures how much space installed games take, one at a time in the background (and again every
        hour, for new installs). Stops while a game runs, so the disk is free for the game."""
        self.after(3600 * 1000, self.measure_sizes)
        if self.sizing:
            return
        todo = [dict(g) for g in self.store.games if self.is_visible(g) and disksize.needs_measuring(g)]
        if not todo:
            return
        self.sizing = True

        def busy():
            return bool(self.tracker.running) or self.quitting

        def work():
            try:
                for g in todo:
                    if busy():
                        break
                    r = disksize.measure(g, busy)
                    if r:
                        self.inbox.put(("size", g["id"], *r))
            except Exception as e:
                crashlog.log(f"measuring sizes failed: {e}")
            finally:
                self.sizing = False
        threading.Thread(target=work, daemon=True).start()

    def load_steam_playtime(self):
        """Reads Steam's own playtime records in the background, and again every 10 minutes."""
        threading.Thread(target=lambda: self.inbox.put(("steam_playtime", steam_playtimes())), daemon=True).start()
        self.after(10 * 60 * 1000, self.load_steam_playtime)

    # ---------- updates from GitHub (only installed copies, never the source files)
    def check_update(self, by_hand=False):
        """Asks GitHub for a newer release now (and again every 6 hours)."""
        if not by_hand:
            self.after(6 * 3600 * 1000, self.check_update)
        if self.updating or not updater.can_update():
            if by_hand:
                bridge.emit("toast", text="This copy runs from its source files, so it doesn't update itself."
                            if not updater.can_update() else "Already updating…")
            return

        def work():
            try:
                info = updater.check()
            except Exception as e:
                crashlog.log(f"update check failed: {e}")
                info = None
            self.inbox.put(("update", info, by_hand))
        threading.Thread(target=work, daemon=True).start()

    def offer_update(self, info, by_hand=False):
        if not info:
            if by_hand:
                bridge.emit("toast", text=f"✓ You have the newest version ({VERSION})")
            return
        if info["version"] in self.declined_updates and not by_hand:
            return
        if self.tracker.running and not by_hand:  # not in the middle of a game: asks again in 10 minutes
            self.after(10 * 60 * 1000, lambda: self.offer_update(info))
            return
        if not messagebox.askyesno(APP_NAME, f"Version {info['version']} of {APP_NAME} is out (you have {VERSION}).\n\n"
                                   "Update now? The launcher downloads and installs it, then opens again. "
                                   "Your library and settings stay."):
            self.declined_updates.add(info["version"])  # (asks again next start)
            return
        self.set_update(version=info["version"], stage="download", progress=0)
        shown = [0]

        def progress(p):  # (from the download thread; the page's update screen shows it)
            if p - shown[0] >= 0.01:
                shown[0] = p
                self.set_update(version=info["version"], stage="download", progress=round(p, 3))

        def work():
            try:
                path, error = updater.download(info, progress), None
            except Exception as e:
                path, error = None, str(e)
            self.inbox.put(("update_ready", info, path, error))
        threading.Thread(target=work, daemon=True).start()

    def set_update(self, **u):
        """The update screen on the page: shown while u is set, hidden with set_update()."""
        self.updating = u or None
        bridge.emit("update", info=self.updating)

    def install_update(self, info, path, error):
        if error:
            self.set_update()
            crashlog.log(f"update download failed: {error}")
            messagebox.showerror(APP_NAME, f"The update couldn't be downloaded:\n{error}")
            return
        try:  # the installer runs once the launcher has closed; its own little window shows it
            updater.apply(path, info["version"])
        except Exception as e:
            self.set_update()
            crashlog.error("starting the update")
            messagebox.showerror(APP_NAME, f"The update couldn't start:\n{e}")
            return
        crashlog.log(f"updating to {info['version']}: closing for the installer")
        self.set_update(version=info["version"], stage="install")
        self.after(1500, self.quit)

    def load_epic_playtime(self):
        """Reads Epic's own playtime records (through Legendary's sign-in) now and every 30 minutes."""
        if not self.legendary_ok:  # (needs Legendary, signed in to Epic)
            return
        threading.Thread(target=lambda: self.inbox.put(("epic_playtime", legendary_playtimes())), daemon=True).start()
        self.after(30 * 60 * 1000, self.load_epic_playtime)

    def apply_epic_playtime(self, times):
        """Like Steam: Epic counts sessions started through it, so the higher number is right."""
        if not times:
            return False
        added = 0
        with self.store.lock:
            for g in self.store.games:
                if g["source"] != "epic" or g.get("source_id") not in times:
                    continue
                secs = times[g["source_id"]]
                if secs > g.get("playtime", 0) + 59:
                    added += secs - g.get("playtime", 0)
                    g["playtime"] = secs
        if added:
            self.store.save()
            if added >= 3600:
                bridge.emit("toast", text=f"⏱ Imported {fmt_time(added)} of playtime from Epic")
        return bool(added)

    def apply_steam_playtime(self, times):
        """Steam counts every session started through it (from here too), so the higher number of the
        two is right: nothing is counted twice. Returns True if anything changed."""
        changed = False
        with self.store.lock:
            for g in self.store.games:
                if g["source"] != "steam" or g.get("source_id") not in times:
                    continue
                secs, last = times[g["source_id"]]
                if secs > g.get("playtime", 0) + 59:
                    g["playtime"] = secs
                    changed = True
                if last and last > (g.get("last_played") or 0) + 60:
                    g["last_played"] = last
                    changed = True
        if changed:
            self.store.save()
        return changed

    # ---------- Epic cloud saves (games this launcher installed/updates with Legendary)
    def sync_saves(self, gid, direction="both", then=None):
        """Syncs a game's saves with Epic's cloud. direction: "download" (before playing), "upload"
        (after playing) or "both" (newer wins). then() runs on the launcher afterwards (e.g. starts the game)."""
        g = self.store.get(gid)
        if not g:
            return
        self.syncing[gid] = {"download": "☁  Downloading saves…", "upload": "☁  Uploading saves…"}.get(direction, "☁  Syncing saves…")
        self.refresh()
        # -y: no questions · --accept-path: use the save folder Legendary works out from Epic's game info
        args = ["sync-saves", g["source_id"], "-y", "--accept-path"]
        if direction == "download":
            args.append("--skip-upload")
        elif direction == "upload":
            args.append("--skip-download")

        def work():
            try:
                code, out, err = legendary_run(*args, timeout=300)
                text = out + err
                if 'Checking "' not in text:  # Legendary only checks games that have Epic cloud saves
                    note = f"{g['name']} doesn't use Epic cloud saves." if direction == "both" else ""
                elif "Uploading local savegame" in text:
                    note = f"☁  Saves uploaded to Epic: {g['name']}"
                elif "Downloading remote savegame" in text:
                    note = f"☁  Newer saves downloaded from Epic: {g['name']}"
                elif "unprocessed variables" in text or code != 0:
                    note = f"☁  Couldn't sync saves for {g['name']}."
                else:  # up to date, or no saves yet
                    note = f"☁  Saves already up to date: {g['name']}" if direction == "both" else ""
            except Exception:
                note = f"☁  Couldn't sync saves for {g['name']}."
            self.inbox.put(("synced", gid, note))
            if then:
                self.loop.call_soon(then)

        threading.Thread(target=work, daemon=True).start()

    def cover_bytes(self, gid, scale=2.0):
        """The cover the page asks for (runs on the web server's thread). Starts downloading it
        if it's missing; until then it's a placeholder with the game's name."""
        if gid.startswith("spotify-local"):  # the song's cover from Windows' media controls
            return self.spotify.cover_bytes()
        g = self.store.get(gid)
        if not g:
            return None
        exists = os.path.exists(cover_path(gid))
        if not exists and gid not in self.cover_failed:
            self.loop.call_soon(self.covers.request, g)
        scale = min(2.0, max(1.0, round(scale * 4) / 4))  # (1, 1.25, 1.5, 1.75 or 2x the card's size)
        key = (gid, self.cover_ver.get(gid, 0), exists, g["name"], scale)
        if key not in self.cover_cache:
            if len(self.cover_cache) > 250:  # (cover pictures kept ready in memory)
                self.cover_cache.clear()
            self.cover_cache[key] = cover_jpeg(g, scale)
        return self.cover_cache[key]

    def borrow_cover(self, g):
        """(runs on the cover thread) The cover file of the same game from another store, or of the
        main game when g is a playtest/demo. None if there's none yet."""
        want = {norm_name(base_title(main_title(g["name"]))), norm_name(main_title(g["name"]))}
        for other in list(self.store.games):
            if other["id"] == g["id"] or other["source"] == "riot":
                continue
            if norm_name(base_title(other["name"])) in want or norm_name(other["name"]) in want:
                path = cover_path(other["id"])
                if os.path.exists(path):
                    return path
        return None

    def refresh_riot_covers(self):
        """Once: Riot covers made from icons get another chance (now they can come from Epic/Steam)."""
        mark = os.path.join(COVER_DIR, ".riot-covers-v2")
        if os.path.exists(mark):
            return
        for g in self.store.games:
            if g["source"] == "riot":
                try:
                    os.remove(cover_path(g["id"]))
                except OSError:
                    pass
        try:
            os.makedirs(COVER_DIR, exist_ok=True)
            open(mark, "w").close()
        except OSError:
            pass

    def bump_cover(self, gid):
        """The cover changed: the page loads it again."""
        self.cover_ver[gid] = self.cover_ver.get(gid, 0) + 1
        self.refresh()

    # ---------- background work: results arrive here, on the window's thread
    def poll(self):
        try:
            while True:
                gid, path = self.covers.results.get_nowait()
                self.covers.pending.discard(gid)
                if path:
                    self.bump_cover(gid)
                else:
                    self.cover_failed.add(gid)
        except queue.Empty:
            pass
        changed = sized = False
        status = dict(self.library_status)
        try:
            while True:
                msg = self.inbox.get_nowait()
                if msg[0] == "status":
                    self.library_status[msg[1]] = msg[2]
                elif msg[0] == "epic":
                    changed |= self.apply_epic_results(*msg[1:])
                elif msg[0] == "size":
                    g = self.store.get(msg[1])
                    if g:
                        g.update(size=msg[2], size_of=msg[3], size_at=int(time.time()))
                        sized = changed = True
                elif msg[0] == "steam_playtime":
                    changed = self.apply_steam_playtime(msg[1]) or changed
                elif msg[0] == "synced":
                    self.syncing.pop(msg[1], None)
                    if msg[2]:
                        bridge.emit("toast", text=msg[2])
                    changed = True
                elif msg[0] == "deleted_game":
                    self.finish_delete(*msg[1:])
                    changed = True
                elif msg[0] == "epic_playtime":
                    changed = self.apply_epic_playtime(msg[1]) or changed
                elif msg[0] == "update":
                    self.offer_update(*msg[1:])
                elif msg[0] == "update_ready":
                    self.install_update(*msg[1:])
                    changed = True
                elif msg[0] == "setup_tick":
                    changed = True
                elif msg[0] == "setup_done":
                    self.finish_setup(*msg[1:])
                    changed = True
                elif msg[0] == "free":
                    if msg[1] is not None:
                        self.free = msg[1]
                        changed = True
                elif msg[0] == "epic_owned":
                    self.library_status.pop("epic", None)
                    changed |= bool(msg[1] and self.store.add_games(msg[1]))
                elif msg[0] == "uninstalled":
                    changed |= self.finish_uninstall(*msg[1:])
                elif msg[0] == "steam_library":
                    self.library_status.pop("steam", None)
                    self.steam_loading = False
                    changed |= self.apply_steam_library(*msg[1:])
        except queue.Empty:
            pass
        if sized:
            self.store.save()
        if changed or status != self.library_status:
            self.refresh()
        self.after(200, self.poll)

    def tick(self):
        running = set(self.tracker.running)
        for gid in running - self.prev_running:  # in errors.log, so a crash can be matched to a game
            crashlog.log(f"game started: {(self.store.get(gid) or {}).get('name', gid)}")
            card = next((c for c, ids in self.groups.items() if gid in ids), gid)
            if self.status_of(card) == "want":  # you started something from your backlog: it's Playing now
                self.set_status(card, "playing")
                bridge.emit("toast", text=f"🎮 {(self.store.get(gid) or {}).get('name', 'The game')} moved to Playing")
        for gid in self.prev_running - running:
            crashlog.log(f"game closed: {(self.store.get(gid) or {}).get('name', gid)}")
        # closed during a game (no tray): the window comes back when the last game closes
        if not running and self.prev_running and self.auto_closed:
            self.open_window(reopen=True)
        for gid in self.prev_running - running:
            g = self.store.get(gid)
            if g and g["source"] == "epic" and g.get("managed") and self.legendary_ok \
                    and not (USES_HEROIC and heroic_available()):  # (Heroic uploads them itself)
                self.sync_saves(gid, "upload")
        self.prev_running = running
        self.check_jobs()
        self.refresh()
        self.update_discord()
        self.after(2000, self.tick)

    # ---------- Epic's free games
    def load_free_games(self):
        """Loads Epic's free games in the background, and again every 3 hours."""
        threading.Thread(target=lambda: self.inbox.put(("free", free_games())), daemon=True).start()
        self.after(3 * 3600 * 1000, self.load_free_games)

    def open_store(self, url):
        """Opens Epic's store page in a window of its own, to claim a free game there (Epic asks you to
        sign in the first time; it stays signed in). Closing it refreshes your Epic library."""
        bridge.window_call("store", wait=False, url=url)

    def load_free_games_once(self):
        threading.Thread(target=lambda: self.inbox.put(("free", free_games())), daemon=True).start()

    # ---------- Discord activity
    STORE_NAMES = {"epic": "Epic Games", "steam": "Steam", "riot": "Riot Games", "rockstar": "Rockstar"}

    def update_discord(self):
        """Shows the running game on your Discord profile (the one started most recently),
        or that you're browsing your library while no game is running."""
        running = self.tracker.running
        now = time.time()
        for gid in running:
            self.session_start.setdefault(gid, now)
        for gid in list(self.session_start):
            if gid not in running:
                del self.session_start[gid]
        games = [g for gid in running if (g := self.store.get(gid))]
        if not games:
            return self.discord.show(browsing_activity(self.opened_at, len(self.library_games())))
        g = max(games, key=lambda x: self.session_start[x["id"]])
        self.discord.show(activity_for(g, self.session_start[g["id"]], self.discord_image(g),
                                       self.STORE_NAMES.get(g["source"], ""), fmt_time(g.get("playtime", 0))))

    def discord_image(self, g):
        """A public link to the game's cover (Discord can't see covers on this PC);
        the logo uploaded to your Discord application (LOGO) if there's none."""
        gid = g["id"]
        if gid not in self.discord_images:
            url = LOGO
            sid = str(g.get("source_id", ""))
            if g["source"] == "steam" and sid.isdigit():
                url = f"https://cdn.cloudflare.steamstatic.com/steam/apps/{sid}/library_600x900.jpg"
            elif g["source"] == "epic":
                try:
                    url = next((u for u in epic_cover_urls(g) if u.startswith("https://")), LOGO)
                except Exception:
                    pass
            self.discord_images[gid] = url
        return self.discord_images[gid]

    # ---------- your Steam library (also tells which Steam apps aren't games)
    def load_steam_library(self):
        if not self.steam_loading:
            self.steam_loading = True
            threading.Thread(target=self._steam_library_worker, daemon=True).start()

    def _steam_library_worker(self):
        try:
            owned = steam_owned_appids()
        except Exception:
            owned = []
        with self.store.lock:
            unchecked = [g["source_id"] for g in self.store.games if g["source"] == "steam" and not g.get("kind")]
        ids = sorted(set(owned) | set(unchecked), key=int)
        details = load_steam_details(ids, on_progress=lambda n, total: self.inbox.put(
            ("status", "steam", f"Loading Steam library… {n}/{total}")))
        self.inbox.put(("steam_library", owned, details))

    def apply_steam_library(self, owned, details):
        """Sets the type of installed Steam apps (non-games get hidden) and adds the games you
        own but haven't installed. Returns True if anything changed."""
        changed = False
        with self.store.lock:
            known = set()
            for g in self.store.games:
                if g["source"] != "steam":
                    continue
                known.add(g["source_id"])
                if not g.get("kind") and g["source_id"] in details:
                    g["kind"] = details[g["source_id"]][0]
                    changed = True
        if changed:
            self.store.save()
        new = [dict(source="steam", source_id=a, name=details[a][1], installed=False, kind="game",
                    launch=f"steam://rungameid/{a}", install_dir="")
               for a in owned if a not in known and a in details
               and details[a][0] == "game" and details[a][1]]
        return bool(self.store.add_games(new)) or changed

    # ---------- keep installs/updates in sync without clicking Scan
    def watch_installs(self):
        try:
            if self.sync_installs():
                self.refresh()
        except Exception:
            pass
        self.after(30000, self.watch_installs)

    def sync_installs(self):
        """Scans every launcher for installed games; marks owned games installed / not installed."""
        epic, steam, riot, rockstar = scan_epic(), scan_steam(), scan_riot(), scan_rockstar()
        if not IS_WIN:  # Linux: Epic games installed with Legendary / Heroic
            epic += scan_legendary()
        # Rockstar also lists its games bought on Epic/Steam: keep those under Epic/Steam only
        taken = {os.path.normcase(g["install_dir"]) for g in epic + steam if g.get("install_dir")}
        rockstar = [g for g in rockstar if os.path.normcase(g["install_dir"]) not in taken]
        added = self.store.add_games(epic + steam + riot + rockstar)
        with self.store.lock:
            managed = {g.get("source_id") for g in self.store.games
                       if g["source"] == "epic" and g.get("managed")}
        changed = self.store.sync_installed("epic", epic, also_installed=managed)
        changed |= self.store.sync_installed("steam", steam)
        changed |= self.store.sync_installed("riot", riot)
        changed |= self.store.sync_installed("rockstar", rockstar)
        if added:
            self.load_steam_library()  # new Steam installs: check whether they're games
        return bool(added) or changed

    # ---------- Epic account + updates through Legendary
    def epic_sync(self, check_updates=False):
        if self.legendary_ok:
            threading.Thread(target=self._epic_sync_worker, args=(check_updates,), daemon=True).start()
        self.set_epic_ui()

    def _epic_sync_worker(self, check_updates):
        acc = legendary_account()
        try:
            installed = legendary_installed(check_updates=bool(acc) and check_updates)
        except Exception:
            installed = None
        self.inbox.put(("epic", acc, installed))
        if acc and check_updates:
            # your whole Epic library, so games you own but haven't installed show up too
            self.inbox.put(("status", "epic", "Loading Epic library…"))
            try:
                owned = legendary_owned()
            except Exception:
                owned = None
            self.inbox.put(("epic_owned", owned))

    def apply_epic_results(self, acc, installed):
        """Returns True if any game changed."""
        self.epic_account = acc
        self.set_epic_ui()
        if installed is None:
            return False
        changed = False
        with self.store.lock:
            for g in self.store.games:
                if g["source"] != "epic":
                    continue
                info = installed.get(g.get("source_id"))
                managed, update = bool(info), bool(info and info["update"])
                if g.get("managed") != managed or g.get("update_available") != update:
                    g["managed"], g["update_available"] = managed, update
                    changed = True
                if info and info.get("path"):
                    if not g.get("installed", True) or g.get("install_dir") != info["path"]:
                        g["installed"], g["install_dir"] = True, info["path"]
                        changed = True
        if changed:
            self.store.save()
        return changed

    def set_epic_ui(self):
        self.refresh()

    def epic_sign_in(self):
        if not self.legendary_ok:
            messagebox.showinfo(APP_NAME, f"First run this in a terminal, then restart {APP_NAME}:\n\n"
                                          "pip install legendary-gl" + ("" if IS_WIN else
                                          "\n\n(Or install Heroic Games Launcher and sign in to Epic there: "
                                          f"{APP_NAME} uses Heroic's sign-in and games.)"))
            return
        messagebox.showinfo(
            APP_NAME,
            "A Legendary window will open and your browser will show Epic's login page.\n\n"
            "1. Sign in to Epic in the browser.\n"
            "2. The page then shows some text with an \"authorizationCode\" value.\n"
            "3. Copy that value into the Legendary window and press Enter.\n\n"
            f"{APP_NAME} never sees your password or the code.")
        try:
            if IS_WIN:
                subprocess.Popen(legendary_cmd("auth"), creationflags=NEW_CONSOLE)
            else:  # Linux: Legendary asks for the code in a terminal window
                run_in_terminal(legendary_cmd("auth"))
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't start Legendary:\n{e}")
            return
        self.login_polls = 60  # check for 5 minutes
        self.after(5000, self.poll_login)

    def poll_login(self):
        if self.epic_account or self.login_polls <= 0:
            return
        self.login_polls -= 1
        self.epic_sync(check_updates=True)
        self.after(5000, self.poll_login)

    @staticmethod
    def epic_launcher_running():
        for p in psutil.process_iter(["name"]):
            if (p.info.get("name") or "").lower() == "epicgameslauncher.exe":
                return True
        return False

    def start_epic_update(self, gid, repair=False):
        g = self.store.get(gid)
        if not g or g["source"] != "epic":
            return
        if not self.legendary_ok or not self.epic_account:
            if messagebox.askyesno(APP_NAME, "To update Epic games here, sign in to your Epic account "
                                             "first.\n\nSign in now?"):
                self.epic_sign_in()
            return
        app = g["source_id"]
        job = self.jobs.get(app)
        if job and job.is_alive():
            return
        if job and job.state == "paused":
            self.resume_job(gid)
            return
        if self.epic_launcher_running():
            messagebox.showwarning(
                APP_NAME, "Please close the Epic Games Launcher first (right-click its icon next to "
                          "the clock → Exit), so it doesn't update the same files at the same time.\n\n"
                          "Then click Update again.")
            return
        if not g.get("managed"):
            if not messagebox.askyesno(
                    APP_NAME, f"{APP_NAME} will take over updates for {g['name']}.\n\n"
                              "It first checks every game file (this can take a few minutes for big "
                              "games), then downloads only what's missing. Epic's half-done update "
                              "is reused.\n\nStart?"):
                return
        job = EpicUpdateJob(app, g["install_dir"], managed=bool(g.get("managed")), repair=repair)
        self.jobs[app] = job
        job.start()
        self.refresh()

    def check_jobs(self):
        for app, job in list(self.jobs.items()):
            if job.is_alive():
                continue
            if job.state == "paused":  # stays on the card until you resume or cancel
                g = self.epic_game(app)
                if g and job.args and not g.get("paused_job"):
                    self.remember_paused(app, job)
                continue
            del self.jobs[app]
            g = self.epic_game(app)
            if g:
                with self.store.lock:
                    g["managed"] = g.get("managed") or job.managed or job.state == "done"
                    if job.state == "done":
                        g["update_available"] = False
                        if job.kind == "install":
                            g["installed"], g["managed"] = True, True
                    g.pop("paused_job", None)
                self.store.save()
            name = g["name"] if g else app
            doing = "Installing" if job.kind == "install" else "Updating"
            if job.state == "failed":
                messagebox.showerror(APP_NAME, f"{doing} {name} failed:\n\n{job.error}")
            elif job.state == "done":
                messagebox.showinfo(APP_NAME, f"{name} is installed." if job.kind == "install"
                                    else f"{name} is up to date.")
            self.epic_sync(check_updates=False)
            self.refresh()

    def game_status(self, g):
        """What to show under a card while something is happening. None = nothing special.
        "controls" are the small clickable buttons under it, e.g. Pause / Cancel."""
        if g["id"] in self.uninstalling:
            return dict(label="Uninstalling…", detail="Deleting the game's files", bar="busy",
                        action=None, dim=True)
        if g["source"] == "epic":
            job = self.jobs.get(g.get("source_id"))
            doing = "Installing" if job and job.kind == "install" else "Updating"
            if job and job.state == "paused" and not job.is_alive():
                pct = job.percent or 0.0
                return dict(label=f"Paused at {pct:.0f}%", detail=f"{doing} paused", bar=pct / 100,
                            action=None, dim=True, controls=(("▶ Resume", "resume"), ("✕ Cancel", "cancel")))
            if job and job.is_alive():
                ctrl = (("⏸ Pause", "pause"), ("✕ Cancel", "cancel"))
                if job.state in ("starting", "importing"):
                    return dict(label="Preparing…", detail="Linking game with Legendary",
                                bar="busy", action=None, dim=True, controls=ctrl)
                pct = job.percent or 0.0
                if job.state == "verifying":
                    return dict(label=f"Checking files {pct:.0f}%", detail="Before downloading",
                                bar=pct / 100, action=None, dim=True, controls=ctrl)
                detail = f"↓ {fmt_size(job.speed)}/s"
                if job.eta:
                    detail += f" · {fmt_eta(job.eta)}"
                return dict(label=f"{doing} {pct:.0f}%", detail=detail, bar=pct / 100,
                            action=None, dim=True, controls=ctrl)
            if not g.get("installed", True):
                if g.get("third_party"):
                    return dict(label="Not installed", detail=f"⬇  Install in Epic ({g['third_party']})",
                                bar=None, action="install", dim=False)
                return dict(label="Not installed", detail="⬇  Install", bar=None, action="install", dim=False)
            if g.get("updating") and not g.get("managed"):
                return dict(label="Updating in Epic…", detail="⟳  Update here instead",
                            bar="busy", action="takeover", dim=True)
            if g.get("managed") and g.get("update_available"):
                return dict(label="Update available", detail="⟳  Update now",
                            bar=None, action="update", dim=False)
        elif g["source"] == "steam":
            p = self.steam_progress.progress.get(g.get("source_id"))
            # Steam lets other programs cancel a new install (by uninstalling it) and resume a paused
            # download (by asking to launch the game), but not pause one: that opens Steam's Downloads page
            steam_btn = ("Pause in Steam", "steam_downloads") if p and p["running"] else ("▶ Resume", "steam_resume")
            ctrl = ((("✕ Cancel", "steam_cancel"), steam_btn) if p and p["first_install"] else (steam_btn,))
            if p and p["percent"] is None:
                return dict(label="Installing…", detail="Almost done", bar="busy", action=None,
                            dim=True, controls=ctrl)
            if p:
                label = f"{p['phase']} {p['percent']:.0f}%" if p["running"] else f"Paused at {p['percent']:.0f}%"
                if p["speed"] >= 1024 and p["phase"] == "Downloading":
                    detail = f"↓ {fmt_size(p['speed'])}/s · {fmt_size(p['total'] - p['done'])} left"
                else:
                    detail = f"{fmt_size(p['done'])} of {fmt_size(p['total'])}"
                return dict(label=label, detail=detail, bar=p["percent"] / 100, action=None, dim=True,
                            controls=ctrl, paused=not p["running"])
            if not g.get("installed", True):
                return dict(label="Not installed", detail="⬇  Install", bar=None, action="install", dim=False)
        elif not g.get("installed", True):  # Riot / Rockstar games you've had but aren't installed
            return dict(label="Not installed", detail="⬇  Install", bar=None, action="install", dim=False)
        return None

    def cover_action(self, g, running, st):
        """What clicking a game's cover does, and the icon shown on hover: (action, icon)."""
        if running:
            return None, None
        job = self.jobs.get(g.get("source_id")) if g["source"] == "epic" else None
        if job and job.is_alive():
            return "pause", "pause"
        if job and job.state == "paused":
            return "resume", "play"
        if st and st["action"] in ("install", "update", "takeover"):
            return st["action"], "download"
        if st and st.get("paused") is not None:  # Steam download
            return ("steam_resume", "play") if st["paused"] else ("steam_downloads", "pause")
        if st and st["dim"]:  # busy (uninstalling, ...): nothing to click
            return None, None
        return "play", "play"

    def cover_click(self, gid):
        """Clicking a cover: play, or start / pause / resume a download (like Epic's library)."""
        g = self.store.get(gid)
        if not g:
            return
        running = gid in self.tracker.running
        action = self.cover_action(g, running, None if running else self.game_status(g))[0]
        if action == "pause":
            self.pause_job(gid)
        elif action == "resume":
            self.resume_job(gid)
        elif action in ("update", "takeover"):
            self.start_epic_update(gid)
        elif action == "install":
            self.install_game(gid)
        elif action in ("steam_downloads", "steam_resume"):
            self.control_click(gid, action)
        elif action == "play":
            self.play(gid)
        self.refresh()

    def card_action(self, gid):
        """The text line under a card was clicked (Play / Install / Update now / ...)."""
        g = self.store.get(gid)
        st = self.game_status(g) if g and gid not in self.tracker.running else None
        key = st["action"] if st else None
        if key in ("takeover", "update"):
            self.start_epic_update(gid)
        elif key == "install":
            self.install_game(gid)
        elif not st:
            self.play(gid)

    def control_click(self, gid, key):
        if gid.startswith("setup:"):
            if key == "cancel":
                self.cancel_setup(gid[6:])
            return
        if key == "pause":
            self.pause_job(gid)
        elif key == "resume":
            self.resume_job(gid)
        elif key == "cancel":
            self.cancel_job(gid)
        elif key == "steam_downloads":
            open_uri("steam://open/downloads")
        elif key == "steam_resume":
            g = self.store.get(gid)
            if g and steam_cmd():
                # asking Steam to launch a game whose download is paused makes it resume the download
                # quietly in the background (and start the game once it's done)
                subprocess.Popen(steam_cmd("-silent", "-applaunch", g["source_id"]))
            else:
                open_uri("steam://open/downloads")
        elif key == "steam_cancel":
            g = self.store.get(gid)
            if g and messagebox.askyesno(APP_NAME, f"Cancel installing {g['name']}?\n\n"
                                                   "Steam will ask you once more, then delete what "
                                                   "was downloaded."):
                open_uri(f"steam://uninstall/{g['source_id']}")

    # ---------- installing, pausing, resuming and cancelling downloads
    def default_epic_folder(self):
        """Where your other Epic games are installed (usually C:\\Program Files\\Epic Games)."""
        parents = {}
        with self.store.lock:
            for g in self.store.games:
                if g["source"] == "epic" and g.get("installed", True) and g.get("install_dir"):
                    parent = os.path.dirname(os.path.normpath(g["install_dir"]))
                    parents[parent] = parents.get(parent, 0) + 1
        if parents:
            return max(parents, key=parents.get)
        if not IS_WIN:  # Linux: where Heroic puts games, so both find them
            return os.path.join(os.path.expanduser("~"), "Games", "Heroic")
        return r"C:\Program Files\Epic Games"

    def install_game(self, gid):
        g = self.store.get(gid)
        if not g:
            return
        if g["source"] == "steam":
            open_uri(f"steam://install/{g['source_id']}")  # Steam's own install window
            return
        if g["source"] in ("riot", "rockstar"):
            subprocess.Popen(g["launch_cmd"])  # the Riot Client / Rockstar launcher installs it
            return
        if g["source"] != "epic":
            return
        if g.get("third_party") or not self.legendary_ok or not self.epic_account:
            if not g.get("third_party") and messagebox.askyesno(
                    APP_NAME, "To install Epic games here, sign in to your Epic account first.\n\n"
                              "Sign in now? (No = install it in the Epic Games Launcher instead)"):
                self.epic_sign_in()
            else:
                open_uri(g["launch"])  # the Epic launcher offers to install it
            return
        app = g["source_id"]
        job = self.jobs.get(app)
        if job and (job.is_alive() or job.state == "paused"):
            return
        base = filedialog.askdirectory(title=f"Where should {g['name']} be installed?",
                                       initialdir=self.default_epic_folder(), mustexist=True)
        if not base:
            return
        base = os.path.normpath(base)
        job = EpicUpdateJob(app, "", managed=False, repair=False, kind="install", install_base=base)
        self.jobs[app] = job
        job.start()
        self.refresh()

    def epic_game(self, app):
        return next((x for x in self.store.games
                     if x["source"] == "epic" and x.get("source_id") == app), None)

    def remember_paused(self, app, job):
        """Saves a paused download in your library, so it's still there after a restart."""
        g = self.epic_game(app)
        if g:
            with self.store.lock:
                if job is None:
                    g.pop("paused_job", None)
                else:
                    g["paused_job"] = dict(kind=job.kind, args=job.args, install_base=job.install_base,
                                           percent=job.percent, managed=job.managed, repair=job.repair)
            self.store.save()

    def restore_paused_jobs(self):
        with self.store.lock:
            paused = [(g["source_id"], g.get("install_dir", ""), g["paused_job"])
                      for g in self.store.games if g["source"] == "epic" and g.get("paused_job")]
        for app, install_dir, p in paused:
            job = EpicUpdateJob(app, install_dir, managed=p.get("managed", True), repair=p.get("repair", False),
                                kind=p.get("kind", "update"), install_base=p.get("install_base"),
                                args=p.get("args"), percent=p.get("percent"))
            job.state = "paused"  # not started: waits for Resume
            self.jobs[app] = job

    def pause_job(self, gid):
        g = self.store.get(gid)
        job = self.jobs.get(g["source_id"]) if g else None
        if job and job.is_alive():
            job.pause()

    def resume_job(self, gid):
        g = self.store.get(gid)
        app = g["source_id"] if g else None
        job = self.jobs.get(app)
        if not job or job.is_alive():
            return
        if job.kind != "install" and self.epic_launcher_running():
            messagebox.showwarning(APP_NAME, "Please close the Epic Games Launcher first (right-click its "
                                             "icon next to the clock → Exit), then click Resume again.")
            return
        new = job.resumed()
        self.jobs[app] = new
        self.remember_paused(app, None)
        new.start()
        self.refresh()

    def cancel_job(self, gid):
        g = self.store.get(gid)
        app = g["source_id"] if g else None
        job = self.jobs.get(app)
        if not job:
            return
        doing = "installing" if job.kind == "install" else "updating"
        if not messagebox.askyesno(APP_NAME, f"Stop {doing} {g['name']}?"):
            return
        job.cancel()
        if job.is_alive():
            job.join(10)
        del self.jobs[app]
        self.remember_paused(app, None)
        if job.kind == "install" and not g.get("installed", True) and job.install_base:
            folder = os.path.join(job.install_base, re.sub(r'[<>:"/\\|?*]', "", g.get("folder_name") or app))
            if os.path.isdir(folder) and messagebox.askyesno(
                    APP_NAME, f"Also delete what was downloaded so far?\n\n{folder}"):
                shutil.rmtree(folder, ignore_errors=True)
                try:
                    os.remove(legendary_resume_file(app))
                except OSError:
                    pass
        self.refresh()

    def spotify_account(self, action, value=None):
        """Your Spotify account through the Web API (spotify_api.py): the setup buttons in the player."""
        api = self.spotify.api
        if action == "dashboard":
            open_uri(DASHBOARD)
        elif action == "client_id":
            api.set_client_id(value)  # (its error message goes to the page)
        elif action == "sign_out":
            api.sign_out()
        elif action == "reset":
            api.reset()
        elif action == "sign_in":
            def run():
                ok, text = api.sign_in()
                self.spotify.api_next = 0
                self.spotify.wake.set()
                crashlog.log("spotify account: " + ("connected" if ok else "sign-in failed"))
                (messagebox.showinfo if ok else messagebox.showerror)(APP_NAME, text)
            threading.Thread(target=run, daemon=True).start()
        self.spotify.api_next = 0
        self.spotify.wake.set()
        return True

    def spotify_player(self, action):
        """The built-in player (builtin_player.py): 'on', 'off', 'signin' (open the page again), 'sign_out'."""
        p = self.spotify.player
        if action == "on":
            if not p.signed_in():
                bridge.emit("toast", text="Spotify's sign-in page opens in your browser: allow it there (only once).")
            threading.Thread(target=p.turn_on, daemon=True).start()
        elif action == "off":
            p.turn_off()
        elif action == "signin":
            p.open_signin() if p.signin_url and p.proc else threading.Thread(target=p.start, daemon=True).start()
        elif action == "sign_out":
            p.sign_out()
        elif action == "again":  # (forget the old sign-in, then sign in fresh)
            p.sign_out()
            threading.Thread(target=p.turn_on, daemon=True).start()
        self.spotify.wake.set()
        return True

    # ---------- the music player's setup buttons
    def spotify_setup(self, action):
        """'connect' / 'disconnect' Spicetify, or 'media' (installs Windows media support, dev copy)."""
        questions = {
            "connect": "Connect Spotify through Spicetify?\n\nThe launcher adds its small extension to Spicetify "
                       "and re-applies Spicetify. Spotify restarts once. You can remove it here any time.",
            "disconnect": "Remove the launcher's Spicetify extension? Spotify restarts once.",
            "media": "Install Windows media support for Python (about 5 MB from PyPI)?",
        }
        if action not in questions or not messagebox.askyesno(APP_NAME, questions[action]):
            return
        work = {"connect": install_bridge, "disconnect": remove_bridge,
                "media": self.spotify.install_media_support}[action]

        def run():
            bridge.emit("toast", text="Working on it… this can take a minute.")
            try:
                ok, text = work()
            except Exception as e:
                ok, text = False, str(e)
            self.spotify.check_setup()
            self.spotify.wake.set()
            (messagebox.showinfo if ok else messagebox.showerror)(APP_NAME, text)
        threading.Thread(target=run, daemon=True).start()

    # ---------- actions
    def play(self, gid):
        g = self.store.get(gid)
        if not g or gid in self.tracker.running:
            return
        if not g.get("installed", True):
            self.install_game(gid)
            return
        job = self.jobs.get(g.get("source_id")) if g["source"] == "epic" else None
        if job and job.is_alive():
            return  # Legendary is changing the game files right now
        try:
            if g["source"] == "custom":  # (ROMs: the emulator, with the ROM file after it)
                # (Windows: asks for admin rights when the game needs them; Linux: Windows games via Wine)
                run_program(g["launch"], g.get("args", []))
            elif g["source"] == "steam" and steam_cmd():
                # -silent: if Steam isn't running yet, it starts hidden in the tray, not as a window
                subprocess.Popen(steam_cmd("-silent", "-applaunch", g["source_id"]))
            elif g.get("launch_cmd"):  # Riot and Rockstar games
                subprocess.Popen(g["launch_cmd"], cwd=g.get("install_dir") or None)
            elif g["source"] == "epic" and not IS_WIN:
                if USES_HEROIC and heroic_available():  # Heroic: its own Wine settings and cloud saves
                    open_uri(heroic_launch_uri(g["source_id"]))
                else:
                    cmd = linux_launch_cmd(g["source_id"])
                    self.sync_saves(gid, "download", then=lambda: subprocess.Popen(cmd, start_new_session=True))
            elif g["source"] == "epic" and g.get("managed") and self.legendary_ok:
                # newest saves from Epic's cloud first, then start (they're uploaded again when it closes)
                self.sync_saves(gid, "download", then=lambda: subprocess.Popen(
                    legendary_cmd("launch", g["source_id"]), creationflags=NO_WINDOW))
            else:
                open_uri(g["launch"])
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't start {g['name']}:\n{e}")

    def scan(self):
        try:
            self.sync_installs()
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Scanning failed:\n{e}")
            return
        self.refresh()
        n = sum(1 for g in self.library_games() if g.get("installed", True))
        messagebox.showinfo(APP_NAME, f"{n} installed games found.")

    def add_custom(self):
        exe = filedialog.askopenfilename(title="Pick the game's .exe" if IS_WIN else "Pick the game (its program, or a Windows .exe)",
                                         filetypes=[("Programs", "*.exe"), ("All files", "*.*")] if IS_WIN else
                                         [("All files", "*"), ("Windows programs", "*.exe"), ("Scripts", "*.sh")])
        if not exe:
            return
        exe = os.path.normpath(exe)
        default = os.path.splitext(os.path.basename(exe))[0]
        name = simpledialog.askstring(APP_NAME, "Game name:", initialvalue=default, parent=self)
        if not name:
            return
        added = self.store.add_games([dict(source="custom", name=name.strip(), launch=exe,
                                           install_dir=os.path.dirname(exe))])
        if not added:
            messagebox.showinfo(APP_NAME, "That game is already in your library.")
        self.refresh()

    # ---------- installing a game from its own setup file (like Lutris, without Wine on Windows)
    def setup_defaults(self):
        return {"root": installer.GAMES_ROOT, "sep": os.sep, "linux": not IS_WIN}

    def browse_setup(self):
        path = filedialog.askopenfilename(title="Pick the game's setup file", filetypes=[
            ("Setup files", "*.exe *.msi" if IS_WIN else "*.exe *.msi *.sh *.run"), ("All files", "*.*")])
        if not path:
            return None
        path = os.path.normpath(path)
        stem = os.path.splitext(os.path.basename(path))[0]
        guess = re.sub(r"(?i)[ _.-]*(setup|install(er)?|x64|x86|win(64|32)?|v?\d+(\.\d+)+)\b", " ", stem)
        return {"path": path, "name": re.sub(r"[_\s]+", " ", guess).strip(" -_.")}

    def browse_folder(self, start=""):
        folder = filedialog.askdirectory(title="Install folder", initialdir=os.path.dirname(start or "") or "")
        return os.path.normpath(folder) if folder else None

    def install_setup(self, opts):
        name = (opts.get("name") or "").strip()
        setup = (opts.get("setup") or "").strip().strip('"')
        # the picked place (C:\Games by default) + a new folder named after the game
        base = os.path.normpath((opts.get("folder") or "").strip().strip('"') or installer.GAMES_ROOT)
        folder = installer.game_folder(base, name)
        if not name or not os.path.isfile(setup):
            messagebox.showwarning(APP_NAME, "Pick a game name and the setup file first.")
            return
        if name in self.setups:
            return
        try:
            os.makedirs(folder, exist_ok=True)
        except OSError:
            pass  # e.g. inside Program Files: the setup itself makes it (with admin rights)
        opts = dict(opts, name=name, setup=setup, folder=folder)
        silent = installer.silent_command(setup, folder) if opts.get("background", True) else None
        info = self.setups[name] = dict(wizard=not silent, procs=set(), folder=folder)
        if silent:
            bridge.emit("toast", text=f"⬇ Installing {name} in the background (see Downloads)")
        elif opts.get("background", True):
            bridge.emit("toast", text=f"This setup can't install in the background, so its window opens. "
                                      f"If it asks for a folder, use {folder}")
        else:
            bridge.emit("toast", text="🛠 Setup started: follow the installer window.")
        self.refresh()

        def work():
            error, before, code = None, None, 0
            try:
                before = installer.snapshot(folder)
                if silent:
                    program, params, verb = silent
                    exact = installer.msi_total(setup) if installer.setup_kind(setup) == "msi" else 0
                    info["progress"] = installer.Progress(setup, folder, exact)
                    tick = lambda: (info["progress"].update(), self.inbox.put(("setup_tick",)))
                else:
                    (program, params), verb, tick = installer.setup_command(setup, folder), "open", None
                if opts.get("mute", True):  # silence the setup's music (only its own sound)
                    plain = tick

                    def tick():
                        installer.mute_processes({p.pid for p in list(info["procs"])})
                        if plain:
                            plain()
                code = installer.run_and_wait(program, params, cwd=os.path.dirname(setup), verb=verb,
                                              tick=tick, procs=info["procs"], owner_title=APP_NAME)
                found = [] if info.get("cancelled") else installer.find_game(name, before)
            except PermissionError as e:
                error, found = ("admin", str(e)), []
            except Exception as e:
                error, found = str(e), []
            self.inbox.put(("setup_done", opts, found, error, code))
        threading.Thread(target=work, daemon=True).start()

    def cancel_setup(self, name):
        info = self.setups.get(name)
        if not info or info.get("cancelling"):
            return
        if not messagebox.askyesno(APP_NAME, f"Cancel installing {name}?"):
            return
        info["cancelled"] = info["cancelling"] = True
        denied = False
        for p in list(info["procs"]):
            try:
                p.kill()
            except psutil.AccessDenied:
                denied = True
            except psutil.Error:
                pass
        if denied:
            info["cancelling"] = False
            info["cancelled"] = False
            messagebox.showwarning(APP_NAME, "Windows doesn't let the launcher stop this setup, because it "
                                             "runs with admin rights. You can end it in Task Manager.")
        self.refresh()

    def finish_setup(self, opts, found, error, code=0):
        name = opts["name"]
        info = self.setups.pop(name, {})
        self.refresh()
        if isinstance(error, tuple):  # the admin-rights question was closed or answered No
            if messagebox.askyesno(APP_NAME, f"{name} needs admin rights to install, but {error[1]}"
                                   "\n\nTry again? (Click Yes when Windows asks.)"):
                self.install_setup(dict(opts, folder=os.path.dirname(opts["folder"])))
            return
        if error:
            messagebox.showerror(APP_NAME, f"The setup of {name} couldn't run:\n{error}")
            return
        folder = opts["folder"]
        if info.get("cancelled"):
            bridge.emit("toast", text=f"Installing {name} was cancelled")
            if os.path.isdir(folder) and os.listdir(folder) and messagebox.askyesno(
                    APP_NAME, f"Delete the half-installed files of {name}?\n\n{folder}\n\nThis can't be undone."):
                shutil.rmtree(folder, ignore_errors=True)
            return
        if not found and code not in (0, 3010):  # 3010 = fine, but Windows wants a restart
            messagebox.showerror(APP_NAME, f"The setup of {name} stopped with error code {code}, "
                                           "and the game wasn't installed.")
            return
        exe = home = None
        if found:
            exe, home = found[0]
            if not messagebox.askyesno(APP_NAME, f"{name} is installed. Is this the game's .exe?\n\n{exe}"):
                exe = None
        elif not messagebox.askyesno(APP_NAME, f"The setup has closed, but I couldn't find {name}'s .exe.\n\n"
                                     "Did it install? Click Yes to pick the .exe yourself."):
            return
        if not exe:
            exe = filedialog.askopenfilename(title=f"Pick {name}'s .exe",
                                             filetypes=[("Programs", "*.exe"), ("All files", "*.*")])
            if not exe:
                return
            exe = os.path.normpath(exe)
            home = next((h for p, h in found if os.path.normcase(p) == os.path.normcase(exe)), os.path.dirname(exe))
        added = self.store.add_games([dict(source="custom", name=name, launch=exe, install_dir=home)])
        if IS_WIN:
            places = (("desktop", os.path.join(os.environ.get("USERPROFILE", ""), "Desktop"), ".lnk"),
                      ("startmenu", os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs"), ".lnk"))
        else:  # Linux: .desktop shortcuts, on the desktop and in the app menu
            places = (("desktop", desktop_dir(), ".desktop"),
                      ("startmenu", os.path.join(os.path.expanduser("~"), ".local", "share", "applications"), ".desktop"))
        for want, base, ext in places:
            if opts.get(want):
                link = os.path.join(base, installer.safe_folder_name(name) + ext)
                try:
                    if IS_WIN:
                        installer.make_shortcut(link, exe)
                    else:
                        make_desktop_entry(link, name, exe)
                except Exception:
                    crashlog.error(f"making a shortcut for {name}")
        bridge.emit("toast", text=f"✓ {name} is in your library" if added else f"{name} was already in your library")

    # ---------- ROMs (each ROM becomes a game card that starts in the emulator you pick)
    def add_roms(self):
        emu = filedialog.askopenfilename(title="Pick the emulator (.exe), e.g. Dolphin, PCSX2, PPSSPP, DuckStation",
                                         filetypes=[("Programs", "*.exe"), ("All files", "*.*")])
        if not emu:
            return
        emu = os.path.normpath(emu)
        roms = filedialog.askopenfilenames(title="Pick the ROMs / game files (you can select several)")
        if not roms:
            return
        added = self.store.add_games([dict(source="custom", name=installer.rom_title(r), launch=emu,
                                           args=[os.path.normpath(r)], rom=os.path.normpath(r)) for r in roms])
        self.refresh()
        bridge.emit("toast", text=f"🎮 {added} ROM{'s' if added != 1 else ''} added"
                    + (f" ({len(roms) - added} already in your library)" if added < len(roms) else ""))

    def menu(self, gid):
        """The ••• / right-click menu of a game, for the page: [{id, label} or {sep: true}]."""
        m = _Menu()
        g = self.store.get(gid)
        group = self.groups.get(gid)
        if group:  # the same game on several stores
            names = {"epic": "Epic Games", "steam": "Steam", "rockstar": "Rockstar"}
            for other in (self.store.get(i) for i in group):
                if other and other.get("installed", True):
                    m.add_command(label=f"▶  Play on {names.get(other['source'], other['source'])}",
                                  command=lambda i=other["id"]: self.play(i))
            for other in (self.store.get(i) for i in group):
                if other and other.get("installed", True) and not other.get("preferred"):
                    m.add_command(label=f"Always use {names.get(other['source'], other['source'])}",
                                  command=lambda i=other["id"]: self.prefer(i))
            if any(self.store.get(i) and self.store.get(i).get("preferred") for i in group):
                m.add_command(label="Ask which store every time", command=lambda: self.forget_preference(gid))
            m.add_separator()
        installed = bool(g) and g.get("installed", True)
        job = self.jobs.get(g.get("source_id")) if g and g["source"] == "epic" else None
        if job and job.is_alive():
            m.add_command(label="Pause download", command=lambda: self.pause_job(gid))
            m.add_command(label="Cancel download", command=lambda: self.cancel_job(gid))
        elif job and job.state == "paused":
            m.add_command(label="Resume download", command=lambda: self.resume_job(gid))
            m.add_command(label="Cancel download", command=lambda: self.cancel_job(gid))
        elif not installed:
            m.add_command(label="Install", command=lambda: self.install_game(gid))
        else:
            m.add_command(label="Play", command=lambda: self.play(gid))
            m.add_command(label="Open game folder", command=lambda: self.open_folder(gid))
            if g and g["source"] != "custom" and gid not in self.uninstalling:
                m.add_command(label="Uninstall…", command=lambda: self.uninstall_game(gid), danger=True)
            if g and g["source"] == "epic":
                m.add_separator()
                if g.get("managed"):
                    m.add_command(label="☁  Sync cloud saves now", command=lambda: self.sync_saves(gid, "both"))
                    m.add_command(label="Check for updates", command=lambda: self.epic_sync(check_updates=True))
                    m.add_command(label="Update now", command=lambda: self.start_epic_update(gid))
                    m.add_command(label="Repair (check all files)",
                                  command=lambda: self.start_epic_update(gid, repair=True))
                else:
                    m.add_command(label="Update with this launcher", command=lambda: self.start_epic_update(gid))
        p = self.steam_progress.progress.get(g.get("source_id")) if g and g["source"] == "steam" else None
        if p:
            if p["first_install"]:
                m.add_command(label="Cancel download", command=lambda: self.control_click(gid, "steam_cancel"))
            if p["running"]:
                m.add_command(label="Pause in Steam", command=lambda: self.control_click(gid, "steam_downloads"))
            else:
                m.add_command(label="Resume download", command=lambda: self.control_click(gid, "steam_resume"))
        # your own tags: where the game is in your backlog
        m.add_separator()
        now = self.status_of(gid)
        for key, label in self.STATUSES:  # one row of three buttons; the lit one is the game's tag (click again: no tag)
            m.add_command(label=label, command=lambda k=key: self.set_status(gid, None if now == k else k), row=key, on=now == key)
        m.add_separator()
        m.add_command(label="Set cover image…", command=lambda: self.set_cover(gid))
        m.add_command(label="Re-download cover", command=lambda: self.redownload_cover(gid))
        m.add_separator()
        m.add_command(label="Rename…", command=lambda: self.rename(gid))
        m.add_command(label="Reset playtime", command=lambda: self.reset_playtime(gid))
        m.add_command(label="Hide (not a game)", command=lambda: self.hide(gid))
        m.add_command(label="Remove from library", command=lambda: self.remove(gid), danger=True)
        if g and g["source"] == "custom" and gid not in self.uninstalling:
            m.add_command(label="Delete game…", command=lambda: self.delete_game(gid), danger=True)
        self.menu_actions = m.actions
        return m.items

    def menu_pick(self, item):
        action = self.menu_actions.pop(item, None)
        self.menu_actions = {}
        if action:
            action()
            self.refresh()

    # ---------- uninstalling
    def uninstall_game(self, gid):
        g = self.store.get(gid)
        if not g:
            return
        if g["source"] == "steam":
            open_uri(f"steam://uninstall/{g['source_id']}")  # Steam asks to confirm, then deletes it
            return
        if g["source"] in ("riot", "rockstar"):
            # Riot and Rockstar have no uninstall command for other programs; Windows can do it
            who = "Riot Client" if g["source"] == "riot" else "Rockstar Games Launcher"
            messagebox.showinfo(APP_NAME, f"Windows' list of installed apps will open.\n\n"
                                          f"Close the {who} first, then find {g['name']} in the list "
                                          f"and click Uninstall.")
            if IS_WIN:
                open_uri("ms-settings:appsfeatures")
            return
        if g["source"] != "epic":
            return
        if not self.legendary_ok or not self.epic_account:
            messagebox.showinfo(APP_NAME, "To uninstall Epic games here, sign in to your Epic account "
                                          "first (Epic account in the sidebar).")
            return
        job = self.jobs.get(g["source_id"])
        if job and (job.is_alive() or job.state == "paused"):
            messagebox.showinfo(APP_NAME, "Cancel the download first.")
            return
        if self.epic_launcher_running():
            messagebox.showwarning(APP_NAME, "Please close the Epic Games Launcher first (right-click its "
                                             "icon next to the clock → Exit), then try again.")
            return
        if not messagebox.askyesno(APP_NAME, f"Uninstall {g['name']}?\n\nThis deletes the game's files:\n"
                                             f"{g.get('install_dir', '')}", icon="warning"):
            return
        self.uninstalling.add(gid)
        threading.Thread(target=lambda: self.inbox.put((
            "uninstalled", gid, legendary_uninstall(g["source_id"], g.get("install_dir", ""),
                                                    bool(g.get("managed"))))), daemon=True).start()
        self.refresh()

    def finish_uninstall(self, gid, error):
        self.uninstalling.discard(gid)
        g = self.store.get(gid)
        if error or not g:
            messagebox.showerror(APP_NAME, f"Uninstalling failed:\n\n{error}")
            return True
        with self.store.lock:
            g.update(installed=False, managed=False, update_available=False, updating=False)
        self.store.save()
        return True

    def open_folder(self, gid):
        g = self.store.get(gid)
        if g and g.get("install_dir") and os.path.isdir(g["install_dir"]):
            open_uri(g["install_dir"])
        else:
            messagebox.showwarning(APP_NAME, "Folder not found.")

    def set_cover(self, gid):
        path = filedialog.askopenfilename(title="Pick a cover image",
                                          filetypes=[("Images", "*.jpg *.jpeg *.png *.webp *.bmp"),
                                                     ("All files", "*.*")])
        if not path:
            return
        try:
            save_cover(Image.open(path), cover_path(gid))
        except Exception as e:
            messagebox.showerror(APP_NAME, f"Couldn't use that image:\n{e}")
            return
        self.cover_failed.discard(gid)
        self.bump_cover(gid)

    def redownload_cover(self, gid):
        try:
            os.remove(cover_path(gid))
        except OSError:
            pass
        self.cover_failed.discard(gid)
        self.bump_cover(gid)

    def rename(self, gid):
        g = self.store.get(gid)
        if not g:
            return
        new = simpledialog.askstring(APP_NAME, "New name:", initialvalue=g["name"], parent=self)
        if new and new.strip():
            with self.store.lock:
                g["name"] = new.strip()
            self.store.save()

            self.refresh()

    def reset_playtime(self, gid):
        g = self.store.get(gid)
        if g and messagebox.askyesno(APP_NAME, f"Reset playtime for {g['name']}?"):
            with self.store.lock:
                g["playtime"] = 0
                g["last_played"] = None
            self.store.save()
            self.refresh()

    # ---------- your tags: Playing / Want to play / Finished (saved with the game; every store's copy gets it)
    STATUSES = (("playing", "Playing"), ("want", "Want to play"), ("finished", "Finished"))

    def status_of(self, gid):
        for i in self.groups.get(gid) or [gid]:
            g = self.store.get(i)
            if g and g.get("status"):
                return g["status"]
        return None

    def set_status(self, gid, status):
        with self.store.lock:
            for i in self.groups.get(gid) or [gid]:
                g = self.store.get(i)
                if not g:
                    continue
                if status:
                    g["status"] = status
                else:
                    g.pop("status", None)
        self.store.save()
        self.refresh()

    def hide(self, gid):
        """Hidden apps stay out of the grid, even after a re-scan."""
        g = self.store.get(gid)
        if not g:
            return
        with self.store.lock:
            g["kind"] = "hidden"
        self.store.save()
        self.refresh()

    def delete_game(self, gid):
        """Non-launcher games: uninstall with the game's own uninstaller if it has one, then move what's
        left to the Recycle Bin and remove it from the library. ROMs: only the ROM file goes."""
        g = self.store.get(gid)
        if not g or g["source"] != "custom" or gid in self.uninstalling:
            return
        if gid in self.tracker.running:
            messagebox.showwarning(APP_NAME, f"{g['name']} is running. Close it first.")
            return
        if g.get("rom"):
            target, uninstaller = g["rom"], None
            what = f"Its ROM file goes to the {BIN_NAME} (the emulator stays):\n\n{target}"
        else:
            folder = g.get("install_dir") or os.path.dirname(g.get("launch", ""))
            if not installer.safe_game_folder(folder, g.get("launch")):
                messagebox.showwarning(APP_NAME, f"I can't tell which folder is only {g['name']}'s, so I won't "
                                       f"delete anything:\n\n{folder}\n\nDelete its files yourself, then use "
                                       "Remove from library.")
                return
            target, uninstaller = folder, installer.find_uninstaller(folder)
            what = (f"Its own uninstaller runs first, then anything left in its folder goes to the {BIN_NAME}:"
                    if uninstaller else f"Its folder goes to the {BIN_NAME}:") + f"\n\n{folder}"
        if not os.path.exists(target):
            if messagebox.askyesno(APP_NAME, f"{g['name']}'s files are already gone:\n\n{target}\n\n"
                                   "Remove it from the library?"):
                self.forget_game(gid)
            return
        if not messagebox.askyesno(APP_NAME, f"Delete {g['name']}?\n\n{what}\n\nIt's also removed from the library."):
            return
        self.uninstalling.add(gid)
        self.refresh()

        def work():
            error = None
            try:
                if uninstaller:
                    code = installer.run_and_wait(uninstaller, "", cwd=target, owner_title=APP_NAME)
                    if code and os.path.exists(g.get("launch", "")):
                        raise InterruptedError("The uninstaller was cancelled.")
                if os.path.exists(target):
                    installer.recycle(target)
            except Exception as e:
                error = str(e)
            self.inbox.put(("deleted_game", gid, error))
        threading.Thread(target=work, daemon=True).start()

    def finish_delete(self, gid, error):
        self.uninstalling.discard(gid)
        g = self.store.get(gid)
        if not g:
            return
        if error:
            messagebox.showerror(APP_NAME, f"{g['name']} wasn't deleted:\n{error}")
            return
        self.forget_game(gid)
        bridge.emit("toast", text=f"🗑 {g['name']} was deleted")

    def forget_game(self, gid):
        self.store.remove(gid)
        try:
            os.remove(cover_path(gid))
        except OSError:
            pass
        self.refresh()

    def remove(self, gid):
        g = self.store.get(gid)
        if g and messagebox.askyesno(APP_NAME, f"Remove {g['name']} from the library?\n(The game itself is not uninstalled.)"):
            self.store.remove(gid)
            try:
                os.remove(cover_path(gid))
            except OSError:
                pass
            self.refresh()

    def on_close(self):
        crashlog.log("closed normally")
        """The window is closing: running downloads are paused (Resume continues them next time)."""
        active = [(app, j) for app, j in self.jobs.items() if j.is_alive()]
        for app, j in active:
            j.pause()
        for app, j in active:
            j.join(10)
            self.remember_paused(app, j)
        self.tracker.stop()
        self.discord.stop()
        self.spotify.stop()
        self.store.save()
        bridge.close()
        return True


class _Menu:
    """Collects menu items the way tkinter's Menu does."""

    def __init__(self):
        self.items, self.actions = [], {}

    def add_command(self, label, command, danger=False, row=None, on=False):
        key = f"m{len(self.actions)}"
        self.actions[key] = command
        self.items.append(dict(id=key, label=label, danger=danger, row=row, on=on))

    def add_separator(self):
        if self.items and not self.items[-1].get("sep"):
            self.items.append(dict(sep=True))
