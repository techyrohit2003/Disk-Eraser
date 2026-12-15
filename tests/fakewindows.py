"""Test helper: a pretend Windows, answering the few questions eraser/windisks.py asks.

It answers in the same bytes Windows does, so that the reading of them is tested
on any computer.
"""
import struct

from eraser import windisks as w

SSD, SPINS, DOES_NOT_SAY = False, True, None
EFI = "c12a7328-f81f-11d2-ba4b-00a0c93ec93b"


def descriptor(vendor, product, bus, removable=False):
    """STORAGE_DEVICE_DESCRIPTOR with its texts behind it."""
    texts, at, offsets = b"", 36, []
    for t in (vendor, product):
        if t is None:
            offsets.append(0)
            continue
        offsets.append(at + len(texts))
        texts += t.encode("ascii") + b"\0"
    return struct.pack("<IIBBBBIIIIII", 40, 36 + len(texts), 0, 0, int(removable), 0,
                       offsets[0], offsets[1], 0, 0, bus, 0) + texts


def layout(parts):
    """DRIVE_LAYOUT_INFORMATION_EX of a GPT disk: parts = [(number, offset, length, name), ...]"""
    out = struct.pack("<II", 1, len(parts)) + bytes(40)
    for number, offset, length, name in parts:
        entry = struct.pack("<IIqqIBBH", 1, 0, offset, length, number, 0, 0, 0)
        entry += bytes(40) + name.encode("utf-16-le").ljust(72, b"\0")
        assert len(entry) == 144
        out += entry
    return out


class PretendDisk:
    def __init__(self, number, *, size=500107862016, vendor="Cablet", product="USB 3.1", bus=w.BUS_USB,
                 seek=SSD, arrival=13440000000123, writable=True, parts=()):
        self.number, self.size, self.vendor, self.product = number, size, vendor, product
        self.bus, self.seek, self.arrival, self.writable, self.parts = bus, seek, arrival, writable, parts


class PretendWindows:
    """disks: [PretendDisk]; volumes: {volume path: (disk, offset, label, letter, file system)}"""

    def __init__(self, disks, volumes=None, windows_on=0, starts_from=0):
        self.disks, self.vols = list(disks), dict(volumes or {})
        self.windows_on, self.starts_from = windows_on, starts_from
        self.open_handles = []
        self.refuse_lock = set()
        self.asked = []

    # the questions
    def disk_paths(self):
        return ["disk:%d" % d.number for d in self.disks]

    def open(self, path, access=0):
        if path == r"\\.\C:":
            handle = ("on", self.windows_on)
        elif path == "system-partition":
            handle = ("on", self.starts_from)
        elif path.startswith("disk:"):
            handle = ("disk", next(d for d in self.disks if d.number == int(path[5:])))
        elif path in self.vols:
            handle = ("volume", path)
        elif path.startswith(r"\\.\Harddisk"):
            handle = ("partition", path)
        else:
            raise FileNotFoundError(2, "no such thing", path)
        self.open_handles.append(handle)
        return handle

    def close(self, handle):
        self.open_handles.remove(handle)

    def control(self, handle, code, data=b"", room=0):
        self.asked.append((handle, code))
        kind, what = handle
        if kind in ("partition", "volume") and code in (w.FSCTL_LOCK_VOLUME, w.FSCTL_DISMOUNT_VOLUME):
            if what in self.refuse_lock:
                raise PermissionError(13, "in use")
            return b""
        if kind == "on" and code == w.IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS:
            if what is None:
                raise OSError(5, "no answer")
            return struct.pack("<IIIIqq", 1, 0, what, 0, 0, 1)
        if kind == "volume" and code == w.IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS:
            disk, offset = self.vols[what][:2]
            return struct.pack("<IIIIqq", 1, 0, disk, 0, offset, 1)
        if kind == "disk":
            if code == w.IOCTL_STORAGE_GET_DEVICE_NUMBER:
                return struct.pack("<III", 7, what.number, 0)
            if code == w.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX:
                return struct.pack("<qIIIIq", 1, 12, 255, 63, 512, what.size) + bytes(8)
            if code == w.IOCTL_DISK_IS_WRITABLE:
                if not what.writable:
                    raise PermissionError(13, "write protected")
                return b""
            if code == w.IOCTL_STORAGE_QUERY_PROPERTY:
                asked = struct.unpack("<I", data[:4])[0]
                if asked == 0:
                    return descriptor(what.vendor, what.product, what.bus)
                if asked == 7 and what.seek is not None:
                    return struct.pack("<IIBBBB", 12, 12, int(what.seek), 0, 0, 0)
            if code == w.IOCTL_DISK_GET_DRIVE_LAYOUT_EX:
                return layout(what.parts)
        raise OSError(22, "not a question this can answer")

    def arrival(self, path):
        return next(d for d in self.disks if d.number == int(path[5:])).arrival

    def volume_paths(self):
        return list(self.vols)

    def volume_words(self, path):
        _, _, label, letter, system = self.vols[path]
        return label, letter, system

    def windows_drive(self):
        return "C:"

    def system_partition(self):
        return "system-partition"

    def sleep(self, seconds):
        pass
