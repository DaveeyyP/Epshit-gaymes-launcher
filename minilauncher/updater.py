"""Updates: on startup the launcher asks GitHub for the newest release; if it's newer, it downloads that
system's installer, checks it, installs it quietly and restarts. Library and settings stay (they're in
the data folder, not the program folder). Running from source files ("dev") never updates itself."""

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import urllib.request

from .config import GITHUB_REPO, USER_AGENT
from .system import IS_WIN, HOME
from .version import VERSION

API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ASSET = "EpshitGaymesLauncher-Windows-Setup.exe" if IS_WIN else "EpshitGaymesLauncher-Linux-Installer.sh"
LINUX_COMMAND = os.path.join(HOME, ".local", "bin", "epshit-gaymes-launcher")


def parse(version):
    """'v1.0.12' -> (1, 0, 12); None for 'dev' or nonsense."""
    nums = re.findall(r"\d+", version or "")
    return tuple(int(n) for n in nums[:4]) if nums else None


def can_update():
    """Only installed copies update themselves: never the source files you're working on."""
    if parse(VERSION) is None:
        return False
    if IS_WIN:
        return bool(getattr(sys, "frozen", False))
    return os.path.exists(LINUX_COMMAND)


def check():
    """The newest release if it's newer than this one: {"version", "url", "size", "digest"}, else None."""
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    tag = data.get("tag_name") or ""
    if data.get("draft") or data.get("prerelease") or not parse(tag) or not parse(VERSION):
        return None
    if parse(tag) <= parse(VERSION):
        return None
    asset = next((a for a in data.get("assets") or [] if a.get("name") == ASSET), None)
    if not asset:
        return None  # (the build for this system isn't attached yet)
    return {"version": tag.lstrip("v"), "url": asset["browser_download_url"], "size": asset.get("size"),
            "digest": asset.get("digest") or ""}


def download(info, progress=None):
    """Downloads the installer and checks it (size, and GitHub's SHA-256 when it lists one). Returns its path."""
    path = os.path.join(tempfile.gettempdir(), f"{info['version']}-{ASSET}")
    sha = hashlib.sha256()
    done = 0
    req = urllib.request.Request(info["url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "wb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress and info.get("size"):
                progress(done / info["size"])
    if info.get("size") and done != info["size"]:
        os.remove(path + ".part")
        raise OSError("The download was incomplete. Try again later.")
    want = info.get("digest", "")
    if want.startswith("sha256:") and want[7:].lower() != sha.hexdigest():
        os.remove(path + ".part")
        raise OSError("The downloaded update didn't match GitHub's checksum, so it wasn't installed.")
    os.replace(path + ".part", path)
    return path


# The update window on Windows (PowerShell + WinForms, both built into Windows): it waits until the
# launcher has closed (its files are locked while it runs) and runs the installer silently; the installer
# starts the new launcher (if it fails, this opens the old one). It's a separate program because the
# launcher's own files get replaced meanwhile.
WIN_HELPER = r"""
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$launcherPid = __PID__
$setup = __SETUP__
$log = __LOG__
$exe = __EXE__
$logo = __LOGO__
$version = __VERSION__

$form = New-Object System.Windows.Forms.Form
$form.Text = "Updating Epshit Gaymes Launcher"
$form.FormBorderStyle = "None"
$form.StartPosition = "CenterScreen"
$form.ClientSize = New-Object System.Drawing.Size(460, 300)
$form.BackColor = [System.Drawing.Color]::FromArgb(7, 7, 12)
$form.TopMost = $true
try { $form.Icon = [System.Drawing.Icon]::ExtractAssociatedIcon($exe) } catch { }
$form.Add_Paint({ param($s, $e)
  $pen = New-Object System.Drawing.Pen([System.Drawing.Color]::FromArgb(168, 85, 247), 2)
  $e.Graphics.DrawRectangle($pen, 1, 1, $s.ClientSize.Width - 2, $s.ClientSize.Height - 2)
})

$pic = New-Object System.Windows.Forms.PictureBox
$pic.SizeMode = "Zoom"
$pic.Size = New-Object System.Drawing.Size(124, 124)
$pic.Location = New-Object System.Drawing.Point(168, 26)
try { $pic.Image = [System.Drawing.Image]::FromStream((New-Object System.IO.MemoryStream(, [System.IO.File]::ReadAllBytes($logo)))) } catch { }
$form.Controls.Add($pic)

$title = New-Object System.Windows.Forms.Label
$title.Text = "Updating to version $version"
$title.Font = New-Object System.Drawing.Font("Segoe UI", 15, [System.Drawing.FontStyle]::Bold)
$title.ForeColor = [System.Drawing.Color]::White
$title.TextAlign = "MiddleCenter"
$title.SetBounds(0, 160, 460, 36)
$form.Controls.Add($title)

$sub = New-Object System.Windows.Forms.Label
$sub.Text = "Waiting for the launcher to close..."
$sub.Font = New-Object System.Drawing.Font("Segoe UI", 10)
$sub.ForeColor = [System.Drawing.Color]::FromArgb(160, 156, 190)
$sub.TextAlign = "MiddleCenter"
$sub.SetBounds(0, 198, 460, 24)
$form.Controls.Add($sub)

$bar = New-Object System.Windows.Forms.ProgressBar
$bar.Style = "Marquee"
$bar.MarqueeAnimationSpeed = 25
$bar.SetBounds(70, 244, 320, 10)
$form.Controls.Add($bar)

$script:stage = "wait"
$script:started = Get-Date
$script:proc = $null
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = 300
$timer.Add_Tick({
  if ($script:stage -eq "wait") {
    $p = Get-Process -Id $launcherPid -ErrorAction SilentlyContinue
    if ($p -and -not $p.HasExited) {
      if (((Get-Date) - $script:started).TotalSeconds -gt 30) { Stop-Process -Id $launcherPid -Force -ErrorAction SilentlyContinue }
      return
    }
    $sub.Text = "Installing the update..."
    $script:proc = Start-Process -FilePath $setup -PassThru -ArgumentList @("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/LOG=`"$log`"")
    $script:stage = "install"
  } elseif ($script:stage -eq "install" -and $script:proc.HasExited) {
    $timer.Stop()
    if ($script:proc.ExitCode -eq 0) {
      $sub.Text = "Done! Opening the launcher..."
      $bar.Style = "Continuous"
      $bar.Value = 100
      # (the installer itself starts the new version)
    } else {
      [System.Windows.Forms.MessageBox]::Show("The update couldn't be installed (code $($script:proc.ExitCode)). The launcher opens with the version you had.`n`nDetails: $log", "Epshit Gaymes Launcher") | Out-Null
      Start-Process -FilePath $exe
    }
    $script:stage = "done"
    $close = New-Object System.Windows.Forms.Timer
    $close.Interval = 900
    $close.Add_Tick({ $form.Close() })
    $close.Start()
  }
})
$timer.Start()
[System.Windows.Forms.Application]::Run($form)
"""


def apply(path, version):
    """Starts the update window / installer, which runs once the launcher has closed and opens the new
    launcher when it's done. The caller then closes the launcher."""
    log = os.path.join(tempfile.gettempdir(), "epshit-gaymes-update.log")
    logo = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "logo.png")
    if IS_WIN:
        q = lambda v: "'" + str(v).replace("'", "''") + "'"  # a PowerShell string
        script = (WIN_HELPER.replace("__PID__", str(os.getpid())).replace("__SETUP__", q(path))
                  .replace("__LOG__", q(log)).replace("__EXE__", q(sys.executable)).replace("__VERSION__", q(version)))
        # the logo is copied first: the installer replaces the launcher's own copy meanwhile
        logo_copy = os.path.join(tempfile.gettempdir(), "epshit-gaymes-update-logo.png")
        try:
            shutil.copyfile(logo, logo_copy)
        except OSError:
            pass
        script = script.replace("__LOGO__", q(logo_copy))
        ps1 = os.path.join(tempfile.gettempdir(), "epshit-gaymes-update.ps1")
        with open(ps1, "w", encoding="utf-8-sig") as f:  # (with BOM: Windows PowerShell 5 then reads it as UTF-8)
            f.write(script)
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-File", ps1],
                         creationflags=0x08000000 | 0x00000200, close_fds=True)  # NO_WINDOW | NEW_PROCESS_GROUP
        return
    # Linux: waits for the launcher to close, runs the installer (with a progress window when the desktop
    # has zenity), then opens the new launcher; an error message if the installer failed
    title = shlex.quote(f"Updating Epshit Gaymes Launcher to {version}")
    work = (f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.5; done; "
            f"bash {shlex.quote(path)} > {shlex.quote(log)} 2>&1 < /dev/null; echo $? > {shlex.quote(log)}.code")
    script = (f"if command -v zenity >/dev/null; then "
              f"( {work} ) | zenity --progress --pulsate --auto-close --no-cancel --width=380 --title={title} "
              f"--text='Installing the update… the launcher opens again when it is done.'; "
              f"else {work}; fi; "
              f"if [ \"$(cat {shlex.quote(log)}.code 2>/dev/null)\" != 0 ]; then "
              f"command -v zenity >/dev/null && zenity --error --width=380 --title={title} "
              f"--text='The update could not be installed. Details: {log}'; fi; "
              f"exec {shlex.quote(LINUX_COMMAND)}")
    subprocess.Popen(["bash", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
