"""The local web server: the page, the state, start an erase, stop it.

It listens on 127.0.0.1 only. Every request must name this address as its host;
an erase or stop request must also carry the page's token, and an Origin, when
the browser sends one, must be the page's own.

"The page is open" means: a request came with the page's token. Only those
keep the tool from its idle stop; a look whether the tool is up does not.

The last erase is kept in a small file, so that its result can still be read
when the tool was stopped and started again in the meantime.
"""
import hmac
import json
import os
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from eraser import macdisks

PORT = 8642
IDLE_SECONDS = 600
DISK_CACHE_SECONDS = 2
MAX_BODY = 10000
LAST_ERASE_SHOWN_SECONDS = 24 * 3600
LAST_ERASE_STATES = ("running", "done", "failed", "stopped")
CUT_OFF = "The erase was cut off before it finished. The disk may be partly overwritten and needs a full erase."
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_PATH = os.path.join(HERE, "page.html")
KIND = {"ssd": "SSD", "hdd": "Hard disk"}
SECURITY_HEADERS = (
    ("Cache-Control", "no-store"),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                "connect-src 'self'; frame-ancestors 'none'"),
)


class LastErase:
    """The last erase, kept in a small file so that its result outlives the tool."""

    def __init__(self, path, wall=time.time):
        self.path = path
        self._wall = wall

    def save(self, entry):
        """Keep {"name", "size", "state", "message"} with the time of now, in place of the one before."""
        new = self.path + ".new"
        with open(new, "w", encoding="utf-8") as f:
            json.dump(dict(entry, at=int(self._wall())), f)
        os.replace(new, self.path)

    def load(self):
        """The kept erase, or None when there is none that can be read."""
        try:
            with open(self.path, encoding="utf-8") as f:
                entry = json.load(f)
        except (OSError, ValueError):
            return None
        whole = (isinstance(entry, dict) and isinstance(entry.get("name"), str) and _plain_int(entry.get("size"))
                 and entry.get("state") in LAST_ERASE_STATES and isinstance(entry.get("message"), str)
                 and _plain_int(entry.get("at")))
        return entry if whole else None


def job_maker(log, store, *, make=None, **options):
    """Makes jobs as the tool runs them: they write to the log and keep their result in the store."""
    if make is None:
        from eraser.job import Job as make
    return lambda disk: make(disk, log=log, record=store.save, **options)


def this_computer():
    """(what lists the disks, what erases one) on the system this runs on."""
    if os.name == "nt":
        from eraser import windisks, winerase
        return windisks.list_disks, winerase.ElevatedJob
    from eraser.job import Job
    return macdisks.list_disks, Job


class App:
    def __init__(self, *, list_disks=macdisks.list_disks, make_job=None, clock=time.monotonic,
                 token=None, page_html=None, last=None, wall=time.time):
        if make_job is None:
            from eraser.job import Job
            make_job = Job
        self.token = token or secrets.token_urlsafe(32)
        self.instance = secrets.token_hex(8)     # tells a page left open that the tool was started again
        self._list_disks = list_disks
        self._make_job = make_job
        self._clock = clock
        if page_html is None:                   # read once: the files may be replaced under a running tool
            with open(PAGE_PATH, encoding="utf-8") as f:
                page_html = f.read()
        self._page_html = page_html
        self._last = last                       # the erase kept by an earlier start of the tool, or None
        self._wall = wall
        self._lock = threading.Lock()
        self._job = None
        self._disks = []
        self._disks_at = None
        self._last_request = clock()

    def touch(self):
        self._last_request = self._clock()

    def page(self):
        return self._page_html.replace("{{TOKEN}}", self.token).replace("{{INSTANCE}}", self.instance)

    def _running(self):
        return self._job is not None and self._job.snapshot()["state"] == "running"

    def _earlier(self):
        """The erase of an earlier start, in the shape of a finished job; None when there is none to show."""
        last = self._last
        if last is None or self._wall() - last["at"] >= LAST_ERASE_SHOWN_SECONDS:
            return None
        cut_off = last["state"] == "running"    # the tool ended in the middle of it
        return {"state": "failed" if cut_off else last["state"],
                "disk": {"name": last["name"], "size": last["size"], "bsd": ""},
                "step": 0, "steps": 0, "label": "", "percent": None, "seconds_left": None,
                "message": CUT_OFF if cut_off else last["message"],
                "when": _when(time.localtime(last["at"]))}

    def state(self):
        with self._lock:
            job = self._job.snapshot() if self._job is not None else self._earlier()
            if job is not None and job["state"] == "running":
                disks = []          # nothing reads the disks while one is being erased
            else:
                now = self._clock()
                if self._disks_at is None or now - self._disks_at >= DISK_CACHE_SECONDS:
                    self._disks, self._disks_at = self._list_disks(), now
                disks = self._disks
            return {"disks": [_disk_json(d) for d in disks], "job": job, "instance": self.instance}

    def erase(self, reg_id, size):
        with self._lock:
            if self._running():
                return 409, {"error": "An erase is already running."}
            disk = next((d for d in self._list_disks() if d.reg_id == reg_id and d.size == size), None)
            if disk is None:
                return 409, {"error": "That disk is no longer connected."}
            self._job = self._make_job(disk)
            self._job.start()
            self._disks_at = None
            return 200, {"ok": True}

    def stop(self):
        with self._lock:
            if not self._running():
                return 409, {"error": "No erase is running."}
            self._job.stop()
            return 200, {"ok": True}

    def idle(self):
        return not self._running() and self._clock() - self._last_request >= IDLE_SECONDS


def _when(t):
    """"14 Dec, 3:20 PM". Windows has no way to leave out the leading zeros."""
    return "%d %s, %d:%02d %s" % (t.tm_mday, time.strftime("%b", t), t.tm_hour % 12 or 12, t.tm_min,
                                  "AM" if t.tm_hour < 12 else "PM")


def _disk_json(disk):
    return {"id": disk.reg_id, "size": disk.size, "name": disk.name, "kind": KIND.get(disk.medium, ""),
            "volumes": [{"name": name, "size": size} for name, size in disk.volumes]}


def _plain_int(value):
    return type(value) is int


class Handler(BaseHTTPRequestHandler):
    server_version = "DiskEraser"
    sys_version = ""
    protocol_version = "HTTP/1.0"       # one request per connection: when the tool stops, the page sees it at once

    def log_message(self, fmt, *args):
        pass

    def _answer(self, status, body, content_type):
        self.send_response(status)
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status, obj):
        self._answer(status, json.dumps(obj).encode(), "application/json")

    def _origin(self):
        return {"http://127.0.0.1:%d" % self.server.server_address[1],
                "http://localhost:%d" % self.server.server_address[1]}

    def _host_ok(self):
        port = self.server.server_address[1]
        if self.headers.get("Host") in ("127.0.0.1:%d" % port, "localhost:%d" % port):
            return True
        self._json(403, {"error": "Forbidden."})
        return False

    def _from_the_page(self):
        token = self.headers.get("X-Token") or ""
        return hmac.compare_digest(token.encode(), self.server.app.token.encode())

    def do_GET(self):
        if not self._host_ok():
            return
        app = self.server.app
        if self.path == "/":
            self._answer(200, app.page().encode("utf-8"), "text/html; charset=utf-8")
        elif self.path == "/api/state":
            if self._from_the_page():
                app.touch()                     # the page's own poll: the page is open
            self._json(200, app.state())
        else:
            self._json(404, {"error": "Not found."})

    def do_POST(self):
        length = self.headers.get("Content-Length", "0")
        length = int(length) if length.isdigit() else 0
        body = self.rfile.read(min(length, MAX_BODY + 1)) if length else b""
        if length > MAX_BODY:
            self.close_connection = True
        if not self._host_ok():
            return
        app = self.server.app
        origin = self.headers.get("Origin")
        if origin is not None and origin not in self._origin():
            self._json(403, {"error": "Forbidden."})
            return
        if not self._from_the_page():
            self._json(403, {"error": "This page is out of date. Reload it."})
            return
        app.touch()
        if self.path == "/api/stop":
            self._json(*app.stop())
        elif self.path == "/api/erase":
            try:
                data = json.loads(body) if len(body) <= MAX_BODY else None
            except ValueError:
                data = None
            if not isinstance(data, dict) or not _plain_int(data.get("id")) or not _plain_int(data.get("size")):
                self._json(400, {"error": "Bad request."})
                return
            self._json(*app.erase(data["id"], data["size"]))
        else:
            self._json(404, {"error": "Not found."})


def var_dir(environ=os.environ):
    """Where the log goes: the folder the start script names, else `var` beside the code."""
    named = environ.get("DISK_ERASER_VAR") or ""
    return named if os.path.isabs(named) else os.path.join(os.path.dirname(HERE), "var")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows "reuse" would let a second program listen on the same address beside this one.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def make_server(app, port=PORT):
    httpd = Server(("127.0.0.1", port), Handler)
    httpd.app = app
    return httpd


def main():
    var = var_dir()
    os.makedirs(var, exist_ok=True)
    log_path = os.path.join(var, "disk-eraser.log")
    log_lock = threading.Lock()

    def log(line):
        with log_lock, open(log_path, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")

    store = LastErase(os.path.join(var, "last-erase.json"))
    list_disks, make = this_computer()
    app = App(list_disks=list_disks, make_job=job_maker(log, store, make=make), last=store.load())
    try:
        httpd = make_server(app)
    except OSError:
        return 0                    # already running: the other one serves the page

    def watchdog():
        while True:
            time.sleep(5)
            if app.idle():
                log("no page for %d s and no job: stopping" % IDLE_SECONDS)
                httpd.shutdown()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    log("serving on http://127.0.0.1:%d" % PORT)
    httpd.serve_forever()
    httpd.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
