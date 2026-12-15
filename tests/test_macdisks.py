import os
import unittest

from eraser import macdisks
from tests import fixtures as fx

HDD = dict(reg_id=5000004, size=1000204886016, vendor="WD", product="Elements 25A2", medium="Rotational")


def listed(answers):
    return macdisks.list_disks(run=fx.fake_run(answers))


def facts(answers, bsd=fx.USB_SSD):
    """The four things offer_refusal judges, read from a set of answers."""
    run = fx.fake_run(answers)
    return (run(fx.info_cmd(bsd).split(" ")), macdisks.registry(run).get(bsd),
            set(answers[fx.LIST_EXT]["WholeDisks"]), macdisks.system_disks(run))


class WhichDisksAreOffered(unittest.TestCase):
    def test_usb_ssd_is_offered(self):
        disks = listed(fx.mac_with_usb_ssd())
        self.assertEqual([d.bsd for d in disks], ["disk4"])
        d = disks[0]
        self.assertEqual((d.reg_id, d.size, d.name, d.medium),
                         (4295956384, 500107862016, "Cablet USB 3.1", "ssd"))
        self.assertEqual(d.volumes, ())

    def test_mac_own_disk_never_listed(self):
        self.assertEqual(listed(fx.mac_alone()), [])

    def test_rotational_is_hdd(self):
        [d] = listed(fx.add_disk(fx.mac_alone(), "disk5", **HDD))
        self.assertEqual((d.bsd, d.medium, d.name), ("disk5", "hdd", "WD Elements 25A2"))

    def test_unreported_medium_is_unknown(self):
        [d] = listed(fx.add_disk(fx.mac_alone(), "disk5", reg_id=5000004, size=64000000000,
                                 vendor="SanDisk", product="Ultra", medium=None))
        self.assertEqual(d.medium, "unknown")

    def test_two_disks_come_in_disk_number_order(self):
        answers = fx.add_disk(fx.mac_with_usb_ssd(), "disk10", **HDD)
        fx.add_disk(answers, "disk5", reg_id=6000004, size=64000000000)
        self.assertEqual([d.bsd for d in listed(answers)], ["disk4", "disk5", "disk10"])

    def test_name_falls_back_when_the_maker_is_not_reported(self):
        [d] = listed(fx.add_disk(fx.mac_alone(), "disk5", reg_id=5000004, size=64000000000,
                                 vendor="", product="Portable SSD T7"))
        self.assertEqual(d.name, "Portable SSD T7")
        answers = fx.add_disk(fx.mac_alone(), "disk5", reg_id=5000004, size=64000000000,
                              vendor=None, product=None)
        fx.set_info(answers, "disk5", MediaName="")
        self.assertEqual(listed(answers)[0].name, "External disk")

    def test_drives_on_the_disk_are_listed_by_name_and_size(self):
        answers = fx.add_disk(fx.mac_alone(), "disk5", reg_id=5000004, size=500107862016, partitions=[
            ("EFI", "NO NAME", 104857600), ("Microsoft Reserved", "", 16777216),
            ("Windows_NTFS", "", 393000000000), ("Microsoft Basic Data", "New Volume", 104857600000)])
        self.assertEqual(listed(answers)[0].volumes, (
            ("NO NAME", 104857600), ("Microsoft Reserved", 16777216),
            ("Windows NTFS", 393000000000), ("New Volume", 104857600000)))

    def test_mac_formatted_disk_shows_its_volumes_with_space_in_use(self):
        answers = fx.add_disk(fx.mac_alone(), "disk5", **HDD,
                              partitions=[("EFI", "EFI", 209715200), ("Apple_APFS", "", 999995129856)],
                              apfs=("disk6", [("Backup", 310000000000), ("Photos", 20000000000)]))
        [d] = listed(answers)       # the container disk6 is not offered, only the real disk
        self.assertEqual(d.bsd, "disk5")
        self.assertEqual(d.volumes, (("EFI", 209715200), ("Backup", 310000000000), ("Photos", 20000000000)))

    def test_disk_formatted_without_a_partition_table_shows_its_one_drive(self):
        answers = fx.add_disk(fx.mac_alone(), "disk5", reg_id=5000004, size=32000000000,
                              vendor="SanDisk", product="Cruzer", medium=None)
        for key in (fx.LIST_ALL, fx.LIST_EXT):
            entry = next(e for e in answers[key]["AllDisksAndPartitions"] if e["DeviceIdentifier"] == "disk5")
            entry.update({"Content": "DOS_FAT_32", "VolumeName": "USBSTICK", "MountPoint": "/Volumes/USBSTICK"})
        self.assertEqual(listed(answers)[0].volumes, (("USBSTICK", 32000000000),))

    def test_mac_own_disks_refused_even_if_the_external_list_named_them(self):
        answers = fx.mac_with_usb_ssd()
        answers[fx.LIST_EXT]["WholeDisks"] += ["disk0", "disk1", "disk2", "disk3"]
        self.assertEqual([d.bsd for d in listed(answers)], ["disk4"])

    def test_one_unreadable_disk_does_not_hide_the_others(self):
        answers = fx.add_disk(fx.mac_with_usb_ssd(), "disk5", **HDD)
        answers[fx.info_cmd("disk5")] = macdisks.DiskReadError("disk5 went away")
        self.assertEqual([d.bsd for d in listed(answers)], ["disk4"])

    def test_nothing_is_offered_when_the_system_disk_cannot_be_worked_out(self):
        answers = fx.mac_with_usb_ssd()
        answers[fx.ROOT] = macdisks.DiskReadError("cannot read /")
        self.assertEqual(listed(answers), [])

    def test_nothing_is_offered_when_the_registry_is_empty_or_unreadable(self):
        answers = fx.mac_with_usb_ssd()
        answers[fx.IOREG] = []
        self.assertEqual(listed(answers), [])
        answers[fx.IOREG] = macdisks.DiskReadError("ioreg failed")
        self.assertEqual(listed(answers), [])

    def test_external_startup_disk_is_not_offered(self):
        answers = fx.add_disk(fx.mac_with_usb_ssd(), "disk6", reg_id=7000004, size=1000204886016,
                              partitions=[("EFI", "EFI", 209715200), ("Apple_APFS", "", 999995129856)],
                              apfs=("disk7", [("Macintosh HD", 19000000000)]))
        for key in (fx.ROOT, fx.DATA):
            answers[key]["ParentWholeDisk"] = "disk7"
            answers[key]["APFSPhysicalStores"] = [{"APFSPhysicalStore": "disk6s2"}]
        self.assertEqual([d.bsd for d in listed(answers)], ["disk4"])


class Refusals(unittest.TestCase):
    def test_the_recorded_usb_ssd_is_not_refused(self):
        self.assertIsNone(macdisks.offer_refusal("disk4", *facts(fx.mac_with_usb_ssd())))

    def test_each_wrong_fact_alone_refuses(self):
        for change in ({"Internal": True}, {"OSInternalMedia": True}, {"WholeDisk": False},
                       {"VirtualOrPhysical": "Virtual"}, {"SystemImage": True}, {"WritableMedia": False},
                       {"Internal": fx.GONE}, {"OSInternalMedia": fx.GONE}, {"WholeDisk": fx.GONE},
                       {"VirtualOrPhysical": fx.GONE}, {"SystemImage": fx.GONE}, {"WritableMedia": fx.GONE},
                       {"Internal": None}, {"Internal": "False"}, {"Internal": 0}):
            answers = fx.mac_with_usb_ssd()
            fx.set_info(answers, "disk4", **change)
            with self.subTest(change=change):
                self.assertIsNotNone(macdisks.offer_refusal("disk4", *facts(answers)))

    def test_refused_when_the_registry_says_internal_or_knows_nothing(self):
        info, reg, ext, system = facts(fx.mac_with_usb_ssd())
        self.assertIsNotNone(macdisks.offer_refusal("disk4", info, None, ext, system))
        for location in ("Internal", "", None):
            answers = fx.add_disk(fx.mac_alone(), "disk4", reg_id=4295956384, size=500107862016,
                                  location=location)
            with self.subTest(location=location):
                self.assertIsNotNone(macdisks.offer_refusal("disk4", *facts(answers)))

    def test_refused_when_not_in_the_external_physical_list(self):
        info, reg, ext, system = facts(fx.mac_with_usb_ssd())
        self.assertIsNotNone(macdisks.offer_refusal("disk4", info, reg, set(), system))

    def test_refused_when_it_holds_the_running_system(self):
        info, reg, ext, system = facts(fx.mac_with_usb_ssd())
        self.assertIsNotNone(macdisks.offer_refusal("disk4", info, reg, ext, {"disk4"}))

    def test_refused_when_sizes_disagree_or_are_zero(self):
        answers = fx.mac_with_usb_ssd()
        fx.set_info(answers, "disk4", Size=500107862016 - 512)
        self.assertIsNotNone(macdisks.offer_refusal("disk4", *facts(answers)))
        answers = fx.add_disk(fx.mac_alone(), "disk4", reg_id=4295956384, size=0)
        self.assertIsNotNone(macdisks.offer_refusal("disk4", *facts(answers)))

    def test_a_container_inside_an_external_disk_is_refused(self):
        answers = fx.add_disk(fx.mac_alone(), "disk5", **HDD,
                              partitions=[("EFI", "EFI", 209715200), ("Apple_APFS", "", 999995129856)],
                              apfs=("disk6", [("Backup", 310000000000)]))
        run = fx.fake_run(answers)
        reg = macdisks.registry(run)["disk6"]
        info = dict(run(fx.info_cmd("disk5").split(" ")), DeviceIdentifier="disk6", ParentWholeDisk="disk6",
                    Size=999995129856, TotalSize=999995129856)    # an answer that would otherwise pass
        self.assertIsNotNone(macdisks.offer_refusal("disk6", info, reg, {"disk5", "disk6"}, {"disk0", "disk3"}))


class SystemDisks(unittest.TestCase):
    def test_this_mac(self):
        self.assertEqual(macdisks.system_disks(fx.fake_run(fx.mac_with_usb_ssd())), {"disk0", "disk3"})


class FindDisk(unittest.TestCase):
    def test_finds_the_offered_disk(self):
        d = macdisks.find_disk("disk4", run=fx.fake_run(fx.mac_with_usb_ssd()))
        self.assertEqual((d.bsd, d.reg_id, d.size), ("disk4", 4295956384, 500107862016))

    def test_the_mac_own_disk_is_not_found(self):
        for bsd in ("disk0", "disk1", "disk3"):
            self.assertIsNone(macdisks.find_disk(bsd, run=fx.fake_run(fx.mac_with_usb_ssd())))

    def test_bad_names_are_refused_without_running_anything(self):
        for bad in ("disk4s1", "../disk4", "disk4; rm -rf /", "", "DISK4", "disk", " disk4", "disk4\n", None, 4):
            calls = []
            with self.subTest(bad=bad):
                self.assertIsNone(macdisks.find_disk(bad, run=fx.fake_run(fx.mac_with_usb_ssd(), calls)))
                self.assertEqual(calls, [])

    def test_an_unplugged_disk_is_not_found(self):
        self.assertIsNone(macdisks.find_disk("disk4", run=fx.fake_run(fx.mac_alone())))


@unittest.skipIf(os.name == "nt", "runs programs of the Mac")
class RunPlist(unittest.TestCase):
    def test_parses_a_property_list(self):
        xml = ('<?xml version="1.0" encoding="UTF-8"?><plist version="1.0"><dict>'
               '<key>Size</key><integer>42</integer></dict></plist>')
        self.assertEqual(macdisks.run_plist(["/bin/echo", xml]), {"Size": 42})

    def test_empty_output_is_an_empty_list(self):
        self.assertEqual(macdisks.run_plist(["/usr/bin/true"]), [])

    def test_a_failing_command_raises(self):
        with self.assertRaises(macdisks.DiskReadError):
            macdisks.run_plist(["/usr/bin/false"])
        with self.assertRaises(macdisks.DiskReadError):
            macdisks.run_plist(["/bin/echo", "not a plist"])
        with self.assertRaises(macdisks.DiskReadError):
            macdisks.run_plist(["/nonexistent/command"])


if __name__ == "__main__":
    unittest.main()
