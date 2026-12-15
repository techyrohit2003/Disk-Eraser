"""The erase on Windows: the tool on one side, the administrator helper on the other.

Here the helper is started as an ordinary program and erases a file, so this runs
on any computer. The real helper on a real (virtual) disk: tests/test_windows_disk.py.
"""
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from eraser import winerase
from eraser.macdisks import Disk

HERE = os.path.dirname(os.path.abspath(__file__))
SIZE = 65536 * 20 + 512


class HelperCase(unittest.TestCase):
    def setUp(self):
        fd, self.path = tempfile.mkstemp(prefix="pretend-disk-")
        os.write(fd, b"OLD SECRET DATA " * (SIZE // 16))
        os.close(fd)
        self.addCleanup(os.unlink, self.path)
        self.lines, self.records, self.procs = [], [], []
        self.addCleanup(self.tidy)

    def tidy(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait(10)

    def launcher(self, mode):
        def launch(args):
            p = subprocess.Popen([sys.executable, "-B", os.path.join(HERE, "pretend_helper.py"), mode, self.path] + args)
            self.procs.append(p)
            return winerase.Helper(lambda: p.poll() is None)
        return launch

    def job(self, launch, **more):
        disk = Disk("PhysicalDrive7", 42, SIZE, "Cablet USB 3.1", "ssd", ())
        return winerase.ElevatedJob(disk, log=self.lines.append, record=self.records.append, launch=launch, **more)

    def finish(self, job, seconds=30):
        job.join(seconds)
        state = job.snapshot()
        self.assertNotEqual(state["state"], "running", self.lines)
        return state

    def content(self):
        with open(self.path, "rb") as f:
            return f.read()


class TheErase(HelperCase):
    def test_the_helper_erases_and_the_tool_hears_all_of_it(self):
        job = self.job(self.launcher("normal"))
        job.start()
        state = self.finish(job)
        self.assertEqual((state["state"], state["message"]), ("done", "Erased. You can unplug it."))
        self.assertEqual(state["disk"], {"name": "Cablet USB 3.1", "size": SIZE, "bsd": "PhysicalDrive7"})
        self.assertEqual(self.content(), bytes(SIZE))
        self.assertTrue(any("step: Writing random data" in line for line in self.lines), self.lines)
        self.assertTrue(any(line.startswith("result: done") for line in self.lines), self.lines)
        self.assertEqual([(r["name"], r["size"], r["state"]) for r in self.records],
                         [("Cablet USB 3.1", SIZE, "running"), ("Cablet USB 3.1", SIZE, "done")])

    def test_before_the_answer_in_the_windows_box_the_page_says_what_to_do(self):
        job = self.job(self.launcher("normal"))
        state = job.snapshot()
        self.assertEqual((state["state"], state["step"], state["percent"]), ("running", 0, None))
        self.assertIn("Yes", state["label"])

    def test_no_in_the_windows_box(self):
        def launch(args):
            raise winerase.NotAllowed()
        job = self.job(launch)
        job.start()
        state = self.finish(job)
        self.assertEqual((state["state"], state["message"]),
                         ("failed", "Windows did not get your permission. Nothing was erased."))
        self.assertEqual(self.records[-1]["state"], "failed")
        self.assertIn(b"OLD SECRET", self.content())

    def test_the_helper_could_not_be_started(self):
        def launch(args):
            raise OSError("no such program")
        job = self.job(launch)
        job.start()
        self.assertEqual(self.finish(job)["message"], "Something went wrong. Nothing was erased.")

    def test_another_disk_under_that_name_is_left_alone(self):
        job = self.job(self.launcher("other"))
        job.start()
        state = self.finish(job)
        self.assertEqual((state["state"], state["message"]),
                         ("failed", "The disk changed or was unplugged. Nothing was erased."))
        self.assertEqual(self.records, [{"name": "Cablet USB 3.1", "size": SIZE, "state": "failed",
                                         "message": "The disk changed or was unplugged. Nothing was erased."}])
        self.assertIn(b"OLD SECRET", self.content())

    def test_a_helper_that_dies_in_the_middle(self):
        job = self.job(self.launcher("crash"))
        job.start()
        state = self.finish(job)
        self.assertEqual(state["state"], "failed")
        self.assertIn("may be partly overwritten", state["message"])
        self.assertEqual([r["state"] for r in self.records], ["running", "failed"])

    def test_a_helper_that_never_calls_back(self):
        job = self.job(self.launcher("silent"))
        job.start()
        self.assertEqual(self.finish(job)["message"], "Something went wrong. Nothing was erased.")


class Stop(HelperCase):
    def test_stop_while_windows_still_asks(self):
        real = self.launcher("normal")

        def launch(args):
            job.stop()                  # pressed on the page while the box is up; then Yes in the box
            return real(args)
        job = self.job(launch)
        job.start()
        state = self.finish(job)
        self.assertEqual((state["state"], state["message"]), ("stopped", "Stopped. Nothing was erased."))
        self.assertIn(b"OLD SECRET", self.content())

    def test_the_helper_stops_when_the_tool_is_gone(self):
        # Nobody could see or stop the erase any more.
        ours = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(ours.close)
        with open(self.path, "r+b") as f:
            f.truncate(400 * 1024 * 1024)
        launch = self.launcher("normal")
        launch(["--port", str(ours.getsockname()[1]), "--key", "k" * 32, "--disk", "PhysicalDrive7",
                "--id", "42", "--size", str(400 * 1024 * 1024)])
        line, _ = ours.accept()
        line.settimeout(20)
        line.sendall(b'{"do": "go"}\n')
        line.recv(65536)
        line.close()
        self.procs[0].wait(20)          # it ends by itself, long before 400 MB are written twice and read


class WhoMayCall(HelperCase):
    def test_a_caller_without_the_key_is_not_listened_to(self):
        real = self.launcher("normal")

        def launch(args):
            port = int(args[args.index("--port") + 1])
            with socket.create_connection(("127.0.0.1", port)) as s:
                s.sendall(b'{"key": "wrong"}\n{"snapshot": {"state": "done"}}\n')
            time.sleep(0.2)
            return real(args)
        job = self.job(launch)
        job.start()
        self.assertEqual(self.finish(job)["state"], "done")
        self.assertEqual(self.content(), bytes(SIZE))

    def test_the_key_is_new_for_every_erase(self):
        seen = []

        def launch(args):
            seen.append(args[args.index("--key") + 1])
            raise winerase.NotAllowed()
        for _ in range(2):
            job = self.job(launch)
            job.start()
            self.finish(job)
        self.assertEqual(len(set(seen)), 2)
        self.assertGreaterEqual(min(map(len, seen)), 32)


if __name__ == "__main__":
    unittest.main()
