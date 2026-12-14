"""Recorded answers of the Mac's read-only disk commands, and builders that vary them.

The recording (tests/recorded/mac_with_usb_ssd.json) was taken on one Mac on
14 Dec 2026 with a 500 GB USB SSD attached as disk4. Serial numbers and the
machine's own UUIDs were stripped or replaced; the UUIDs left are Apple's standard
partition-type ids. Everything else a test needs is built from it.
"""
import copy
import json
import os

from eraser import macdisks

LIST_ALL = "diskutil list -plist"
LIST_EXT = "diskutil list -plist external physical"
IOREG = "ioreg -a -r -c IOBlockStorageDevice -l"
ROOT = "diskutil info -plist /"
DATA = "diskutil info -plist /System/Volumes/Data"

USB_SSD = "disk4"
USB_SSD_REG_ID = 4295956384
USB_SSD_SIZE = 500107862016

GONE = object()          # "this key is missing from the answer"

with open(os.path.join(os.path.dirname(__file__), "recorded", "mac_with_usb_ssd.json")) as _f:
    _RECORDED = json.load(_f)


def info_cmd(target):
    return "diskutil info -plist " + target


def mac_with_usb_ssd():
    return copy.deepcopy(_RECORDED)


def mac_alone():
    answers = mac_with_usb_ssd()
    remove_disk(answers, USB_SSD)
    return answers


def fake_run(answers, calls=None):
    """A stand-in for macdisks.run_plist that answers from a dict keyed by the command line."""
    def run(argv):
        key = " ".join(argv)
        if calls is not None:
            calls.append(key)
        if key not in answers:
            raise macdisks.DiskReadError("no answer recorded for: " + key)
        answer = answers[key]
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)
    return run


def remove_disk(answers, bsd):
    for key in (LIST_ALL, LIST_EXT):
        listing = answers[key]
        listing["AllDisks"] = [d for d in listing["AllDisks"] if d != bsd and not d.startswith(bsd + "s")]
        listing["WholeDisks"] = [d for d in listing["WholeDisks"] if d != bsd]
        listing["AllDisksAndPartitions"] = [e for e in listing["AllDisksAndPartitions"]
                                            if e["DeviceIdentifier"] != bsd]
    answers.pop(info_cmd(bsd), None)
    answers[IOREG] = [root for root in answers[IOREG] if not _has_bsd(root, bsd)]


def _has_bsd(node, bsd):
    if node.get("BSD Name") == bsd:
        return True
    return any(_has_bsd(c, bsd) for c in node.get("IORegistryEntryChildren", []))


def set_info(answers, bsd, **changes):
    info = answers[info_cmd(bsd)]
    for key, value in changes.items():
        if value is GONE:
            info.pop(key, None)
        else:
            info[key] = value


def add_disk(answers, bsd, *, reg_id, size, vendor="Cablet", product="USB 3.1",
             medium="Solid State", location="External", partitions=(), apfs=None,
             external=True):
    """Attach one more disk, modelled on the recorded USB SSD.

    partitions: (content, volume name, size) for each drive on it.
    apfs: (container bsd, [(volume name, bytes in use), ...]) for a Mac-formatted disk; the
          container's store is the LAST partition given.
    external=False keeps it out of the "external physical" list.
    """
    parts = []
    for i, (content, volname, psize) in enumerate(partitions, 1):
        part = {"Content": content, "DeviceIdentifier": "%ss%d" % (bsd, i), "Size": psize}
        if volname:
            part["VolumeName"] = volname
        parts.append(part)
    entry = {"Content": "GUID_partition_scheme" if parts else "", "DeviceIdentifier": bsd,
             "OSInternal": False, "Size": size}
    if parts:
        entry["Partitions"] = parts
    keys = (LIST_ALL, LIST_EXT) if external else (LIST_ALL,)
    for key in keys:
        listing = answers[key]
        listing["AllDisks"] += [bsd] + [p["DeviceIdentifier"] for p in parts]
        listing["WholeDisks"].append(bsd)
        listing["AllDisksAndPartitions"].append(copy.deepcopy(entry))

    info = copy.deepcopy(_RECORDED[info_cmd(USB_SSD)])
    info.update({"DeviceIdentifier": bsd, "DeviceNode": "/dev/" + bsd, "ParentWholeDisk": bsd,
                 "Size": size, "TotalSize": size, "IOKitSize": size,
                 "MediaName": product or "", "IORegistryEntryName": ("%s %s Media" % (vendor, product)).strip(),
                 "SolidState": medium == "Solid State"})
    answers[info_cmd(bsd)] = info

    root = copy.deepcopy(next(r for r in _RECORDED[IOREG] if _has_bsd(r, USB_SSD)))
    root["IORegistryEntryID"] = reg_id - 3
    chars = {"Product Revision Level": "1.00"}
    if vendor is not None:
        chars["Vendor Name"] = vendor
    if product is not None:
        chars["Product Name"] = product
    if medium is not None:
        chars["Medium Type"] = medium
    root["Device Characteristics"] = chars
    root["Protocol Characteristics"]["Physical Interconnect Location"] = location
    driver = root["IORegistryEntryChildren"][0]
    driver["IORegistryEntryID"] = reg_id - 2
    media = driver["IORegistryEntryChildren"][0]
    media.update({"IORegistryEntryID": reg_id, "BSD Name": bsd, "Size": size,
                  "IORegistryEntryName": info["IORegistryEntryName"]})
    media.pop("IORegistryEntryChildren", None)
    if apfs:
        container, volumes = apfs
        store = parts[-1]
        listing = answers[LIST_ALL]
        listing["AllDisks"] += [container] + ["%ss%d" % (container, i) for i in range(1, len(volumes) + 1)]
        listing["WholeDisks"].append(container)
        listing["AllDisksAndPartitions"].append({
            "APFSPhysicalStores": [{"DeviceIdentifier": store["DeviceIdentifier"]}],
            "APFSVolumes": [{"DeviceIdentifier": "%ss%d" % (container, i), "VolumeName": name,
                             "CapacityInUse": used, "Size": store["Size"], "OSInternal": False}
                            for i, (name, used) in enumerate(volumes, 1)],
            "Content": "Apple_APFS_Container", "DeviceIdentifier": container,
            "OSInternal": False, "Partitions": [], "Size": store["Size"]})
        media["IORegistryEntryChildren"] = [{
            "IOObjectClass": "IOGUIDPartitionScheme", "IORegistryEntryID": reg_id + 1,
            "IORegistryEntryName": "IOGUIDPartitionScheme",
            "IORegistryEntryChildren": [{
                "IOObjectClass": "IOMedia", "IORegistryEntryID": reg_id + 2,
                "IORegistryEntryName": "Container", "BSD Name": store["DeviceIdentifier"],
                "Whole": False, "Size": store["Size"],
                "IORegistryEntryChildren": [{
                    "IOObjectClass": "AppleAPFSContainerScheme", "IORegistryEntryID": reg_id + 3,
                    "IORegistryEntryName": "AppleAPFSContainerScheme", "Statistics": {"Bytes (Write)": 0, "Errors (Write)": 0},
                    "IORegistryEntryChildren": [{
                        "IOObjectClass": "AppleAPFSMedia", "IORegistryEntryID": reg_id + 4,
                        "IORegistryEntryName": "AppleAPFSMedia", "BSD Name": container,
                        "Whole": True, "Size": store["Size"]}]}]}]}]
    answers[IOREG].append(root)
    return answers
