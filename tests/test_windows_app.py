"""make-app.cmd and the Desktop icon on a real Windows, into a pretend home folder."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from eraser import winstart

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


@unittest.skipUnless(os.name == "nt", "needs Windows")
class MakeApp(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="home of eraser ")       # a name with spaces, as many are
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        self.desktop = os.path.join(self.home, "Desktop")
        os.mkdir(self.desktop)
        self.app = os.path.join(self.home, "Disk Eraser", "app")
        self.env = dict(os.environ, LOCALAPPDATA=self.home, DISK_ERASER_DESKTOP=self.desktop, DISK_ERASER_NO_PAGE="1")
        self.addCleanup(self.stop_tool)

    def stop_tool(self):
        from eraser import winsetup
        for pid in winsetup.listeners(winstart.PORT):
            subprocess.run(["taskkill", "/F", "/PID", pid], stdout=subprocess.DEVNULL)
            time.sleep(1)

    def make(self):
        done = subprocess.run([os.path.join(ROOT, "make-app.cmd")], env=self.env, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=120)
        return done.returncode, done.stdout.decode("oem", "replace")

    def open_icon(self):
        link = os.path.join(self.desktop, "Disk Eraser.lnk")
        subprocess.run(["cmd", "/c", "start", "", link], env=self.env, timeout=60, check=True)
        for _ in range(100):
            if winstart.ours():
                return
            time.sleep(0.3)
        out = os.path.join(self.home, "Disk Eraser", "logs", "server.out")
        self.fail("the tool did not start: " + (open(out).read() if os.path.exists(out) else "no log"))

    def test_install_open_install_again(self):
        code, said = self.make()
        self.assertEqual(code, 0, said)
        for name in os.listdir(os.path.join(ROOT, "eraser")):
            if name.endswith((".py", ".html")):
                self.assertTrue(os.path.exists(os.path.join(self.app, "eraser", name)), name)
        self.open_icon()
        state = json.loads(winstart.ask("/api/state"))
        self.assertIsNone(state["job"])
        self.assertEqual(state["disks"], [])                        # no USB disk on a test computer
        self.assertTrue(os.path.exists(os.path.join(self.home, "Disk Eraser", "logs", "disk-eraser.log")))
        code, said = self.make()
        self.assertEqual(code, 0, said)
        self.assertIn("Stopped the running Disk Eraser.", said)
        self.assertFalse(winstart.ours())

    def test_nothing_is_installed_during_an_erase(self):
        self.env["DISK_ERASER_PORT"] = "18642"
        tool = subprocess.Popen([sys.executable, "-B", "-m", "tests.pretend_tool", "18642", "erasing"], cwd=ROOT)
        self.addCleanup(tool.wait, 10)
        self.addCleanup(tool.kill)
        for _ in range(50):
            if winstart.ours(18642):
                break
            time.sleep(0.2)
        code, said = self.make()
        self.assertEqual(code, 1, said)
        self.assertIn("is erasing a disk", said)
        self.assertFalse(os.path.exists(self.app))

    def test_a_folder_or_icon_of_someone_else_is_left_alone(self):
        os.makedirs(os.path.join(self.home, "Disk Eraser"))
        with open(os.path.join(self.home, "Disk Eraser", "mine.txt"), "w") as f:
            f.write("x")
        code, said = self.make()
        self.assertEqual(code, 1, said)
        self.assertEqual(os.listdir(os.path.join(self.home, "Disk Eraser")), ["mine.txt"])


@unittest.skipUnless(os.name == "nt", "needs Windows")
class OneToolAtATime(unittest.TestCase):
    def test_a_second_one_cannot_listen_beside_the_first(self):
        from eraser import server
        first = server.make_server(server.App(list_disks=lambda: []), port=0)
        self.addCleanup(first.server_close)
        with self.assertRaises(OSError):
            server.make_server(server.App(list_disks=lambda: []), port=first.server_address[1]).server_close()


if __name__ == "__main__":
    unittest.main()
