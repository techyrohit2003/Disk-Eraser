"""Which disks Windows offers, read from the bytes Windows answers. Runs on any computer."""
import unittest

from eraser import windisks as w
from tests.fakewindows import DOES_NOT_SAY, SPINS, SSD, PretendDisk, PretendWindows

GB = 1000 ** 3


def inside(number=0, **more):
    return PretendDisk(number, vendor=None, product="Samsung SSD 980", bus=17, **more)


class WhichDisksAreOffered(unittest.TestCase):
    def names(self, windows):
        return [d.bsd for d in w.list_disks(windows)]

    def test_a_usb_disk_is_offered_with_what_the_page_needs(self):
        disk = PretendDisk(2, parts=[(1, 1048576, 100 * GB, "Basic data partition")])
        windows = PretendWindows([inside(), disk], {"vol-a": (2, 1048576, "BACKUP", "E:", "NTFS")})
        (got,) = w.list_disks(windows)
        self.assertEqual((got.bsd, got.reg_id, got.size, got.name, got.medium),
                         ("PhysicalDrive2", 13440000000123, 500107862016, "Cablet USB 3.1", "ssd"))
        self.assertEqual(got.volumes, (("E: BACKUP", 100 * GB),))

    def test_the_computers_own_disk_is_never_offered(self):
        self.assertEqual(self.names(PretendWindows([inside()])), [])

    def test_only_usb_disks_are_offered(self):
        for bus in range(0, 21):
            with self.subTest(bus=bus):
                windows = PretendWindows([inside(), PretendDisk(1, bus=bus)])
                self.assertEqual(self.names(windows), ["PhysicalDrive1"] if bus == 7 else [])

    def test_a_usb_disk_that_windows_runs_from_is_not_offered(self):
        self.assertEqual(self.names(PretendWindows([PretendDisk(1)], windows_on=1, starts_from=0)), [])

    def test_a_usb_disk_that_the_computer_starts_from_is_not_offered(self):
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1)], windows_on=0, starts_from=1)), [])

    def test_nothing_is_offered_when_the_windows_disk_cannot_be_worked_out(self):
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1)], windows_on=None)), [])
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1)], starts_from=None)), [])

    def test_a_write_protected_disk_is_not_offered(self):
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1, writable=False)])), [])

    def test_a_reader_without_a_card_is_not_offered(self):
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1, size=0)])), [])

    def test_a_disk_without_an_arrival_time_is_not_offered(self):
        self.assertEqual(self.names(PretendWindows([inside(), PretendDisk(1, arrival=None)])), [])

    def test_two_disks_come_in_the_order_of_their_numbers(self):
        windows = PretendWindows([PretendDisk(10), inside(), PretendDisk(2)])
        self.assertEqual(self.names(windows), ["PhysicalDrive2", "PhysicalDrive10"])

    def test_every_handle_is_closed_again(self):
        windows = PretendWindows([inside(), PretendDisk(1), PretendDisk(2, writable=False)],
                                 {"vol-a": (1, 0, "X", "E:", "NTFS")})
        w.list_disks(windows)
        self.assertEqual(windows.open_handles, [])


class WhatThePageIsTold(unittest.TestCase):
    def one(self, disk, volumes=None):
        (got,) = w.list_disks(PretendWindows([inside(), disk], volumes))
        return got

    def test_only_a_disk_that_surely_does_not_spin_is_called_an_ssd(self):
        # Behind a USB case "it spins" can also mean "the case does not say": never called a hard disk.
        self.assertEqual(self.one(PretendDisk(1, seek=SSD)).medium, "ssd")
        self.assertEqual(self.one(PretendDisk(1, seek=SPINS)).medium, "unknown")
        self.assertEqual(self.one(PretendDisk(1, seek=DOES_NOT_SAY)).medium, "unknown")

    def test_names(self):
        self.assertEqual(self.one(PretendDisk(1, vendor="  SanDisk ", product=" Ultra  ")).name, "SanDisk Ultra")
        self.assertEqual(self.one(PretendDisk(1, vendor=None, product="Elements")).name, "Elements")
        self.assertEqual(self.one(PretendDisk(1, vendor=None, product=None)).name, "External disk")

    def test_the_drives_on_it(self):
        parts = [(1, 1000, 200, "EFI system partition"), (2, 2000, 300, "Microsoft reserved partition"),
                 (3, 3000, 400, "Basic data partition"), (4, 4000, 500, ""), (0, 0, 0, "")]
        volumes = {"a": (1, 3000, "", "F:", "NTFS"), "b": (0, 1000, "Windows", "C:", "NTFS"),
                   "c": (1, 4000, "NO LETTER", "", "NTFS")}
        self.assertEqual(self.one(PretendDisk(1, parts=parts), volumes).volumes,
                         (("EFI system partition", 200), ("Microsoft reserved partition", 300),
                          ("Drive F:", 400), ("NO LETTER", 500)))


class FindDisk(unittest.TestCase):
    def test_finds_the_disk_by_its_name(self):
        windows = PretendWindows([inside(), PretendDisk(1)])
        self.assertEqual(w.find_disk("PhysicalDrive1", windows).reg_id, 13440000000123)

    def test_not_the_computers_own_disk_and_no_strange_names(self):
        windows = PretendWindows([inside(), PretendDisk(1)])
        for name in ("PhysicalDrive0", "PhysicalDrive01", "PhysicalDrive1 ", "PhysicalDrive1\n", "physicaldrive1",
                     "disk1", "", None, 1, r"\\.\PhysicalDrive1"):
            with self.subTest(name=name):
                self.assertIsNone(w.find_disk(name, windows))


class WhyNot(unittest.TestCase):
    def test_says_for_each_disk_why_it_is_not_offered(self):
        windows = PretendWindows([inside(), PretendDisk(1), PretendDisk(2, writable=False)])
        text = "\n".join(w.describe(windows))
        self.assertIn("PhysicalDrive0", text)
        self.assertIn("holds the running Windows", text)
        self.assertIn("PhysicalDrive1  Cablet USB 3.1  500.1 GB  offered", text)
        self.assertIn("write protected", text)


class TakingTheDiskFromWindows(unittest.TestCase):
    def setUp(self):
        self.parts = [(1, 1000, 200, "a"), (2, 2000, 300, "b")]
        self.windows = PretendWindows([inside(), PretendDisk(1, parts=self.parts)])
        self.steps = w.WindowsSteps(self.windows, log=lambda line: None)

    def test_every_drive_is_locked_and_stays_locked(self):
        self.assertEqual(self.steps.run(self.steps.unmount("PhysicalDrive1"), 5)[0], 0)
        self.assertEqual(self.windows.open_handles, [("partition", r"\\.\Harddisk1Partition1"),
                                                     ("partition", r"\\.\Harddisk1Partition2")])
        asked = [code for handle, code in self.windows.asked if handle[0] == "partition"]
        self.assertEqual(asked, [w.FSCTL_LOCK_VOLUME, w.FSCTL_DISMOUNT_VOLUME] * 2)

    def test_a_disk_that_is_one_drive_without_partitions_is_locked_too(self):
        self.windows.disks[1].parts = []
        self.windows.vols = {"whole": (1, 0, "STICK", "E:", "FAT32"), "other": (0, 0, "Windows", "C:", "NTFS")}
        self.steps.run(self.steps.unmount("PhysicalDrive1"), 5)
        self.assertEqual(self.windows.open_handles, [("volume", "whole")])

    def test_a_drive_windows_lists_is_locked_once(self):
        self.windows.vols = {"a": (1, 1000, "A", "E:", "NTFS")}
        self.steps.run(self.steps.unmount("PhysicalDrive1"), 5)
        self.assertEqual(self.windows.open_handles, [("volume", "a"), ("partition", r"\\.\Harddisk1Partition2")])

    def test_a_drive_in_use_gives_all_of_them_back(self):
        self.windows.refuse_lock = {r"\\.\Harddisk1Partition2"}
        code, text = self.steps.run(self.steps.unmount("PhysicalDrive1"), 5)
        self.assertNotEqual(code, 0)
        self.assertIn("in use", text)
        self.assertEqual(self.windows.open_handles, [])

    def test_mount_gives_the_drives_back(self):
        self.steps.run(self.steps.unmount("PhysicalDrive1"), 5)
        self.assertEqual(self.steps.run(self.steps.mount("PhysicalDrive1"), 5)[0], 0)
        self.assertEqual(self.windows.open_handles, [])

    def test_a_command_it_does_not_know_does_nothing(self):
        self.assertNotEqual(self.steps.run(["diskutil", "eject", "disk4"], 5)[0], 0)
        self.assertNotEqual(self.steps.run(["format", "PhysicalDrive1 & del"], 5)[0], 0)


class TheDiskpartScript(unittest.TestCase):
    def test_a_disk_up_to_2_tb_is_made_so_that_every_computer_reads_it(self):
        lines = w.drive_script(3, 500107862016).splitlines()
        self.assertEqual(lines[:2], ["select disk 3", "clean"])
        self.assertIn("create partition primary", lines)
        self.assertIn("format fs=exfat label=ERASED quick", lines)
        self.assertNotIn("convert gpt", lines)

    def test_a_larger_disk_gets_the_newer_table(self):
        self.assertIn("convert gpt", w.drive_script(3, 4000787030016).splitlines())


if __name__ == "__main__":
    unittest.main()
