import errno
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
import zlib

from eraser import engine
from tests.fakedisk import FakeDisk, FileHandle, OLD

SMALL = 4096                      # chunk used in most tests, so a few KB already means several chunks
SIZE = 5 * SMALL + 1234           # not a multiple of the chunk


def never():
    return False


def old_data(size):
    return (OLD * (size // len(OLD) + 1))[:size]


class EngineCase(unittest.TestCase):
    def disk(self, size=SIZE):
        d = FakeDisk(size)
        self.addCleanup(d.remove)
        return d

    def file_handle(self, content):
        fd, path = tempfile.mkstemp(prefix="engine-")
        os.write(fd, content)
        handle = FileHandle(fd)
        self.addCleanup(os.unlink, path)
        self.addCleanup(self.close_quietly, handle)
        return handle, path

    @staticmethod
    def close_quietly(handle):
        try:
            handle.close()
        except OSError:
            pass

    @staticmethod
    def read(path):
        with open(path, "rb") as f:
            return f.read()


class WritePass(EngineCase):
    def test_zero_pass_overwrites_every_byte(self):
        handle, path = self.file_handle(old_data(SIZE))
        engine.write_pass(handle, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(self.read(path), bytes(SIZE))

    def test_zero_pass_with_the_real_chunk_size(self):
        size = 2 * engine.CHUNK + 4096
        handle, path = self.file_handle(b"\xab" * size)
        engine.write_pass(handle, size, "zeros", progress=lambda n: None, should_stop=never)
        self.assertEqual(self.read(path).count(0), size)

    def test_random_pass_overwrites_every_byte(self):
        size = 64 * SMALL + 100
        handle, path = self.file_handle(b"\xab" * size)
        engine.write_pass(handle, size, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        after = self.read(path)
        self.assertEqual(len(after), size)
        self.assertNotIn(b"\xab" * 16, after)                      # no stretch of the old data is left
        chunks = [after[i:i + SMALL] for i in range(0, size - 100, SMALL)]
        self.assertEqual(len(set(chunks)), len(chunks))            # no chunk is a repeat of another
        self.assertGreater(len(zlib.compress(after, 9)), size * 0.99)   # it does not compress: no pattern

    def test_two_random_passes_differ(self):
        size = 4 * SMALL
        handle, path = self.file_handle(bytes(size))
        engine.write_pass(handle, size, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        first = self.read(path)
        engine.write_pass(handle, size, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertNotEqual(self.read(path), first)

    def test_pass_reports_progress_up_to_the_size(self):
        for kind in ("zeros", "random"):
            with self.subTest(kind=kind):
                handle, _ = self.file_handle(old_data(SIZE))
                seen = []
                engine.write_pass(handle, SIZE, kind, progress=seen.append, should_stop=never, chunk=SMALL)
                self.assertEqual(seen, [4096, 8192, 12288, 16384, 20480, 21714])

    def test_pass_never_writes_past_the_size(self):
        for kind in ("zeros", "random"):
            with self.subTest(kind=kind):
                handle, path = self.file_handle(old_data(SIZE) + b"KEEP" * 1000)
                engine.write_pass(handle, SIZE, kind, progress=lambda n: None, should_stop=never, chunk=SMALL)
                after = self.read(path)
                self.assertEqual(after[SIZE:], b"KEEP" * 1000)
                self.assertNotEqual(after[:SIZE], old_data(SIZE))

    def test_stop_ends_a_pass_before_the_next_chunk(self):
        for kind in ("zeros", "random"):
            with self.subTest(kind=kind):
                handle, path = self.file_handle(old_data(SIZE))
                answers = iter([False, False, False, True])
                with self.assertRaises(engine.Stopped):
                    engine.write_pass(handle, SIZE, kind, progress=lambda n: None,
                                      should_stop=lambda: next(answers), chunk=SMALL)
                after = self.read(path)
                self.assertNotEqual(after[:3 * SMALL], old_data(SIZE)[:3 * SMALL])
                self.assertEqual(after[3 * SMALL:], old_data(SIZE)[3 * SMALL:])    # untouched from the stop on

    def test_stop_before_the_first_chunk_writes_nothing(self):
        disk = self.disk()
        with self.assertRaises(engine.Stopped):
            engine.write_pass(disk, SIZE, "random", progress=lambda n: None, should_stop=lambda: True, chunk=SMALL)
        self.assertEqual(disk.writes, [])
        self.assertEqual(disk.content(), old_data(SIZE))

    def test_a_failed_write_is_raised(self):
        for kind in ("zeros", "random"):
            with self.subTest(kind=kind):
                disk = self.disk()
                disk.fail_write_at = 2 * SMALL + 10
                seen = []
                with self.assertRaises(OSError) as caught:
                    engine.write_pass(disk, SIZE, kind, progress=seen.append, should_stop=never, chunk=SMALL)
                self.assertEqual(caught.exception.errno, errno.EIO)
                self.assertEqual(seen, [4096, 8192])
                self.assertEqual(disk.flushes, 0)

    def test_a_short_write_is_finished(self):
        disk = self.disk()
        disk.short_writes = True
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(disk.content(), bytes(SIZE))

    def test_a_disk_that_takes_nothing_fails_instead_of_looping(self):
        disk = self.disk()
        disk.takes_nothing = True
        with self.assertRaises(OSError):
            engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)

    def test_a_pass_ends_with_one_flush(self):
        disk = self.disk()
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(disk.flushes, 1)

    def test_a_pass_can_be_told_not_to_flush(self):
        disk = self.disk()
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL, flush=False)
        self.assertEqual(disk.flushes, 0)
        self.assertEqual(disk.content(), bytes(SIZE))

    def test_a_failed_flush_fails_the_pass(self):
        disk = self.disk()
        disk.fail_flush = True
        with self.assertRaises(OSError):
            engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)

    def test_no_helper_thread_is_left_behind(self):
        before = threading.active_count()
        disk = self.disk()
        disk.fail_write_at = SMALL
        with self.assertRaises(OSError):
            engine.write_pass(disk, SIZE, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        engine.write_pass(self.disk(), SIZE, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(threading.active_count(), before)

    def test_unknown_kind_is_refused_before_writing(self):
        disk = self.disk()
        with self.assertRaises(ValueError):
            engine.write_pass(disk, SIZE, "ones", progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(disk.writes, [])


class CheckBlank(EngineCase):
    def test_passes_on_zeros_and_reports_progress(self):
        handle, _ = self.file_handle(bytes(SIZE))
        seen = []
        engine.check_blank(handle, SIZE, progress=seen.append, should_stop=never, chunk=SMALL)
        self.assertEqual(seen, [4096, 8192, 12288, 16384, 20480, 21714])

    def test_finds_one_wrong_byte_anywhere(self):
        for offset in (0, 1, SMALL - 1, SMALL, 3 * SMALL + 77, SIZE - 1):
            with self.subTest(offset=offset):
                content = bytearray(SIZE)
                content[offset] = 1
                handle, _ = self.file_handle(bytes(content))
                with self.assertRaises(engine.NotBlank) as caught:
                    engine.check_blank(handle, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)
                self.assertEqual(caught.exception.offset, offset)

    def test_reports_the_first_of_several_wrong_bytes(self):
        content = bytearray(SIZE)
        content[9000] = 7
        content[9001] = 7
        content[20000] = 7
        handle, _ = self.file_handle(bytes(content))
        with self.assertRaises(engine.NotBlank) as caught:
            engine.check_blank(handle, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(caught.exception.offset, 9000)

    def test_does_not_look_past_the_size(self):
        handle, _ = self.file_handle(bytes(SIZE) + b"not part of the disk")
        engine.check_blank(handle, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)

    def test_a_disk_shorter_than_expected_is_an_error_not_blank(self):
        handle, _ = self.file_handle(bytes(SIZE - 500))
        with self.assertRaises(OSError):
            engine.check_blank(handle, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)

    def test_a_failed_read_is_raised(self):
        disk = self.disk()
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        disk.fail_read_at = SMALL + 5
        with self.assertRaises(OSError) as caught:
            engine.check_blank(disk, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(caught.exception.errno, errno.EIO)

    def test_stop_ends_the_check(self):
        handle, _ = self.file_handle(bytes(SIZE))
        answers = iter([False, True])
        seen = []
        with self.assertRaises(engine.Stopped):
            engine.check_blank(handle, SIZE, progress=seen.append, should_stop=lambda: next(answers), chunk=SMALL)
        self.assertEqual(seen, [4096])

    def test_write_then_check_agree(self):
        disk = self.disk()
        engine.write_pass(disk, SIZE, "random", progress=lambda n: None, should_stop=never, chunk=SMALL)
        with self.assertRaises(engine.NotBlank):
            engine.check_blank(disk, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        engine.check_blank(disk, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)

    def test_a_disk_that_drops_writes_is_caught(self):
        disk = self.disk()
        disk.forgets = (2 * SMALL, 3 * SMALL)
        engine.write_pass(disk, SIZE, "zeros", progress=lambda n: None, should_stop=never, chunk=SMALL)
        with self.assertRaises(engine.NotBlank) as caught:
            engine.check_blank(disk, SIZE, progress=lambda n: None, should_stop=never, chunk=SMALL)
        self.assertEqual(caught.exception.offset, 2 * SMALL)


@unittest.skipIf(os.name == "nt", "the Mac's open disk")
class TheHandle(EngineCase):
    def test_size_of_a_file(self):
        handle, _ = self.file_handle(b"x" * 12345)
        self.assertEqual(handle.size(), 12345)

    def test_a_plain_file_is_not_a_device(self):
        handle, path = self.file_handle(b"x")
        self.assertFalse(handle.is_device(path))

    def test_is_device_means_that_very_device(self):
        handle = engine.Handle(os.open("/dev/null", os.O_RDWR))
        self.addCleanup(handle.close)
        self.assertTrue(handle.is_device("/dev/null"))
        self.assertFalse(handle.is_device("/dev/zero"))
        self.assertFalse(handle.is_device("/dev/no-such-device"))

    def test_flush_on_a_file_and_on_a_device_without_a_cache(self):
        handle, _ = self.file_handle(b"x")
        handle.flush()
        null = engine.Handle(os.open("/dev/null", os.O_RDWR))
        self.addCleanup(null.close)
        null.flush()

    def test_close_closes(self):
        handle, _ = self.file_handle(b"x")
        fd = handle.fd
        handle.close()
        with self.assertRaises(OSError):
            os.fstat(fd)


PRETEND_AUTHOPEN = """#!/usr/bin/python3 -I
import os, socket, sys, time
here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "argv"), "w") as f:
    f.write("\\n".join(sys.argv[1:]))
with open(os.path.join(here, "pid"), "w") as f:
    f.write(str(os.getpid()))
mode = open(os.path.join(here, "mode")).read().strip()
if mode == "refuse":
    sys.stderr.write("authopen: authorization was denied\\n")
    sys.exit(1)
if mode == "wait":
    time.sleep(60)
    sys.exit(1)
if mode == "silent":
    sys.exit(0)
fd = os.open(sys.argv[-1], int(sys.argv[-2]))
out = socket.socket(fileno=1)
socket.send_fds(out, [b"\\0"], [fd])
"""


@unittest.skipIf(os.name == "nt", "the Mac's way to open a disk")
class OpenWithPermission(unittest.TestCase):
    """The Mac's helper is replaced by a script that does what its manual says: it gets
    `-stdoutpipe -o <flags> <path>` and sends the open file back over its standard output."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="authopen-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.helper = os.path.join(self.dir, "authopen")
        with open(self.helper, "w") as f:
            f.write(PRETEND_AUTHOPEN)
        os.chmod(self.helper, 0o755)
        self.target = os.path.join(self.dir, "disk")
        with open(self.target, "wb") as f:
            f.write(b"A" * 1000)
        self.mode("send")

    def mode(self, mode):
        with open(os.path.join(self.dir, "mode"), "w") as f:
            f.write(mode)

    def helper_pid(self):
        with open(os.path.join(self.dir, "pid")) as f:
            return int(f.read())

    def test_takes_the_open_disk_sent_back(self):
        handle = engine.open_with_permission(self.target, authopen=self.helper)
        self.addCleanup(handle.close)
        self.assertEqual(handle.pread(4, 0), b"AAAA")
        handle.pwrite(b"BB", 1)
        with open(self.target, "rb") as f:
            self.assertEqual(f.read(4), b"ABBA")

    def test_asks_for_exactly_that_path_read_and_write(self):
        engine.open_with_permission(self.target, authopen=self.helper).close()
        with open(os.path.join(self.dir, "argv")) as f:
            self.assertEqual(f.read().split("\n"), ["-stdoutpipe", "-o", "2", self.target])
        self.assertEqual(os.O_RDWR, 2)

    def test_the_handle_is_not_passed_on_to_other_programs(self):
        handle = engine.open_with_permission(self.target, authopen=self.helper)
        self.addCleanup(handle.close)
        self.assertFalse(os.get_inheritable(handle.fd))

    def test_refused(self):
        self.mode("refuse")
        with self.assertRaises(engine.Refused) as caught:
            engine.open_with_permission(self.target, authopen=self.helper)
        self.assertIn("authorization was denied", str(caught.exception))

    def test_helper_that_ends_without_sending_anything(self):
        self.mode("silent")
        with self.assertRaises(engine.Refused):
            engine.open_with_permission(self.target, authopen=self.helper)

    def test_helper_that_cannot_be_started(self):
        with self.assertRaises(engine.Refused):
            engine.open_with_permission(self.target, authopen=os.path.join(self.dir, "missing"))

    def test_stopped_while_waiting(self):
        self.mode("wait")
        started = time.monotonic()
        asked = []

        def should_stop():
            asked.append(1)
            return len(asked) >= 2

        with self.assertRaises(engine.Stopped):
            engine.open_with_permission(self.target, authopen=self.helper, should_stop=should_stop)
        self.assertLess(time.monotonic() - started, 5)
        pid = self.helper_pid()
        deadline = time.monotonic() + 5
        gone = False
        while time.monotonic() < deadline and not gone:
            try:
                os.kill(pid, 0)
                time.sleep(0.05)
            except ProcessLookupError:
                gone = True
        self.assertTrue(gone, "the waiting helper was left running")

    def test_no_open_files_are_left_behind(self):
        def open_files():
            return len(os.listdir("/dev/fd"))

        before = open_files()
        engine.open_with_permission(self.target, authopen=self.helper).close()
        self.mode("refuse")
        with self.assertRaises(engine.Refused):
            engine.open_with_permission(self.target, authopen=self.helper)
        self.assertEqual(open_files(), before)


if __name__ == "__main__":
    unittest.main()
