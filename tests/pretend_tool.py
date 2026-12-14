"""Test helper: something that answers on a port like a running Disk Eraser, with no disk behind it.

Run as: python3 -B -m tests.pretend_tool <port> <idle|erasing|stubborn|other>
"stubborn" is an idle one that does not end when asked to.
"other" answers like some unrelated program that happens to use the port.
"""
import signal
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

from eraser import server
from eraser.macdisks import Disk

DISK = Disk("disk9", 9000001, 32000000000, "Pretend disk", "hdd", ())


class RunningJob:
    def __init__(self, disk):
        self.disk = disk

    def start(self):
        pass

    def stop(self):
        pass

    def snapshot(self):
        return {"state": "running", "disk": {"name": self.disk.name, "size": self.disk.size, "bsd": self.disk.bsd},
                "step": 1, "steps": 3, "label": "Writing zeros", "percent": 10.0, "seconds_left": 900, "message": ""}


class SomethingElse(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"<title>Something else</title>"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, fmt, *args):
        pass


def main():
    port, mode = int(sys.argv[1]), sys.argv[2]
    if mode == "other":
        httpd = HTTPServer(("127.0.0.1", port), SomethingElse)
    else:
        app = server.App(list_disks=lambda: [DISK], make_job=RunningJob)
        if mode == "erasing":
            app.erase(DISK.reg_id, DISK.size)
        if mode == "stubborn":
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        httpd = server.make_server(app, port=port)
    print("ready", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
