"""Windows: start Disk Eraser if it is not already running, then open its page.

The Desktop icon runs this file. It works from the installed copy and from the
project folder (py eraser\\winstart.py).
"""
import http.client
import os
import subprocess
import sys
import time

PORT = 8642
URL = "http://127.0.0.1:%d/" % PORT
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
START_SECONDS = 30


def ask(path, port=PORT):
    """The answer of what listens on the tool's address; "" when nothing does."""
    line = http.client.HTTPConnection("127.0.0.1", port, timeout=3)     # never through a proxy
    try:
        line.request("GET", path)
        return line.getresponse().read().decode("utf-8", "replace")
    except (OSError, http.client.HTTPException):
        return ""
    finally:
        line.close()


def ours(port=PORT):
    return "<title>Disk Eraser</title>" in ask("/", port)


def folder_of_the_tool():
    return os.path.join(os.environ["LOCALAPPDATA"], "Disk Eraser")


def log_folder():
    """The installed copy logs beside itself, the project folder in var."""
    home = folder_of_the_tool()
    if os.path.normcase(ROOT) == os.path.normcase(os.path.join(home, "app")):
        return os.path.join(home, "logs")
    return os.path.join(ROOT, "var")


def start(var):
    """Start the server as a program of its own, without a window."""
    from eraser.winerase import windowless_python
    os.makedirs(var, exist_ok=True)
    with open(os.path.join(var, "server.out"), "ab") as out:
        subprocess.Popen([windowless_python(), "-B", "-E", "-s", "-m", "eraser.server"], cwd=ROOT,
                         env=dict(os.environ, DISK_ERASER_VAR=var), stdin=subprocess.DEVNULL, stdout=out, stderr=out,
                         creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)


def main():
    if not ours():
        var = log_folder()
        start(var)
        until = time.monotonic() + START_SECONDS
        while not ours():
            if time.monotonic() > until:
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, "Disk Eraser did not start. See\n" +
                                                 os.path.join(var, "server.out"), "Disk Eraser", 0x10)
                return 1
            time.sleep(0.2)
    if not os.environ.get("DISK_ERASER_NO_PAGE"):
        os.startfile(URL)
    return 0


if __name__ == "__main__":
    sys.path[0] = ROOT
    sys.exit(main())
