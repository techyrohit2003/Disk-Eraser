# Disk Eraser — design

14 Dec 2026. The written form of what was agreed with the owner.

## What it is for

The owner connects an external SSD or hard disk to this Mac, opens one page, presses
**Delete all data**, confirms once, and the whole disk is overwritten so the old data
cannot be read back. When it finishes, the disk is an empty drive that works on Mac
and Windows.

The owner said: a page on this Mac; connect the disk; press delete; the data is erased
completely; SSD and hard disk both.

Assumed, and told to the owner: one person uses it, on this Mac; the Mac's own disk must never
be touchable; one confirm before an erase starts.

## What it does not do

- It never shows or erases the Mac's own disk, a disk image, or a network drive.
- It erases whole disks only, never one drive (partition) of a disk.
- No history page, no two erases at once, no access from another computer.

## How an erase runs

Changed on 14 Dec 2026 after the first real erase; the reason is in "Why the tool
writes by itself" below. The change brought one Touch ID or password per erase and a
longer run (the check, step 5); the owner was told and has run it that way.

| # | Step | How | When |
|---|---|---|---|
| 1 | Unmount | `diskutil unmountDisk <disk>` | always |
| 2 | Ask the Mac for the disk | `/usr/libexec/authopen` opens `/dev/r<disk>` and hands it to the tool; the Mac shows its own Touch ID or password box | always |
| 3 | Write random data | the tool writes over every byte | SSD, or type unknown |
| 4 | Write zeros | the tool writes over every byte | always |
| 5 | Check | the tool reads every byte back; every one must be zero | always |
| 6 | Make empty drive | `diskutil eraseDisk ExFAT ERASED GPT <disk>` | always |
| 7 | Eject | `diskutil eject <disk>` | always |

- **SSD (or unknown type): two full passes.** An SSD sometimes writes new data to a
  different place than the old data; the second pass cycles those spare places.
- **Hard disk: one full pass of zeros.** A hard disk writes new data exactly over the
  old. The tool treats a disk as a hard disk only when the Mac reports its medium as
  `Rotational`. Any other external disk, a pen drive for example, gets the two passes.
- Step 1 is not forced. If the disk is in use, the erase does not start and the page
  says to close what is using it.
- If an erase ends before a single byte was written (the disk is in use, permission
  is not given, Stop in time), the tool mounts the disk's drives again
  (`diskutil mountDisk`), so that the disk does not just vanish from Finder. It does
  not do so once a byte may have been written.
- Before the first write the tool sends the disk its flush command once. A disk that
  refuses that command is erased without it, and the log says so; a flush that fails
  later fails the pass.
- **One Touch ID or password per erase.** The tool never runs as the administrator.
  The Mac opens that one disk and hands the open disk to the tool. If permission is
  not given, nothing is erased.
- If step 3 or 4 fails, the job stops there and the page says so.
- If step 5 finds a byte that is not zero, the page says the check failed and that
  the disk may be faulty.
- If step 6 or 7 fails, the data is already gone. The page says "Erased" and adds
  that the empty drive could not be made, or that the disk should be ejected by hand.
- The `diskutil` steps are short. Each has a time limit. A step that gave no answer in
  that time is tried once more; steps 6 and 7 also when the first try failed. Every
  try has its own same-disk check just before it.
- The Mac is kept awake while a job runs (`caffeinate`). A closed lid still sleeps it.

### Why the tool writes by itself

The first design let `diskutil` do the two passes, with no password. On 14 Dec 2026
the first real pass on the 500 GB SSD stopped for good at 91.6%. On macOS 27.0.1
`diskutil` hands the work to a system service, `storagekitd`. The Mac counts that
service as idle while it erases, and shut it in the middle of the pass to free memory
(kernel log, 12:36:06: "memorystatus: killing (idle) storagekitd ... due to
idle-exit"). `diskutil` then waits for ever and reports nothing. A tool built on that
can hang at any minute of a long pass. So the long steps are done by the tool's own
code, on a disk the Mac has opened for it, and `diskutil` is kept for the three short
steps.

Measured on 14 Dec 2026 with a 500 GB NVMe SSD in a USB 3.1 case: 220 to 340 MB a
second, about 30 minutes a pass; with the check about an hour and a half in all. A
hard disk is slower; a 1 TB one needs about 4 to 6 hours with the check.

Honest limit: an SSD keeps a small hidden spare area that no computer can address.
After two passes only a chip-level lab could try to read anything from it.

## Which disks are offered

A disk is offered only if **all** of these hold. Anything missing or unreadable means
"not offered".

1. `diskutil list -plist external physical` lists it as a whole disk.
2. `diskutil info -plist` says: `WholeDisk` true, `Internal` false, `OSInternalMedia`
   false, `VirtualOrPhysical` = `Physical`, `SystemImage` false, `WritableMedia` true.
3. The I/O registry agrees: its storage device has `Physical Interconnect Location` =
   `External`.
4. It is not a disk that holds the running system. The whole disks behind `/` and
   `/System/Volumes/Data` are worked out at every check and are never offered.

## Knowing it is still the same disk

- Each connected disk has a registry id that changes every time it is plugged in.
- The page sends that id and the disk's size with the erase request.
- Before **every try of every** command of a job the tool reads the disk again and
  compares the disk name (`disk4`), the id and the size. Any difference stops the job
  before the command runs. A command is never run on a disk that did not pass the
  check just before: while a try hangs, the name can come to mean another disk. A
  disk that cannot be seen at that moment gets one more look after a short pause.
- Right after the Mac has opened the disk, and before the first byte is written, the
  tool checks three more things: the open disk is that same device, the size the open
  disk itself reports is the size on the page, and the id has still not changed.

## The page

One page, English, plain: white, system font, grey borders, one red button. No dark
mode, nothing sticky.

- **No disk:** "Connect an external disk."
- **A disk:** a card with its name (maker and model), size, "SSD" or "Hard disk", the
  drives on it by name and size, and the button **Delete all data**.
- **Confirm:** "Erase Cablet USB 3.1 (500 GB)? Everything on it will be gone for
  good." Buttons **Erase forever** and **Cancel**.
- **Running:** the step ("Step 1 of 4 · Writing random data"), a bar with per cent,
  time left, "Keep the disk connected and the lid open", and **Stop**. The page counts
  four steps for an SSD (random data, zeros, check, empty drive), three for a hard
  disk. While the Mac asks, the page says "Waiting for Touch ID or password".
- **Done:** "Erased. You can unplug it." It stays on the page until another disk is
  chosen.
- **Failed or stopped:** the reason in one sentence, and that the disk may be partly
  overwritten and needs a full erase.
- **Opened again later:** an erase takes an hour or more and the page may be closed
  long before it ends. The tool keeps the last erase in a small file. Opened again
  within a day, the page shows that erase with its result and the time, for example
  "500.1 GB · 14 Dec, 3:20 PM" and "Erased. You can unplug it." If the tool itself
  ended in the middle of an erase (the Mac restarted or lost power), the page says
  "The erase was cut off before it finished. The disk may be partly overwritten and
  needs a full erase."

Progress comes from the tool's own count of the bytes it has written or read in the
step, against the disk's size. Time left uses the speed of the last 30 seconds and
covers the whole erase: the rest of this step and the long steps still to come. The
card of a running erase is made once and only filled in again, so that a press on
**Stop** is never lost between two numbers.

## How it starts and stops

- A **Disk Eraser** icon on the Desktop. Double-click: it starts the tool if it is not
  running and opens `http://127.0.0.1:8642`.
- The tool stops by itself 10 minutes after the page was last open, unless a job is
  running. "Open" means that the page's own requests arrive (they carry the token);
  the icon's look every few seconds whether the tool is up does not count.
- The tool reads its page once, at the start. `make-app.sh` builds nothing while an
  erase runs and stops an idle running tool before it replaces the app, so the next
  double-click always runs the new code.
- The icon stays in the Dock while the tool runs and leaves when the tool has stopped.
  It stays so that the Mac's permission boxes carry the name Disk Eraser.
- A page left open from an earlier start reloads itself when the tool is started
  again; a request from an old page is answered "This page is out of date. Reload it."

## Keeping other things out

- It listens on `127.0.0.1` only.
- Every request must name this address as its host (`127.0.0.1:8642` or
  `localhost:8642`).
- An erase or stop request must carry a token that is made new at each start and is
  written into the page. If the browser sends an `Origin`, it must be the page's own.
  This keeps other web sites out: they cannot read the page. It does not keep out
  another program run by the signed-in user, which can read the page as a browser
  does. What such a program still cannot pass is the Mac's own Touch ID or password
  box: by the Mac's rule for this right (`sys.openfile.`, "shared: false") one
  approval is not reused by another program, so the box comes up for every erase.
- One job at a time. A second erase request while one runs is refused.

## Windows

Added on 15 Dec 2026. The page, the two passes, the check, the same-disk checks, the
messages and the kept result are the same code as on the Mac. What is different:

- **Which disks are offered.** Only disks on the USB bus, writable, with a known size,
  and never the disk Windows runs from or the one the computer starts from. If one of
  those two cannot be worked out, nothing is offered. A disk in a Thunderbolt or eSATA
  case is not offered: Windows does not say reliably whether such a disk is inside or
  outside the computer.
- **The id of a connection** is the time Windows notes when a disk is connected
  (`DEVPKEY_Device_LastArrivalDate`). It is new on every re-plug.
- **Permission.** Windows lets only an administrator write to a whole disk. The tool
  itself is never one. For each erase it has Windows start a helper
  (`eraser/winerase.py`) as administrator, and Windows asks with its own Yes/No box.
  The helper is started for one disk (name, id, size), looks for itself whether that
  disk may be offered, runs the erase job, reports over `127.0.0.1` with a key that is
  new each time, and ends. The tool can only tell it "go" and "stop". When the tool is
  gone, the helper stops the erase.
- **Taking the disk from Windows.** Every drive on the disk is locked and stays locked
  while the tool writes. A drive that is in use cannot be locked; then nothing is
  erased and the page says that the disk is in use.
- **Always two passes.** Windows does not say reliably whether a disk in a USB case is
  a hard disk. The page says "SSD" when Windows is sure of that, else nothing.
- **The empty drive** is made with `diskpart` (exFAT, named ERASED). Up to 2 TB the disk
  gets the older kind of partition table, which every computer reads. `diskpart` answers
  in the computer's language, so the tool looks at the disk to see whether it worked.
- **Eject.** Windows is asked to eject the device. When it refuses, the page says "Erased.
  Use Safely Remove Hardware before unplugging it."
- **Where it lives.** `make-app.cmd` puts a copy into `%LOCALAPPDATA%\Disk Eraser\app`,
  the logs go to `logs` beside it, and an icon goes on the Desktop.

## Parts

All Python 3 standard library, run with `/usr/bin/python3` on a Mac and with Python 3.9
or newer on Windows.

| File | What it does |
|---|---|
| `eraser/macdisks.py` | Reads `diskutil` and the I/O registry. Returns the disks, whether each may be offered, medium type, registry id. |
| `eraser/engine.py` | Gets the open disk from the Mac, writes a pass over it, reads it back. Knows nothing about which disk; it works on the handle it is given. |
| `eraser/job.py` | One erase job: the steps, the same-disk checks, progress, stop, result. Takes the disk opener and the command runner as parameters so tests can replace them. |
| `eraser/server.py` | The local web server: page, state, erase, stop. Host, token and origin checks. Idle stop. Keeps the last erase. |
| `eraser/page.html` | The page. |
| `start.sh`, `make-app.sh` | Mac: start the tool and open the page; build the Desktop icon. |
| `eraser/windisks.py` | Windows: the disks and which may be offered, the open disk, the short steps (lock, empty drive, eject). |
| `eraser/winerase.py` | Windows: the erase job in a helper that runs as administrator, and the tool's side of it. |
| `eraser/winstart.py`, `eraser/winsetup.py`, `make-app.cmd` | Windows: start the tool and open the page; install it with its Desktop icon. |
| `.github/workflows/windows.yml` | Runs the tests on GitHub's Windows computers. |
| `tests/` | See below. |

A log line per job event goes to `disk-eraser.log`, and the last erase to
`last-erase.json`: in `var/` in this folder when the tool is started from here, in
`~/Library/Logs/Disk Eraser/` when it is started from the app.

## Tests

- **Which disks are offered:** recorded answers for the Mac's own disk, this USB SSD,
  a hard disk, a disk image, an external startup disk, and answers with a key
  missing. Only the right ones pass.
- **Same-disk check:** a changed id, size or name stops the job before any command,
  also when the disk changes between the first and the second try of a command.
- **The engine, on plain files:** every byte overwritten, the random pass really
  random, the check finds one wrong byte anywhere, Stop, a write that fails.
- **The job, with a file as the disk and a pretend command runner:** SSD path, hard
  disk path (no random pass), a failure at each step, Stop, disk unplugged, disk in
  use, permission not given, a disk that does not keep what was written.
- **The server:** wrong host, missing token, wrong origin, stale disk id, second
  erase while one runs; each is refused.
- **Real steps on a disk image:** a 64 MB image with a marker file is erased by the
  real steps (the test opens the image's device itself, where the tool would ask the
  Mac); the image file is then read to show the marker is gone and an exFAT drive
  named ERASED is there. The image is also read right before the format step, to show
  that every byte was zero by then: the Mac's format step blanks an image by itself
  and would hide a miss. More images: one whose size is not a whole number of
  chunks, one with no partition table, and a refusal, after which the drive is
  mounted again with its data. Only these tests may point the job at an image.
- **The Mac's own box, by hand:** the same on an image, but opened through `authopen`
  for real. It asks for Touch ID or the password, so it runs only when started with
  `DISK_ERASER_ASK_THE_MAC=1`.
- **The page, in headless Chrome:** every state, a drive name holding HTML shown as
  text, a press on Stop that spans a redraw, an open page keeping the tool running.
- **The app builder:** `make-app.sh` is run for real into a pretend home folder on a
  spare port: it builds the app, replaces only its own, builds nothing during an
  erase, stops an idle tool, and leaves another program on the port alone.
- **On a real Windows** (GitHub's test computers, Windows Server 2022 and 2025): the real
  steps on virtual disks the tests make themselves: an old Windows disk with hidden
  partitions, a disk without any partition, one that is a single drive without a
  partition table, a file kept open, Stop before the first byte, a re-plug, and the
  whole way through the administrator helper. `make-app.cmd` and the icon are run for
  real into a pretend home folder. Those computers have no USB disk and do not show the
  Yes/No box: both are still unproven, and so are Windows 10 and 11.
- **On a real disk, started by the owner (14 Dec 2026, a 500 GB SSD in a USB case):**
  - The Mac's box was cancelled once: the page said "The Mac did not give permission.
    Nothing was erased." and the disk was mounted again.
  - With Touch ID given, the Mac handed the disk over in two seconds and the tool
    wrote at more than 400 MB/s. No other permission box was needed.
  - After two and a half minutes, at about 13%, the USB case dropped its link. The
    tool ended with "Failed while writing random data. The disk may be partly
    overwritten and needs a full erase."
  - The next run, on the same disk and case, completed in 49 minutes: random data
    19 min 27 s (429 MB/s), zeros 18 min 01 s (463 MB/s), the read-back check
    11 min 18 s (738 MB/s). The USB case accepted the flush command. The empty drive
    was made, the Mac mounted it, and the tool ejected it: "Erased. You can unplug it."
  - Later the same day a second disk, a 512 GB SSD in the same case, completed in 55
    minutes.
  - Still unproven on real hardware: a hard disk, a pen drive, another Mac or macOS
    version.
