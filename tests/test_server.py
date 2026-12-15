import http.client
import json
import os
import shutil
import tempfile
import threading
import time
import unittest

from eraser import server
from eraser.macdisks import Disk

SSD = Disk("disk4", 4295956384, 500107862016, "Cablet USB 3.1", "ssd", (("NO NAME", 104857600),))
HDD = Disk("disk5", 5000004, 1000204886016, "WD Elements 25A2", "hdd", ())
STICK = Disk("disk6", 6000004, 32000000000, "SanDisk Cruzer", "unknown", ())
TOKEN = "test-token-123"
ENDED = 1797240000                      # 14 Dec 2026, 09:20 UTC
LAST = {"name": "Cablet USB 3.1", "size": 500107862016, "state": "done",
        "message": "Erased. You can unplug it.", "at": ENDED}
CUT_OFF = "The erase was cut off before it finished. The disk may be partly overwritten and needs a full erase."
PAGE = "<html><body data-token='{{TOKEN}}'>page</body></html>"


class FakeJob:
    """Stands in for the erase job: no disk is touched. Records what the server asked of it."""

    def __init__(self, disk):
        self.disk = disk
        self.state = "running"
        self.started = False
        self.stop_calls = 0

    def start(self):
        self.started = True

    def stop(self):
        self.stop_calls += 1
        self.state = "stopped"

    def snapshot(self):
        return {"state": self.state, "disk": {"name": self.disk.name, "size": self.disk.size, "bsd": self.disk.bsd},
                "step": 1, "steps": 3, "label": "Writing random data", "percent": 42.0,
                "seconds_left": 600, "message": ""}


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class ServerCase(unittest.TestCase):
    def setUp(self):
        self.disks = [SSD, HDD]
        self.list_calls = 0
        self.jobs = []
        self.clock = Clock()

        def list_disks():
            self.list_calls += 1
            return list(self.disks)

        def make_job(disk):
            job = FakeJob(disk)
            self.jobs.append(job)
            return job

        self.app = server.App(list_disks=list_disks, make_job=make_job, clock=self.clock,
                              token=TOKEN, page_html=PAGE)
        self.httpd = server.make_server(self.app, port=0)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def call(self, method, path, body=None, *, host=None, token=TOKEN, origin=None, raw=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Host": host or "127.0.0.1:%d" % self.port}
        if token is not None:
            headers["X-Token"] = token
        if origin is not None:
            headers["Origin"] = origin
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            headers["Content-Type"] = "application/json"
        conn.request(method, path, body=data, headers=headers)
        resp = conn.getresponse()
        text = resp.read().decode()
        conn.close()
        return resp, text

    def erase(self, disk, **kw):
        return self.call("POST", "/api/erase", {"id": disk.reg_id, "size": disk.size}, **kw)


class State(ServerCase):
    def test_lists_the_disks_and_no_job(self):
        resp, text = self.call("GET", "/api/state")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(text), {
            "disks": [
                {"id": 4295956384, "size": 500107862016, "name": "Cablet USB 3.1", "kind": "SSD",
                 "volumes": [{"name": "NO NAME", "size": 104857600}]},
                {"id": 5000004, "size": 1000204886016, "name": "WD Elements 25A2", "kind": "Hard disk",
                 "volumes": []}],
            "job": None, "instance": self.app.instance})

    def test_each_start_has_its_own_instance_mark_and_the_page_carries_it(self):
        other = server.App(list_disks=lambda: [], make_job=FakeJob, page_html="<i>{{INSTANCE}}</i>")
        self.assertNotEqual(other.instance, self.app.instance)
        self.assertGreaterEqual(len(other.instance), 16)
        self.assertEqual(other.page(), "<i>%s</i>" % other.instance)

    def test_unknown_medium_has_no_kind_word(self):
        self.disks = [STICK]
        self.assertEqual(json.loads(self.call("GET", "/api/state")[1])["disks"][0]["kind"], "")

    def test_disk_list_is_reused_for_two_seconds(self):
        self.call("GET", "/api/state")
        self.call("GET", "/api/state")
        self.assertEqual(self.list_calls, 1)
        self.clock.now += 2.1
        self.call("GET", "/api/state")
        self.assertEqual(self.list_calls, 2)

    def test_while_a_job_runs_the_disks_are_not_read_at_all(self):
        self.erase(SSD)
        before = self.list_calls
        self.clock.now += 60
        state = json.loads(self.call("GET", "/api/state")[1])
        self.assertEqual(self.list_calls, before)
        self.assertEqual(state["disks"], [])
        self.assertEqual(state["job"]["state"], "running")

    def test_a_finished_job_stays_until_the_next_erase(self):
        self.erase(SSD)
        self.jobs[0].state = "done"
        self.clock.now += 3600
        state = json.loads(self.call("GET", "/api/state")[1])
        self.assertEqual(state["job"]["state"], "done")
        self.assertEqual(len(state["disks"]), 2)
        self.erase(HDD)
        self.assertEqual(json.loads(self.call("GET", "/api/state")[1])["job"]["disk"]["bsd"], "disk5")


class Page(ServerCase):
    def test_page_carries_the_token(self):
        resp, text = self.call("GET", "/", token=None)
        self.assertEqual(resp.status, 200)
        self.assertIn("data-token='test-token-123'", text)
        self.assertNotIn("{{TOKEN}}", text)
        self.assertTrue(resp.getheader("Content-Type").startswith("text/html"))

    def test_every_answer_forbids_framing_and_caching(self):
        for method, path in (("GET", "/"), ("GET", "/api/state"), ("GET", "/nope"), ("POST", "/api/stop")):
            resp, _ = self.call(method, path)
            with self.subTest(path=path):
                self.assertEqual(resp.getheader("X-Frame-Options"), "DENY")
                self.assertEqual(resp.getheader("Cache-Control"), "no-store")
                self.assertIn("frame-ancestors 'none'", resp.getheader("Content-Security-Policy"))
                self.assertIn("default-src 'none'", resp.getheader("Content-Security-Policy"))

    def test_the_page_is_read_once_when_the_tool_starts(self):
        # A rebuilt app replaces the files under a running tool: it must go on serving the page it
        # started with, not a newer page that does not fit its code.
        folder = tempfile.mkdtemp(prefix="eraser-page-")
        self.addCleanup(shutil.rmtree, folder, True)
        path = os.path.join(folder, "page.html")
        with open(path, "w") as f:
            f.write("<p>first {{TOKEN}}</p>")
        self.addCleanup(setattr, server, "PAGE_PATH", server.PAGE_PATH)
        server.PAGE_PATH = path
        app = server.App(list_disks=lambda: [], make_job=FakeJob, token=TOKEN)
        with open(path, "w") as f:
            f.write("<p>second {{TOKEN}}</p>")
        self.assertEqual(app.page(), "<p>first test-token-123</p>")
        os.unlink(path)
        self.assertEqual(app.page(), "<p>first test-token-123</p>")

    def test_unknown_path_is_404(self):
        self.assertEqual(self.call("GET", "/etc/passwd")[0].status, 404)
        self.assertEqual(self.call("GET", "/api/state?x=1")[0].status, 404)
        self.assertEqual(self.call("POST", "/api/format", {})[0].status, 404)


class Refusals(ServerCase):
    def test_wrong_host_is_refused(self):
        for host in ("evil.example", "evil.example:%d" % self.port, "127.0.0.1", "127.0.0.1:1", "localhost"):
            with self.subTest(host=host):
                self.assertEqual(self.call("GET", "/", host=host)[0].status, 403)
                self.assertEqual(self.call("GET", "/api/state", host=host)[0].status, 403)
                self.assertEqual(self.erase(SSD, host=host)[0].status, 403)
        self.assertEqual(self.jobs, [])

    def test_localhost_name_is_accepted(self):
        self.assertEqual(self.call("GET", "/api/state", host="localhost:%d" % self.port)[0].status, 200)

    def test_a_page_from_an_earlier_start_is_told_to_reload(self):
        resp, text = self.erase(SSD, token="token-of-an-earlier-start")
        self.assertEqual((resp.status, json.loads(text)), (403, {"error": "This page is out of date. Reload it."}))
        resp, text = self.call("POST", "/api/stop", token="token-of-an-earlier-start")
        self.assertEqual((resp.status, json.loads(text)), (403, {"error": "This page is out of date. Reload it."}))
        self.assertEqual(self.jobs, [])

    def test_erase_needs_the_token(self):
        self.assertEqual(self.erase(SSD, token=None)[0].status, 403)
        self.assertEqual(self.erase(SSD, token="wrong")[0].status, 403)
        self.assertEqual(self.erase(SSD, token="")[0].status, 403)
        self.assertEqual(self.call("POST", "/api/stop", token=None)[0].status, 403)
        self.assertEqual(self.jobs, [])

    def test_erase_from_a_foreign_origin_is_refused(self):
        for origin in ("http://evil.example", "https://127.0.0.1:%d" % self.port, "null",
                       "http://127.0.0.1:1", "http://127.0.0.1:%d.evil.example" % self.port):
            with self.subTest(origin=origin):
                self.assertEqual(self.erase(SSD, origin=origin)[0].status, 403)
        self.assertEqual(self.jobs, [])

    def test_erase_from_the_page_own_origin_is_accepted(self):
        self.assertEqual(self.erase(SSD, origin="http://127.0.0.1:%d" % self.port)[0].status, 200)

    def test_bad_json_is_400(self):
        for raw in (b"", b"not json", b"[1,2]", b'{"id": "4295956384", "size": 500107862016}',
                    b'{"id": 4295956384}', b'{"id": true, "size": 500107862016}',
                    b'{"id": 4295956384.0, "size": 500107862016}'):
            with self.subTest(raw=raw):
                self.assertEqual(self.call("POST", "/api/erase", raw=raw)[0].status, 400)
        self.assertEqual(self.jobs, [])

    def test_a_huge_body_is_refused(self):
        self.assertEqual(self.call("POST", "/api/erase", raw=b"x" * 20000)[0].status, 400)


class Erase(ServerCase):
    def test_starts_a_job_for_the_matching_disk_only(self):
        resp, text = self.erase(HDD)
        self.assertEqual((resp.status, json.loads(text)), (200, {"ok": True}))
        self.assertEqual(len(self.jobs), 1)
        self.assertEqual(self.jobs[0].disk, HDD)
        self.assertTrue(self.jobs[0].started)

    def test_the_disks_are_read_fresh_for_an_erase(self):
        self.call("GET", "/api/state")            # fills the 2-second cache with SSD + HDD
        self.disks = [HDD]                        # the SSD is unplugged right after
        resp, text = self.erase(SSD)
        self.assertEqual(resp.status, 409)
        self.assertEqual(json.loads(text), {"error": "That disk is no longer connected."})
        self.assertEqual(self.jobs, [])

    def test_stale_id_or_wrong_size_is_refused(self):
        for body in ({"id": SSD.reg_id + 1, "size": SSD.size}, {"id": SSD.reg_id, "size": SSD.size - 512},
                     {"id": HDD.reg_id, "size": SSD.size}):
            with self.subTest(body=body):
                resp, text = self.call("POST", "/api/erase", body)
                self.assertEqual(resp.status, 409)
                self.assertEqual(json.loads(text), {"error": "That disk is no longer connected."})
        self.assertEqual(self.jobs, [])

    def test_second_erase_while_one_runs_is_refused(self):
        self.erase(SSD)
        resp, text = self.erase(HDD)
        self.assertEqual((resp.status, json.loads(text)), (409, {"error": "An erase is already running."}))
        self.assertEqual(len(self.jobs), 1)

    def test_stop_reaches_the_running_job(self):
        self.erase(SSD)
        resp, text = self.call("POST", "/api/stop")
        self.assertEqual((resp.status, json.loads(text)), (200, {"ok": True}))
        self.assertEqual(self.jobs[0].stop_calls, 1)

    def test_stop_without_a_running_job_is_refused(self):
        self.assertEqual(self.call("POST", "/api/stop")[0].status, 409)
        self.erase(SSD)
        self.jobs[0].state = "done"
        self.assertEqual(self.call("POST", "/api/stop")[0].status, 409)
        self.assertEqual(self.jobs[0].stop_calls, 0)


class Idle(ServerCase):
    def test_idle_only_after_600_s_without_requests(self):
        self.call("GET", "/api/state")
        self.clock.now += 599
        self.assertFalse(self.app.idle())
        self.clock.now += 2
        self.assertTrue(self.app.idle())
        self.call("GET", "/api/state")
        self.assertFalse(self.app.idle())

    def test_never_idle_while_a_job_runs(self):
        self.erase(SSD)
        self.clock.now += 100000
        self.assertFalse(self.app.idle())
        self.jobs[0].state = "done"
        self.assertTrue(self.app.idle())

    def test_only_the_pages_own_polls_count_as_the_page_being_open(self):
        self.clock.now += 601
        self.call("GET", "/", token=None)                       # a look whether the tool is up
        self.assertTrue(self.app.idle())
        self.call("GET", "/api/state", token=None)              # not from the page of this start
        self.assertTrue(self.app.idle())
        self.call("GET", "/api/state", token="token-of-an-earlier-start")
        self.assertTrue(self.app.idle())
        self.call("GET", "/nope")
        self.assertTrue(self.app.idle())
        resp, text = self.call("GET", "/api/state")             # the page's poll, with its token
        self.assertEqual(resp.status, 200)
        self.assertFalse(self.app.idle())

    def test_the_state_can_be_read_without_the_token(self):
        # a page left open from an earlier start must still learn that the tool was started again
        resp, text = self.call("GET", "/api/state", token="token-of-an-earlier-start")
        self.assertEqual(resp.status, 200)
        self.assertEqual(json.loads(text)["instance"], self.app.instance)

    def test_the_launchers_look_every_five_seconds_does_not_keep_the_tool_running(self):
        for _ in range(130):                                    # nearly eleven minutes of looks
            self.clock.now += 5
            self.call("GET", "/", token=None)
        self.assertTrue(self.app.idle())

    def test_a_press_on_the_page_counts_as_the_page_being_open(self):
        self.clock.now += 601
        self.assertEqual(self.call("POST", "/api/stop")[0].status, 409)     # nothing to stop, but it is the page
        self.assertFalse(self.app.idle())

    def test_a_refused_press_does_not_count(self):
        self.clock.now += 601
        self.call("POST", "/api/stop", token="token-of-an-earlier-start")
        self.call("POST", "/api/stop", origin="http://evil.example")
        self.assertTrue(self.app.idle())

    def test_a_refused_request_does_not_keep_it_awake(self):
        self.clock.now += 601
        self.call("GET", "/api/state", host="evil.example")
        self.assertTrue(self.app.idle())


class WhereTheLogGoes(unittest.TestCase):
    def test_the_folder_named_by_the_start_script(self):
        folder = os.path.join(tempfile.gettempdir(), "Logs", "Disk Eraser")
        self.assertEqual(server.var_dir({"DISK_ERASER_VAR": folder}), folder)

    def test_var_beside_the_code_when_none_is_named(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(server.__file__)))
        self.assertEqual(server.var_dir({}), os.path.join(here, "var"))
        self.assertEqual(server.var_dir({"DISK_ERASER_VAR": ""}), os.path.join(here, "var"))

    def test_a_relative_folder_is_not_taken(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(server.__file__)))
        self.assertEqual(server.var_dir({"DISK_ERASER_VAR": "logs"}), os.path.join(here, "var"))


class TheLastErase(unittest.TestCase):
    """The small file that keeps the last erase."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="eraser-last-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.path = os.path.join(self.dir, "last-erase.json")
        self.now = ENDED + 0.7
        self.store = server.LastErase(self.path, wall=lambda: self.now)

    def entry(self, state="done", message="Erased. You can unplug it."):
        return {"name": "Cablet USB 3.1", "size": 500107862016, "state": state, "message": message}

    def test_what_is_saved_comes_back_with_the_time_it_was_saved(self):
        self.store.save(self.entry())
        self.assertEqual(server.LastErase(self.path).load(), dict(self.entry(), at=ENDED))

    def test_a_later_one_takes_its_place_and_nothing_else_is_left_in_the_folder(self):
        self.store.save(self.entry("running", ""))
        self.now += 5000
        self.store.save(self.entry())
        self.assertEqual(self.store.load(), dict(self.entry(), at=ENDED + 5000))
        self.assertEqual(os.listdir(self.dir), ["last-erase.json"])

    def test_no_file_gives_nothing(self):
        self.assertIsNone(self.store.load())

    def test_a_damaged_file_gives_nothing(self):
        good = dict(self.entry(), at=ENDED)
        without_time = {k: v for k, v in good.items() if k != "at"}
        damaged = ["", "not json", "[1, 2]", json.dumps(without_time),
                   json.dumps(dict(good, state="exploded")), json.dumps(dict(good, size="big")),
                   json.dumps(dict(good, size=True)), json.dumps(dict(good, name=5)),
                   json.dumps(dict(good, message=None)), json.dumps(dict(good, at="noon"))]
        for text in damaged:
            with self.subTest(text=text):
                with open(self.path, "w") as f:
                    f.write(text)
                self.assertIsNone(self.store.load())
        with open(self.path, "w") as f:
            f.write(json.dumps(good))
        self.assertEqual(self.store.load(), good)           # and a good one is still read


class AfterTheToolWasStartedAgain(unittest.TestCase):
    """The last erase of an earlier start is shown like a finished job, for a day."""

    def app(self, last, now=ENDED + 3600):
        self.jobs = []

        def make_job(disk):
            self.jobs.append(FakeJob(disk))
            return self.jobs[-1]

        return server.App(list_disks=lambda: [HDD], make_job=make_job, token=TOKEN, page_html=PAGE,
                          last=last, wall=lambda: now)

    def test_the_last_result_is_shown_with_when_it_ended(self):
        state = self.app(LAST).state()
        job = state["job"]
        self.assertEqual((job["state"], job["message"]), ("done", "Erased. You can unplug it."))
        self.assertEqual(job["disk"], {"name": "Cablet USB 3.1", "size": 500107862016, "bsd": ""})
        self.assertEqual(job["when"], server._when(time.localtime(ENDED)))
        self.assertRegex(job["when"], r"^\d{1,2} [A-Z][a-z]{2}, \d{1,2}:\d{2} [AP]M$")
        self.assertEqual((job["percent"], job["seconds_left"]), (None, None))
        self.assertEqual([d["name"] for d in state["disks"]], ["WD Elements 25A2"])     # the disks are listed beside it

    def test_an_erase_that_was_cut_off_is_shown_as_failed(self):
        job = self.app(dict(LAST, state="running", message="")).state()["job"]
        self.assertEqual((job["state"], job["message"]), ("failed", CUT_OFF))

    def test_failed_and_stopped_come_back_as_they_were(self):
        for state, message in (("failed", "The check found data left on the disk. The disk may be faulty. Erase it again."),
                               ("stopped", "Stopped. The disk is partly overwritten and needs a full erase.")):
            with self.subTest(state=state):
                job = self.app(dict(LAST, state=state, message=message)).state()["job"]
                self.assertEqual((job["state"], job["message"]), (state, message))

    def test_after_a_day_it_is_no_longer_shown(self):
        self.assertIsNotNone(self.app(LAST, now=ENDED + 24 * 3600 - 1).state()["job"])
        self.assertIsNone(self.app(LAST, now=ENDED + 24 * 3600).state()["job"])

    def test_nothing_kept_shows_no_job(self):
        self.assertIsNone(self.app(None).state()["job"])

    def test_a_new_erase_takes_its_place(self):
        app = self.app(LAST)
        self.assertEqual(app.erase(HDD.reg_id, HDD.size)[0], 200)
        job = app.state()["job"]
        self.assertEqual((job["state"], job["disk"]["name"]), ("running", "WD Elements 25A2"))
        self.assertNotIn("when", job)

    def test_it_is_not_a_running_job(self):
        app = self.app(dict(LAST, state="running", message=""))
        self.assertEqual(app.stop()[0], 409)                    # there is nothing to stop
        self.assertEqual(app.erase(HDD.reg_id, HDD.size)[0], 200)
        self.assertEqual(len(self.jobs), 1)


class OnWhichComputer(unittest.TestCase):
    def test_each_system_gets_its_own_disks_and_its_own_erase(self):
        from eraser import job, macdisks, windisks, winerase
        real = os.name
        self.addCleanup(setattr, os, "name", real)
        os.name = "posix"
        self.assertEqual(server.this_computer(), (macdisks.list_disks, job.Job))
        os.name = "nt"
        self.assertEqual(server.this_computer(), (windisks.list_disks, winerase.ElevatedJob))

    def test_the_time_of_an_erase_reads_the_same_everywhere(self):
        for text, want in (("2026-12-14 15:20", "14 Dec, 3:20 PM"), ("2026-12-04 00:05", "4 Dec, 12:05 AM"),
                           ("2026-12-04 12:00", "4 Dec, 12:00 PM")):
            self.assertEqual(server._when(time.strptime(text, "%Y-%m-%d %H:%M")), want)


class Binding(unittest.TestCase):
    def test_listens_on_loopback_only(self):
        httpd = server.make_server(server.App(list_disks=lambda: [], make_job=FakeJob, page_html=PAGE), port=0)
        try:
            self.assertEqual(httpd.server_address[0], "127.0.0.1")
        finally:
            httpd.server_close()

    def test_each_start_makes_its_own_long_token(self):
        a = server.App(list_disks=lambda: [], make_job=FakeJob, page_html=PAGE)
        b = server.App(list_disks=lambda: [], make_job=FakeJob, page_html=PAGE)
        self.assertNotEqual(a.token, b.token)
        self.assertGreaterEqual(len(a.token), 32)


if __name__ == "__main__":
    unittest.main()
