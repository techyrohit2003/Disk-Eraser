import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest

from eraser import engine, job, server
from eraser.macdisks import Disk
from tests.fakedisk import FakeDisk, OLD

CHUNK = 1000
SIZE = 10 * CHUNK                       # ten chunks a pass
REG_ID = 4295956384

UNMOUNT = ["diskutil", "unmountDisk", "disk4"]
FORMAT = ["diskutil", "eraseDisk", "ExFAT", "ERASED", "GPT", "disk4"]
EJECT = ["diskutil", "eject", "disk4"]
MOUNT = ["diskutil", "mountDisk", "disk4"]

DONE = "Erased. You can unplug it."
NO_DRIVE = "Erased. The empty drive could not be made; format the disk before using it."
EJECT_BY_HAND = "Erased. Eject the disk in Finder before unplugging it."
IN_USE = "The disk is in use. Close its windows and files, then press Delete again. Nothing was erased."
CHANGED = "The disk changed or was unplugged. Nothing was erased."
NO_PERMISSION = "The Mac did not give permission. Nothing was erased."
NOT_BLANK = "The check found data left on the disk. The disk may be faulty. Erase it again."
STOPPED = "Stopped. The disk is partly overwritten and needs a full erase."
STOPPED_NOTHING = "Stopped. Nothing was erased."
STOPPED_CHECK = "Stopped during the check. The disk was overwritten but not checked. Format it before using it."


def failed_while(what):
    return "Failed while %s. The disk may be partly overwritten and needs a full erase." % what


def old_data(size=SIZE):
    return (OLD * (size // len(OLD) + 1))[:size]


def a_disk(medium="ssd", bsd="disk4", reg_id=REG_ID, size=SIZE):
    return Disk(bsd, reg_id, size, "Cablet USB 3.1", medium, ())


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class Awake:
    def __init__(self):
        self.ended = 0
        self.collected = 0

    def terminate(self):
        self.ended += 1

    def wait(self, timeout=None):
        self.collected += 1
        return 0


class JobCase(unittest.TestCase):
    """One job with everything around it pretended: the disk is a file, the commands are
    recorded, the Mac's disk list is `self.present`. `self.events` keeps the order."""

    def setUp(self):
        self.fake = FakeDisk(SIZE)
        self.addCleanup(self.fake.remove)
        self.events = []
        self.shown = []                         # (step, steps, label) as the page would see them, in order
        self.timeouts = []
        self.present = a_disk()                 # what the Mac says is at disk4 right now
        self.others = {"disk6": a_disk(bsd="disk6", reg_id=6000004)}
        self.results = {}                       # verb -> list of (exit code, text) to give, in order
        self.refuse_open = None                 # an exception to raise instead of handing over the disk
        self.find_fails = False
        self.before_run = {}                    # verb -> callable run just before that command
        self.before_open = None
        self.before_write = {}                  # offset -> callable; "second 0" = offset 0 of the second pass
        self.before_read = {}
        self.awake = []
        self.log = []
        self.clock = Clock()
        self.seconds_per_write = 0
        self.writes_at_zero = 0
        self.fake.on_write = self.on_write
        self.fake.on_read = self.on_read
        self.fake.on_close = lambda: self.events.append(("close",))
        self.job = None

    # --- the pretend world ---
    def note(self):
        snap = self.job.snapshot()
        seen = (snap["step"], snap["steps"], snap["label"])
        if not self.shown or self.shown[-1] != seen:
            self.shown.append(seen)

    def find(self, bsd):
        self.events.append(("find", bsd))
        if self.find_fails:
            raise RuntimeError("the disk list could not be read")
        if self.present is not None and bsd == "disk4":
            return self.present
        return self.others.get(bsd)

    def run_command(self, argv, timeout):
        self.note()
        hook = self.before_run.get(argv[1])
        if hook:
            hook()
        self.events.append(("run", argv))
        self.timeouts.append(timeout)
        queue = self.results.get(argv[1])
        return queue.pop(0) if queue else (0, "ok")

    def open_device(self, path, should_stop=None):
        self.note()
        self.events.append(("open", path))
        if self.before_open:
            self.before_open()
        if self.refuse_open is not None:
            raise self.refuse_open
        return self.fake

    def keep_awake(self):
        self.awake.append(Awake())
        return self.awake[-1]

    def on_write(self, offset):
        self.note()
        self.clock.now += self.seconds_per_write
        key = offset
        if offset == 0:
            self.writes_at_zero += 1
            if self.writes_at_zero == 2:
                key = "second 0"
        self.events.append(("write", offset))
        hook = self.before_write.get(key)
        if hook:
            hook()

    def on_read(self, offset):
        self.note()
        self.clock.now += self.seconds_per_write
        self.events.append(("read", offset))
        hook = self.before_read.get(offset)
        if hook:
            hook()

    # --- running it ---
    def make(self, medium="ssd"):
        self.job = job.Job(a_disk(medium), find=self.find, open_device=self.open_device,
                           run_command=self.run_command, keep_awake=self.keep_awake,
                           log=self.log.append, clock=self.clock, chunk=CHUNK, retry_pause=0)
        return self.job

    def run_job(self, medium="ssd"):
        if self.job is None:
            self.make(medium)
        self.job.start()
        self.job.join(10)
        snap = self.job.snapshot()
        self.assertNotEqual(snap["state"], "running", "the job did not end")
        return snap

    def commands(self):
        return [e[1] for e in self.events if e[0] == "run"]

    def outline(self):
        """The order of what happened, with runs of writes and reads folded into one word."""
        out = []
        for e in self.events:
            word = {"find": "check", "open": "open", "close": "close", "write": "write", "read": "read"}.get(e[0])
            if e[0] == "run":
                word = e[1][1]
            if not out or out[-1] != word or word == "check":
                out.append(word)
        return out

    def count(self, kind):
        return sum(1 for e in self.events if e[0] == kind)

    def assert_nothing_touched(self):
        self.assertEqual(self.fake.writes, [])
        self.assertEqual(self.fake.content(), old_data())


class TheErase(JobCase):
    def test_ssd_erase_leaves_only_zeros(self):
        after_first_pass = []
        self.before_write["second 0"] = lambda: after_first_pass.append(self.fake.content())
        snap = self.run_job("ssd")
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.fake.content(), bytes(SIZE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])
        self.assertEqual(self.shown, [
            (0, 4, "Starting"), (0, 4, "Waiting for Touch ID or password"),
            (1, 4, "Writing random data"), (2, 4, "Writing zeros"), (3, 4, "Checking it is blank"),
            (4, 4, "Making empty drive"), (0, 4, "Finishing")])
        self.assertEqual(self.count("write"), 20)
        self.assertEqual(self.count("read"), 10)
        self.assertIn(("open", "/dev/rdisk4"), self.events)
        self.assertEqual(self.fake.asked_path, "/dev/rdisk4")
        self.assertEqual(len(after_first_pass[0]), SIZE)
        self.assertNotIn(OLD, after_first_pass[0])              # the first pass left no old data...
        self.assertNotEqual(after_first_pass[0], bytes(SIZE))   # ...and it was not zeros

    def test_unknown_medium_gets_two_passes(self):
        snap = self.run_job("unknown")
        self.assertEqual((snap["state"], snap["steps"]), ("done", 4))
        self.assertEqual(self.count("write"), 20)
        self.assertEqual(self.fake.content(), bytes(SIZE))

    def test_hard_disk_gets_no_random_pass(self):
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.shown, [
            (0, 3, "Starting"), (0, 3, "Waiting for Touch ID or password"),
            (1, 3, "Writing zeros"), (2, 3, "Checking it is blank"),
            (3, 3, "Making empty drive"), (0, 3, "Finishing")])
        self.assertEqual(self.count("write"), 10)
        self.assertEqual(self.fake.content(), bytes(SIZE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])

    def test_same_disk_check_before_every_command_and_after_the_open(self):
        self.run_job("ssd")
        self.assertEqual(self.outline(), [
            "check", "unmountDisk", "check", "open", "check", "write", "read", "close",
            "check", "eraseDisk", "check", "eject"])

    def test_every_command_names_only_the_chosen_disk(self):
        self.run_job("ssd")
        self.assertEqual([argv[-1] for argv in self.commands()], ["disk4", "disk4", "disk4"])
        self.assertEqual({e[1] for e in self.events if e[0] == "find"}, {"disk4"})
        self.assertEqual([e[1] for e in self.events if e[0] == "open"], ["/dev/rdisk4"])

    def test_every_command_has_a_time_limit(self):
        self.run_job("ssd")
        self.assertEqual(len(self.timeouts), 3)
        for t in self.timeouts:
            self.assertTrue(0 < t <= 600, t)

    def test_snapshot_names_the_disk(self):
        self.make("hdd")
        snap = self.job.snapshot()
        self.assertEqual(snap, {"state": "running", "disk": {"name": "Cablet USB 3.1", "size": SIZE, "bsd": "disk4"},
                                "step": 0, "steps": 3, "label": "Starting", "percent": None,
                                "seconds_left": None, "message": ""})

    def test_bad_disk_name_refused(self):
        for bsd in ("disk4s1", "rdisk4", "/dev/disk4", "disk4 ", "disk", "disk4;eject", ""):
            with self.subTest(bsd=bsd):
                with self.assertRaises(ValueError):
                    job.Job(a_disk(bsd=bsd), find=self.find, open_device=self.open_device,
                            run_command=self.run_command, keep_awake=self.keep_awake)
        self.assertEqual(self.events, [])

    def test_the_log_gets_the_story(self):
        snap = self.run_job("ssd")
        self.assertIn("disk4", self.log[0])
        self.assertIn("Cablet USB 3.1", self.log[0])
        self.assertIn(snap["message"], self.log[-1])


class NotTheSameDisk(JobCase):
    def test_changed_id_stops_before_any_command(self):
        self.present = a_disk(reg_id=REG_ID + 1)
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.count("open"), 0)
        self.assert_nothing_touched()

    def test_changed_size_or_missing_disk_stops(self):
        for name, present in (("gone", None), ("bigger", a_disk(size=SIZE + 512)), ("smaller", a_disk(size=SIZE - 512)),
                              ("other name", a_disk(bsd="disk5"))):
            with self.subTest(name):
                self.setUp()
                self.present = present
                snap = self.run_job()
                self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
                self.assertEqual(self.commands(), [])
                self.assert_nothing_touched()

    def test_a_disk_list_that_cannot_be_read_stops(self):
        self.find_fails = True
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertEqual(self.commands(), [])

    def test_every_try_of_a_command_has_its_own_check(self):
        self.results["unmountDisk"] = [(None, "timed out"), (0, "ok")]
        self.results["eraseDisk"] = [(1, "Resource busy"), (0, "ok")]
        self.results["eject"] = [(None, "timed out"), (0, "ok")]
        snap = self.run_job("hdd")
        self.assertEqual(snap["state"], "done")
        self.assertEqual(self.outline(), [
            "check", "unmountDisk", "check", "unmountDisk", "check", "open", "check", "write", "read", "close",
            "check", "eraseDisk", "check", "eraseDisk", "check", "eject", "check", "eject"])

    def swap_when(self, verb):
        def swap():
            self.present = a_disk(reg_id=REG_ID + 7)        # another disk has the name disk4 from now on
        self.before_run[verb] = swap

    def test_a_second_try_of_the_format_never_reaches_another_disk(self):
        for first in ((None, "timed out"), (1, "Resource busy")):
            with self.subTest(first=first):
                self.setUp()
                self.swap_when("eraseDisk")                 # the name changes hands while the first try runs
                self.results["eraseDisk"] = [first, (0, "ok")]
                snap = self.run_job()
                self.assertEqual(self.commands(), [UNMOUNT, FORMAT])          # no second try, and no eject
                self.assertEqual((snap["state"], snap["message"]), ("done", NO_DRIVE))

    def test_a_second_try_of_the_eject_never_reaches_another_disk(self):
        self.swap_when("eject")
        self.results["eject"] = [(None, "timed out"), (0, "ok")]
        snap = self.run_job()
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])
        self.assertEqual((snap["state"], snap["message"]), ("done", EJECT_BY_HAND))

    def test_a_second_try_of_the_unmount_never_reaches_another_disk(self):
        self.swap_when("unmountDisk")
        self.results["unmountDisk"] = [(None, "timed out"), (0, "ok")]
        snap = self.run_job()
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertEqual(self.count("open"), 0)
        self.assert_nothing_touched()

    def test_a_disk_that_cannot_be_seen_for_a_moment_gets_a_second_look(self):
        # right after the tool lets go of the disk the Mac reads it again and may not answer at once
        looks = []
        seen = self.find

        def find(bsd):
            looks.append(bsd)
            if len(looks) == 4:                             # the look before the format
                self.events.append(("find", bsd))
                return None
            return seen(bsd)
        self.find = find
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])
        self.assertEqual(len(looks), 6)

    def test_disk_swapped_between_unmount_and_open(self):
        def swap():
            self.present = a_disk(reg_id=REG_ID + 7)
        self.before_run["unmountDisk"] = swap
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertEqual(self.count("open"), 0)
        self.assert_nothing_touched()

    def test_disk_swapped_while_the_mac_asks(self):
        def swap():
            self.present = a_disk(reg_id=REG_ID + 7)
        self.before_open = swap
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertTrue(self.fake.closed)
        self.assert_nothing_touched()
        self.assertEqual(self.commands(), [UNMOUNT])

    def test_open_disk_of_another_size_is_refused(self):
        for claims in (SIZE + 512, SIZE - 512, 0):
            with self.subTest(claims=claims):
                self.setUp()
                self.fake.claims_size = claims
                snap = self.run_job()
                self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
                self.assertTrue(self.fake.closed)
                self.assert_nothing_touched()
                self.assertEqual(self.commands(), [UNMOUNT, MOUNT])

    def test_open_disk_whose_size_cannot_be_read_is_refused(self):
        def broken():
            raise OSError(25, "Inappropriate ioctl for device")
        self.fake.size = broken
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertTrue(self.fake.closed)
        self.assert_nothing_touched()

    def test_open_disk_that_is_not_that_device_is_refused(self):
        self.fake.is_that_device = False
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", CHANGED))
        self.assertTrue(self.fake.closed)
        self.assert_nothing_touched()

    def test_disk_changed_after_the_check_makes_no_drive(self):
        def swap():
            self.present = a_disk(reg_id=REG_ID + 7)
        self.fake.on_close = swap
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", NO_DRIVE))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertEqual(self.fake.content(), bytes(SIZE))

    def test_disk_changed_after_the_format_is_not_ejected(self):
        def swap():
            self.present = None
        self.before_run["eraseDisk"] = swap                  # it goes right as the format runs
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", EJECT_BY_HAND))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT])


class ThingsThatFail(JobCase):
    def test_permission_not_given(self):
        for refusal in (engine.Refused("authopen: authorization was denied"), OSError(1, "Operation not permitted")):
            with self.subTest(refusal=type(refusal).__name__):
                self.setUp()
                self.refuse_open = refusal
                snap = self.run_job()
                self.assertEqual((snap["state"], snap["message"]), ("failed", NO_PERMISSION))
                self.assertEqual(self.commands(), [UNMOUNT, MOUNT])
                self.assert_nothing_touched()

    def test_disk_unplugged_mid_pass(self):
        for medium, label in (("ssd", "writing random data"), ("hdd", "writing zeros")):
            with self.subTest(medium=medium):
                self.setUp()
                self.fake.fail_write_at = 3 * CHUNK + 1
                snap = self.run_job(medium)
                self.assertEqual((snap["state"], snap["message"]), ("failed", failed_while(label)))
                self.assertEqual(self.commands(), [UNMOUNT])          # no later command
                self.assertTrue(self.fake.closed)
                self.assertEqual(self.count("read"), 0)

    def test_second_pass_failure(self):
        self.before_write["second 0"] = lambda: setattr(self.fake, "fail_write_at", 5 * CHUNK)
        snap = self.run_job("ssd")
        self.assertEqual((snap["state"], snap["message"]), ("failed", failed_while("writing zeros")))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertTrue(self.fake.closed)

    def test_unmount_failure_erases_nothing(self):
        self.results["unmountDisk"] = [(1, "Unmount of disk4 failed: at least one volume could not be unmounted")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", IN_USE))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])           # not tried again: it is in use
        self.assertEqual(self.count("open"), 0)
        self.assert_nothing_touched()

    def test_unmount_that_hangs_is_tried_again(self):
        self.results["unmountDisk"] = [(None, "timed out"), (0, "ok")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.commands(), [UNMOUNT, UNMOUNT, FORMAT, EJECT])

    def test_unmount_that_hangs_twice_erases_nothing(self):
        self.results["unmountDisk"] = [(None, "timed out"), (None, "timed out")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", IN_USE))
        self.assertEqual(self.commands(), [UNMOUNT, UNMOUNT, MOUNT])
        self.assert_nothing_touched()

    def test_disk_that_does_not_keep_writes_fails_the_check(self):
        self.fake.forgets = (2 * CHUNK, 3 * CHUNK)
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("failed", NOT_BLANK))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertTrue(self.fake.closed)

    def test_check_that_cannot_read(self):
        self.fake.fail_read_at = 4 * CHUNK
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("failed", failed_while("checking it is blank")))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertTrue(self.fake.closed)

    def test_a_disk_that_refuses_the_flush_command_is_still_erased(self):
        self.fake.fail_flush = True
        snap = self.run_job("ssd")
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.fake.content(), bytes(SIZE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])
        self.assertTrue(any("flush" in line for line in self.log), self.log)

    def test_the_flush_command_is_tried_before_the_first_write(self):
        asked_before = []
        self.before_write[0] = lambda: asked_before.append(self.fake.flushes)
        self.run_job("hdd")
        self.assertEqual(asked_before, [1])                 # asked once before any byte was written
        self.assertEqual(self.fake.flushes, 2)              # and once after the pass

    def test_a_flush_that_fails_after_it_worked_fails_the_pass(self):
        self.before_write[5 * CHUNK] = lambda: setattr(self.fake, "fail_flush", True)
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("failed", failed_while("writing zeros")))
        self.assertEqual(self.commands(), [UNMOUNT])

    def test_format_failure_still_erased(self):
        self.results["eraseDisk"] = [(1, "Error: -69877: Couldn't open device"), (1, "Error: -69877: Couldn't open device")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", NO_DRIVE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, FORMAT, EJECT])   # eject still attempted
        self.assertEqual(self.fake.content(), bytes(SIZE))

    def test_format_is_tried_twice(self):
        for first in ((None, "timed out"), (1, "Resource busy")):
            with self.subTest(first=first):
                self.setUp()
                self.results["eraseDisk"] = [first, (0, "Finished erase on disk4")]
                snap = self.run_job()
                self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
                self.assertEqual(self.commands(), [UNMOUNT, FORMAT, FORMAT, EJECT])

    def test_eject_failure_still_erased(self):
        self.results["eject"] = [(1, "x"), (None, "timed out")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", EJECT_BY_HAND))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT, EJECT])

    def test_format_and_eject_both_fail(self):
        self.results["eraseDisk"] = [(1, "x"), (1, "x")]
        self.results["eject"] = [(1, "x"), (1, "x")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", NO_DRIVE))

    def test_handle_closed_before_the_format(self):
        closed_at_format = []
        self.before_run["eraseDisk"] = lambda: closed_at_format.append(self.fake.closed)
        self.run_job()
        self.assertEqual(closed_at_format, [True])

    def test_a_surprise_does_not_leave_it_running(self):
        self.refuse_open = RuntimeError("a bug")
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", "Something went wrong. Nothing was erased."))
        self.assertEqual(self.awake[0].ended, 1)
        self.assert_nothing_touched()

    def test_a_surprise_during_a_pass_says_partly_overwritten(self):
        def bug():
            raise RuntimeError("a bug")
        self.before_write[3 * CHUNK] = bug
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("failed", failed_while("writing zeros")))
        self.assertTrue(self.fake.closed)
        self.assertEqual(self.commands(), [UNMOUNT])

    def test_a_surprise_in_the_last_steps_still_says_erased(self):
        def bug():
            raise RuntimeError("a bug")
        self.before_run["eraseDisk"] = bug
        snap = self.run_job("hdd")
        self.assertEqual((snap["state"], snap["message"]), ("done", NO_DRIVE))
        self.assertEqual(self.commands()[-1], EJECT)
        self.assertEqual(self.fake.content(), bytes(SIZE))


class Stop(JobCase):
    def test_stop_during_a_pass(self):
        self.make("ssd")
        self.before_write[4 * CHUNK] = self.job.stop        # pressed while the fifth chunk is going out
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED))
        self.assertEqual(self.fake.content()[5 * CHUNK:], old_data()[5 * CHUNK:])    # nothing after that chunk
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertTrue(self.fake.closed)
        self.assertEqual(self.count("read"), 0)

    def test_stop_before_the_job_starts(self):
        self.make("ssd")
        self.job.stop()
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED_NOTHING))
        self.assertEqual(self.commands(), [])
        self.assert_nothing_touched()

    def test_stop_while_waiting_for_permission(self):
        self.make("ssd")
        self.refuse_open = engine.Stopped()
        self.before_open = self.job.stop
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED_NOTHING))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])
        self.assert_nothing_touched()

    def test_stop_just_as_permission_comes(self):
        self.make("ssd")
        self.before_open = self.job.stop                     # the disk is handed over all the same
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED_NOTHING))
        self.assertTrue(self.fake.closed)
        self.assert_nothing_touched()

    def test_stop_during_the_check(self):
        self.make("hdd")
        self.before_read[2 * CHUNK] = self.job.stop
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED_CHECK))
        self.assertEqual(self.commands(), [UNMOUNT])
        self.assertTrue(self.fake.closed)
        self.assertEqual(self.fake.content(), bytes(SIZE))

    def test_stop_right_after_the_check_is_too_late(self):
        self.make("hdd")
        self.fake.on_close = self.job.stop                   # the check has passed; the disk is being closed
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])

    def test_stop_is_ignored_once_the_data_is_gone(self):
        self.make("hdd")
        self.before_run["eraseDisk"] = self.job.stop
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])


class PutBack(JobCase):
    """When nothing was written, the disk's drives are mounted again, so that it does not just
    vanish from Finder."""

    def test_after_a_refusal(self):
        self.refuse_open = engine.Refused("authopen: authorization was denied")
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", NO_PERMISSION))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])
        self.assertTrue(0 < self.timeouts[-1] <= 600)
        self.assertEqual(self.outline()[-2:], ["check", "mountDisk"])       # the same disk, checked first

    def test_after_an_unmount_that_failed_half_way(self):
        self.results["unmountDisk"] = [(1, "Unmount of disk4 failed: at least one volume could not be unmounted")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", IN_USE))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])

    def test_after_stop_before_the_first_write(self):
        self.make("ssd")
        self.before_open = self.job.stop
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("stopped", STOPPED_NOTHING))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])
        self.assert_nothing_touched()

    def test_after_a_surprise_before_the_first_write(self):
        self.refuse_open = RuntimeError("a bug")
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", "Something went wrong. Nothing was erased."))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])

    def test_not_once_a_byte_may_have_been_written(self):
        for name, arrange in (("stop in a pass", lambda: self.before_write.__setitem__(4 * CHUNK, self.job.stop)),
                              ("first write fails", lambda: setattr(self.fake, "fail_write_at", 5)),
                              ("the check fails", lambda: setattr(self.fake, "forgets", (2 * CHUNK, 3 * CHUNK)))):
            with self.subTest(name):
                self.setUp()
                self.make("hdd")
                arrange()
                snap = self.run_job()
                self.assertNotEqual(snap["state"], "done")
                self.assertEqual(self.commands(), [UNMOUNT])

    def test_never_on_another_disk(self):
        def swap():
            self.present = a_disk(reg_id=REG_ID + 7)
        self.before_open = swap
        self.refuse_open = engine.Refused("no")
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", NO_PERMISSION))
        self.assertEqual(self.commands(), [UNMOUNT])

    def test_a_mount_that_fails_does_not_change_the_result(self):
        self.refuse_open = engine.Refused("no")
        self.results["mountDisk"] = [(1, "x")]
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("failed", NO_PERMISSION))
        self.assertEqual(self.commands(), [UNMOUNT, MOUNT])                  # tried once, not twice


class Progress(JobCase):
    def pause_at(self, hooks, key):
        reached, go = threading.Event(), threading.Event()

        def hook():
            reached.set()
            go.wait(10)
        hooks[key] = hook
        return reached, go

    def test_progress_and_time_left(self):
        self.make("hdd")
        self.seconds_per_write = 2
        at_write, go_write = self.pause_at(self.before_write, 5 * CHUNK)       # five chunks are down
        at_first_read, go_first_read = self.pause_at(self.before_read, 0)
        at_read, go_read = self.pause_at(self.before_read, 2 * CHUNK)
        self.job.start()
        self.assertTrue(at_write.wait(10))
        snap = self.job.snapshot()
        self.assertEqual((snap["step"], snap["label"]), (1, "Writing zeros"))
        self.assertEqual(snap["percent"], 50.0)
        self.assertEqual(snap["seconds_left"], 30)             # 5,000 bytes left, then the check of all 10,000, at 500 a second
        go_write.set()
        self.assertTrue(at_first_read.wait(10))
        snap = self.job.snapshot()
        self.assertEqual((snap["step"], snap["percent"], snap["seconds_left"]), (2, 0.0, None))   # the bar starts again
        go_first_read.set()
        self.assertTrue(at_read.wait(10))
        snap = self.job.snapshot()
        self.assertEqual((snap["step"], snap["label"]), (2, "Checking it is blank"))
        self.assertEqual(snap["percent"], 20.0)
        self.assertEqual(snap["seconds_left"], 16)
        go_read.set()
        self.job.join(10)
        snap = self.job.snapshot()
        self.assertEqual((snap["state"], snap["percent"], snap["seconds_left"]), ("done", None, None))

    def test_time_left_uses_the_last_30_seconds(self):
        self.make("hdd")
        slow_then_fast = iter([100, 100, 100, 1, 1, 1, 1, 1, 1, 1])

        def tick():
            self.clock.now += next(slow_then_fast)
        for offset in range(0, SIZE, CHUNK):
            self.before_write[offset] = tick
        reached, go = threading.Event(), threading.Event()

        def pause():
            tick()
            reached.set()
            go.wait(10)
        self.before_write[8 * CHUNK] = pause
        self.job.start()
        self.assertTrue(reached.wait(10))
        snap = self.job.snapshot()
        self.assertEqual(snap["percent"], 80.0)
        self.assertEqual(snap["seconds_left"], 12)            # 2,000 bytes and the check of 10,000, at the recent 1,000 a second
        go.set()
        self.job.join(10)

    def test_time_left_counts_the_steps_still_to_come(self):
        self.make("ssd")
        self.seconds_per_write = 2
        reached, go = self.pause_at(self.before_write, 5 * CHUNK)              # half of the first of three long steps
        self.job.start()
        self.assertTrue(reached.wait(10))
        snap = self.job.snapshot()
        self.assertEqual((snap["step"], snap["percent"]), (1, 50.0))
        self.assertEqual(snap["seconds_left"], 50)             # 5,000 + zeros 10,000 + check 10,000, at 500 a second
        go.set()
        self.job.join(10)

    def test_no_bar_outside_the_long_steps(self):
        seen = {}
        self.make("hdd")
        self.before_open = lambda: seen.setdefault("waiting", self.job.snapshot())
        self.before_run["unmountDisk"] = lambda: seen.setdefault("starting", self.job.snapshot())
        self.before_run["eraseDisk"] = lambda: seen.setdefault("format", self.job.snapshot())
        self.before_run["eject"] = lambda: seen.setdefault("eject", self.job.snapshot())
        self.run_job()
        for name in ("starting", "waiting", "format", "eject"):
            with self.subTest(name):
                self.assertEqual((seen[name]["percent"], seen[name]["seconds_left"]), (None, None))
                self.assertEqual(seen[name]["state"], "running")

    def test_no_time_left_before_there_is_a_speed(self):
        self.make("hdd")
        reached, go = self.pause_at(self.before_write, 0)
        self.job.start()
        self.assertTrue(reached.wait(10))
        snap = self.job.snapshot()
        self.assertEqual((snap["percent"], snap["seconds_left"]), (0.0, None))
        go.set()
        self.job.join(10)


class KeepAwake(JobCase):
    def test_started_and_ended(self):
        self.run_job()
        self.assertEqual([a.ended for a in self.awake], [1])

    @unittest.skipIf(os.name == "nt", "caffeinate is the Mac's")
    def test_the_real_one_is_gone_when_the_job_ends(self):
        started = []

        def real():
            started.append(job.keep_awake())
            return started[-1]
        self.job = job.Job(a_disk("hdd"), find=self.find, open_device=self.open_device,
                           run_command=self.run_command, keep_awake=real, clock=self.clock,
                           chunk=CHUNK, retry_pause=0)
        self.run_job()
        self.assertIsNotNone(started[0].returncode)       # ended and collected, not left as a dead entry

    def test_ended_after_a_failure_too(self):
        self.present = None
        self.run_job()
        self.assertEqual([a.ended for a in self.awake], [1])

    def test_the_erase_runs_even_if_the_mac_cannot_be_kept_awake(self):
        def broken():
            raise OSError(2, "No such file or directory: 'caffeinate'")
        self.job = job.Job(a_disk("hdd"), find=self.find, open_device=self.open_device,
                           run_command=self.run_command, keep_awake=broken, clock=self.clock,
                           chunk=CHUNK, retry_pause=0)
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))


@unittest.skipIf(os.name == "nt", "runs programs of the Mac")
class RealHelpers(unittest.TestCase):
    def test_run_command_gives_exit_code_and_last_line(self):
        self.assertEqual(job.run_command(["/bin/sh", "-c", "echo one; echo two >&2; exit 3"], 10), (3, "two"))
        self.assertEqual(job.run_command(["/usr/bin/true"], 10), (0, ""))

    def test_run_command_ends_a_command_that_hangs(self):
        started = time.monotonic()
        code, text = job.run_command(["/bin/sleep", "30"], 0.3)
        self.assertIsNone(code)
        self.assertLess(time.monotonic() - started, 5)

    def test_run_command_with_a_missing_program(self):
        code, text = job.run_command(["/no/such/program"], 5)
        self.assertNotIn(code, (0, None))

    def test_keep_awake_is_caffeinate_tied_to_this_process(self):
        proc = job.keep_awake()
        try:
            self.assertIsNone(proc.poll())
            command = subprocess.run(["/bin/ps", "-o", "command=", "-p", str(proc.pid)],
                                     capture_output=True, text=True).stdout.strip()
            self.assertEqual(command, "caffeinate -i -m -s -w %d" % os.getpid())
        finally:
            proc.terminate()
            proc.wait(5)


class TheRecord(JobCase):
    """What a job leaves behind, so that its result can be shown after the tool was started again."""

    def setUp(self):
        super().setUp()
        self.records = []

    def record(self, entry):
        self.events.append(("record", entry["state"]))
        self.records.append(dict(entry))

    def make(self, medium="ssd", record=None):
        self.job = job.Job(a_disk(medium), find=self.find, open_device=self.open_device,
                           run_command=self.run_command, keep_awake=self.keep_awake,
                           log=self.log.append, clock=self.clock, chunk=CHUNK, retry_pause=0,
                           record=record or self.record)
        return self.job

    def entry(self, state, message):
        return {"name": "Cablet USB 3.1", "size": SIZE, "state": state, "message": message}

    def test_a_finished_erase_leaves_running_then_its_result(self):
        snap = self.run_job()
        self.assertEqual(snap["state"], "done")
        self.assertEqual(self.records, [self.entry("running", ""), self.entry("done", DONE)])

    def test_running_is_left_once_the_open_disk_is_known_to_be_the_right_one_and_before_the_first_write(self):
        self.run_job()
        kinds = [e[0] for e in self.events]
        at = kinds.index("record")
        self.assertLess(kinds.index("open"), at)
        self.assertLess(at, kinds.index("write"))
        self.assertEqual(self.events[at - 1], ("find", "disk4"))     # the check after the open came first

    def test_an_erase_that_touched_nothing_leaves_only_its_result(self):
        self.refuse_open = engine.Refused("no")
        self.run_job()
        self.assertEqual(self.records, [self.entry("failed", NO_PERMISSION)])

    def test_a_disk_in_use_leaves_only_its_result(self):
        self.results["unmountDisk"] = [(1, "busy")]
        self.run_job()
        self.assertEqual(self.records, [self.entry("failed", IN_USE)])

    def test_a_stopped_erase_leaves_that(self):
        self.make("ssd")
        self.before_write[4 * CHUNK] = self.job.stop
        self.run_job()
        self.assertEqual(self.records, [self.entry("running", ""), self.entry("stopped", STOPPED)])

    def test_a_failed_pass_leaves_that(self):
        self.fake.fail_write_at = 3 * CHUNK
        self.run_job()
        self.assertEqual(self.records, [self.entry("running", ""),
                                        self.entry("failed", failed_while("writing random data"))])

    def test_a_stop_before_the_first_write_leaves_no_running(self):
        self.make("ssd")
        self.before_open = self.job.stop
        self.run_job()
        self.assertEqual(self.records, [self.entry("stopped", STOPPED_NOTHING)])

    def test_the_result_is_kept_and_logged_while_the_job_still_counts_as_running(self):
        # The tool may stop itself the moment no job runs: the result must be in its files before that.
        kept, logged = [], []

        def record(entry):
            kept.append((entry["state"], self.job.snapshot()["state"]))

        def log(line):
            if line.startswith("result:"):
                logged.append(self.job.snapshot()["state"])
        self.job = job.Job(a_disk("hdd"), find=self.find, open_device=self.open_device,
                           run_command=self.run_command, keep_awake=self.keep_awake,
                           log=log, record=record, clock=self.clock, chunk=CHUNK, retry_pause=0)
        snap = self.run_job()
        self.assertEqual(snap["state"], "done")
        self.assertEqual(kept, [("running", "running"), ("done", "running")])
        self.assertEqual(logged, ["running"])

    def test_a_result_that_cannot_be_kept_does_not_stop_the_erase(self):
        def broken(entry):
            raise OSError("no room")
        self.make("ssd", record=broken)
        snap = self.run_job()
        self.assertEqual((snap["state"], snap["message"]), ("done", DONE))
        self.assertEqual(self.fake.content(), bytes(SIZE))
        self.assertEqual(self.commands(), [UNMOUNT, FORMAT, EJECT])


class AsTheToolMakesThem(JobCase):
    def test_its_jobs_write_the_log_and_keep_their_result_in_the_folder(self):
        folder = tempfile.mkdtemp(prefix="eraser-job-")
        self.addCleanup(shutil.rmtree, folder, True)
        store = server.LastErase(os.path.join(folder, "last-erase.json"))
        make = server.job_maker(self.log.append, store, find=self.find, open_device=self.open_device,
                                run_command=self.run_command, keep_awake=self.keep_awake,
                                clock=self.clock, chunk=CHUNK, retry_pause=0)
        self.job = make(a_disk("hdd"))
        snap = self.run_job()
        self.assertEqual(snap["state"], "done")
        kept = store.load()
        self.assertEqual((kept["name"], kept["size"], kept["state"], kept["message"]),
                         ("Cablet USB 3.1", SIZE, "done", DONE))
        self.assertLess(abs(kept["at"] - time.time()), 60)
        self.assertIn("result: done: " + DONE, self.log)


if __name__ == "__main__":
    unittest.main()
