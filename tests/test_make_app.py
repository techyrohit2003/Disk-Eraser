"""The app builder, run for real into a pretend home folder.

Nothing here touches the real ~/Applications, the real Desktop or a real Disk Eraser:
the script is given another HOME and another port.
"""
import filecmp
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests import browser

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "make-app.sh")


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("osacompile"), "needs the Mac's osacompile")
class MakeApp(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="eraser-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        os.makedirs(os.path.join(self.home, "Desktop"))
        self.port = browser.free_port()
        self.app = os.path.join(self.home, "Applications", "Disk Eraser.app")
        self.link = os.path.join(self.home, "Desktop", "Disk Eraser")
        self.resources = os.path.join(self.app, "Contents", "Resources")

    def build(self):
        env = dict(os.environ, HOME=self.home, DISK_ERASER_PORT=str(self.port))
        return subprocess.run([SCRIPT], env=env, capture_output=True, text=True, timeout=180)

    def pretend(self, mode):
        """Something answering on the port: a Disk Eraser that is idle or erasing, or another program."""
        proc = subprocess.Popen([sys.executable, "-B", "-m", "tests.pretend_tool", str(self.port), mode],
                                cwd=ROOT, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.put_away, proc)
        self.assertEqual(proc.stdout.readline().strip(), "ready")
        return proc

    @staticmethod
    def put_away(proc):
        if proc.poll() is None:
            proc.kill()
        proc.wait(10)
        proc.stdout.close()

    def info(self):
        with open(os.path.join(self.app, "Contents", "Info.plist"), "rb") as f:
            return plistlib.load(f)

    def test_builds_the_app_with_its_own_copy_of_the_code_and_a_link(self):
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        info = self.info()
        self.assertEqual(info["CFBundleIdentifier"], "local.disk-eraser")
        self.assertEqual(info["CFBundleName"], "Disk Eraser")
        self.assertTrue(info["OSAAppletStayOpen"])
        self.assertIn("NSRemovableVolumesUsageDescription", info)
        self.assertNotIn("CFBundleIconName", info)
        self.assertTrue(os.access(os.path.join(self.resources, "start.sh"), os.X_OK))
        self.assertTrue(filecmp.cmp(os.path.join(ROOT, "start.sh"), os.path.join(self.resources, "start.sh"), False))
        code = sorted(n for n in os.listdir(os.path.join(ROOT, "eraser")) if n.endswith(".py")) + ["page.html"]
        self.assertEqual(sorted(os.listdir(os.path.join(self.resources, "eraser"))), sorted(code))
        for name in code:
            self.assertTrue(filecmp.cmp(os.path.join(ROOT, "eraser", name),
                                        os.path.join(self.resources, "eraser", name), False), name)
        self.assertTrue(filecmp.cmp(os.path.join(ROOT, "app", "icon.icns"),
                                    os.path.join(self.resources, "applet.icns"), False))
        self.assertFalse(os.path.exists(os.path.join(self.resources, "Assets.car")))
        self.assertTrue(os.path.islink(self.link))
        self.assertEqual(os.readlink(self.link), self.app)
        signed = subprocess.run(["codesign", "--verify", "--deep", self.app], capture_output=True, text=True)
        self.assertEqual(signed.returncode, 0, signed.stderr)

    def test_a_second_build_replaces_the_first(self):
        self.assertEqual(self.build().returncode, 0)
        left_over = os.path.join(self.resources, "from-the-first-build.txt")
        with open(left_over, "w") as f:
            f.write("x")
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(os.path.exists(left_over))
        self.assertEqual(self.info()["CFBundleIdentifier"], "local.disk-eraser")
        self.assertEqual(os.listdir(os.path.join(self.home, "Applications")), ["Disk Eraser.app"])
        self.assertEqual(os.readlink(self.link), self.app)

    def test_an_app_of_that_name_that_is_not_disk_eraser_is_not_replaced(self):
        os.makedirs(os.path.join(self.app, "Contents"))
        with open(os.path.join(self.app, "Contents", "Info.plist"), "wb") as f:
            plistlib.dump({"CFBundleIdentifier": "com.example.other"}, f)
        keep = os.path.join(self.app, "Contents", "keep.txt")
        with open(keep, "w") as f:
            f.write("someone else's")
        done = self.build()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Not touching it", done.stderr)
        self.assertTrue(os.path.exists(keep))
        self.assertEqual(self.info()["CFBundleIdentifier"], "com.example.other")
        self.assertFalse(os.path.lexists(self.link))

    def test_a_desktop_item_of_that_name_that_is_not_its_link_is_left_alone(self):
        with open(self.link, "w") as f:
            f.write("my notes")
        done = self.build()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Not touching it", done.stderr)
        with open(self.link) as f:
            self.assertEqual(f.read(), "my notes")
        self.assertFalse(os.path.exists(self.app))

    def test_nothing_is_built_while_an_erase_runs(self):
        self.assertEqual(self.build().returncode, 0)
        marker = os.path.join(self.resources, "the-app-in-use.txt")
        with open(marker, "w") as f:
            f.write("x")
        tool = self.pretend("erasing")
        done = self.build()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("erasing a disk", done.stderr)
        self.assertIsNone(tool.poll())                       # the erase was not disturbed
        self.assertTrue(os.path.exists(marker))              # and the app it runs from is still there

    def test_a_tool_that_is_running_idle_is_stopped_so_that_the_next_start_runs_the_new_code(self):
        tool = self.pretend("idle")
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(tool.wait(10), -15)                 # ended by the script
        self.assertEqual(self.info()["CFBundleIdentifier"], "local.disk-eraser")

    def test_nothing_is_built_when_the_running_tool_cannot_be_stopped(self):
        tool = self.pretend("stubborn")
        done = self.build()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("could not be stopped", done.stderr)
        self.assertIsNone(tool.poll())
        self.assertFalse(os.path.exists(self.app))

    def test_another_program_on_the_port_is_left_alone(self):
        other = self.pretend("other")
        done = self.build()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIsNone(other.poll())
        self.assertTrue(os.path.exists(self.app))


if __name__ == "__main__":
    unittest.main()
