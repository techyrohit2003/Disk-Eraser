"""The real steps on a real Windows, on virtual disks these tests make themselves.

Needs Windows and an administrator. No other disk is ever touched: the virtual disk
is found by its exact size and its kind (a disk that is a file).
"""
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import uuid

from eraser import engine, job, windisks, winerase
from tests.windows_helper import BUSES

MARK = b"OLD SECRET DATA "


def administrator():
    if os.name != "nt":
        return False
    import ctypes
    return bool(ctypes.windll.shell32.IsUserAnAdmin())


def diskpart(*lines):
    done = subprocess.run(["diskpart"], input=("\n".join(lines) + "\nexit\n").encode(), stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=180)
    return done.stdout.decode("oem", "replace")


def virtual_disk_call(file, what):
    """Attach or detach a virtual disk with Windows' own call. (diskpart can make one, but it sometimes takes an
    attached one for detached.) Returns Windows' error number, 0 when it went through."""
    import ctypes
    dll = ctypes.WinDLL("virtdisk")
    kind = (ctypes.c_ubyte * 20).from_buffer_copy(
        struct.pack("<I", 2) + uuid.UUID("ec984aec-a0f9-47e9-901f-71415a66345b").bytes_le)      # .vhd, Microsoft
    h = ctypes.c_void_p()
    dll.OpenVirtualDisk.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32,
                                    ctypes.c_void_p, ctypes.c_void_p]
    dll.AttachVirtualDisk.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32,
                                      ctypes.c_void_p, ctypes.c_void_p]
    dll.DetachVirtualDisk.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32]
    answer = dll.OpenVirtualDisk(ctypes.byref(kind), file, 0x003F0000, 0, None, ctypes.byref(h))
    if answer:
        return answer
    try:
        if what == "attach":
            return dll.AttachVirtualDisk(h, None, 4, 0, None, None)     # 4: stays when this program ends
        return dll.DetachVirtualDisk(h, 0, 0)
    finally:
        ctypes.WinDLL("kernel32").CloseHandle(h)


class VirtualDisk:
    def __init__(self, megabytes):
        self.folder = tempfile.mkdtemp(prefix="eraser-")
        self.file = os.path.join(self.folder, "disk.vhd")
        self.size = megabytes * 1024 * 1024
        before = {d.bsd for d in self.listed()}
        said = diskpart('create vdisk file="%s" maximum=%d type=fixed' % (self.file, megabytes))
        self.name = self.wait_for(before, (said, virtual_disk_call(self.file, "attach")))

    @staticmethod
    def listed():
        return windisks.list_disks(buses=BUSES)

    def wait_for(self, before, said):
        until = time.monotonic() + 30
        while time.monotonic() < until:
            new = [d for d in self.listed() if d.bsd not in before and d.size == self.size]
            if len(new) == 1:
                return new[0].bsd
            time.sleep(0.5)
        raise AssertionError("the virtual disk did not come up: %s\n%s" % (said, "\n".join(windisks.describe())))

    def now(self):
        return windisks.find_disk(self.name, buses=BUSES)

    def drives(self):
        """[(label, letter, file system)] of the drives on this disk."""
        api, number, out = windisks.windows(), int(self.name[len("PhysicalDrive"):]), []
        for v in api.volume_paths():
            try:
                if any(n == number for n, _ in windisks._places(api, v)):
                    out.append(api.volume_words(v))
            except OSError:
                pass
        return out

    def fill(self):
        """The partitions of an old Windows disk, with a file on the main drive. Returns its letter."""
        number = self.name[len("PhysicalDrive"):]
        said = diskpart("select disk " + number, "online disk noerr", "attributes disk clear readonly noerr", "clean",
                        "convert gpt", "create partition efi size=10", "format fs=fat quick label=SYSTEM",
                        "create partition msr size=16", "create partition primary size=20",
                        "format fs=ntfs quick label=OLDFILES", "assign", "create partition primary",
                        "format fs=ntfs quick label=HIDDEN")
        for _ in range(60):
            for label, letter, _ in self.drives():
                if label == "OLDFILES" and letter:
                    with open(letter + "\\secret.bin", "wb") as f:
                        f.write(MARK * 65536)
                        f.flush()
                        os.fsync(f.fileno())
                    return letter
            time.sleep(0.5)
        raise AssertionError("no drive came up: %s\n%r" % (said, self.drives()))

    def detach(self):
        """Take the disk away; tried again while some program of the computer still looks at it."""
        for _ in range(30):
            answer = virtual_disk_call(self.file, "detach")
            for _ in range(4):
                if self.now() is None:
                    return
                time.sleep(0.25)
        raise AssertionError("the virtual disk could not be taken away: %s %r" % (answer, self.now()))

    def make_one_drive_without_partitions(self):
        """Like many pen drives: the file system begins at the very first byte."""
        number = self.name[len("PhysicalDrive"):]
        diskpart("select disk " + number, "clean", "create partition primary", "format fs=fat32 quick label=STICK")
        api = windisks.windows()
        ((_, offset, length, _),) = windisks.partitions(api, windisks.WindowsSteps(api)._path(int(number)))
        with open(self.file, "rb") as f:
            f.seek(offset)
            drive = f.read(length)
        diskpart("select disk " + number, "clean")
        h = windisks.DiskHandle(api, api.open("\\\\.\\" + self.name, windisks.READ_WRITE))
        try:
            engine._write_all(h, drive, 0)
            h.flush()
        finally:
            h.close()
        self.detach()
        self.attach()
        for _ in range(60):
            if [d[0] for d in self.drives()] == ["STICK"]:
                return
            time.sleep(0.5)
        raise AssertionError("no drive came up: %r" % self.drives())

    def attach(self):
        before = {d.bsd for d in self.listed()}
        self.name = self.wait_for(before, virtual_disk_call(self.file, "attach"))

    def remove(self):
        if self.now() is not None:
            self.detach()
        shutil.rmtree(self.folder, ignore_errors=True)


@unittest.skipUnless(os.name == "nt", "needs Windows")
class WhatWindowsSays(unittest.TestCase):
    def test_the_disks_windows_runs_and_starts_from_are_known_and_never_offered(self):
        api = windisks.windows()
        system = windisks.system_disks(api)
        self.assertTrue(system)
        print("\n".join([""] + windisks.describe(api)), file=sys.stderr)
        all_kinds = tuple(range(0, 32))
        for d in windisks.list_disks(api, buses=all_kinds):
            self.assertNotIn(int(d.bsd[len("PhysicalDrive"):]), system)

    def test_facts_of_the_disk_windows_runs_from(self):
        api = windisks.windows()
        system = windisks.system_disks(api)
        mine = []
        for path in api.disk_paths():
            try:
                f = windisks.facts(api, path)
            except OSError:
                continue                        # a virtual disk of the test before, just going away
            if f.number in system:
                mine.append(f)
        self.assertEqual({f.number for f in mine}, system)
        for f in mine:
            self.assertGreater(f.size, 10 ** 9)
            self.assertTrue(f.writable)
            self.assertGreater(f.arrival, 12 * 10 ** 12)        # after the year 1980
            self.assertLess(f.arrival, 2 ** 53)                 # the page keeps it as a plain number


@unittest.skipUnless(administrator(), "needs an administrator on Windows")
class OnAVirtualDisk(unittest.TestCase):
    def setUp(self):
        self.disk = VirtualDisk(67)             # not a whole number of 8 MiB pieces
        self.addCleanup(self.disk.remove)
        self.lines, self.records = [], []

    def finish(self, erase, seconds=240):
        erase.start()
        erase.join(seconds)
        state = erase.snapshot()
        self.assertNotEqual(state["state"], "running", self.lines)
        return state

    def erase_here(self, **more):
        """The helper's own job, in this process."""
        found = self.disk.now()
        self.assertIsNotNone(found)
        return winerase.windows_job(found, self.lines.append, self.records.append, buses=BUSES, **more)

    def assert_erased(self, state):
        self.assertEqual(state["state"], "done", self.lines)
        self.assertIn(state["message"], (job.DONE, windisks.WindowsSteps.EJECT_BY_HAND), self.lines)
        print("\n" + "\n".join(self.lines), file=sys.stderr)
        self.disk.detach()
        with open(self.disk.file, "rb") as f:
            self.assertNotIn(MARK, f.read())
        self.disk.attach()
        for _ in range(40):
            if self.disk.drives():
                break
            time.sleep(0.5)
        ((label, _, system),) = self.disk.drives()
        self.assertEqual((label, system.lower()), ("ERASED", "exfat"))

    def test_every_byte_is_zero_before_the_empty_drive_is_made(self):
        self.disk.fill()
        self.assertEqual([name for name, _ in self.disk.now().volumes][-1], "HIDDEN")
        erase = self.erase_here()
        real, seen = erase._run_command, []

        def run(argv, timeout):
            if argv[0] == "format":
                api = windisks.windows()
                h = windisks.DiskHandle(api, api.open("\\\\.\\" + argv[1], windisks.READ_WRITE))
                try:
                    engine.check_blank(h, h.size(), progress=lambda n: None, should_stop=lambda: False)
                    seen.append(h.size())
                finally:
                    h.close()
            return real(argv, timeout)
        erase._run_command = run
        self.assert_erased(self.finish(erase))
        self.assertEqual(seen, [self.disk.size])

    def test_a_disk_without_any_partition(self):
        self.assert_erased(self.finish(self.erase_here()))

    def test_a_disk_that_is_one_drive_without_partitions(self):
        self.disk.make_one_drive_without_partitions()
        print("\n%r" % (self.disk.now(),), file=sys.stderr)
        self.assert_erased(self.finish(self.erase_here()))

    def test_a_file_that_is_open_keeps_the_disk_from_being_erased(self):
        letter = self.disk.fill()
        with open(letter + "\\secret.bin", "r+b") as f:
            state = self.finish(self.erase_here(retry_pause=0))
            self.assertEqual((state["state"], state["message"]), ("failed", job.IN_USE), self.lines)
            self.assertEqual(f.read(16), MARK)
        with open(letter + "\\secret.bin", "rb") as f:          # the drive is still there for everyone
            self.assertEqual(f.read(), MARK * 65536)

    def test_stop_before_the_first_byte_gives_the_drives_back(self):
        letter = self.disk.fill()
        erase = self.erase_here()
        real = erase._open_device

        def open_device(path, should_stop=None):
            erase.stop()
            return real(path)
        erase._open_device = open_device
        state = self.finish(erase)
        self.assertEqual((state["state"], state["message"]), ("stopped", job.STOPPED_NOTHING), self.lines)
        with open(letter + "\\secret.bin", "rb") as f:
            self.assertEqual(f.read(), MARK * 65536)

    def test_the_id_changes_when_the_disk_is_connected_again(self):
        first = self.disk.now().reg_id
        self.disk.detach()
        time.sleep(1)
        self.disk.attach()
        self.assertNotEqual(self.disk.now().reg_id, first)

    def test_a_virtual_disk_is_never_offered_by_the_tool_itself(self):
        self.assertIsNone(windisks.find_disk(self.disk.name))
        self.assertNotIn(self.disk.name, [d.bsd for d in windisks.list_disks()])

    def test_the_whole_way_through_the_administrator_helper(self):
        # On a test computer Windows gives the right without asking; everything else is as on a PC.
        self.disk.fill()
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "windows_helper.py")
        erase = winerase.ElevatedJob(self.disk.now(), log=self.lines.append, record=self.records.append,
                                     launch=lambda args: winerase.launch_as_administrator(args, script))
        self.assert_erased(self.finish(erase))
        self.assertEqual([r["state"] for r in self.records], ["running", "done"])

    def test_the_tools_own_helper_refuses_a_virtual_disk(self):
        self.disk.fill()
        erase = winerase.ElevatedJob(self.disk.now(), log=self.lines.append, record=self.records.append)
        state = self.finish(erase)
        self.assertEqual((state["state"], state["message"]), ("failed", job.CHANGED), self.lines)
        self.assertIn("OLDFILES", [d[0] for d in self.disk.drives()])


if __name__ == "__main__":
    unittest.main()
