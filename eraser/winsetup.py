"""Windows: put Disk Eraser into %LOCALAPPDATA%\\Disk Eraser and an icon on the Desktop.

make-app.cmd runs this. The installed copy has its own code, so later edits in the
project folder change nothing until this is run again.

A Disk Eraser that is running is stopped first, so that the next start runs the new
code. While it is erasing a disk, nothing is installed.
"""
import json
import os
import shutil
import subprocess
import sys
import time

if not __package__:
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from eraser import winstart                     # noqa: E402
from eraser.winerase import windowless_python   # noqa: E402

SOURCE = winstart.ROOT

# Run by PowerShell, which every Windows has; the values come in through the environment.
SHORTCUT = r"""
$ErrorActionPreference = 'Stop'
$folder = $env:DISK_ERASER_DESKTOP
if (-not $folder) { $folder = [Environment]::GetFolderPath('Desktop') }
$file = Join-Path $folder 'Disk Eraser.lnk'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($file)
if ((Test-Path $file) -and ($link.Arguments -notlike '*winstart.py*')) {
    Write-Output "$file exists and is not the icon of Disk Eraser. Not touching it."
    exit 3
}
$link.TargetPath = $env:DISK_ERASER_PYTHON
$link.Arguments = '-B -E -s "' + $env:DISK_ERASER_APP + '\eraser\winstart.py"'
$link.WorkingDirectory = $env:DISK_ERASER_APP
$link.IconLocation = $env:DISK_ERASER_APP + '\icon.ico'
$link.Description = 'Erase an external disk completely'
$link.Save()
Write-Output "Icon  $file"
"""


class Refused(Exception):
    """Nothing was installed; the text says why."""


def listeners(port):
    """The process ids that listen on this port of this computer."""
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], stdout=subprocess.PIPE).stdout.decode("oem", "replace")
    found = set()
    for line in out.splitlines():
        part = line.split()                     # TCP  127.0.0.1:8642  0.0.0.0:0  LISTENING  1234
        if len(part) == 5 and part[1] == "127.0.0.1:%d" % port and part[2] == "0.0.0.0:0" and part[4].isdigit():
            found.add(part[4])
    return found


def stop_running(port):
    if not winstart.ours(port):
        return
    try:
        job = json.loads(winstart.ask("/api/state", port))["job"]
    except (ValueError, KeyError, TypeError):
        raise Refused("Disk Eraser is running but does not answer. Nothing installed.")
    if job is not None and job.get("state") == "running":
        raise Refused("Disk Eraser is erasing a disk. Nothing installed; run this again when it has finished.")
    for pid in listeners(port):
        subprocess.run(["taskkill", "/F", "/PID", pid], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    until = time.monotonic() + 10
    while listeners(port):
        if time.monotonic() > until:
            raise Refused("The running Disk Eraser could not be stopped. Nothing installed.")
        time.sleep(0.2)
    print("Stopped the running Disk Eraser.")


def put_in_place(home):
    app, new, old = (os.path.join(home, n) for n in ("app", "app.new", "app.old"))
    if os.path.isdir(home) and os.listdir(home) and not any(
            os.path.exists(os.path.join(home, n, "eraser", "server.py")) for n in ("app", "app.old")) \
            and os.listdir(home) != ["logs"]:
        raise Refused("%s exists and is not Disk Eraser. Not touching it." % home)
    for left_over in (new, old):
        shutil.rmtree(left_over, ignore_errors=True)
    os.makedirs(os.path.join(new, "eraser"))
    for name in sorted(os.listdir(os.path.join(SOURCE, "eraser"))):
        if name.endswith((".py", ".html")):
            shutil.copy(os.path.join(SOURCE, "eraser", name), os.path.join(new, "eraser", name))
    shutil.copy(os.path.join(SOURCE, "app", "icon.ico"), os.path.join(new, "icon.ico"))
    if os.path.exists(app):
        os.rename(app, old)
    try:
        os.rename(new, app)
    except OSError:
        if os.path.exists(old):
            os.rename(old, app)
        raise
    shutil.rmtree(old, ignore_errors=True)
    return app


def put_icon(app):
    env = dict(os.environ, DISK_ERASER_APP=app, DISK_ERASER_PYTHON=windowless_python())
    done = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", SHORTCUT],
                          env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    said = done.stdout.decode("oem", "replace").strip()
    if done.returncode:
        raise Refused(said or "The icon could not be put on the Desktop.")
    print(said)


def main():
    port = int(os.environ.get("DISK_ERASER_PORT") or winstart.PORT)     # another port only in the tests
    if "\\windowsapps\\" in sys.base_prefix.lower() + "\\":
        print("This Python comes from the Microsoft Store and keeps its files apart from the rest of Windows.\n"
              "Install the other one:  winget install -e --id Python.Python.3.13", file=sys.stderr)
        return 1
    try:
        stop_running(port)
        app = put_in_place(winstart.folder_of_the_tool())
        print("Built " + app)
        put_icon(app)
    except (Refused, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
