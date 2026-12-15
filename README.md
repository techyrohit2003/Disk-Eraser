# Disk Eraser

Erases an external SSD, hard disk or pen drive completely, from one page on your own
computer: connect the disk, press **Delete all data**, confirm, done. Works on Mac and
Windows.

**Erased data cannot be brought back.** Read "Status" and "Honest limits" before you
use it on a disk that matters.

- [Set up on Windows](#set-up-on-windows)
- [Set up on a Mac](#set-up-on-a-mac)
- [Use it](#use-it)

## Set up on Windows

For a new computer with nothing installed. Windows 10 or 11, about 10 minutes, once.

**Step 1. Open PowerShell.** Press the Windows key, type `powershell`, press Enter. A
normal window is right; it need not be "as administrator".

**Step 2. Install Git and Python.** Paste these two lines, one after the other, and
press Enter after each. If it asks about terms, type `Y` and press Enter. If Windows
asks for permission, press **Yes**.

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.13
```

**Step 3. Close PowerShell and open it again.** Only a new window knows the programs
you just installed. Check them; each line must answer with a version number:

```powershell
git --version
py --version
```

**Step 4. Get the code.**

```powershell
cd $HOME
git clone https://github.com/techyrohit2003/Disk-Eraser.git
cd Disk-Eraser
```

**Step 5. Install Disk Eraser.**

```powershell
.\make-app.cmd
```

It ends with two lines, `Built ...` and `Icon ...`. There is now a **Disk Eraser** icon
on the Desktop. Go on with [Use it](#use-it).

If something does not work:

| You see | Do this |
|---|---|
| `winget` is not recognized | Open the Microsoft Store, search "App Installer", press Update, open a new PowerShell. Or install by hand: [Git](https://git-scm.com/download/win) and [Python](https://www.python.org/downloads/windows/) (tick "Add python.exe to PATH"). |
| `git` or `py` is not recognized | Close PowerShell and open a new one (step 3). |
| "Python 3.9 or newer was not found" | Do the second line of step 2 again, then step 3. |
| The disk is not on the page | In the `Disk-Eraser` folder run `py -m eraser.windisks`. It lists every disk and says why one is not offered. |

## Set up on a Mac

For a new Mac with nothing installed. About 10 minutes, once. Your account must be an
administrator of the Mac.

**Step 1. Open Terminal.** Press Command and Space, type `terminal`, press Enter.

**Step 2. Install Apple's Command Line Tools.** They bring Git and Python.

```sh
xcode-select --install
```

A window opens: press **Install**, then **Agree**, and wait until it says that the
software was installed. If it says that the tools are already installed, go on.

**Step 3. Check them.** Each line must answer with a version number:

```sh
git --version
/usr/bin/python3 --version
```

**Step 4. Get the code.**

```sh
cd ~
git clone https://github.com/techyrohit2003/Disk-Eraser.git
cd Disk-Eraser
```

**Step 5. Install Disk Eraser.**

```sh
./make-app.sh
```

It ends with two lines, `Built ...` and `Link ...`. There is now a **Disk Eraser** icon
on the Desktop.

## Use it

1. Connect the disk.
2. Double-click **Disk Eraser** on the Desktop. A page opens in the browser.
3. Look at the name and the size: is it the right disk?
4. Press **Delete all data**, then **Erase forever**.
5. Give permission, once for every erase:
   - **Windows** asks whether Python may make changes to this device. Press **Yes**. If
     you do not see the box, look for a blinking icon in the taskbar.
   - **macOS** shows its Touch ID or password box (it may carry the name `authopen`,
     the Mac's helper that opens the disk).

   No or Cancel erases nothing.
6. Keep the disk connected and the lid open until the page says "Erased." The disk is
   then one empty drive named ERASED for Mac and Windows.

A 500 GB SSD took 49 minutes. A hard disk is slower and can take many hours.

- **The computer says the disk must be formatted or is not readable:** press **Cancel**
  on Windows, **Ignore** on a Mac. The tool makes the empty drive itself at the end.
- **"The disk is in use":** close every window and file of that disk, then press Delete
  again.
- **The page was closed:** open Disk Eraser again. A running erase goes on, and for a
  day the page shows how the last erase ended.
- The tool stops by itself ten minutes after its page was closed, unless an erase is
  running.

## More commands

Run these in the `Disk-Eraser` folder.

**Windows (PowerShell)**

```powershell
# Update to the newest code and install it again
git pull
.\make-app.cmd

# Watch what an erase is doing
Get-Content "$env:LOCALAPPDATA\Disk Eraser\logs\disk-eraser.log" -Wait -Tail 20

# Run it without installing (log in var\)
py eraser\winstart.py

# Run the tests; in a PowerShell opened as administrator also the ones on virtual disks
py -m unittest discover -s tests -t .

# Remove the app, its icon and its logs
Remove-Item -Recurse "$env:LOCALAPPDATA\Disk Eraser"
Remove-Item "$([Environment]::GetFolderPath('Desktop'))\Disk Eraser.lnk"
```

**Mac (Terminal)**

```sh
# Update to the newest code and install it again
git pull && ./make-app.sh

# Watch what an erase is doing
tail -f ~/Library/Logs/"Disk Eraser"/disk-eraser.log

# Run it without installing (log in var/)
./start.sh

# Run the tests (they erase only disk images they make themselves)
/usr/bin/python3 -m unittest discover -s tests -t .

# Rehearse the Mac's real Touch ID box, still on a disk image
DISK_ERASER_ASK_THE_MAC=1 /usr/bin/python3 -m unittest tests.test_image_e2e.WithTheMacsOwnBox

# Remove the app, its Desktop link and its logs
rm -rf ~/Applications/"Disk Eraser.app" ~/Desktop/"Disk Eraser" ~/Library/Logs/"Disk Eraser"
```

Installing again does nothing while an erase runs, and stops an idle running tool first.

## What it does

Writes over every byte (random data, then zeros), reads every byte back to check that
it is zero, then makes one empty exFAT drive named ERASED and ejects the disk. A disk
that the Mac surely knows as a hard disk gets the zeros only; Windows does not say
this reliably about USB disks, so there every disk gets both. If an erase ends before
anything was written (permission not given, the disk in use), the disk stays as it was.

The tool itself never runs as administrator. On a Mac the system opens that one disk and
hands it to the tool. On Windows a helper is started as administrator for that one
erase and ends with it.

The tool uses only Python's standard library and the computer's own commands. Nothing
is sent anywhere; the page listens on this computer only (`127.0.0.1`).

## What it never touches

The computer's own disks, disk images, network drives. On a Mac only external disks are
offered, on Windows only USB disks, and never the one the computer runs or starts from.
The disk is checked to be the same one before every step.

## Honest limits

- An SSD keeps a small hidden spare area that no computer can address; after the two
  passes only a chip-level lab could try to read anything from it. A hard disk likewise
  keeps the few bad sectors it has replaced over its life out of reach.
- A closed lid puts the computer to sleep and the erase fails; keep the lid open.
- A USB case or cable that drops its link in the middle ends the erase with a failure
  message; the erase then has to be started again from the beginning.
- Every external disk is offered, also a backup disk or a memory card in a reader. Read
  the name on the page before you confirm.

## Status

**Mac:** used on one Mac (macOS 27.0.1, Apple Silicon). Two real disks erased completely
on 14 Dec 2026, a 500 GB and a 512 GB SSD in a USB case, in 49 and 55 minutes. On the
first one an earlier run ended at about 13% because the USB case dropped its link,
which the tool reported. Not yet run on a real hard disk or pen drive.

**Windows:** new. The whole erase runs in automatic tests on Windows Server 2022 and
2025, on virtual disks, together with the installer and the icon. Not yet used on a
real USB disk or on Windows 10 or 11, and the Yes/No box could not be tried there,
because those test computers do not show it. Try it first on a disk you do not need.

How it works, and why, is written down in
[`docs/superpowers/specs/2026-12-14-disk-eraser-design.md`](docs/superpowers/specs/2026-12-14-disk-eraser-design.md).
