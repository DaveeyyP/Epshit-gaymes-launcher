"""Installing a game from its own Windows setup file (setup.exe / .msi), like Lutris does with Wine.

The setup's own wizard opens and the user clicks through it. When it closes, we look at what it
installed (new folders, new shortcuts) and find the game's .exe."""

import os
import re
import shutil
import string
import subprocess
import time

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
GAMES_ROOT = (os.path.join(os.environ.get("SystemDrive", "C:") + os.sep, "Games") if os.name == "nt"
              else os.path.join(os.path.expanduser("~"), "Games"))  # Linux: ~/Games

# .exe files in a game folder that are not the game
NOT_GAME = re.compile(r"unins|uninstall|setup|install|redist|vc_?redist|vcredist|dxsetup|directx|dotnet|"
                      r"crash|report|helper|update|patcher|prereq|easyanticheat|eac_|be_service|battleye|"
                      r"unitycrash|cefprocess|webhelper|ue4prereq|ue5prereq|python|java|7z|unity ?player|"
                      r"config|settings|server|benchmark|touchup|dxwebsetup|oalinst|physx", re.I)


def safe_folder_name(name):
    keep = set(string.ascii_letters + string.digits + " -_.()'&!")
    return "".join(c if c in keep or ord(c) > 127 else " " for c in name).strip(" .") or "Game"


def default_folder(name):
    return game_folder(GAMES_ROOT, name)


def game_folder(base, name):
    """base + the game name (a new folder for the game, so its files don't land loose in base)."""
    sub = safe_folder_name(name)
    if os.path.normcase(os.path.basename(os.path.normpath(base))) == os.path.normcase(sub):
        return os.path.normpath(base)  # the game's own folder was picked already
    return os.path.join(base, sub)


def setup_kind(path):
    """'msi', 'inno', 'nsis' or 'other' (the first three let us choose the install folder)."""
    if path.lower().endswith(".msi"):
        return "msi"
    try:
        with open(path, "rb") as f:
            head = f.read(8 << 20)
    except OSError:
        return "other"
    if b"Inno Setup" in head or b"JR.Inno.Setup" in head:
        return "inno"
    if b"Nullsoft" in head or b"NullsoftInst" in head:
        return "nsis"
    return "other"


def linux_setup_cmd(path, folder, silent):
    """Linux: the command that runs a Windows setup with Wine (folder given as Wine sees it, Z:\\...).
    A list, so folders with spaces stay whole."""
    from .system import needs_wine, wine_cmd, to_wine_path
    if not needs_wine(path):  # a Linux installer (.sh / .run, e.g. GOG's): runs as it is, with its own window
        return ["bash", path] if path.endswith(".sh") and not os.access(path, os.X_OK) else [path]
    w, kind = to_wine_path(folder), setup_kind(path)
    if kind == "msi":
        return wine_cmd(path, *(["/qn", "/norestart"] if silent else []), *[f"{p}={w}" for p in ("TARGETDIR", "INSTALLDIR", "INSTALLFOLDER", "APPLICATIONFOLDER")])
    if kind == "inno":
        return wine_cmd(path, *(["/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"] if silent else []), f"/DIR={w}")
    if kind == "nsis":
        return wine_cmd(path, *(["/S"] if silent else []), f"/D={w}")
    return wine_cmd(path)


def setup_command(path, folder):
    """(program, parameters) that start the setup wizard with our install folder filled in."""
    if os.name != "nt":
        return linux_setup_cmd(path, folder, silent=False), ""
    kind = setup_kind(path)
    if kind == "msi":
        props = " ".join(f'{p}="{folder}"' for p in ("TARGETDIR", "INSTALLDIR", "INSTALLFOLDER", "APPLICATIONFOLDER"))
        return "msiexec.exe", f'/i "{path}" {props}'
    if kind == "inno":
        return path, f'/DIR="{folder}"'
    if kind == "nsis":
        return path, f"/D={folder}"  # NSIS wants it last and without quotes
    return path, ""


def silent_command(path, folder):
    """(program, parameters, verb) that install with no setup window, or None if this setup can't."""
    kind = setup_kind(path)
    if os.name != "nt":
        return None if kind == "other" else (linux_setup_cmd(path, folder, silent=True), "", "open")
    if kind == "msi":  # msiexec can't ask for admin rights when silent, so it's asked for first ("runas")
        props = " ".join(f'{p}="{folder}"' for p in ("TARGETDIR", "INSTALLDIR", "INSTALLFOLDER", "APPLICATIONFOLDER"))
        return "msiexec.exe", f'/i "{path}" /qn /norestart {props}', "runas"
    if kind == "inno":
        return path, f'/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /SP- /DIR="{folder}"', "open"
    if kind == "nsis":
        return path, f"/S /D={folder}", "open"
    return None


def bundle_size(path):
    """The setup file plus its data files next to it (setup-1.bin, data.cab, ...)."""
    d = os.path.dirname(path)
    stem = os.path.splitext(os.path.basename(path))[0].lower()
    total = 0
    try:
        for e in os.scandir(d):
            n = e.name.lower()
            if e.is_file() and (e.path == path or (n.startswith(stem) and n.endswith((".bin", ".cab")))
                                or n.endswith((".bin", ".cab")) and n.startswith(("data", "setup"))):
                total += e.stat().st_size
    except OSError:
        pass
    return total or os.path.getsize(path)


def msi_total(path):
    """Exact size of everything an .msi installs (Windows Installer's own file list), or 0."""
    if os.name != "nt":
        return 0
    script = ('$i = New-Object -ComObject WindowsInstaller.Installer; '
              '$db = $i.GetType().InvokeMember("OpenDatabase", "InvokeMethod", $null, $i, @($env:ML_MSI, 0)); '
              '$v = $db.GetType().InvokeMember("OpenView", "InvokeMethod", $null, $db, @("SELECT FileSize FROM File")); '
              '[void]$v.GetType().InvokeMember("Execute", "InvokeMethod", $null, $v, $null); $t = 0; '
              'while (($r = $v.GetType().InvokeMember("Fetch", "InvokeMethod", $null, $v, $null)) -ne $null) '
              '{ $t += $r.GetType().InvokeMember("IntegerData", "GetProperty", $null, $r, 1) }; $t')
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             env={**os.environ, "ML_MSI": path}, capture_output=True, text=True,
                             timeout=60, creationflags=NO_WINDOW).stdout
        return int(out.strip().splitlines()[-1])
    except Exception:
        return 0


def folder_size(folder):
    total = 0
    for base, _subs, files in os.walk(folder):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(base, f))
            except OSError:
                pass
    return total


class Progress:
    """How far a setup is, from how much it has written to the game folder.
    .msi files tell their exact size; other setups are guessed from the setup's own size (games
    usually take a bit more space installed than packed), and the guess grows if it was too small."""

    def __init__(self, setup, folder, exact_total=0):
        self.folder = folder
        self.exact = bool(exact_total)
        self.total = exact_total or int(bundle_size(setup) * 1.3)
        self.start = folder_size(folder) if os.path.isdir(folder) else 0
        self.written, self.speed, self.at = 0, 0.0, time.monotonic()

    def update(self):
        now = time.monotonic()
        written = max(0, (folder_size(self.folder) if os.path.isdir(self.folder) else 0) - self.start)
        dt = now - self.at
        if dt > 0:
            self.speed = 0.6 * self.speed + 0.4 * max(0, written - self.written) / dt
        self.written, self.at = written, now
        if not self.exact and written > self.total * 0.95:
            self.total = int(written / 0.95)  # the guess was too small: keep it just ahead (stays under 100%)
        return self.fraction()

    def fraction(self):
        return min(0.99, self.written / self.total) if self.total else 0.0

    def eta(self):
        return (self.total - self.written) / self.speed if self.speed > 1 << 16 else None


def run_and_wait(program, params, cwd=None, verb="open", tick=None, procs=None, owner_title=None):
    """Starts the setup the way a double-click does (Windows asks for admin rights if it needs them)
    and waits until it - and anything it started, like the real installer it unpacked - has closed.
    tick() is called every couple of seconds meanwhile; procs (a set) gets the setup's processes.
    Returns the setup's exit code (0 = fine)."""
    if os.name != "nt":  # Linux: program is a command list (Windows programs go through Wine)
        import shlex
        from .system import needs_wine, wine_cmd, wine_env
        if isinstance(program, list):
            cmd = program
        else:
            cmd = [program, *(shlex.split(params) if params else [])]
            if needs_wine(program):
                cmd = wine_cmd(*cmd)
        wine = "wine" in os.path.basename(cmd[0]) or (len(cmd) > 1 and cmd[0].endswith("/wine"))
        proc = subprocess.Popen(cmd, cwd=cwd, env=wine_env() if wine else None, stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            me = psutil.Process(proc.pid)
        except psutil.Error:
            me = None
        n = 0
        while proc.poll() is None:
            time.sleep(1)
            if procs is not None:
                if me:
                    procs.add(me)
                procs |= _children(proc.pid)
            n += 1
            if tick and n % 2 == 0:
                tick()
        return proc.returncode
    import ctypes
    from ctypes import wintypes

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.ULONG), ("hwnd", wintypes.HWND),
                    ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
                    ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
                    ("dwHotKey", wintypes.DWORD), ("hIcon", wintypes.HANDLE), ("hProcess", wintypes.HANDLE)]

    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    ole32 = ctypes.WinDLL("ole32")
    shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
    shell32.ShellExecuteExW.restype = wintypes.BOOL
    kernel32.GetProcessId.argtypes = [wintypes.HANDLE]
    kernel32.GetProcessId.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.WaitForSingleObject.restype = wintypes.DWORD
    kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel32.GetExitCodeProcess.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.AllowSetForegroundWindow.argtypes = [wintypes.DWORD]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    # SEE_MASK_NOCLOSEPROCESS (0x40: give us the process to wait for) | SEE_MASK_NOASYNC (0x100).
    # Never SEE_MASK_FLAG_NO_UI (0x400): it also hides Windows' admin-rights question, which then counts as "No".
    info.fMask = 0x40 | 0x100
    info.hwnd = user32.FindWindowW(None, owner_title) if owner_title else None  # the question belongs to our window
    info.lpVerb = verb
    info.lpFile = program
    info.lpParameters = params or None
    info.lpDirectory = cwd or None
    info.nShow = 1
    ole32.CoInitializeEx(None, 0x2 | 0x4)  # Windows wants COM ready in this thread for ShellExecuteEx
    try:
        user32.AllowSetForegroundWindow(0xFFFFFFFF)  # ASFW_ANY: the setup / admin question may come to the front
        if not shell32.ShellExecuteExW(ctypes.byref(info)):
            err = ctypes.get_last_error()
            if err == 1223:  # ERROR_CANCELLED
                raise PermissionError("Windows' admin-rights question was closed or answered with No.")
            raise ctypes.WinError(err)
    finally:
        ole32.CoUninitialize()
    if not info.hProcess:
        return 0
    pid = kernel32.GetProcessId(info.hProcess)
    family = set()
    try:
        family.add(psutil.Process(pid))
    except psutil.Error:
        pass
    n = 0
    while kernel32.WaitForSingleObject(info.hProcess, 1000) == 0x102:  # WAIT_TIMEOUT: still running
        family |= _children(pid)
        if procs is not None:
            procs |= family
        n += 1
        if tick and n % 2 == 0:
            tick()
    code = wintypes.DWORD()
    kernel32.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    kernel32.CloseHandle(info.hProcess)
    # setups that unpack themselves and start the real installer, then exit
    while True:
        family = {p for p in family if _alive(p)}
        for p in list(family):
            family |= _children(p.pid)
        if procs is not None:
            procs |= family
        if not family:
            return code.value
        time.sleep(2)
        tick and tick()


def _alive(p):
    try:
        return p.is_running() and p.status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def _children(pid):
    try:
        return set(psutil.Process(pid).children(recursive=True))
    except psutil.Error:
        return set()


# ---------- what did the setup install?
def _watch_roots(folder):
    if os.name != "nt":  # Linux: ~/Games, the chosen folder's parent, and Program Files in the Wine prefix
        from .system import wine_prefix
        c = os.path.join(wine_prefix(), "drive_c")
        roots = [GAMES_ROOT, os.path.dirname(folder) if folder else None, os.path.join(c, "Program Files"),
                 os.path.join(c, "Program Files (x86)"), os.path.join(c, "GOG Games"), os.path.join(c, "Games")]
        return {os.path.normcase(r) for r in roots if r and os.path.isdir(r)}
    env = os.environ.get
    roots = [env("ProgramFiles"), env("ProgramFiles(x86)"), env("ProgramW6432"), GAMES_ROOT,
             env("LOCALAPPDATA") and os.path.join(env("LOCALAPPDATA"), "Programs"),
             os.path.dirname(folder) if folder else None]
    return {os.path.normcase(r) for r in roots if r and os.path.isdir(r)}


def _shortcut_dirs():
    if os.name != "nt":
        return []
    env = os.environ.get
    dirs = [env("APPDATA") and os.path.join(env("APPDATA"), r"Microsoft\Windows\Start Menu\Programs"),
            env("ProgramData") and os.path.join(env("ProgramData"), r"Microsoft\Windows\Start Menu\Programs"),
            env("USERPROFILE") and os.path.join(env("USERPROFILE"), "Desktop"),
            env("PUBLIC") and os.path.join(env("PUBLIC"), "Desktop")]
    return [d for d in dirs if d and os.path.isdir(d)]


def snapshot(folder):
    """What's there before the setup runs (folders in the usual install places, shortcuts)."""
    dirs = set()
    for root in _watch_roots(folder):
        try:
            dirs |= {os.path.normcase(e.path) for e in os.scandir(root) if e.is_dir()}
        except OSError:
            pass
    links = set()
    for d in _shortcut_dirs():
        for base, _sub, files in os.walk(d):
            links |= {os.path.join(base, f) for f in files if f.lower().endswith(".lnk")}
    return {"folder": folder, "dirs": dirs, "links": links}


def resolve_shortcuts(paths):
    """{shortcut: target} for .lnk files (asks Windows' own shortcut reader)."""
    if not paths or os.name != "nt":
        return {}
    script = ("$s = New-Object -ComObject WScript.Shell; "
              "$env:ML_LINKS -split \"`n\" | ForEach-Object { if ($_) { $_ + \"`t\" + $s.CreateShortcut($_).TargetPath } }")
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             env={**os.environ, "ML_LINKS": "\n".join(paths)}, capture_output=True,
                             text=True, timeout=30, creationflags=NO_WINDOW).stdout
    except Exception:
        return {}
    return dict(line.split("\t", 1) for line in out.splitlines() if "\t" in line)


def make_shortcut(link, target, icon=None):
    if os.name != "nt":
        return
    script = ("$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:ML_LINK); "
              "$s.TargetPath = $env:ML_TARGET; $s.WorkingDirectory = Split-Path $env:ML_TARGET; "
              "$s.IconLocation = $env:ML_TARGET; $s.Save()")
    os.makedirs(os.path.dirname(link), exist_ok=True)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                   env={**os.environ, "ML_LINK": link, "ML_TARGET": target}, capture_output=True,
                   timeout=30, creationflags=NO_WINDOW)


def _similar(name, path):
    a = set(re.findall(r"[a-z0-9]+", name.lower()))
    b = set(re.findall(r"[a-z0-9]+", os.path.splitext(os.path.basename(path))[0].lower()))
    joined = re.sub(r"[^a-z0-9]", "", name.lower())
    stem = re.sub(r"[^a-z0-9]", "", os.path.splitext(os.path.basename(path))[0].lower())
    return len(a & b) + (2 if joined and stem and (joined in stem or stem in joined) else 0)


def find_game(name, before):
    """After the setup closed: [(exe, install folder)] best first."""
    folder = before["folder"]
    new_dirs = []
    if folder and os.path.isdir(folder) and os.listdir(folder):
        new_dirs.append(folder)
    for root in _watch_roots(folder):
        try:
            for e in os.scandir(root):
                p = os.path.normcase(e.path)
                if e.is_dir() and p not in before["dirs"] and p != os.path.normcase(folder or ""):
                    new_dirs.append(e.path)
        except OSError:
            pass

    links = []
    for d in _shortcut_dirs():
        for base, _sub, files in os.walk(d):
            links += [os.path.join(base, f) for f in files
                      if f.lower().endswith(".lnk") and os.path.join(base, f) not in before["links"]]
    from_links = {t for t in resolve_shortcuts(links).values()
                  if t.lower().endswith(".exe") and os.path.isfile(t) and not NOT_GAME.search(os.path.basename(t))}

    scored = {}
    for t in from_links:  # the setup made a shortcut to it: very likely the game
        scored[t] = (3 + _similar(name, t), os.path.getsize(t))
    for d in new_dirs:
        for base, subs, files in os.walk(d):
            if base[len(d):].count(os.sep) >= 4:
                subs[:] = []
            for f in files:
                if f.lower().endswith(".exe") and not NOT_GAME.search(f):
                    p = os.path.join(base, f)
                    try:
                        size = os.path.getsize(p)
                    except OSError:
                        continue
                    old = scored.get(p, (0, 0))
                    scored[p] = (max(old[0], _similar(name, p) - base[len(d):].count(os.sep) * 0.5), size)
    best = sorted(scored, key=lambda p: scored[p], reverse=True)

    def home(exe):  # the game's top folder (so playtime counts any of its programs)
        n = os.path.normcase(exe)
        for d in new_dirs:
            if n.startswith(os.path.normcase(d) + os.sep):
                return d
        return os.path.dirname(exe)
    return [(p, home(p)) for p in best]


def rom_title(path):
    """'Super Mario 64 (USA) [!].z64' -> 'Super Mario 64'"""
    stem = os.path.splitext(os.path.basename(path))[0]
    stem = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", stem).replace("_", " ")
    return re.sub(r"\s+", " ", stem).strip() or os.path.basename(path)


# ---------- deleting a game that was added by hand
def find_uninstaller(folder):
    """The game's own uninstaller in its folder (Inno: unins000.exe, NSIS: uninstall.exe), or None."""
    try:
        names = sorted(e.name for e in os.scandir(folder) if e.is_file())
    except OSError:
        return None
    for n in names:
        if re.fullmatch(r"(?i)unins\d*\.exe|uninstall(er)?\.exe|uninst\.exe", n):
            return os.path.join(folder, n)
    return None


def _protected():
    if os.name != "nt":  # Linux: system folders, your home and what's directly in it, Wine's own folders
        from .system import wine_prefix
        home = os.path.expanduser("~")
        c = os.path.join(wine_prefix(), "drive_c")
        paths = ["/", "/usr", "/opt", "/home", "/mnt", "/media", "/run/media", "/var", "/etc", "/tmp", home, GAMES_ROOT,
                 wine_prefix(), c, os.path.join(c, "Program Files"), os.path.join(c, "Program Files (x86)"),
                 os.path.join(home, ".local"), os.path.join(home, ".local", "share"), os.path.join(home, ".config"),
                 os.path.join(home, "Games", "Heroic"),
                 os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))]  # this launcher
        try:
            paths += [e.path for e in os.scandir(home) if e.is_dir()]
        except OSError:
            pass
        return [os.path.normcase(os.path.normpath(p)) for p in paths]
    env = os.environ.get
    home = env("USERPROFILE") or os.path.expanduser("~")
    paths = [home, env("SystemRoot"), env("ProgramFiles"), env("ProgramFiles(x86)"), env("ProgramW6432"),
             env("ProgramData"), env("APPDATA"), env("LOCALAPPDATA"), env("PUBLIC"), GAMES_ROOT,
             env("LOCALAPPDATA") and os.path.join(env("LOCALAPPDATA"), "Programs"),
             os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),  # this launcher
             ]
    try:
        paths += [e.path for e in os.scandir(home) if e.is_dir()]  # Desktop, Downloads, Documents, ...
    except OSError:
        pass
    return [os.path.normcase(os.path.normpath(p)) for p in paths if p]


def safe_game_folder(folder, launch):
    """True if folder is clearly this one game's own folder, so deleting it can't hit anything else."""
    if not folder or not os.path.isdir(folder):
        return False
    f = os.path.normcase(os.path.normpath(os.path.abspath(folder)))
    drive, rest = os.path.splitdrive(f)
    if rest.strip("\\/") == "":  # a whole drive like D:\
        return False
    exe = os.path.normcase(os.path.normpath(os.path.abspath(launch or "")))
    if not exe.startswith(f + os.sep):  # the game's .exe must be inside it
        return False
    for p in _protected():
        if f == p or p.startswith(f + os.sep):  # a protected folder, or a folder holding one
            return False
    return True


def recycle(path):
    """Moves a file or folder to the Recycle Bin (Windows warns first if it's too big for the bin)."""
    if os.name != "nt":  # Linux: the Trash, like the file manager
        from .system import trash
        trash(path)
        return
    import ctypes
    from ctypes import wintypes

    class SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR), ("fFlags", ctypes.c_ushort), ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]

    shell32 = ctypes.WinDLL("shell32")
    shell32.SHFileOperationW.argtypes = [ctypes.POINTER(SHFILEOPSTRUCTW)]
    op = SHFILEOPSTRUCTW()
    op.wFunc = 3  # FO_DELETE
    op.pFrom = os.path.abspath(path) + "\0"  # (the API wants it ending in two zero characters)
    # FOF_ALLOWUNDO (Recycle Bin) | FOF_NOCONFIRMATION (we asked already) | FOF_WANTNUKEWARNING
    # (Windows asks before deleting for good, if it doesn't fit in the bin) | FOF_NOERRORUI
    op.fFlags = 0x40 | 0x10 | 0x4000 | 0x400
    err = shell32.SHFileOperationW(ctypes.byref(op))
    if op.fAnyOperationsAborted:
        raise InterruptedError("Deleting was cancelled.")
    if err:
        raise OSError(f"Windows couldn't delete it (error {err}). Is the game still running?")


# ---------- muting a setup (its music) in Windows' volume mixer
_CLSID_DEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_DEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_SESSION_MANAGER2 = "77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"
_IID_SESSION_CONTROL2 = "BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"
_IID_SIMPLE_VOLUME = "87CE5498-68D6-44E5-9215-6DA47EF883D8"


def mute_processes(pids):
    """Mutes the sound of these processes (their audio sessions on the default speakers), like
    clicking their speaker in the volume mixer. Returns how many sessions were muted."""
    if not pids:
        return 0
    if os.name != "nt":
        return _mute_linux(pids)
    import ctypes
    import uuid
    from ctypes import wintypes
    P = ctypes.POINTER

    def guid(s):
        return ctypes.byref((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(s).bytes_le))

    def method(obj, index, *argtypes):  # calls a COM method by its place in the object's table
        table = ctypes.cast(obj, P(P(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *argtypes)(table[index])
        return lambda *a: fn(obj, *a)

    def release(obj):
        if obj is not None and obj.value:
            table = ctypes.cast(obj, P(P(ctypes.c_void_p))).contents
            ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[2])(obj)

    def query(obj, iid):
        out = ctypes.c_void_p()
        method(obj, 0, ctypes.c_void_p, P(ctypes.c_void_p))(guid(iid), ctypes.byref(out))  # QueryInterface
        return out

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                       P(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    started = ole32.CoInitializeEx(None, 0x2)  # S_OK / S_FALSE (already) -> balance with CoUninitialize
    held, muted = [], 0
    try:
        devices = ctypes.c_void_p()
        ole32.CoCreateInstance(guid(_CLSID_DEVICE_ENUMERATOR), None, 23, guid(_IID_DEVICE_ENUMERATOR),
                               ctypes.byref(devices))
        held.append(devices)
        speakers = ctypes.c_void_p()  # GetDefaultAudioEndpoint(eRender, eMultimedia)
        method(devices, 4, ctypes.c_int, ctypes.c_int, P(ctypes.c_void_p))(0, 1, ctypes.byref(speakers))
        held.append(speakers)
        manager = ctypes.c_void_p()  # IMMDevice::Activate(IAudioSessionManager2)
        method(speakers, 3, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, P(ctypes.c_void_p))(
            guid(_IID_SESSION_MANAGER2), 23, None, ctypes.byref(manager))
        held.append(manager)
        sessions = ctypes.c_void_p()  # GetSessionEnumerator
        method(manager, 5, P(ctypes.c_void_p))(ctypes.byref(sessions))
        held.append(sessions)
        count = ctypes.c_int()
        method(sessions, 3, P(ctypes.c_int))(ctypes.byref(count))
        for i in range(count.value):
            control = ctypes.c_void_p()
            method(sessions, 4, ctypes.c_int, P(ctypes.c_void_p))(i, ctypes.byref(control))
            control2 = volume = None
            try:
                control2 = query(control, _IID_SESSION_CONTROL2)
                pid = wintypes.DWORD()
                method(control2, 14, P(wintypes.DWORD))(ctypes.byref(pid))  # GetProcessId
                if pid.value in pids:
                    volume = query(control, _IID_SIMPLE_VOLUME)
                    method(volume, 5, wintypes.BOOL, ctypes.c_void_p)(True, None)  # SetMute(TRUE)
                    muted += 1
            except OSError:
                pass
            finally:
                for obj in (volume, control2, control):
                    release(obj)
    except OSError:
        pass
    finally:
        for obj in reversed(held):
            release(obj)
        if started >= 0:
            ole32.CoUninitialize()
    return muted


def _mute_linux(pids):
    """Linux: mutes these processes' sound streams in PulseAudio / PipeWire (what pavucontrol shows)."""
    pactl = shutil.which("pactl")
    if not pactl:
        return 0
    try:
        out = subprocess.run([pactl, "list", "sink-inputs"], capture_output=True, text=True, timeout=10,
                             env=dict(os.environ, LC_ALL="C")).stdout
    except Exception:
        return 0
    muted = 0
    for block in re.split(r"\n(?=Sink Input #)", out):
        m = re.match(r"Sink Input #(\d+)", block.strip())
        pid = re.search(r'application\.process\.id = "(\d+)"', block)
        if m and pid and int(pid.group(1)) in pids and not re.search(r"Mute: yes", block):
            if subprocess.run([pactl, "set-sink-input-mute", m.group(1), "1"], capture_output=True).returncode == 0:
                muted += 1
    return muted
