"""The real steps on a disk image the test made itself.

Nothing here names a real disk. Every command that changes a disk, and the
open for writing, first checks that the target is the image this test made.
The one thing replaced is where the tool would ask the Mac for the open disk:
an image's device belongs to the user who attached it, so the test opens it.
"""
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from eraser import engine, job, macdisks
from eraser.macdisks import Disk

HDIUTIL = "/usr/bin/hdiutil"
DONE = "Erased. You can unplug it."
IN_USE = "The disk is in use. Close its windows and files, then press Delete again. Nothing was erased."
NO_PERMISSION = "The Mac did not give permission. Nothing was erased."
STOPPED = "Stopped. The disk is partly overwritten and needs a full erase."


def run(argv):
    done = subprocess.run(argv, capture_output=True)
    if done.returncode != 0:
        raise RuntimeError("%s failed: %s" % (" ".join(argv), done.stderr.decode("utf-8", "replace").strip()))
    return done.stdout


def plist(argv):
    return plistlib.loads(run(argv))


class Image:
    """A disk image made, attached and thrown away by a test."""

    def __init__(self, megabytes, fs="ExFAT", sparse=False, raw_content=None):
        """raw_content: bytes to use as the whole disk, with no partition table at all."""
        self.dir = tempfile.mkdtemp(prefix="eraser-e2e-")
        self.raw_disk = raw_content is not None
        self.bsd = None
        self.mount = None
        if self.raw_disk:
            self.path = os.path.join(self.dir, "disk.img")
            with open(self.path, "wb") as f:
                f.write(raw_content)
            return
        self.path = os.path.join(self.dir, "disk.sparseimage" if sparse else "disk.dmg")
        argv = [HDIUTIL, "create", "-size", "%dm" % megabytes, "-fs", fs, "-volname", "OLDDATA",
                "-layout", "GPTSPUD"]
        if sparse:
            argv += ["-type", "SPARSE"]
        run(argv + [self.path])

    def attach(self, mount=True):
        argv = [HDIUTIL, "attach", "-nobrowse", "-plist"]
        argv += ["-mountrandom", self.dir] if mount else ["-nomount"]
        if self.raw_disk:
            argv += ["-imagekey", "diskimage-class=CRawDiskImage"]
        entities = plist(argv + [self.path])["system-entities"]
        whole = [e["dev-entry"] for e in entities if e.get("content-hint") == "GUID_partition_scheme"]
        if self.raw_disk and not whole:
            whole = [e["dev-entry"] for e in entities]
        assert len(whole) == 1, entities
        self.bsd = os.path.basename(whole[0])
        mounts = [e["mount-point"] for e in entities if e.get("mount-point")]
        self.mount = mounts[0] if mounts else None
        return self.bsd

    def devices(self):
        """Device names the Mac has attached for this image file right now."""
        for image in plist([HDIUTIL, "info", "-plist"]).get("images", []):
            if os.path.realpath(image.get("image-path", "")) == os.path.realpath(self.path):
                return [os.path.basename(e["dev-entry"]) for e in image.get("system-entities", [])]
        return []

    def raw(self):
        with open(self.path, "rb") as f:
            return f.read()

    def remove(self):
        for bsd in self.devices()[:1]:
            subprocess.run([HDIUTIL, "detach", "/dev/" + bsd, "-force"], capture_output=True)
        shutil.rmtree(self.dir, ignore_errors=True)


@unittest.skipUnless(sys.platform == "darwin" and os.path.exists(HDIUTIL), "needs the Mac's disk image tool")
class ImageCase(unittest.TestCase):
    medium = "ssd"

    def make_image(self, megabytes=64, fs="ExFAT", sparse=False, mount=True, raw_content=None):
        self.image = Image(megabytes, fs, sparse, raw_content)
        self.addCleanup(self.image.remove)
        self.bsd = self.image.attach(mount)
        self.assert_is_my_image()
        entry = macdisks.registry()[self.bsd]
        self.disk = Disk(self.bsd, entry.reg_id, entry.size, "Test image", self.medium, ())
        self.ids_seen = []
        self.commands = []
        self.before_format = None
        return self.image

    def assert_is_my_image(self):
        """The guard: the target is a disk image, and it is the one this test made."""
        info = plist(["diskutil", "info", "-plist", self.bsd])
        self.assertEqual(info.get("VirtualOrPhysical"), "Virtual")
        self.assertIn(self.bsd, self.image.devices())

    # --- what the job is given ---
    def find(self, bsd):
        if bsd != self.bsd:
            return None
        entry = macdisks.registry().get(bsd)
        if entry is None:
            return None
        # The tool's own look asks diskutil as well. It must get its answers while the disk is
        # held open for writing and right after it is let go; a failure here fails the job.
        plist(["diskutil", "info", "-plist", bsd])
        plist(["diskutil", "list", "-plist"])
        self.ids_seen.append(entry.reg_id)
        return Disk(bsd, entry.reg_id, entry.size, "Test image", self.medium, ())

    def open_device(self, path, should_stop=None):
        if path != "/dev/r" + self.bsd:
            raise AssertionError("the job tried to open %s" % path)
        self.assert_is_my_image()
        return engine.Handle(os.open(path, os.O_RDWR))

    def run_command(self, argv, timeout):
        if argv[0] != "diskutil" or argv[-1] != self.bsd:
            raise AssertionError("the job tried to run %r" % (argv,))
        self.assert_is_my_image()
        self.commands.append(argv[1])
        if argv[1] == "eraseDisk":
            # What the tool itself left on the disk. Taken here because the Mac's format step
            # blanks a disk image on its own, which would hide a pass that missed a part.
            self.before_format = self.image.raw()[:self.disk.size]
        return job.run_command(argv, timeout)

    def erase(self, timeout=120):
        self.job = job.Job(self.disk, find=self.find, open_device=self.open_device,
                           run_command=self.run_command, retry_pause=1.0)
        self.job.start()
        self.job.join(timeout)
        snap = self.job.snapshot()
        self.assertNotEqual(snap["state"], "running", "the job did not end")
        return snap

    # --- helpers ---
    def write_marker(self):
        marker = os.urandom(1024 * 1024)
        with open(os.path.join(self.image.mount, "secret.bin"), "wb") as f:
            f.write(marker)
            f.flush()
            os.fsync(f.fileno())
        piece = marker[4096:8192]
        deadline = time.monotonic() + 20
        while piece not in self.image.raw():
            self.assertLess(time.monotonic(), deadline, "the marker never reached the image file")
            os.sync()
            time.sleep(0.5)
        return piece

    def assert_every_byte_was_zero_before_the_format(self):
        self.assertIsNotNone(self.before_format, "the job never reached the format step")
        self.assertEqual(len(self.before_format), self.disk.size)
        if self.before_format != bytes(self.disk.size):
            first = len(self.before_format) - len(self.before_format.lstrip(b"\0"))
            self.fail("byte %d of %d was not zero when the tool said the disk was blank" % (first, self.disk.size))

    def mounted_now(self):
        """Mount points of the image's drives right now."""
        parts = plist(["diskutil", "list", "-plist", self.bsd])["AllDisksAndPartitions"][0].get("Partitions", [])
        return [p["MountPoint"] for p in parts if p.get("MountPoint")]

    def drives_after(self):
        """Attach the image again without mounting; the drives now on it, as (name, file system)."""
        bsd = self.image.attach(mount=False)
        parts = plist(["diskutil", "list", "-plist", bsd])["AllDisksAndPartitions"][0].get("Partitions", [])
        out = []
        for part in parts:
            info = plist(["diskutil", "info", "-plist", part["DeviceIdentifier"]])
            out.append((info.get("VolumeName"), info.get("FilesystemType")))
        return out


class RealSteps(ImageCase):
    def check_erased(self, piece):
        snap = self.erase()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.commands, ["unmountDisk", "eraseDisk", "eject"])
        self.assert_every_byte_was_zero_before_the_format()
        self.assertEqual(self.image.devices(), [])                   # ejected
        raw = self.image.raw()
        self.assertNotIn(piece, raw)
        self.assertNotIn("OLDDATA".encode("utf-16-le"), raw)
        self.assertNotIn(b"OLDDATA", raw)
        self.assertEqual(self.drives_after(), [("ERASED", "exfat")])

    def test_ssd_path_removes_the_marker_and_leaves_ERASED(self):
        self.medium = "ssd"
        self.make_image()
        piece = self.write_marker()
        self.assertIn("OLDDATA".encode("utf-16-le"), self.image.raw())
        self.check_erased(piece)

    def test_hard_disk_path_removes_the_marker(self):
        self.medium = "hdd"
        self.make_image()
        piece = self.write_marker()
        self.check_erased(piece)

    def test_apfs_image_is_erased_too(self):
        self.medium = "ssd"
        self.make_image(megabytes=128, fs="APFS")
        piece = self.write_marker()
        self.assertIn(b"OLDDATA", self.image.raw())
        self.check_erased(piece)

    def test_disk_in_use_erases_nothing(self):
        self.make_image()
        piece = self.write_marker()
        held = open(os.path.join(self.image.mount, "held-open.txt"), "w")
        try:
            snap = self.erase()
        finally:
            held.close()
        self.assertEqual((snap["state"], snap["message"]), ("failed", IN_USE))
        self.assertEqual(self.commands, ["unmountDisk", "mountDisk"])
        self.assertIn(piece, self.image.raw())
        self.assertTrue(os.path.exists(os.path.join(self.image.mount, "secret.bin")))    # still mounted, still there

    def test_when_the_mac_refuses_the_drive_is_mounted_again_with_its_data(self):
        self.make_image()
        piece = self.write_marker()

        def refuse(path, should_stop=None):
            self.assert_is_my_image()
            raise engine.Refused("pretend: the Mac's box was cancelled")
        self.open_device = refuse
        snap = self.erase()
        self.assertEqual((snap["state"], snap["message"]), ("failed", NO_PERMISSION))
        self.assertEqual(self.commands, ["unmountDisk", "mountDisk"])
        mounted = self.mounted_now()
        self.assertEqual(len(mounted), 1, mounted)
        with open(os.path.join(mounted[0], "secret.bin"), "rb") as f:
            self.assertIn(piece, f.read())
        self.assertIn(piece, self.image.raw())

    def test_stop_really_stops(self):
        self.medium = "ssd"
        self.make_image(megabytes=1024, sparse=True, mount=False)
        self.job = job.Job(self.disk, find=self.find, open_device=self.open_device,
                           run_command=self.run_command, retry_pause=1.0)
        self.job.start()
        deadline = time.monotonic() + 60
        while True:
            snap = self.job.snapshot()
            if snap["state"] != "running" or (snap["step"] == 1 and (snap["percent"] or 0) > 0):
                break
            self.assertLess(time.monotonic(), deadline, "the first pass never started")
            time.sleep(0.01)
        self.assertEqual((snap["state"], snap["label"]), ("running", "Writing random data"))
        pressed = time.monotonic()
        self.job.stop()
        self.job.join(15)
        snap = self.job.snapshot()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED))
        self.assertLess(time.monotonic() - pressed, 15)
        self.assertEqual(self.commands, ["unmountDisk"])
        again = os.open("/dev/r" + self.bsd, os.O_RDWR)             # the job let go of the disk
        os.close(again)

    def test_a_half_erased_disk_with_no_partition_table_can_be_erased(self):
        # What a disk looks like after Stop or a failure: random data, no partition table.
        self.medium = "ssd"
        leftovers = os.urandom(16 * 1024 * 1024)
        self.make_image(mount=False, raw_content=leftovers)
        self.assertEqual(plist(["diskutil", "list", "-plist", self.bsd])["AllDisksAndPartitions"][0].get("Partitions", []), [])
        snap = self.erase()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assert_every_byte_was_zero_before_the_format()
        self.assertEqual(self.image.devices(), [])
        self.assertNotIn(leftovers[4096:8192], self.image.raw())
        self.assertEqual(self.drives_after(), [("ERASED", "exfat")])

    def test_a_disk_whose_size_is_not_a_whole_number_of_chunks_is_erased_to_its_last_byte(self):
        # Real disks end in a short last piece: 500107862016 bytes is 59617 chunks and 4218880 bytes.
        self.medium = "ssd"
        size = 19 * 1024 * 1024 + 9 * 512
        leftovers = os.urandom(size)
        self.make_image(mount=False, raw_content=leftovers)
        self.assertEqual(self.disk.size, size)
        self.assertNotEqual(size % engine.CHUNK, 0)
        snap = self.erase()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assert_every_byte_was_zero_before_the_format()
        self.assertEqual(len(self.image.raw()), size)
        self.assertEqual(self.drives_after(), [("ERASED", "exfat")])

    def test_registry_id_survives_the_passes(self):
        self.medium = "hdd"
        self.make_image(megabytes=16, mount=False)
        snap = self.erase()
        self.assertEqual(snap["state"], "done")
        self.assertEqual(len(self.ids_seen), 5)                      # before each command, and after the open
        self.assertEqual(set(self.ids_seen), {self.disk.reg_id})

    def test_the_open_image_answers_like_a_disk(self):
        self.make_image(megabytes=16, mount=False)
        handle = engine.Handle(os.open("/dev/r" + self.bsd, os.O_RDWR))
        try:
            self.assertEqual(handle.size(), self.disk.size)
            self.assertEqual(handle.size(), 16 * 1024 * 1024)
            self.assertTrue(handle.is_device("/dev/r" + self.bsd))
            self.assertFalse(handle.is_device("/dev/" + self.bsd))           # the buffered twin is not it
            self.assertFalse(handle.is_device("/dev/r" + self.bsd + "s1"))
            handle.flush()
        finally:
            handle.close()


@unittest.skipUnless(os.environ.get("DISK_ERASER_ASK_THE_MAC") == "1",
                     "asks for Touch ID or the password; run by hand with DISK_ERASER_ASK_THE_MAC=1")
class WithTheMacsOwnBox(ImageCase):
    """A rehearsal of the one step the other tests replace: the Mac itself opens the disk and
    hands it over. Still on a disk image this test made, and still behind the same guard."""

    def open_device(self, path, should_stop=None):
        if path != "/dev/r" + self.bsd:
            raise AssertionError("the job tried to open %s" % path)
        self.assert_is_my_image()
        return engine.open_with_permission(path, should_stop=should_stop)

    def test_the_mac_hands_over_the_image_and_it_is_erased_to_its_last_byte(self):
        self.medium = "ssd"
        self.make_image(mount=False, raw_content=os.urandom(16 * 1024 * 1024 + 3 * 512))
        snap = self.erase(timeout=600)
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assert_every_byte_was_zero_before_the_format()
        self.assertEqual(self.drives_after(), [("ERASED", "exfat")])


if __name__ == "__main__":
    unittest.main()
