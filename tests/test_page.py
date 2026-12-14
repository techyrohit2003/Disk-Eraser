"""The page, looked at in a real (headless) Chrome against the real server with pretend disks."""
import json
import threading
import time
import unittest

from eraser import server
from eraser.macdisks import Disk
from tests import browser

SSD = Disk("disk4", 4295956384, 500107862016, "Cablet USB 3.1", "ssd",
           (("NO NAME", 104857600), ("Microsoft Reserved", 16777216), ("Windows Recovery", 887095296)))
HDD = Disk("disk5", 5000004, 1000204886016, "WD Elements 25A2", "hdd", ())
EVIL = Disk("disk6", 6000004, 32000000000, '<img src=x onerror="window.pwned=1">', "unknown",
            (("<b>bold</b>", 2000398934016), ("Tiny", 0)))


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class FakeJob:
    """Stands in for the erase job: no disk is touched. The test sets what it reports."""

    def __init__(self, disk):
        self.disk = disk
        self.started = False
        self.stop_calls = 0
        self.fields = {"state": "running", "step": 1, "steps": 3, "label": "Writing random data",
                       "percent": 42.0, "seconds_left": 600, "message": ""}

    def start(self):
        self.started = True

    def stop(self):
        self.stop_calls += 1

    def snapshot(self):
        return dict(self.fields, disk={"name": self.disk.name, "size": self.disk.size, "bsd": self.disk.bsd})


@unittest.skipUnless(browser.available(), "Google Chrome is not installed")
class PageCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.chrome = browser.Chrome()

    @classmethod
    def tearDownClass(cls):
        cls.chrome.close()

    def setUp(self):
        self.disks = []
        self.jobs = []
        self.served = False
        self.serve()
        self.chrome.problems.clear()

    def make_job(self, disk):
        self.jobs.append(FakeJob(disk))
        return self.jobs[-1]

    def serve(self, **app_options):
        """Start the tool (again), with the pretend disks and jobs of this test."""
        self.stop_server()
        self.app = server.App(list_disks=lambda: list(self.disks), make_job=self.make_job, **app_options)
        self.httpd = server.make_server(self.app, port=0)
        self.url = "http://127.0.0.1:%d/" % self.httpd.server_address[1]
        self.thread = threading.Thread(target=lambda: self.httpd.serve_forever(poll_interval=0.01), daemon=True)
        self.thread.start()
        self.served = True

    def tearDown(self):
        self.stop_server()
        self.chrome.open("about:blank")

    def stop_server(self):
        if self.served:
            self.served = False
            self.httpd.shutdown()
            self.httpd.server_close()
            self.thread.join(5)

    def open(self):
        self.chrome.open(self.url)

    def see(self, text):
        self.chrome.wait("document.body.innerText.includes(%s)" % json.dumps(text))

    def shows(self, text):
        return text in self.chrome.text()

    def running(self, disk=SSD, **fields):
        self.disks = [disk]
        self.app.erase(disk.reg_id, disk.size)
        self.jobs[-1].fields.update(fields)
        return self.jobs[-1]

    def delete_button_of(self, disk):
        clicked = self.chrome.js("""(() => {
            const b = document.querySelector('[data-id="%d"] button');
            if (!b) return false; b.click(); return true; })()""" % disk.reg_id)
        self.assertTrue(clicked, "no button on the card of " + disk.bsd)

    def assert_no_page_errors(self):
        self.assertEqual(self.chrome.problems, [])


class Disks(PageCase):
    def test_no_disk(self):
        self.open()
        self.see("Connect an external disk.")
        self.assertEqual(self.chrome.js("document.title"), "Disk Eraser")
        self.assertFalse(self.shows("Delete all data"))
        self.assert_no_page_errors()

    def test_each_disk_has_its_card_and_button(self):
        self.disks = [SSD, HDD]
        self.open()
        self.see("WD Elements 25A2")
        ssd = self.chrome.js("document.querySelector('[data-id=\"4295956384\"]').innerText")
        hdd = self.chrome.js("document.querySelector('[data-id=\"5000004\"]').innerText")
        for part in ("Cablet USB 3.1", "500.1 GB", "SSD", "NO NAME (104.9 MB)", "Microsoft Reserved (16.8 MB)",
                     "Windows Recovery (887.1 MB)", "Delete all data"):
            self.assertIn(part, ssd)
        for part in ("WD Elements 25A2", "1 TB", "Hard disk", "Delete all data"):
            self.assertIn(part, hdd)
        self.assertNotIn("SSD", hdd)
        self.assertFalse(self.shows("Connect an external disk."))
        self.assert_no_page_errors()

    def test_a_name_holding_html_is_shown_as_text(self):
        self.disks = [EVIL]
        self.open()
        self.see('<img src=x onerror="window.pwned=1">')
        self.see("<b>bold</b> (2 TB)")
        self.assertEqual(self.chrome.js("document.querySelectorAll('main img, main b').length"), 0)
        self.assertIsNone(self.chrome.js("window.pwned === undefined ? null : window.pwned"))
        self.delete_button_of(EVIL)
        self.chrome.wait("document.querySelector('dialog').open")
        self.assertIn('Erase <img src=x onerror="window.pwned=1"> (32 GB)?',
                      self.chrome.js("document.querySelector('dialog').innerText"))
        self.assertEqual(self.chrome.js("document.querySelectorAll('dialog img').length"), 0)
        self.assertIsNone(self.chrome.js("window.pwned === undefined ? null : window.pwned"))
        self.assert_no_page_errors()

    def test_a_drive_of_unknown_size_shows_its_name_only(self):
        self.disks = [EVIL]
        self.open()
        self.see("Tiny")
        self.assertFalse(self.shows("Tiny ("))

    def test_a_newly_plugged_disk_appears_by_itself(self):
        self.open()
        self.see("Connect an external disk.")
        self.disks = [HDD]
        self.see("WD Elements 25A2")


class Confirm(PageCase):
    def setUp(self):
        super().setUp()
        self.disks = [SSD, HDD]
        self.open()
        self.see("WD Elements 25A2")

    def dialog_open(self):
        return self.chrome.js("document.querySelector('dialog').open")

    def test_delete_asks_first_and_sends_nothing(self):
        self.delete_button_of(HDD)
        self.chrome.wait("document.querySelector('dialog').open")
        self.assertIn("Erase WD Elements 25A2 (1 TB)? Everything on it will be gone for good.",
                      self.chrome.js("document.querySelector('dialog').innerText"))
        time.sleep(0.3)
        self.assertEqual(self.jobs, [])

    def test_cancel_closes_and_sends_nothing(self):
        self.delete_button_of(HDD)
        self.chrome.wait("document.querySelector('dialog').open")
        self.chrome.click_button("Cancel")
        self.chrome.wait("!document.querySelector('dialog').open")
        time.sleep(0.3)
        self.assertEqual(self.jobs, [])

    def test_erase_forever_starts_the_chosen_disk_only(self):
        self.delete_button_of(HDD)
        self.chrome.wait("document.querySelector('dialog').open")
        self.chrome.click_button("Erase forever")
        self.see("Stop")
        self.assertEqual([j.disk for j in self.jobs], [HDD])
        self.assertTrue(self.jobs[0].started)
        self.assertFalse(self.dialog_open())
        self.assert_no_page_errors()

    def test_a_refused_erase_shows_the_reason(self):
        self.disks = []                         # both unplugged after the page drew them
        self.delete_button_of(SSD)
        self.chrome.wait("document.querySelector('dialog').open")
        self.chrome.click_button("Erase forever")
        self.see("That disk is no longer connected.")
        self.assertEqual(self.jobs, [])


class Running(PageCase):
    def test_running_view(self):
        self.running(SSD)
        self.open()
        self.see("Step 1 of 3 · Writing random data")
        for part in ("Cablet USB 3.1", "500.1 GB", "42%", "about 10 min left",
                     "Keep the disk connected and the lid open", "Stop"):
            self.assertTrue(self.shows(part), part)
        self.assertFalse(self.shows("Delete all data"))
        self.assertFalse(self.shows("Connect an external disk."))
        self.assertEqual(self.chrome.js("document.querySelector('progress').value"), 42)
        self.assert_no_page_errors()

    def test_stop_reaches_the_server(self):
        job = self.running(SSD)
        self.open()
        self.see("Stop")
        self.chrome.click_button("Stop")
        deadline = time.time() + 5
        while job.stop_calls == 0 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(job.stop_calls, 1)

    def test_a_press_on_stop_that_spans_a_redraw_is_not_lost(self):
        # The page takes in new numbers every second. A press is: button down, a moment, button up.
        job = self.running(SSD)
        self.open()
        self.see("Stop")
        x, y = json.loads(self.chrome.js("""(() => {
            const r = [...document.querySelectorAll('button')].find(b => b.textContent.trim() === 'Stop')
                .getBoundingClientRect();
            return JSON.stringify([r.left + r.width / 2, r.top + r.height / 2]); })()"""))
        self.chrome.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
        job.fields["percent"] = 43.0                            # the bar moves while the button is down
        self.see("43%")
        self.chrome.send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", clickCount=1)
        deadline = time.time() + 5
        while job.stop_calls == 0 and time.time() < deadline:
            time.sleep(0.05)
        self.assertEqual(job.stop_calls, 1)
        self.assert_no_page_errors()

    def test_the_card_follows_the_job_it_shows(self):
        job = self.running(SSD)
        self.open()
        self.see("Cablet USB 3.1")
        job.disk = HDD                                          # another erase has taken its place
        job.fields["percent"] = 7.0
        self.see("WD Elements 25A2")
        self.see("1 TB")
        self.assertFalse(self.shows("Cablet USB 3.1"))

    def test_time_left_wording(self):
        job = self.running(SSD)
        self.open()
        for seconds, words in ((45, "less than a minute left"), (60, "about 1 min left"),
                               (3540, "about 59 min left"), (5400, "about 1 h 30 min left"),
                               (7200, "about 2 h left")):
            job.fields["seconds_left"] = seconds
            with self.subTest(seconds=seconds):
                self.see(words)

    def test_a_step_without_a_measure_shows_no_per_cent(self):
        self.running(SSD, step=3, label="Making empty drive", percent=None, seconds_left=None)
        self.open()
        self.see("Step 3 of 3 · Making empty drive")
        self.assertFalse(self.shows("%"))
        self.assertFalse(self.shows("left"))
        self.assertFalse(self.chrome.js(
            "[...document.querySelectorAll('progress')].some(p => p.getClientRects().length > 0)"))

    def test_the_bar_comes_and_goes_with_the_step(self):
        job = self.running(SSD, step=0, label="Waiting for Touch ID or password", percent=None, seconds_left=None)
        self.open()
        self.see("Waiting for Touch ID or password")
        self.assertFalse(self.shows("%"))
        job.fields.update(step=1, label="Writing random data", percent=3.2, seconds_left=4000)
        self.see("3% · about 1 h 7 min left")
        self.assertEqual(self.chrome.js("document.querySelector('progress').getClientRects().length"), 1)
        job.fields.update(step=3, label="Making empty drive", percent=None, seconds_left=None)
        self.see("Step 3 of 3 · Making empty drive")
        self.assertFalse(self.shows("%"))
        self.assertFalse(self.shows("left"))

    def test_a_label_before_the_first_step_shows_without_a_step_number(self):
        self.running(SSD, step=0, label="Waiting for Touch ID or password", percent=None, seconds_left=None)
        self.open()
        self.see("Waiting for Touch ID or password")
        self.assertFalse(self.shows("Step 0"))

    def test_progress_moves_without_reloading(self):
        job = self.running(SSD)
        self.open()
        self.see("42%")
        job.fields.update(percent=43.7, step=2, label="Writing zeros")
        self.see("Step 2 of 3 · Writing zeros")
        self.see("43%")


class StayingOpen(PageCase):
    def wait_for(self, what, seconds=6):
        deadline = time.time() + seconds
        while not what():
            self.assertLess(time.time(), deadline, "waited %s s" % seconds)
            time.sleep(0.05)

    def test_an_open_page_keeps_the_tool_running_and_a_closed_one_does_not(self):
        clock = Clock()
        self.disks = [HDD]
        self.serve(clock=clock)
        self.open()
        self.see("WD Elements 25A2")
        clock.now += 100000                                     # a long time, by the tool's clock
        self.wait_for(lambda: not self.app.idle())              # the page's next poll says it is still open
        self.chrome.open("about:blank")
        time.sleep(1.5)                                         # anything still on its way has arrived
        clock.now += 100000
        self.assertTrue(self.app.idle())


class Results(PageCase):
    def test_done_stays_with_the_other_disks_below(self):
        self.running(SSD, state="done", message="Erased. You can unplug it.", percent=None, seconds_left=None)
        self.disks = [HDD]
        self.open()
        self.see("Erased. You can unplug it.")
        self.see("WD Elements 25A2")
        self.assertTrue(self.shows("Delete all data"))
        self.assertFalse(self.shows("Stop"))
        self.assertFalse(self.shows("Keep the disk connected"))
        self.assert_no_page_errors()

    def test_failed_and_stopped_show_their_sentence(self):
        for state, message in (("failed", "Failed while writing zeros. The disk may be partly overwritten and needs a full erase."),
                               ("stopped", "Stopped. The disk is partly overwritten and needs a full erase.")):
            job = self.running(SSD, state=state, message=message, percent=None, seconds_left=None)
            self.open()
            with self.subTest(state=state):
                self.see(message)
                self.assertFalse(self.shows("Stop\n"))
            job.fields["state"] = "done"

    def test_the_last_erase_of_an_earlier_start_shows_with_its_time(self):
        ended = 1797240000
        self.disks = [HDD]
        self.serve(last={"name": "Cablet USB 3.1", "size": 500107862016, "state": "done",
                         "message": "Erased. You can unplug it.", "at": ended}, wall=lambda: ended + 600)
        self.open()
        self.see("Erased. You can unplug it.")
        self.see("500.1 GB · " + time.strftime("%-d %b, %-I:%M %p", time.localtime(ended)))
        self.see("WD Elements 25A2")
        self.assertTrue(self.shows("Delete all data"))
        self.assertFalse(self.shows("Stop"))
        self.assert_no_page_errors()

    def test_a_result_of_this_start_shows_no_time(self):
        self.running(SSD, state="done", message="Erased. You can unplug it.", percent=None, seconds_left=None)
        self.disks = []
        self.open()
        self.see("Erased. You can unplug it.")
        self.assertFalse(self.shows(" · "))
        self.assertFalse(self.shows("undefined"))

    def test_a_page_left_open_works_again_after_the_tool_is_started_again(self):
        self.disks = [HDD]
        self.open()
        self.see("WD Elements 25A2")
        port = self.httpd.server_address[1]
        self.stop_server()
        self.see("Disk Eraser has stopped. Open it again from the Desktop icon.")
        # the tool is started again: a new token, the same address
        jobs = []

        def make_job(disk):
            jobs.append(FakeJob(disk))
            return jobs[-1]
        app = server.App(list_disks=lambda: [HDD], make_job=make_job)
        httpd = server.make_server(app, port=port)
        thread = threading.Thread(target=lambda: httpd.serve_forever(poll_interval=0.01), daemon=True)
        thread.start()
        try:
            self.see("Delete all data")
            self.delete_button_of(HDD)
            self.chrome.wait("document.querySelector('dialog').open")
            self.chrome.click_button("Erase forever")
            self.see("Stop")
            self.assertEqual([j.disk for j in jobs], [HDD])
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(5)

    def test_when_the_tool_has_stopped_the_page_says_so(self):
        self.disks = [HDD]
        self.open()
        self.see("WD Elements 25A2")
        self.stop_server()
        self.see("Disk Eraser has stopped. Open it again from the Desktop icon.")
        self.assertFalse(self.shows("Delete all data"))


if __name__ == "__main__":
    unittest.main()
