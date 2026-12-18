"""The launcher's window: its own process, showing the page that the launcher's core serves.

Closing the window ends this process, and with it the web engine and its memory (hundreds of MB).
The core keeps running (playtime, Discord, music, downloads) and opens a new window when needed:
from the tray, when a game closes, or when you start the launcher again.

The core asks this process for things only a window can do (file pickers, the Epic store window,
closing, coming to the front) over the same local web server the page uses: /api/window_poll.
"""

import json
import os
import sys
import threading
import time
import urllib.request
from urllib.parse import parse_qs, urlparse

from . import crashlog
from .config import APP_NAME
from .system import IS_WIN

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


def run(url):
    crashlog.setup("window opened")
    if IS_WIN:
        try:  # its own taskbar button (with the launcher's icon) instead of Python's
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EpshitGaymes.Launcher")
        except Exception:
            pass
    parts = urlparse(url)
    base, token = f"{parts.scheme}://{parts.netloc}", parse_qs(parts.query)["t"][0]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # (straight to 127.0.0.1)

    def call(path, data=None, timeout=30):
        body = None if data is None else json.dumps(data).encode("utf-8")
        req = urllib.request.Request(base + path, data=body, headers={"X-Token": token, "Content-Type": "application/json"})
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read() or b"null")

    # let the intro play its music without waiting for a click (and keep pywebview's own option)
    os.environ.setdefault("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
                          "--disable-features=ElasticOverscroll --autoplay-policy=no-user-gesture-required")
    # Linux (Qt's Chromium): the page needs far less graphics memory than Chromium reserves for a browser
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS",
                          "--force-gpu-mem-available-mb=256 --force-gpu-mem-discardable-limit-mb=64")
    import webview
    window = webview.create_window(APP_NAME, url, width=1360, height=840, min_size=(900, 560),
                                   background_color="#07070c")
    store = {"window": None}

    def open_store(store_url):
        """Epic's store page in a window of its own (to claim free games; it stays signed in)."""
        if store["window"]:
            try:
                store["window"].load_url(store_url)
                store["window"].restore()
                return True
            except Exception:
                store["window"] = None
        w = webview.create_window("Epic Games Store", store_url, width=1280, height=860, min_size=(800, 560),
                                  background_color="#121212")
        store["window"] = w

        def closed():
            store["window"] = None
            try:
                call("/api/store_closed", [])  # (the core refreshes the Epic library: a claimed game shows up)
            except Exception:
                pass
        w.events.closed += closed
        if IS_WIN:
            w.events.shown += lambda: (dark_title_bar(w), window_icon(w))
        return True

    def file_dialog(mode, types=(), directory=""):
        if mode == "folder":
            result = window.create_file_dialog(webview.FileDialog.FOLDER, directory=directory or "")
            if isinstance(result, (list, tuple)):
                result = result[0] if result else ""
            return result or ""
        result = window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=mode == "many",
                                           file_types=tuple(types))
        return list(result or []) if mode == "many" else (result[0] if result else "")

    def focus():
        window.restore()
        window.show()
        if IS_WIN:
            try:  # (Windows won't hand focus to a window that asks for it itself, so: on top for a moment)
                window.on_top = True
                window.on_top = False
            except Exception:
                pass
        return True

    def handle(req):
        kind, args = req.get("kind"), req.get("args") or {}
        try:
            if kind == "close":
                window.destroy()
                result = True
            elif kind == "focus":
                result = focus()
            elif kind == "file_dialog":
                result = file_dialog(**args)
            elif kind == "store":
                result = open_store(args["url"])
            elif kind == "memory":
                result = memory_level(window, args.get("level"))
            else:
                result = None
        except Exception:
            crashlog.error(f"window request {kind}")
            result = None
        try:
            call("/api/window_answer", [req["id"], result])
        except Exception:
            pass

    def requests():
        after, fails = 0, 0
        while True:
            try:
                got = call(f"/api/window_poll?after={after}", timeout=40)
                fails = 0
            except Exception:
                fails += 1
                if fails >= 5:  # the core is gone (closed or crashed): nothing to show anymore
                    crashlog.log("window: the launcher's core isn't answering, closing")
                    window.destroy()
                    return
                time.sleep(1)
                continue
            for req in got or []:
                after = max(after, req["id"])
                threading.Thread(target=handle, args=(req,), daemon=True).start()

    threading.Thread(target=requests, daemon=True, name="window-requests").start()
    if IS_WIN:  # (these talk to Windows / WebView2 directly)
        window.events.shown += lambda: (dark_title_bar(window), window_icon(window))
        window.events.loaded += lambda: (no_autofill(window), watch_webview(window))
        webview.start(private_mode=False)  # private_mode off: the page remembers e.g. sound on/off
    else:  # Linux: GTK (WebKit) or Qt (QtWebEngine), whichever is installed; the logo as the window icon
        window.events.shown += lambda: light_webkit(window)
        webview.start(private_mode=False, icon=os.path.join(WEB_DIR, "logo.png"))
    # (a windowed .exe has no console: Python's exit would fail flushing it and report code 120, which
    # the launcher would take for a crash, so: a plain exit)
    os._exit(0)


_qt_sleeper = None


def qt_sleep(window, low):
    """Linux, Qt: a page that isn't visible (minimized window) is put to sleep ("discarded": its whole
    renderer process ends); it loads again when the window comes back. Done on Qt's own thread."""
    global _qt_sleeper
    from qtpy import QtCore
    from qtpy.QtWidgets import QApplication
    from qtpy.QtWebEngineCore import QWebEnginePage
    if _qt_sleeper is None:
        class Sleeper(QtCore.QObject):
            wanted = QtCore.Signal(bool)

            @QtCore.Slot(bool)
            def apply(self, low):
                page = window.native.webview.page()
                states = QWebEnginePage.LifecycleState
                if low:
                    page.setLifecycleState(states.Discarded)
                elif page.lifecycleState() != states.Active:
                    page.setLifecycleState(states.Active)
        _qt_sleeper = Sleeper()
        _qt_sleeper.moveToThread(QApplication.instance().thread())
        _qt_sleeper.wanted.connect(_qt_sleeper.apply, QtCore.Qt.ConnectionType.QueuedConnection)
    _qt_sleeper.wanted.emit(low)


def memory_level(window, level):
    """Windows: WebView2's memory target. "low" while you're in a game or minimized, "trim" while another
    window has been in front for a minute: it frees its caches and graphics memory (made for apps in the
    background); "normal" when you come back. Linux (Qt): "low" puts the page to sleep."""
    if not IS_WIN:
        if level == "trim":  # (Qt can only put the whole page to sleep: not while it's on screen)
            return True
        try:
            qt_sleep(window, level == "low")
            return True
        except Exception:
            crashlog.error("Qt page sleep")
            return False
    try:
        from System import Action
        view = window.native.browser.webview

        def apply():
            core = view.CoreWebView2
            if core is None:
                return
            from Microsoft.Web.WebView2.Core import CoreWebView2MemoryUsageTargetLevel as Level
            core.MemoryUsageTargetLevel = Level.Low if level in ("low", "trim") else Level.Normal
        view.Invoke(Action(apply))  # (only from the window's own thread)
        return True
    except Exception:
        crashlog.error("WebView2 memory level")
        return False


def window_icon(window):
    """Windows: the launcher's logo as the window and taskbar icon (web/icon.ico)."""
    try:
        import ctypes
        path = os.path.join(WEB_DIR, "icon.ico")
        hwnd = window.native.Handle.ToInt32()
        user32 = ctypes.windll.user32
        user32.LoadImageW.restype = ctypes.c_void_p
        user32.SendMessageW.argtypes = (ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p)
        for which, size in ((1, 256), (0, 32)):  # ICON_BIG, ICON_SMALL
            icon = user32.LoadImageW(None, path, 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            if icon:
                user32.SendMessageW(hwnd, 0x80, which, icon)        # WM_SETICON
    except Exception:
        pass


def watch_webview(window):
    """If WebView2's own processes fail (the page's renderer, the graphics process...), note it in
    errors.log and load the page again, instead of leaving a dead window."""
    try:
        from System import Action
        view = window.native.browser.webview

        def attach():
            core = view.CoreWebView2
            if core is None or getattr(window, "_ml_watched", None) is core:
                return
            window._ml_watched = core

            def failed(sender, args):
                kind = str(args.ProcessFailedKind)
                try:
                    reason = str(args.Reason)
                except Exception:
                    reason = "?"
                crashlog.log(f"WebView2 process failed: {kind} (reason: {reason})")
                if "Render" in kind or "Frame" in kind:  # the page died: load it again
                    try:
                        sender.Reload()
                        crashlog.log("page reloaded")
                    except Exception:
                        crashlog.error("reload after failure")
            core.ProcessFailed += failed
        view.Invoke(Action(attach))
    except Exception:
        crashlog.error("watching WebView2")


def no_autofill(window):
    """Turns off WebView2's memory of what was typed in text boxes (the suggestions under them)."""
    try:
        from System import Action
        view = window.native.browser.webview  # pywebview's WebView2 control

        def apply():
            if view.CoreWebView2:
                view.CoreWebView2.Settings.IsGeneralAutofillEnabled = False
        view.Invoke(Action(apply))  # it can only be changed from the window's own thread
    except Exception:
        pass


def light_webkit(window):
    """Linux with GTK's WebKit: its default "web browser" cache mode keeps every picture it ever showed
    in memory (for back/forward browsing). The launcher is one page, so the "document viewer" mode fits:
    measured ~1 GB -> much less on a 550-game library. (Does nothing with Qt.)"""
    WebKit2 = sys.modules.get("gi.repository.WebKit2")
    if not WebKit2:
        return
    from gi.repository import GLib, Gtk

    def apply():
        todo = [window.native]
        while todo:
            w = todo.pop()
            if isinstance(w, WebKit2.WebView):
                w.get_context().set_cache_model(WebKit2.CacheModel.DOCUMENT_VIEWER)
                break
            if isinstance(w, Gtk.Container):
                todo.extend(w.get_children())
        return False
    GLib.idle_add(apply)


def dark_title_bar(window):
    """Windows 10/11: dark title bar, to match the launcher."""
    try:
        import ctypes
        hwnd = window.native.Handle.ToInt32()
        on = ctypes.c_int(1)
        for attr in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (new / older Windows 10)
            if not ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4):
                break
    except Exception:
        pass
