"""The few things that work differently on Windows and Linux: where data lives, opening links and
folders, starting programs (Windows games run through Wine on Linux), and finding Wine."""

import glob
import os
import shutil
import subprocess
import sys

IS_WIN = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")
HOME = os.path.expanduser("~")
BIN_NAME = "Recycle Bin" if IS_WIN else "Trash"  # where deleted things go


def data_dir():
    """Windows: %APPDATA%\\MiniLauncher. Linux: ~/.local/share/MiniLauncher (or $XDG_DATA_HOME)."""
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA", HOME), "MiniLauncher")
    return os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "MiniLauncher")


def _detached(cmd, cwd=None, env=None):
    """Starts a program that outlives the launcher, without a console window, and without its output."""
    kw = dict(cwd=cwd or None, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if IS_WIN:
        kw["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    else:
        kw["start_new_session"] = True
    return subprocess.Popen(cmd, **kw)


def open_uri(target):
    """Opens a link (steam://..., https://...) or a file/folder with its usual app, like a double-click."""
    if IS_WIN:
        os.startfile(target)
    elif sys.platform == "darwin":
        _detached(["open", target])
    else:
        opener = shutil.which("xdg-open") or shutil.which("gio")
        if not opener:
            raise OSError("No program to open links (xdg-open) was found.")
        _detached([opener, "open", target] if opener.endswith("gio") else [opener, target])


# ---------- Wine (Windows programs on Linux)
def find_wine():
    """The Wine to use: $ML_WINE, a Wine from Heroic or Lutris (usually the newest, best for games),
    or the system's wine. None if there's none."""
    if IS_WIN:
        return None
    env = os.environ.get("ML_WINE")
    if env and os.path.exists(env):
        return env
    roots = [os.path.join(HOME, ".config", "heroic", "tools", "wine"),
             os.path.join(HOME, ".var", "app", "com.heroicgameslauncher.hgl", "config", "heroic", "tools", "wine"),
             os.path.join(HOME, ".local", "share", "lutris", "runners", "wine")]
    found = []
    for root in roots:
        found += [p for p in glob.glob(os.path.join(root, "*", "bin", "wine")) if os.access(p, os.X_OK)]
    if found:
        return sorted(found, key=os.path.getmtime)[-1]  # the newest one
    return shutil.which("wine")


def wine_prefix():
    """The launcher's own Wine "C: drive" for games it starts or installs with Wine."""
    path = os.environ.get("ML_WINEPREFIX") or os.path.join(data_dir(), "wineprefix")
    os.makedirs(path, exist_ok=True)
    return path


def wine_env():
    env = dict(os.environ, WINEPREFIX=wine_prefix())
    env.setdefault("WINEDEBUG", "-all")
    return env


def to_wine_path(path):
    """/home/me/Games/X -> Z:\\home\\me\\Games\\X (how Windows programs see Linux folders)."""
    return "Z:" + os.path.abspath(path).replace("/", "\\")


def needs_wine(path):
    return not IS_WIN and path.lower().endswith((".exe", ".msi", ".bat"))


def wine_cmd(program, *args):
    """The command that runs a Windows program on Linux, or raises if Wine isn't installed."""
    wine = find_wine()
    if not wine:
        raise OSError("This is a Windows program, and Wine isn't installed. Install Wine (or Heroic or "
                      "Lutris, which bring their own) and try again.")
    if program.lower().endswith(".msi"):
        return [wine, "msiexec", "/i", program, *args]
    return [wine, program, *args]


def run_program(path, args=(), cwd=None):
    """Starts a game or program. Windows: normally, or like a double-click when it asks for admin
    rights. Linux: directly, or through Wine for Windows programs."""
    cwd = cwd or os.path.dirname(path) or None
    if IS_WIN:
        try:
            return subprocess.Popen([path, *args], cwd=cwd)
        except OSError as e:
            if getattr(e, "winerror", None) != 740:
                raise
            # 740: the game asks for admin rights; a double-click-style start lets Windows ask for them
            os.startfile(path, "open", subprocess.list2cmdline(list(args)), cwd)
            return None
    if needs_wine(path):
        return _detached(wine_cmd(path, *args), cwd=cwd, env=wine_env())
    if not os.access(path, os.X_OK) and os.path.isfile(path):
        try:  # downloaded Linux games sometimes lose the "can run" flag
            os.chmod(path, os.stat(path).st_mode | 0o111)
        except OSError:
            pass
    return _detached([path, *args], cwd=cwd)


# ---------- the Trash (Linux): deleting puts things where the file manager can bring them back
def trash(path):
    """Moves a file or folder to the Trash (freedesktop.org Trash, like the file manager does)."""
    for tool in (["gio", "trash"], ["trash-put"], ["kioclient", "move", None, "trash:/"]):
        exe = shutil.which(tool[0])
        if exe:
            cmd = [exe] + [path if t is None else t for t in tool[1:]] + ([] if None in tool else [path])
            if subprocess.run(cmd, capture_output=True).returncode == 0 and not os.path.lexists(path):
                return
    # no tool: do it the way the Trash specification says (same as the file managers)
    import datetime
    import urllib.parse
    base = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(HOME, ".local", "share"), "Trash")
    files, info = os.path.join(base, "files"), os.path.join(base, "info")
    os.makedirs(files, exist_ok=True)
    os.makedirs(info, exist_ok=True)
    name = os.path.basename(path.rstrip("/"))
    stem, n = name, 1
    while os.path.lexists(os.path.join(files, name)) or os.path.exists(os.path.join(info, name + ".trashinfo")):
        n += 1
        name = f"{stem}.{n}"
    with open(os.path.join(info, name + ".trashinfo"), "w", encoding="utf-8") as f:
        f.write(f"[Trash Info]\nPath={urllib.parse.quote(os.path.abspath(path))}\n"
                f"DeletionDate={datetime.datetime.now().strftime('%Y-%m-%dT%H:%M:%S')}\n")
    shutil.move(path, os.path.join(files, name))


# ---------- shortcuts (Linux): .desktop files, for the app menu and the desktop
def desktop_dir():
    try:
        out = subprocess.run(["xdg-user-dir", "DESKTOP"], capture_output=True, text=True, timeout=5).stdout.strip()
        if out and os.path.isdir(out):
            return out
    except Exception:
        pass
    return os.path.join(HOME, "Desktop")


def _desktop_quote(arg):
    """Quoting the way .desktop files want it (double quotes; \\ " ` $ escaped; % doubled)."""
    arg = arg.replace("%", "%%")
    if not any(c in arg for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return arg
    return '"' + "".join("\\" + c if c in '"`$\\' else c for c in arg) + '"'


def make_desktop_entry(path, name, exe, args=(), icon=None):
    """Writes a .desktop shortcut (Linux) that starts exe (through Wine if it's a Windows program)."""
    cmd = wine_cmd(exe, *args) if needs_wine(exe) else [exe, *args]
    if needs_wine(exe):
        cmd = ["env", f"WINEPREFIX={wine_prefix()}", *cmd]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write("[Desktop Entry]\nType=Application\n"
                f"Name={name}\nExec={' '.join(_desktop_quote(c) for c in cmd)}\n"
                f"Path={os.path.dirname(exe)}\n" + (f"Icon={icon}\n" if icon else "") + "Categories=Game;\n")
    os.chmod(path, 0o755)


def run_in_terminal(cmd):
    """Linux: runs a command in a terminal window (for programs that ask you to type something)."""
    import shlex
    line = " ".join(shlex.quote(c) for c in cmd) + "; echo; read -p 'Press Enter to close…' _"
    terminals = [("x-terminal-emulator", ["-e", "bash", "-c", line]), ("gnome-terminal", ["--", "bash", "-c", line]),
                 ("kgx", ["--", "bash", "-c", line]), ("konsole", ["-e", "bash", "-c", line]),
                 ("xfce4-terminal", ["-x", "bash", "-c", line]), ("mate-terminal", ["-x", "bash", "-c", line]),
                 ("tilix", ["-e", "bash", "-c", line]), ("kitty", ["bash", "-c", line]),
                 ("alacritty", ["-e", "bash", "-c", line]), ("foot", ["bash", "-c", line]),
                 ("wezterm", ["start", "--", "bash", "-c", line]), ("xterm", ["-e", "bash", "-c", line])]
    for name, args in terminals:
        exe = shutil.which(name)
        if exe:
            return _detached([exe, *args])
    raise OSError("No terminal program was found to run: " + " ".join(cmd))
