# Disk Eraser

Erases an external SSD or hard disk completely, from one page on your Mac: connect the
disk, press **Delete all data**, confirm, give Touch ID once.

**Erased data cannot be brought back.** Read "Status" and "Honest limits" before you
use it on a disk that matters.

## Set up

In Terminal:

```sh
# 1. Once per Mac: Apple's Command Line Tools (they bring git and /usr/bin/python3)
xcode-select --install

# 2. Get the code
git clone https://github.com/techyrohit2003/Disk-Eraser.git
cd Disk-Eraser

# 3. Build the app: ~/Applications/Disk Eraser.app and a "Disk Eraser" link on the Desktop
./make-app.sh
```

Nothing else is installed: the tool uses only Python's standard library and the Mac's
own commands. Your account must be an administrator of the Mac.

## Use it

1. Connect the disk.
2. Double-click **Disk Eraser** on the Desktop. From Terminal: `open ~/Applications/"Disk Eraser.app"`
3. On the page press **Delete all data**, then **Erase forever**.
4. macOS shows its own Touch ID or password box (it may carry the name `authopen`, the
   Mac's helper that opens the disk). Give Touch ID or the password. Cancel erases nothing.
5. Keep the disk connected and the lid open until the page says
   "Erased. You can unplug it." The disk is then one empty drive for Mac and Windows.

- If macOS says "The disk you attached was not readable by this computer", press **Ignore**.
- If the page was closed in the meantime, open Disk Eraser again: for a day it shows how
  the last erase ended.
- The tool stops by itself ten minutes after its page was closed, unless an erase is running.

## More commands

```sh
# Run it without building the app (page: http://127.0.0.1:8642, log in var/)
./start.sh

# Update to the newest code and rebuild the app
git pull && ./make-app.sh

# Watch what an erase is doing
tail -f ~/Library/Logs/"Disk Eraser"/disk-eraser.log

# Run the tests (they erase only disk images they make themselves)
/usr/bin/python3 -m unittest discover -s tests -t .

# Rehearse the Mac's real Touch ID box, still on a disk image
DISK_ERASER_ASK_THE_MAC=1 /usr/bin/python3 -m unittest tests.test_image_e2e.WithTheMacsOwnBox

# Remove the app, its Desktop link and its logs
rm -rf ~/Applications/"Disk Eraser.app" ~/Desktop/"Disk Eraser" ~/Library/Logs/"Disk Eraser"
```

`make-app.sh` builds nothing while an erase runs, and stops an idle running tool first.
The page tests need Google Chrome and are skipped without it.

## What it does

Writes over every byte (random data and then zeros for an SSD or pen drive, zeros for a
hard disk), reads every byte back to check it is zero, then makes one empty exFAT drive
named ERASED and ejects the disk. If an erase ends before anything was written (the
Mac's box cancelled, the disk in use), the disk comes back in Finder as it was.

The tool never runs as the administrator. For each erase the Mac itself opens that one
disk, after your Touch ID or password, and hands the open disk to the tool.

## What it never touches

The Mac's own disk, disk images, network drives. Only whole external disks are offered,
and the disk is checked to be the same one before every step. The page listens on this
Mac only (`127.0.0.1`).

## Honest limits

- An SSD keeps a small hidden spare area that no computer can address; after the two
  passes only a chip-level lab could try to read anything from it. A hard disk likewise
  keeps the few bad sectors it has replaced over its life out of reach.
- A closed lid puts the Mac to sleep and the erase fails; keep the lid open.
- A USB case or cable that drops its link in the middle ends the erase with a failure
  message; the erase then has to be started again from the beginning.
- Every external disk is offered, also a backup disk or a memory card in a reader. Read
  the name on the page before you confirm.

## Status

Built and tested on one Mac: macOS 27.0.1, Apple Silicon, `/usr/bin/python3` 3.9.

- 239 automated tests. The ones that run the real steps erase disk images only.
- One complete erase of a real disk so far (14 Dec 2026): a 500 GB SSD in a USB case,
  49 minutes from the press to "Erased. You can unplug it." Writing random data took
  19 minutes, writing zeros 18, reading every byte back 11.
- On the same disk before that: a cancelled Touch ID box erased nothing, and one run
  ended at about 13% because the USB case dropped its link, which the tool reported.
- Not yet run on a real hard disk or pen drive, or on another Mac or macOS version.

How it works, and why, is written down in
[`docs/superpowers/specs/2026-12-14-disk-eraser-design.md`](docs/superpowers/specs/2026-12-14-disk-eraser-design.md).
