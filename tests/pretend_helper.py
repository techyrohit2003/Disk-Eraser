"""Test helper: stands where the administrator helper stands, with a file as the disk.

    python pretend_helper.py MODE FILE  then what eraser/winerase.py passes on

MODE: normal   erases the file
      other    finds another disk under that name
      crash    dies in the middle of the first pass
      silent   ends without ever calling back
"""
import os
import sys

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from eraser import job, winerase                # noqa: E402
from eraser.macdisks import Disk                # noqa: E402
from tests.fakedisk import FileHandle           # noqa: E402


class File(FileHandle):
    def is_device(self, path):
        return True

    def pwrite(self, data, offset):
        if MODE == "crash" and offset >= 2 * 65536:
            os._exit(9)
        return super().pwrite(data, offset)


class Steps(job.MacSteps):
    OPENING = "Opening the disk"

    @staticmethod
    def valid_name(name):
        return name == "PhysicalDrive7"


def make_job(name, log, record):
    size = os.path.getsize(FILE)
    disk = Disk(name, 1 if MODE == "other" else 42, size, "Cablet USB 3.1", "ssd", ())

    def run_command(argv, timeout):
        return 0, "pretended"

    def open_device(path, should_stop=None):
        return File(os.open(FILE, os.O_RDWR | getattr(os, "O_BINARY", 0)))

    class Awake:
        def terminate(self): pass
        def wait(self, timeout=None): pass

    return disk, lambda: job.Job(disk, find=lambda n: disk, open_device=open_device, run_command=run_command,
                                 keep_awake=Awake, log=log, record=record, chunk=65536, retry_pause=0, steps=Steps)


if __name__ == "__main__":
    MODE, FILE = sys.argv[1], sys.argv[2]
    if MODE == "silent":
        sys.exit(3)
    winerase.helper(sys.argv[3:], make_job=make_job)
