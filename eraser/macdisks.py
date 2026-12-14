"""What the Mac says about its disks. This module runs read-only commands only.

A disk is offered for erasing only when every check in offer_refusal passes.
Anything missing, unreadable or of the wrong type means "not offered".
"""
import plistlib
import re
import subprocess
from dataclasses import dataclass
from typing import Optional

DISK_NAME = re.compile(r"\Adisk[0-9]+\Z")
_WHOLE_PREFIX = re.compile(r"disk[0-9]+")

REQUIRED_FACTS = (
    ("WholeDisk", True),
    ("Internal", False),
    ("OSInternalMedia", False),
    ("VirtualOrPhysical", "Physical"),
    ("SystemImage", False),
    ("WritableMedia", True),
)
SYSTEM_PATHS = ("/", "/System/Volumes/Data")
_MISSING = object()


class DiskReadError(Exception):
    """A read-only disk command failed or gave an answer that cannot be read."""


@dataclass(frozen=True)
class Disk:
    bsd: str            # "disk4"
    reg_id: int         # registry id of this connection; changes on every re-plug
    size: int           # bytes
    name: str           # maker and model
    medium: str         # "ssd", "hdd" or "unknown"
    volumes: tuple      # ((name, bytes), ...) the drives on it


@dataclass(frozen=True)
class RegEntry:
    reg_id: object
    size: object
    device: dict        # "Device Characteristics" of the storage device it hangs under
    protocol: dict      # "Protocol Characteristics" of that device
    synthesized: bool   # True for a whole disk that lives inside another whole disk


def valid_name(bsd):
    return isinstance(bsd, str) and DISK_NAME.match(bsd) is not None


def run_plist(argv):
    try:
        done = subprocess.run(argv, capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError) as e:
        raise DiskReadError("%s: %s" % (argv[0], e))
    if done.returncode != 0:
        raise DiskReadError("%s exited with %d" % (" ".join(argv), done.returncode))
    if not done.stdout.strip():
        return []
    try:
        return plistlib.loads(done.stdout)
    except Exception as e:
        raise DiskReadError("unreadable answer from %s: %s" % (argv[0], e))


def registry(run=run_plist):
    """Every whole disk in the I/O registry, by disk name."""
    tree = run(["ioreg", "-a", "-r", "-c", "IOBlockStorageDevice", "-l"])
    found = {}
    for root in tree if isinstance(tree, list) else []:
        if isinstance(root, dict):
            _walk(root, _dict(root.get("Device Characteristics")),
                  _dict(root.get("Protocol Characteristics")), False, found)
    return found


def _walk(node, device, protocol, inside_whole, found):
    bsd = node.get("BSD Name")
    if isinstance(bsd, str) and node.get("Whole") is True:
        found.setdefault(bsd, RegEntry(node.get("IORegistryEntryID"), node.get("Size"),
                                       device, protocol, inside_whole))
        inside_whole = True
    for child in node.get("IORegistryEntryChildren") or []:
        if isinstance(child, dict):
            _walk(child, device, protocol, inside_whole, found)


def system_disks(run=run_plist):
    """The whole disks behind the running system. Raises if that cannot be worked out."""
    disks = set()
    for path in SYSTEM_PATHS:
        info = run(["diskutil", "info", "-plist", path])
        if not isinstance(info, dict):
            raise DiskReadError("no facts for " + path)
        names = [info.get("ParentWholeDisk")]
        names += [s.get("APFSPhysicalStore") for s in info.get("APFSPhysicalStores") or []
                  if isinstance(s, dict)]
        wholes = {m.group(0) for m in (_WHOLE_PREFIX.match(n) for n in names if isinstance(n, str)) if m}
        if not wholes:
            raise DiskReadError("cannot tell which disk holds " + path)
        disks |= wholes
    return disks


def offer_refusal(bsd, info, reg, listed, system):
    """None when the disk may be offered, else the reason it may not."""
    if not valid_name(bsd):
        return "not a whole-disk name"
    if bsd not in listed:
        return "not in the external physical list"
    if bsd in system:
        return "holds the running system"
    if not isinstance(info, dict) or info.get("DeviceIdentifier") != bsd:
        return "no facts for this disk"
    for key, wanted in REQUIRED_FACTS:
        got = info.get(key, _MISSING)
        if got is _MISSING or type(got) is not type(wanted) or got != wanted:
            return "%s is not %r" % (key, wanted)
    if reg is None:
        return "not in the registry"
    if reg.synthesized:
        return "a container inside another disk"
    if reg.protocol.get("Physical Interconnect Location") != "External":
        return "the registry does not call it external"
    size = info.get("Size")
    if type(size) is not int or size <= 0 or reg.size != size:
        return "size unknown or inconsistent"
    if type(reg.reg_id) is not int:
        return "no registry id"
    return None


def list_disks(run=run_plist):
    """The disks that may be offered, in disk-number order."""
    try:
        external = run(["diskutil", "list", "-plist", "external", "physical"])
        listing = run(["diskutil", "list", "-plist"])
        reg = registry(run)
        system = system_disks(run)
    except DiskReadError:
        return []
    names = {n for n in _dict(external).get("WholeDisks") or [] if valid_name(n)}
    disks = []
    for bsd in sorted(names, key=lambda n: int(n[4:])):
        try:
            info = run(["diskutil", "info", "-plist", bsd])
        except DiskReadError:
            continue
        entry = reg.get(bsd)
        if offer_refusal(bsd, info, entry, names, system) is None:
            disks.append(Disk(bsd, entry.reg_id, info["Size"], _name(info, entry),
                              _medium(entry), _volumes(bsd, _dict(listing))))
    return disks


def find_disk(bsd, run=run_plist):
    """The disk with this name if it may be offered right now, else None."""
    if not valid_name(bsd):
        return None
    for disk in list_disks(run):
        if disk.bsd == bsd:
            return disk
    return None


def _dict(value):
    return value if isinstance(value, dict) else {}


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _int(value):
    return value if type(value) is int else 0


def _medium(entry):
    return {"Rotational": "hdd", "Solid State": "ssd"}.get(entry.device.get("Medium Type"), "unknown")


def _name(info, entry):
    name = " ".join(p for p in (_text(entry.device.get("Vendor Name")),
                                _text(entry.device.get("Product Name"))) if p)
    return name or _text(info.get("MediaName")) or "External disk"


def _volumes(bsd, listing):
    entries = [e for e in listing.get("AllDisksAndPartitions") or [] if isinstance(e, dict)]
    mine = next((e for e in entries if e.get("DeviceIdentifier") == bsd), None)
    if mine is None:
        return ()
    part_name = re.compile(re.escape(bsd) + r"s[0-9]+\Z")
    containers = {}
    for e in entries:
        for store in e.get("APFSPhysicalStores") or []:
            sid = _dict(store).get("DeviceIdentifier")
            if isinstance(sid, str) and part_name.match(sid):
                containers[sid] = e
    partitions = [p for p in mine.get("Partitions") or [] if isinstance(p, dict)]
    if not partitions and _text(mine.get("VolumeName")):
        return ((_text(mine.get("VolumeName")), _int(mine.get("Size"))),)
    out = []
    for p in partitions:
        container = containers.get(p.get("DeviceIdentifier"))
        if container is not None:
            for v in container.get("APFSVolumes") or []:
                v = _dict(v)
                out.append((_text(v.get("VolumeName")) or "Mac volume",
                            _int(v.get("CapacityInUse", v.get("Size")))))
            continue
        name = _text(p.get("VolumeName")) or _text(p.get("Content")).replace("_", " ") or "Drive"
        out.append((name, _int(p.get("Size"))))
    return tuple(out)
