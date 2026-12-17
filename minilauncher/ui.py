"""The bridge between the launcher's Python code and its window (a web page in web/).

- Loop: runs all launcher logic on one thread, one thing at a time, like a GUI event loop
  (after(ms, fn) for timers). Clicks from the page are queued onto it.
- A tiny web server on 127.0.0.1 serves the page, the covers and the /api/ calls. The page asks
  /api/events for news (the library's state, dialogs to show) and posts clicks to /api/<name>.
  Every request needs a secret token, so other programs and websites can't use it.
- messagebox / filedialog / simpledialog work like tkinter's, but show the page's own neon
  dialogs (file pickers are Windows' own).
"""

import heapq
import json
import mimetypes
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from .config import DATA_DIR
from . import crashlog

PAGE_SETTINGS = os.path.join(DATA_DIR, "page_settings.json")

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")


class Loop:
    def __init__(self):
        self.heap = []
        self.cv = threading.Condition()
        self.seq = 0
        self.running = True
        self.thread = threading.Thread(target=self._run, daemon=True, name="launcher")

    def start(self):
        self.thread.start()

    def stop(self):
        with self.cv:
            self.running = False
            self.cv.notify_all()

    def after(self, ms, fn, *args):
        self._push(time.monotonic() + ms / 1000, fn, args, None)

    def call_soon(self, fn, *args):
        self._push(0, fn, args, None)

    def call(self, fn, *args):
        """Runs fn on the loop and returns its result (waits for it)."""
        if threading.current_thread() is self.thread:
            return fn(*args)
        box, done = {}, threading.Event()
        self._push(0, fn, args, (box, done))
        done.wait()
        if "error" in box:
            raise box["error"]
        return box.get("value")

    def _push(self, when, fn, args, waiter):
        with self.cv:
            self.seq += 1
            heapq.heappush(self.heap, (when, self.seq, fn, args, waiter))
            self.cv.notify()

    def _run(self):
        while True:
            with self.cv:
                while self.running and (not self.heap or self.heap[0][0] > time.monotonic()):
                    self.cv.wait(self.heap[0][0] - time.monotonic() if self.heap else None)
                if not self.running:
                    return
                _, _, fn, args, waiter = heapq.heappop(self.heap)
            try:
                value = fn(*args)
                if waiter:
                    waiter[0]["value"] = value
            except Exception as e:
                crashlog.error(f"error in {getattr(fn, '__qualname__', fn)}")
                if waiter:
                    waiter[0]["error"] = e
            finally:
                if waiter:
                    waiter[1].set()


class Bridge:
    def __init__(self):
        self.token = secrets.token_urlsafe(18)
        self.cv = threading.Condition()
        self.state, self.state_ver = "null", 0
        self.events, self.event_seq = [], 0
        self.answers = {}            # dialog id -> [threading.Event, answer]
        self.handlers = {}           # api name -> (function, wait for the result?)
        self.cover_source = None     # gid -> JPEG bytes (or None)
        self.loop = None
        self.window = None           # the pywebview window, for file pickers
        self.closing = False
        self.server = None
        # the page's own settings (theme, sound, ...). They live here and not in the page's storage,
        # because the page gets a new address (port) every start, which would empty its storage.
        try:
            with open(PAGE_SETTINGS, encoding="utf-8") as f:
                self.page_settings = {str(k): str(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            self.page_settings = {}
        self.settings_lock = threading.Lock()
        self.handlers["pref_set"] = (self.set_page_setting, False)
        self.page_errors = 0
        self.handlers["page_error"] = (self.page_error, False)

    def page_error(self, text):
        self.page_errors += 1
        if self.page_errors <= 30:  # (a broken loop could repeat one error forever)
            crashlog.log("page error: " + str(text)[:2000])

    def set_page_setting(self, key, value):
        with self.settings_lock:
            self.page_settings[str(key)[:100]] = str(value)[:10000]
            os.makedirs(DATA_DIR, exist_ok=True)
            tmp = PAGE_SETTINGS + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.page_settings, f, indent=1)
            os.replace(tmp, PAGE_SETTINGS)

    # ---------- Python -> page
    def set_state(self, state):
        """The whole library as the page should show it. Sent only when something changed."""
        s = json.dumps(state, separators=(",", ":"), ensure_ascii=False)
        with self.cv:
            if s != self.state:
                self.state, self.state_ver = s, self.state_ver + 1
                self.cv.notify_all()

    def emit(self, kind, **data):
        with self.cv:
            self.event_seq += 1
            self.events.append((self.event_seq, dict(kind=kind, **data)))
            del self.events[:-100]
            self.cv.notify_all()

    def dialog(self, kind, text, value=None):
        """Shows a dialog on the page and waits for the answer (like tkinter's messagebox)."""
        if self.closing:
            return None
        with self.cv:
            self.event_seq += 1
            did = self.event_seq
        entry = self.answers[did] = [threading.Event(), None]
        self.emit("dialog", id=did, type=kind, text=text, value=value)
        entry[0].wait()
        return self.answers.pop(did)[1]

    def close(self):
        self.closing = True
        for ev, _ in list(self.answers.values()):
            ev.set()
        with self.cv:
            self.cv.notify_all()
        if self.server:
            threading.Thread(target=self.server.shutdown, daemon=True).start()

    # ---------- page -> Python
    def api(self, name, func, wait=False, direct=False):
        """wait: the page gets the result (runs on the launcher's loop). direct: runs right away on the
        web server's own thread (for slow answers that mustn't hold up the loop, like Spotify search)."""
        self.handlers[name] = (func, "direct" if direct else wait)

    def handle(self, name, args):
        if name == "answer":
            entry = self.answers.get(args[0])
            if entry:
                entry[1] = args[1]
                entry[0].set()
            return None
        func, wait = self.handlers[name]
        if wait == "direct":
            return func(*args)
        if wait:
            return self.loop.call(func, *args)
        self.loop.call_soon(func, *args)
        return None

    def wait_events(self, after, have_ver, timeout=20):
        end = time.monotonic() + timeout
        with self.cv:
            while (not self.closing and self.state_ver == have_ver
                   and not (self.events and self.events[-1][0] > after)):
                left = end - time.monotonic()
                if left <= 0:
                    break
                self.cv.wait(left)
            events = [e for seq, e in self.events if seq > after]
            state = self.state if self.state_ver != have_ver else "null"
            return (f'{{"v":{self.state_ver},"last":{self.event_seq},"closing":{json.dumps(self.closing)},'
                    f'"state":{state},"events":{json.dumps(events, ensure_ascii=False)}}}')

    # ---------- the web server
    def serve(self):
        bridge = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _ok_host(self):
                return self.headers.get("Host", "") == f"127.0.0.1:{bridge.port}"

            def _authorized(self, query):
                return (self.headers.get("X-Token") == bridge.token
                        or query.get("t", [""])[0] == bridge.token)

            def _send(self, code, body, ctype, cache="no-store"):
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", cache)
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the page was closed or reloaded while waiting

            def do_GET(self):
                if not self._ok_host():
                    return self.send_error(403)
                url = urlparse(self.path)
                query = parse_qs(url.query)
                if url.path.startswith(("/api/", "/cover/")) and not self._authorized(query):
                    return self.send_error(403)
                if url.path == "/api/events":
                    body = bridge.wait_events(int(query.get("after", ["0"])[0]), int(query.get("v", ["-1"])[0]))
                    return self._send(200, body.encode("utf-8"), "application/json")
                if url.path.startswith("/cover/"):
                    data = bridge.cover_source(unquote(url.path[len("/cover/"):]))
                    if data is None:
                        return self.send_error(404)
                    # the page adds ?v=<n> when a cover changes, so it can be cached
                    return self._send(200, data, "image/jpeg", cache="max-age=31536000")
                name = "index.html" if url.path == "/" else unquote(url.path.lstrip("/"))
                path = os.path.normpath(os.path.join(WEB_DIR, name))
                if not path.startswith(WEB_DIR + os.sep) or not os.path.isfile(path):
                    return self.send_error(404)
                with open(path, "rb") as f:
                    body = f.read()
                if name == "index.html":  # hand the page its saved settings before its code runs
                    with bridge.settings_lock:
                        saved = json.dumps(bridge.page_settings, ensure_ascii=False).replace("</", "<\\/")
                    body = body.replace(b"<head>", f"<head>\n<script>window.PREFS = {saved};</script>".encode("utf-8"), 1)
                ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype.endswith("javascript"):
                    ctype += "; charset=utf-8"
                self._send(200, body, ctype)

            def do_POST(self):
                url = urlparse(self.path)
                if not self._ok_host() or self.headers.get("X-Token") != bridge.token:
                    return self.send_error(403)
                if not url.path.startswith("/api/"):
                    return self.send_error(404)
                name = url.path[len("/api/"):]
                if name != "answer" and name not in bridge.handlers:
                    return self.send_error(404)
                length = int(self.headers.get("Content-Length") or 0)
                args = json.loads(self.rfile.read(length) or b"[]") if length else []
                try:
                    result = bridge.handle(name, args)
                except Exception as e:
                    return self._send(500, json.dumps({"error": str(e)}).encode(), "application/json")
                self._send(200, json.dumps({"result": result}, ensure_ascii=False).encode("utf-8"),
                           "application/json")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True, name="web").start()
        return f"http://127.0.0.1:{self.port}/?t={self.token}"


bridge = Bridge()


# ---------- tkinter-style dialogs, shown by the page
class _MessageBox:
    def showinfo(self, title, message, **kw):
        bridge.dialog("info", message)

    def showwarning(self, title, message, **kw):
        bridge.dialog("warning", message)

    def showerror(self, title, message, **kw):
        bridge.dialog("error", message)

    def askyesno(self, title, message, **kw):
        return bool(bridge.dialog("confirm", message))


class _SimpleDialog:
    def askstring(self, title, prompt, initialvalue="", **kw):
        answer = bridge.dialog("prompt", prompt, initialvalue or "")
        return answer if isinstance(answer, str) else None


class _FileDialog:
    """Windows' own file pickers (through pywebview)."""

    def askopenfilename(self, title="", filetypes=(), **kw):
        if not bridge.window:
            return ""
        import webview
        types = tuple(f"{name} ({pattern.replace(' ', ';')})" for name, pattern in filetypes)
        result = bridge.window.create_file_dialog(webview.FileDialog.OPEN, file_types=types)
        return result[0] if result else ""

    def askopenfilenames(self, title="", filetypes=(), **kw):
        if not bridge.window:
            return []
        import webview
        types = tuple(f"{name} ({pattern.replace(' ', ';')})" for name, pattern in filetypes)
        result = bridge.window.create_file_dialog(webview.FileDialog.OPEN, allow_multiple=True, file_types=types)
        return list(result or [])

    def askdirectory(self, title="", initialdir="", **kw):
        if not bridge.window:
            return ""
        import webview
        result = bridge.window.create_file_dialog(webview.FileDialog.FOLDER, directory=initialdir or "")
        if isinstance(result, (list, tuple)):
            result = result[0] if result else ""
        return result or ""


messagebox, simpledialog, filedialog = _MessageBox(), _SimpleDialog(), _FileDialog()
