"""Test helper, Windows: the real administrator helper, but allowed to take a virtual disk."""
import os
import sys

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from eraser import windisks, winerase           # noqa: E402

BUSES = (windisks.BUS_USB, 15)                  # 15: a disk that is a file


def make_job(name, log, record):
    disk = windisks.find_disk(name, buses=BUSES)
    return disk, lambda: winerase.windows_job(disk, log, record, buses=BUSES)


if __name__ == "__main__":
    winerase.helper(sys.argv[1:], make_job=make_job)
