"""An erase on Windows.

Windows lets only an administrator write to a whole disk. The tool itself never
runs as one. For each erase it has Windows start this file once more as
administrator; Windows asks for that with its own Yes/No box. That helper runs
the erase job for the one disk it was started for, reports back, and ends.

`ElevatedJob` is the tool's side and has the same face as `job.Job`. The two talk
over a connection inside this computer (127.0.0.1), one JSON text per line; the
helper shows first that it knows the key it was started with. The tool can only
tell it "go" and "stop". What is erased is fixed at the start of the helper, and
it checks by itself that this disk may be offered.
"""
import os
import sys

if not __package__:                 # started as a file, by Windows: find the rest of the tool beside it
    sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import argparse
import hmac
import json
import secrets
import socket
import threading
import time

from eraser import job as jobs

ASKING = "Waiting for your Yes in the Windows box (look for it in the taskbar)"
NOT_ALLOWED = "Windows did not get your permission. Nothing was erased."
CUT_OFF = "The erase was cut off before it finished. The disk may be partly overwritten and needs a full erase."
CALL_BACK_SECONDS = 60
REPORT_SECONDS = 0.5
LINE_LIMIT = 100000


class NotAllowed(Exception):
    """No was pressed in the Windows box."""


class Helper:
    """The started helper, as far as the tool sees it."""

    def __init__(self, alive):
        self.alive = alive


class _Line:
    """JSON texts over a connection, one per line."""

    def __init__(self, sock):
        self._sock, self._rest, self._lock = sock, b"", threading.Lock()

    def send(self, what):
        with self._lock:
            self._sock.sendall(json.dumps(what).encode() + b"\n")

    def receive(self):
        """The next text, or None when the other side is gone."""
        while b"\n" not in self._rest:
            try:
                more = self._sock.recv(65536)
            except socket.timeout:
                raise
            except OSError:
                return None
            if not more or len(self._rest) > LINE_LIMIT:
                return None
            self._rest += more
        line, self._rest = self._rest.split(b"\n", 1)
        try:
            got = json.loads(line)
        except ValueError:
            return None
        return got if isinstance(got, dict) else None


class ElevatedJob:
    def __init__(self, disk, *, log=None, record=None, launch=None):
        self.disk = disk
        self._log, self._record_to = log, record
        self._launch = launch or launch_as_administrator
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._line = None
        self._writing = False                   # the helper said that it begins to write
        self._snapshot = {"state": "running", "disk": {"name": disk.name, "size": disk.size, "bsd": disk.bsd},
                          "step": 0, "steps": 0, "label": ASKING, "percent": None, "seconds_left": None,
                          "message": ""}
        self._thread = threading.Thread(target=self._run, name="erase-" + disk.bsd, daemon=True)

    # --- what the server uses ---
    def start(self):
        self._thread.start()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def snapshot(self):
        with self._lock:
            return dict(self._snapshot)

    def stop(self):
        with self._lock:
            self._stop.set()
            line = self._line
        self._say("stop pressed")
        if line is not None:
            try:
                line.send({"do": "stop"})
            except OSError:
                pass                            # the helper is gone; _run sees that

    # --- the work ---
    def _say(self, text):
        if self._log is not None:
            try:
                self._log(text)
            except Exception:
                pass

    def _record(self, entry):
        if self._record_to is not None:
            try:
                self._record_to(entry)
            except Exception as e:
                self._say("the result could not be kept: %r" % (e,))

    def _end(self, state, message):
        """An end that the helper could not report itself."""
        self._say("result: %s: %s" % (state, message))
        self._record({"name": self.disk.name, "size": self.disk.size, "state": state, "message": message})
        with self._lock:
            self._snapshot.update(state=state, message=message, percent=None, seconds_left=None)

    def _run(self):
        try:
            self._with_helper()
        except NotAllowed:
            self._end("failed", NOT_ALLOWED)
        except Exception as e:
            self._say("unexpected: %r" % (e,))
            self._end("failed", CUT_OFF if self._writing else jobs.SURPRISE_NOTHING)

    def _with_helper(self):
        d = self.disk
        key = secrets.token_hex(32)
        self._say("asking Windows to start the helper for %s (%s)" % (d.name, d.bsd))
        with socket.create_server(("127.0.0.1", 0)) as ours:
            helper = self._launch(["--port", str(ours.getsockname()[1]), "--key", key, "--disk", d.bsd,
                                   "--id", str(d.reg_id), "--size", str(d.size)])
            sock, line = self._wait_for_call(ours, helper, key)
        with sock:
            with self._lock:
                self._line = line
                stopped = self._stop.is_set()
            line.send({"do": "stop" if stopped else "go"})
            while True:
                got = line.receive()
                if got is None:
                    break
                if isinstance(got.get("log"), str):
                    self._say(got["log"])
                if isinstance(got.get("record"), dict):
                    self._writing = self._writing or got["record"].get("state") == "running"
                    self._record(dict(got["record"], name=d.name, size=d.size))
                if isinstance(got.get("snapshot"), dict):
                    with self._lock:
                        self._snapshot.update({k: v for k, v in got["snapshot"].items() if k != "disk"})
                    if got["snapshot"].get("state") != "running":
                        return
        raise OSError("the helper ended without a result")

    @staticmethod
    def _wait_for_call(ours, helper, key):
        """The connection of the helper that knows the key."""
        until = time.monotonic() + CALL_BACK_SECONDS
        ours.settimeout(0.25)
        while True:
            alive = helper.alive()              # asked first: it may call and end at once
            try:
                sock, _ = ours.accept()
            except socket.timeout:
                if not alive or time.monotonic() > until:
                    raise OSError("the helper did not call back")
                continue
            sock.settimeout(5)
            line = _Line(sock)
            try:
                first = line.receive() or {}
            except OSError:
                first = {}
            if hmac.compare_digest(str(first.get("key", "")).encode(), key.encode()):
                sock.settimeout(None)
                return sock, line
            sock.close()


# --- the helper's side ---

def make_windows_job(name, log, record):
    """The disk with this name and what starts its erase; (None, None) when it may not be offered."""
    from eraser import windisks
    disk = windisks.find_disk(name)
    return disk, (None if disk is None else lambda: windows_job(disk, log, record))


def windows_job(disk, log, record, **more):
    from eraser import windisks
    buses = more.pop("buses", (windisks.BUS_USB,))
    steps = windisks.WindowsSteps(log=log, buses=buses)
    return jobs.Job(disk, find=lambda name: windisks.find_disk(name, buses=buses), open_device=steps.open_disk,
                    run_command=steps.run, keep_awake=windisks.AwakeWindows, log=log, record=record,
                    steps=steps, **more)


def helper(argv, make_job=make_windows_job):
    """Run the one erase this helper was started for."""
    p = argparse.ArgumentParser()
    for name, kind in (("--port", int), ("--key", str), ("--disk", str), ("--id", int), ("--size", int)):
        p.add_argument(name, type=kind, required=True)
    a = p.parse_args(argv)
    with socket.create_connection(("127.0.0.1", a.port), timeout=10) as sock:
        sock.settimeout(None)
        line = _Line(sock)
        line.send({"key": a.key})
        first = line.receive()
        if first is None:
            return

        def tell(what):
            try:
                line.send(what)
            except OSError:
                pass                            # the tool is gone; the listener below stops the job

        def end(state, message):
            tell({"log": "result: %s: %s" % (state, message)})
            tell({"record": {"state": state, "message": message}})
            tell({"snapshot": {"state": state, "message": message, "percent": None, "seconds_left": None}})

        if first.get("do") != "go":
            return end("stopped", jobs.STOPPED_NOTHING)
        disk, make = make_job(a.disk, lambda text: tell({"log": text}), lambda entry: tell({"record": entry}))
        if disk is None or disk.bsd != a.disk or disk.reg_id != a.id or disk.size != a.size:
            return end("failed", jobs.CHANGED)
        job = make()

        def listen():
            while True:
                got = line.receive()
                if got is None or got.get("do") == "stop":
                    job.stop()                  # Stop, or the tool is gone and nobody could see the erase
                    if got is None:
                        return

        threading.Thread(target=listen, daemon=True).start()
        job.start()
        while True:
            job.join(REPORT_SECONDS)
            state = job.snapshot()
            tell({"snapshot": state})
            if state["state"] != "running":
                return


def launch_as_administrator(args, script=os.path.abspath(__file__)):
    """Have Windows start this file as administrator. Windows shows its Yes/No box and this waits for the
    answer. Raises NotAllowed on No."""
    import ctypes
    import subprocess

    class Info(ctypes.Structure):               # SHELLEXECUTEINFOW
        _fields_ = [("size", ctypes.c_uint32), ("mask", ctypes.c_uint32), ("window", ctypes.c_void_p),
                    ("verb", ctypes.c_wchar_p), ("file", ctypes.c_wchar_p), ("parameters", ctypes.c_wchar_p),
                    ("folder", ctypes.c_wchar_p), ("show", ctypes.c_int), ("instance", ctypes.c_void_p),
                    ("id_list", ctypes.c_void_p), ("class_name", ctypes.c_wchar_p), ("class_key", ctypes.c_void_p),
                    ("hot_key", ctypes.c_uint32), ("icon", ctypes.c_void_p), ("process", ctypes.c_void_p)]

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    kernel.WaitForSingleObject.restype = ctypes.c_uint32
    shell.ShellExecuteExW.argtypes = [ctypes.c_void_p]
    info = Info(size=ctypes.sizeof(Info), mask=0x40 | 0x100,       # give the process; wait until it is started
                verb="runas", file=windowless_python(), show=0,
                parameters=subprocess.list2cmdline(["-B", "-E", "-s", script] + args))
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        code = ctypes.get_last_error()
        if code == 1223:                        # ERROR_CANCELLED
            raise NotAllowed()
        raise ctypes.WinError(code)
    return Helper(lambda: kernel.WaitForSingleObject(info.process, 0) == 0x102)     # still running


def windowless_python():
    """pythonw.exe beside the Python that runs now; it opens no black window."""
    beside = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return beside if os.path.exists(beside) else sys.executable


if __name__ == "__main__":
    helper(sys.argv[1:])
