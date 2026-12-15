"""Windows: which disks there are, the open disk, and the short steps of an erase.

Only USB disks are offered, and never the disk Windows runs from or the one the
computer starts from. Anything missing or unreadable means "not offered".

Reading what disks there are needs no special right. Opening a disk for writing
does: that part runs only in the helper of `eraser/winerase.py`, which Windows
starts as administrator for one erase.

    py -m eraser.windisks       prints every disk and why it is or is not offered
"""
import ctypes
import errno
import mmap
import os
import re
import struct
import subprocess
import sys
import time
from dataclasses import dataclass

from eraser import engine
from eraser.macdisks import Disk, DiskReadError

DISK_NAME = re.compile(r"\APhysicalDrive(0|[1-9][0-9]{0,3})\Z")
BUS_USB = 7
ASK, READ_WRITE = 0, 0xC0000000                 # CreateFile: only ask about a disk / read and write it

# <winioctl.h>
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
IOCTL_DISK_GET_DRIVE_LAYOUT_EX = 0x00070050
IOCTL_DISK_IS_WRITABLE = 0x00070024
IOCTL_DISK_GET_LENGTH_INFO = 0x0007405C
IOCTL_DISK_DELETE_DRIVE_LAYOUT = 0x0007C100
IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS = 0x00560000
FSCTL_LOCK_VOLUME = 0x00090018
FSCTL_DISMOUNT_VOLUME = 0x00090020

LOCK_TRIES, LOCK_PAUSE = 20, 0.25               # a virus scanner may hold a drive for a moment
EJECT_TRIES, EJECT_PAUSE = 10, 0.5
DRIVE_READY_SECONDS = 30
LARGEST_OLD_TABLE = 2 ** 32 * 512               # an MBR partition table reaches 2 TB and no further


def valid_name(name):
    return isinstance(name, str) and DISK_NAME.match(name) is not None


def _number(name):
    if not valid_name(name):
        raise ValueError("not the name of a whole disk: %r" % (name,))
    return int(DISK_NAME.match(name).group(1))


# --- reading Windows' answers ---

@dataclass(frozen=True)
class Facts:
    number: int
    size: int
    bus: int
    name: str
    spins: object       # True, False, or None when the disk does not say
    writable: bool
    arrival: object     # when this disk was connected, in milliseconds; changes on every re-plug


def _text_at(data, offset):
    if not 0 < offset < len(data):
        return ""
    return data[offset:].split(b"\0", 1)[0].decode("ascii", "replace").strip()


def facts(api, path):
    """What Windows says about the disk at this path. Raises OSError when it does not answer."""
    h = api.open(path, ASK)
    try:
        _, number, _ = struct.unpack_from("<III", api.control(h, IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 12))
        about = api.control(h, IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<III", 0, 0, 0), 1024)
        vendor, product = struct.unpack_from("<II", about, 12)
        bus = struct.unpack_from("<I", about, 28)[0]
        name = " ".join(t for t in (_text_at(about, vendor), _text_at(about, product)) if t)
        size = struct.unpack_from("<q", api.control(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, b"", 256), 24)[0]
        try:
            seek = api.control(h, IOCTL_STORAGE_QUERY_PROPERTY, struct.pack("<III", 7, 0, 0), 12)
            spins = seek[8] != 0
        except (OSError, IndexError):
            spins = None
        try:
            api.control(h, IOCTL_DISK_IS_WRITABLE)
            writable = True
        except OSError:
            writable = False
    except (struct.error, IndexError) as e:
        raise OSError(errno.EIO, "unreadable answer about %s: %s" % (path, e))
    finally:
        api.close(h)
    return Facts(number, size, bus, name or "External disk", spins, writable, api.arrival(path))


def _places(api, path):
    """[(disk number, offset)] that the drive at this path lies on."""
    h = api.open(path, ASK)
    try:
        data = api.control(h, IOCTL_VOLUME_GET_VOLUME_DISK_EXTENTS, b"", 8 + 24 * 32)
    finally:
        api.close(h)
    count = struct.unpack_from("<I", data)[0]
    return [struct.unpack_from("<Iq", _without_gap(data, 8 + 24 * i)) for i in range(count)]


def _without_gap(data, at):
    return data[at:at + 4] + data[at + 8:at + 16]       # number, 4 bytes of nothing, offset


def system_disks(api):
    """The numbers of the disks Windows runs from and the computer starts from.
    Raises DiskReadError when that cannot be worked out."""
    found = set()
    for what, path in (("Windows", "\\\\.\\" + api.windows_drive()), ("the start files", api.system_partition())):
        try:
            places = _places(api, path)
        except (OSError, struct.error) as e:
            raise DiskReadError("cannot tell which disk holds %s: %s" % (what, e))
        if not places:
            raise DiskReadError("cannot tell which disk holds " + what)
        found |= {number for number, _ in places}
    return found


def partitions(api, path):
    """[(partition number, offset, length, name)] of the disk at this path."""
    h = api.open(path, ASK)
    try:
        data = api.control(h, IOCTL_DISK_GET_DRIVE_LAYOUT_EX, b"", 48 + 144 * 130)
    finally:
        api.close(h)
    style, count = struct.unpack_from("<II", data)
    out = []
    for at in range(48, min(len(data), 48 + 144 * count) - 143, 144):
        offset, length, number = struct.unpack_from("<qqI", data, at + 8)
        if number > 0 and length > 0:
            name = data[at + 72:at + 144].decode("utf-16-le", "replace").split("\0", 1)[0] if style == 1 else ""
            out.append((number, offset, length, name.strip()))
    return out


def offer_refusal(disk, system, buses=(BUS_USB,)):
    """None when the disk may be offered, else the reason it may not."""
    if disk.number in system:
        return "holds the running Windows or what the computer starts from"
    if disk.bus not in buses:
        return "not a USB disk"
    if type(disk.size) is not int or disk.size <= 0:
        return "size unknown, or no card in the reader"
    if not disk.writable:
        return "write protected"
    if type(disk.arrival) is not int or disk.arrival <= 0:
        return "no connection time"
    return None


def _drives(api, path, number):
    """((name, size), ...) of what is on the disk, for the page."""
    try:
        parts = partitions(api, path)
    except (OSError, struct.error):
        return ()
    names = {}
    for volume in api.volume_paths():
        try:
            places = _places(api, volume)
            for disk, offset in places:
                if disk == number:
                    label, letter, _ = api.volume_words(volume)
                    names[offset] = " ".join(t for t in (letter, label) if t) if label else (
                        "Drive " + letter if letter else "")
        except (OSError, struct.error):
            continue
    return tuple((names.get(offset) or name or "Drive", length) for _, offset, length, name in parts)


def _look(api, buses):
    """[(path, Facts or None, reason it is not offered or None)]; raises DiskReadError."""
    system = system_disks(api)
    out = []
    for path in api.disk_paths():
        try:
            disk = facts(api, path)
        except OSError as e:
            out.append((path, None, "does not answer: %s" % e))
            continue
        out.append((path, disk, offer_refusal(disk, system, buses)))
    return out


def list_disks(api=None, *, buses=(BUS_USB,)):
    """The disks that may be offered, in disk-number order."""
    api = api or windows()
    try:
        seen = _look(api, buses)
    except (DiskReadError, OSError):
        return []
    good = sorted(((d.number, path, d) for path, d, reason in seen if reason is None), key=lambda x: x[0])
    return [Disk("PhysicalDrive%d" % number, d.arrival, d.size, d.name,
                 "ssd" if d.spins is False else "unknown", _drives(api, path, number))
            for number, path, d in good]


def find_disk(name, api=None, *, buses=(BUS_USB,)):
    """The disk with this name if it may be offered right now, else None."""
    if not valid_name(name):
        return None
    return next((d for d in list_disks(api, buses=buses) if d.bsd == name), None)


def describe(api=None):
    """One line per disk: what it is and why it is or is not offered."""
    api = api or windows()
    try:
        seen = _look(api, (BUS_USB,))
    except (DiskReadError, OSError) as e:
        return ["No disk is offered: %s" % e]
    out = []
    for path, d, reason in seen:
        if d is None:
            out.append("%s  %s" % (path, reason))
        else:
            out.append("PhysicalDrive%d  %s  %.1f GB  %s" % (
                d.number, d.name, d.size / 1e9, "offered" if reason is None else "not offered: " + reason))
    return out or ["Windows shows no disk at all."]


# --- the open disk ---

class DiskHandle:
    """The open disk, read and written at any position. Same face as engine.Handle."""

    def __init__(self, api, handle, log=None, chunk=engine.CHUNK):
        self._api, self._h, self._log = api, handle, log
        self._room = mmap.mmap(-1, chunk)       # whole memory pages: some disks take nothing else
        self._fresh = True                      # nothing written yet

    def size(self):
        return struct.unpack("<q", self._api.control(self._h, IOCTL_DISK_GET_LENGTH_INFO, b"", 8))[0]

    def is_device(self, path):
        """True when this handle is the disk that `path` names."""
        try:
            _, number, _ = struct.unpack("<III", self._api.control(self._h, IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 12))
        except (OSError, struct.error):
            return False
        return path == "\\\\.\\PhysicalDrive%d" % number

    def pread(self, n, offset):
        n = min(n, len(self._room))
        got = self._api.read(self._h, self._room, n, offset)
        return self._room[:got]

    def pwrite(self, data, offset):
        if self._fresh:
            self._fresh = False
            self._forget_the_drives()
        n = min(len(data), len(self._room))
        self._room[:n] = data[:n]
        return self._api.write(self._h, self._room, n, offset)

    def _forget_the_drives(self):
        """Have Windows drop the partition table, so that it does not look at drives that are being overwritten."""
        try:
            self._api.control(self._h, IOCTL_DISK_DELETE_DRIVE_LAYOUT)
        except OSError as e:                    # the drives are locked as well, so the writing goes on
            if self._log is not None:
                self._log("the partition table could not be dropped first: %s" % e)

    def flush(self):
        self._api.flush(self._h)

    def close(self):
        self._api.close(self._h)
        self._room.close()


# --- the short steps ---

def drive_script(number, size):
    """What diskpart is told: one empty drive named ERASED that Windows and a Mac can both use."""
    lines = ["select disk %d" % number, "clean"]
    if size > LARGEST_OLD_TABLE:
        lines.append("convert gpt")
    lines += ["create partition primary", "format fs=exfat label=ERASED quick", "assign noerr", "exit"]
    return "\n".join(lines) + "\n"


class WindowsSteps:
    """Windows' words, and the short steps on the disk with a given name.

    `unmount` locks every drive on the disk and keeps them locked: Windows lets
    nobody write over a drive that is in use. `mount` lets them go again.
    """
    OPENING = "Opening the disk"
    NOT_OPENED = "Windows did not open the disk. Nothing was erased."
    EJECT_BY_HAND = "Erased. Use Safely Remove Hardware before unplugging it."

    valid_name = staticmethod(valid_name)

    def __init__(self, api=None, log=None, *, buses=(BUS_USB,)):
        self._api = api or windows()
        self._log = log
        self._buses = buses
        self._locked = []

    @staticmethod
    def device(name):
        return "\\\\.\\PhysicalDrive%d" % _number(name)

    @staticmethod
    def unmount(name):
        return ["lock", name]

    @staticmethod
    def mount(name):
        return ["unlock", name]

    @staticmethod
    def make_drive(name):
        return ["format", name]

    @staticmethod
    def eject(name):
        return ["eject", name]

    def run(self, argv, timeout):
        """Run one step. Returns (0 or another number, one line about it); (None, line) when it took too long."""
        step = {"lock": self._lock, "unlock": self._unlock, "format": self._format, "eject": self._eject}.get(argv[0])
        if step is None or len(argv) != 2 or not valid_name(argv[1]):
            return 127, "not a step: %r" % (argv,)
        try:
            return step(_number(argv[1]), timeout)
        except subprocess.TimeoutExpired:
            return None, "no answer in %g s" % timeout
        except (OSError, struct.error) as e:
            return 1, str(e)

    def open_disk(self, path, should_stop=None):
        return DiskHandle(self._api, self._api.open(path, READ_WRITE), self._log)

    def _path(self, number):
        """The path under which Windows lists the disk with this number."""
        for path in self._api.disk_paths():
            try:
                if facts(self._api, path).number == number:
                    return path
            except OSError:
                continue
        raise OSError(errno.ENODEV, "PhysicalDrive%d is gone" % number)

    def _to_lock(self, number):
        """[(words for the log, path)] of every drive on the disk. A drive Windows lists is taken from that list: a
        disk can be one drive without any partition. The rest are partitions, some of them hidden."""
        out, seen = [], set()
        for volume in self._api.volume_paths():
            try:
                places = [offset for disk, offset in _places(self._api, volume) if disk == number]
            except (OSError, struct.error):
                continue
            if places:
                seen.update(places)
                out.append(("the drive at byte %d" % places[0], volume))
        for part, offset, _, _ in partitions(self._api, self._path(number)):
            if offset not in seen:
                out.append(("partition %d" % part, "\\\\.\\Harddisk%dPartition%d" % (number, part)))
        return out

    def _lock(self, number, timeout):
        self._let_go()
        for words, path in self._to_lock(number):
            try:
                h = self._api.open(path, READ_WRITE)
            except FileNotFoundError:
                continue                        # a reserved partition: there is no drive behind it
            except OSError as e:
                self._let_go()
                return 1, "%s cannot be opened: %s" % (words, e)
            self._locked.append(h)
            for left in range(LOCK_TRIES - 1, -1, -1):
                try:
                    self._api.control(h, FSCTL_LOCK_VOLUME)
                    break
                except OSError as e:
                    if left == 0:
                        self._let_go()
                        return 1, "%s is in use: %s" % (words, e)
                    self._api.sleep(LOCK_PAUSE)
            self._api.control(h, FSCTL_DISMOUNT_VOLUME)
        return 0, "%d drives locked" % len(self._locked)

    def _let_go(self):
        while self._locked:
            self._api.close(self._locked.pop())

    def _unlock(self, number, timeout):
        self._let_go()
        return 0, "drives unlocked"

    def _format(self, number, timeout):
        self._let_go()
        size = facts(self._api, self._path(number)).size
        tool = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "diskpart.exe")
        # The script goes in through a pipe: a file could be changed by another program before it is read.
        done = subprocess.run([tool], input=drive_script(number, size).encode("ascii"), stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        until = time.monotonic() + DRIVE_READY_SECONDS
        while True:                             # diskpart's own answer is in the computer's language: look at the disk
            if self._has_empty_drive(number):
                return 0, "one exFAT drive named ERASED"
            if time.monotonic() >= until:
                break
            self._api.sleep(1)
        said = done.stdout.decode("oem" if os.name == "nt" else "utf-8", "replace")
        return done.returncode or 1, " / ".join(line.strip() for line in said.splitlines() if line.strip())[-600:]

    def _has_empty_drive(self, number):
        for volume in self._api.volume_paths():
            try:
                if any(disk == number for disk, _ in _places(self._api, volume)):
                    label, _, system = self._api.volume_words(volume)
                    if label == "ERASED" and system.lower() == "exfat":
                        return True
            except (OSError, struct.error):
                continue
        return False

    def _eject(self, number, timeout):
        self._let_go()
        path = self._path(number)
        for left in range(EJECT_TRIES - 1, -1, -1):
            answer = self._api.eject(path)
            if answer is None:
                return 0, "ejected"
            if left:
                self._api.sleep(EJECT_PAUSE)
        return 1, answer


class AwakeWindows:
    """Keeps the computer from idle sleep while the thread that made it lives, or until terminate()."""
    CONTINUOUS, SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self):
        self._set(self.CONTINUOUS | self.SYSTEM_REQUIRED)

    def _set(self, flags):
        f = ctypes.WinDLL("kernel32").SetThreadExecutionState
        f.argtypes, f.restype = [ctypes.c_uint32], ctypes.c_uint32
        if not f(flags):
            raise OSError("SetThreadExecutionState was refused")

    def terminate(self):
        self._set(self.CONTINUOUS)

    def wait(self, timeout=None):
        pass


# --- Windows itself ---

class _Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


class _PropertyKey(ctypes.Structure):
    _fields_ = [("guid", _Guid), ("pid", ctypes.c_uint32)]


class _Overlapped(ctypes.Structure):
    _fields_ = [("internal", ctypes.c_void_p), ("internal_high", ctypes.c_void_p),
                ("offset", ctypes.c_uint32), ("offset_high", ctypes.c_uint32), ("event", ctypes.c_void_p)]


def _guid(text):
    import uuid
    return _Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


class RealWindows:
    """The calls into Windows. Everything that thinks is above; here it is only asked."""
    NO_HANDLE = ctypes.c_void_p(-1).value
    DISKS = "53f56307-b6bf-11d0-94f2-00a0c91efb8b"                      # GUID_DEVINTERFACE_DISK
    INSTANCE_ID = ("78c34fc8-104a-4aca-9ea4-524d52996e57", 256)         # DEVPKEY_Device_InstanceId
    LAST_ARRIVAL = ("83da6326-97a6-4088-9453-a1923f573b29", 102)        # DEVPKEY_Device_LastArrivalDate

    def __init__(self):
        p, u32, w = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_wchar_p
        k = self._k = ctypes.WinDLL("kernel32", use_last_error=True)
        c = self._c = ctypes.WinDLL("cfgmgr32")
        for f, result, takes in (
                (k.CreateFileW, p, [w, u32, u32, p, u32, u32, p]),
                (k.CloseHandle, ctypes.c_int, [p]),
                (k.DeviceIoControl, ctypes.c_int, [p, u32, p, u32, p, u32, p, p]),
                (k.ReadFile, ctypes.c_int, [p, p, u32, p, p]),
                (k.WriteFile, ctypes.c_int, [p, p, u32, p, p]),
                (k.FlushFileBuffers, ctypes.c_int, [p]),
                (k.FindFirstVolumeW, p, [p, u32]),
                (k.FindNextVolumeW, ctypes.c_int, [p, p, u32]),
                (k.FindVolumeClose, ctypes.c_int, [p]),
                (k.GetVolumeInformationW, ctypes.c_int, [w, p, u32, p, p, p, p, u32]),
                (k.GetVolumePathNamesForVolumeNameW, ctypes.c_int, [w, p, u32, p]),
                (k.GetSystemWindowsDirectoryW, u32, [p, u32]),
                (k.SetErrorMode, u32, [u32]),
                (c.CM_Get_Device_Interface_List_SizeW, u32, [p, p, w, u32]),
                (c.CM_Get_Device_Interface_ListW, u32, [p, w, p, u32, u32]),
                (c.CM_Get_Device_Interface_PropertyW, u32, [w, p, p, p, p, u32]),
                (c.CM_Locate_DevNodeW, u32, [p, w, u32]),
                (c.CM_Get_DevNode_PropertyW, u32, [u32, p, p, p, p, u32]),
                (c.CM_Get_Parent, u32, [p, u32, u32]),
                (c.CM_Request_Device_EjectW, u32, [u32, p, p, u32, u32])):
            f.restype, f.argtypes = result, takes
        k.SetErrorMode(1)                       # no "there is no disk in the drive" boxes

    @staticmethod
    def _fail(path=None):
        e = ctypes.WinError(ctypes.get_last_error())
        e.filename = path
        raise e

    def open(self, path, access=ASK):
        h = self._k.CreateFileW(path, access, 3, None, 3, 0, None)      # others may read and write too; must exist
        if h is None or h == self.NO_HANDLE:
            self._fail(path)
        return h

    def close(self, h):
        self._k.CloseHandle(h)

    def control(self, h, code, data=b"", room=0):
        given = ctypes.create_string_buffer(data, len(data)) if data else None
        out = ctypes.create_string_buffer(room) if room else None
        got = ctypes.c_uint32()
        if not self._k.DeviceIoControl(h, code, given, len(data), out, room, ctypes.byref(got), None):
            self._fail()
        return out.raw[:got.value] if room else b""

    def _move(self, f, h, room, n, offset):
        at = _Overlapped(None, None, offset & 0xFFFFFFFF, offset >> 32, None)
        done = ctypes.c_uint32()
        view = (ctypes.c_char * len(room)).from_buffer(room)
        try:
            if not f(h, ctypes.byref(view), n, ctypes.byref(done), ctypes.byref(at)):
                self._fail()
        finally:
            del view                            # else the room can never be closed
        return done.value

    def read(self, h, room, n, offset):
        return self._move(self._k.ReadFile, h, room, n, offset)

    def write(self, h, room, n, offset):
        return self._move(self._k.WriteFile, h, room, n, offset)

    def flush(self, h):
        if not self._k.FlushFileBuffers(h):
            self._fail()

    def sleep(self, seconds):
        time.sleep(seconds)

    def disk_paths(self):
        guid, n = _guid(self.DISKS), ctypes.c_uint32()
        for _ in range(5):                      # a disk may come between the two calls
            if self._c.CM_Get_Device_Interface_List_SizeW(ctypes.byref(n), ctypes.byref(guid), None, 0):
                break
            names = ctypes.create_unicode_buffer(n.value)
            if self._c.CM_Get_Device_Interface_ListW(ctypes.byref(guid), None, names, n.value, 0) == 0:
                return [t for t in names[:].split("\0") if t]
        raise DiskReadError("Windows did not list its disks")

    def _property(self, ask, of, key):
        prop = _PropertyKey(_guid(key[0]), key[1])
        kind, size, out = ctypes.c_uint32(), ctypes.c_uint32(1024), ctypes.create_string_buffer(1024)
        if ask(of, ctypes.byref(prop), ctypes.byref(kind), out, ctypes.byref(size), 0):
            return None
        return out.raw[:size.value]

    def _node(self, path):
        name = self._property(self._c.CM_Get_Device_Interface_PropertyW, path, self.INSTANCE_ID)
        node = ctypes.c_uint32()
        if name is None or self._c.CM_Locate_DevNodeW(ctypes.byref(node), name.decode("utf-16-le").rstrip("\0"), 0):
            return None
        return node.value

    def arrival(self, path):
        node = self._node(path)
        when = None if node is None else self._property(self._c.CM_Get_DevNode_PropertyW, node, self.LAST_ARRIVAL)
        return struct.unpack("<Q", when)[0] // 10000 if when and len(when) == 8 else None

    def eject(self, path):
        """Ask Windows to eject the device the disk is in. None when it did, else why not."""
        node, parent = self._node(path), ctypes.c_uint32()
        if node is None or self._c.CM_Get_Parent(ctypes.byref(parent), node, 0):
            return "the device is not known"
        veto, who = ctypes.c_uint32(), ctypes.create_unicode_buffer(260)
        answer = self._c.CM_Request_Device_EjectW(parent.value, ctypes.byref(veto), who, 260, 0)
        if answer == 0 and veto.value == 0:
            return None
        return "Windows did not eject it (%d, %d, %s)" % (answer, veto.value, who.value)

    def volume_paths(self):
        name = ctypes.create_unicode_buffer(260)
        h = self._k.FindFirstVolumeW(name, 260)
        if h is None or h == self.NO_HANDLE:
            return []
        out = []
        try:
            while True:
                out.append(name.value.rstrip("\\"))     # with a backslash it would be the top folder
                if not self._k.FindNextVolumeW(h, name, 260):
                    return out
        finally:
            self._k.FindVolumeClose(h)

    def volume_words(self, path):
        """(label, "E:" or "", file system) of a drive; empty texts when it has none."""
        label, system = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261)
        if not self._k.GetVolumeInformationW(path + "\\", label, 261, None, None, None, system, 261):
            label.value = system.value = ""
        letters, n = ctypes.create_unicode_buffer(1024), ctypes.c_uint32()
        letter = ""
        if self._k.GetVolumePathNamesForVolumeNameW(path + "\\", letters, 1024, ctypes.byref(n)):
            letter = letters.value.rstrip("\\")
        return label.value, letter, system.value

    def windows_drive(self):
        folder = ctypes.create_unicode_buffer(261)
        if not self._k.GetSystemWindowsDirectoryW(folder, 261) or folder.value[1:2] != ":":
            raise DiskReadError("Windows did not say where it is")
        return folder.value[:2]

    def system_partition(self):
        """The partition this computer started from, as Windows noted it at the start."""
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\Setup") as key:
                name = winreg.QueryValueEx(key, "SystemPartition")[0]
        except OSError as e:
            raise DiskReadError("Windows did not say what the computer starts from: %s" % e)
        return r"\\?\GLOBALROOT" + str(name)


_windows = None


def windows():
    global _windows
    if _windows is None:
        _windows = RealWindows()
    return _windows


if __name__ == "__main__":
    print("\n".join(describe()))
    sys.exit(0)
