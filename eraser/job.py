"""One erase job: the steps, the same-disk checks, progress, stop, result.

Order: unmount; ask the Mac for the open disk; write over every byte (random
data first unless it is a hard disk, then zeros); read every byte back; make
an empty drive; eject.

The disk is checked to be the same one before every try of every command, and
once more after the Mac has opened it: a name like disk4 can come to mean
another disk at any moment, and a command is never run on a disk that did not
pass the check just before.

What differs between the Mac and Windows is in a set of "steps": the words on the
page and the commands of the short steps. `MacSteps` is here, the one for Windows
in `eraser/windisks.py`.

When a job ends before a single byte was written, the disk's drives are mounted
again, so that the disk does not just vanish from Finder.

A job can be given a `record`: it is told "running" just before the first
write and the result at the end, so that the tool can show after a restart
how the last erase ended, or that it was cut off.
"""
import collections
import os
import subprocess
import threading
import time

from eraser import engine, macdisks

UNMOUNT_SECONDS = 120
MOUNT_SECONDS = 120
FORMAT_SECONDS = 300
EJECT_SECONDS = 120
SPEED_WINDOW = 30.0

DONE = "Erased. You can unplug it."
NO_DRIVE = "Erased. The empty drive could not be made; format the disk before using it."
EJECT_BY_HAND = "Erased. Eject the disk in Finder before unplugging it."
IN_USE = "The disk is in use. Close its windows and files, then press Delete again. Nothing was erased."
CHANGED = "The disk changed or was unplugged. Nothing was erased."
NO_PERMISSION = "The Mac did not give permission. Nothing was erased."
FAILED_WHILE = "Failed while %s. The disk may be partly overwritten and needs a full erase."
NOT_BLANK = "The check found data left on the disk. The disk may be faulty. Erase it again."
STOPPED = "Stopped. The disk is partly overwritten and needs a full erase."
STOPPED_NOTHING = "Stopped. Nothing was erased."
STOPPED_CHECK = "Stopped during the check. The disk was overwritten but not checked. Format it before using it."
SURPRISE_NOTHING = "Something went wrong. Nothing was erased."

CHECK_LABEL = "Checking it is blank"


class MacSteps:
    """The Mac's words, and its commands for the short steps on the disk with a given name."""
    OPENING = "Waiting for Touch ID or password"
    NOT_OPENED = NO_PERMISSION
    EJECT_BY_HAND = EJECT_BY_HAND

    valid_name = staticmethod(macdisks.valid_name)

    @staticmethod
    def device(name):
        return "/dev/r" + name

    @staticmethod
    def unmount(name):
        return ["diskutil", "unmountDisk", name]

    @staticmethod
    def mount(name):
        return ["diskutil", "mountDisk", name]

    @staticmethod
    def make_drive(name):
        return ["diskutil", "eraseDisk", "ExFAT", "ERASED", "GPT", name]

    @staticmethod
    def eject(name):
        return ["diskutil", "eject", name]


def run_command(argv, timeout):
    """Run a short command. Returns (exit code, last line of what it printed).

    The exit code is None when the command gave no answer in `timeout` seconds
    and was ended.
    """
    try:
        done = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None, "no answer in %g s" % timeout
    except OSError as e:
        return 127, str(e)
    lines = done.stdout.decode("utf-8", "replace").strip().splitlines()
    return done.returncode, (lines[-1].strip() if lines else "")


def keep_awake():
    """Keep the Mac from idle sleep for as long as this process lives."""
    return subprocess.Popen(["caffeinate", "-i", "-m", "-s", "-w", str(os.getpid())],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Job:
    def __init__(self, disk, *, find=macdisks.find_disk, open_device=engine.open_with_permission,
                 run_command=run_command, keep_awake=keep_awake, log=None, record=None,
                 clock=time.monotonic, chunk=engine.CHUNK, retry_pause=3.0, steps=MacSteps):
        if not steps.valid_name(disk.bsd):
            raise ValueError("not the name of a whole disk: %r" % (disk.bsd,))
        self.disk = disk
        self._find = find
        self._open_device = open_device
        self._run_command = run_command
        self._keep_awake = keep_awake
        self._log = log
        self._record_to = record
        self._clock = clock
        self._chunk = chunk
        self._retry_pause = retry_pause
        self._words = steps
        self._passes = [("zeros", "Writing zeros")]
        if disk.medium != "hdd":                # SSD, or not known to be a hard disk: random data first
            self._passes.insert(0, ("random", "Writing random data"))
        self._steps = len(self._passes) + 2
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._state, self._message = "running", ""
        self._step, self._label = 0, "Starting"
        self._done = None                       # bytes done in the current long step; None outside one
        self._samples = collections.deque()     # (time, bytes done) of the last SPEED_WINDOW seconds
        self._touched = False                   # a write to the disk may have happened
        self._thread = threading.Thread(target=self._run, name="erase-" + disk.bsd, daemon=True)

    # --- what the server uses ---
    def start(self):
        self._thread.start()

    def join(self, timeout=None):
        self._thread.join(timeout)

    def stop(self):
        self._stop.set()
        self._say("stop pressed")

    def snapshot(self):
        with self._lock:
            percent = left = None
            if self._state == "running" and self._done is not None:
                size = self.disk.size
                percent = min(100.0, 100.0 * self._done / size) if size else 100.0
                (t0, b0), (t1, b1) = self._samples[0], self._samples[-1]
                if t1 > t0 and b1 > b0:
                    # the rest of this step, and the long steps still to come over the whole disk
                    later = max(0, len(self._passes) + 1 - self._step)
                    left = int(round((size - self._done + later * size) * (t1 - t0) / (b1 - b0)))
            return {"state": self._state,
                    "disk": {"name": self.disk.name, "size": self.disk.size, "bsd": self.disk.bsd},
                    "step": self._step, "steps": self._steps, "label": self._label,
                    "percent": percent, "seconds_left": left, "message": self._message}

    # --- the work ---
    def _say(self, line):
        if self._log is not None:
            try:
                self._log(line)
            except Exception:
                pass                            # a log that cannot be written must not stop an erase

    def _record(self, state, message):
        if self._record_to is None:
            return
        d = self.disk
        try:
            self._record_to({"name": d.name, "size": d.size, "state": state, "message": message})
        except Exception as e:                  # a result that cannot be kept must not stop an erase
            self._say("the result could not be kept: %r" % (e,))

    def _show(self, step, label, measured=False):
        with self._lock:
            self._step, self._label = step, label
            self._done = 0 if measured else None
            self._samples.clear()
            if measured:
                self._samples.append((self._clock(), 0))
        self._say("step: " + label)

    def _before_chunk(self):
        """Asked before each chunk of a write pass: True means stop. The first time a chunk is
        let through, the disk counts as touched and the record says that an erase is running."""
        if self._stop.is_set():
            return True
        if not self._touched:
            self._touched = True
            self._record("running", "")
        return False

    def _progress(self, done):
        now = self._clock()
        with self._lock:
            self._done = done
            self._samples.append((now, done))
            while len(self._samples) > 2 and self._samples[0][0] < now - SPEED_WINDOW:
                self._samples.popleft()

    def _same_disk(self):
        d = self.disk
        try:
            now = self._find(d.bsd)
        except Exception as e:
            self._say("the disk could not be read again: %r" % (e,))
            return False
        same = now is not None and now.bsd == d.bsd and now.reg_id == d.reg_id and now.size == d.size
        if not same:
            self._say("not the same disk any more: %r" % (now,))
        return same

    def _command(self, argv, timeout, retry_failed):
        """Run a command on the chosen disk. Returns "ok", "failed" or "changed".

        The disk is checked to be the same one before every try, and a try is
        only made on a disk that has just passed: while a try runs or waits,
        the name can come to mean another disk. "changed" means the last look
        did not find the chosen disk. A try that gave no answer is made once
        more; with `retry_failed`, so is one that failed; and a disk that could
        not be seen gets a second look.
        """
        outcome = "failed"
        for attempt in (1, 2):
            if self._same_disk():
                try:
                    code, text = self._run_command(argv, timeout)
                except Exception as e:
                    code, text = 1, repr(e)
                self._say("%s -> %s %s" % (" ".join(argv), "no answer" if code is None else code, text))
                if code == 0:
                    return "ok"
                outcome, again = "failed", code is None or retry_failed
            else:
                outcome, again = "changed", True
            if attempt == 2 or not again:
                break
            if self._retry_pause:
                time.sleep(self._retry_pause)
        return outcome

    def _run(self):
        awake = None
        try:
            awake = self._keep_awake()
        except Exception as e:
            self._say("the computer could not be kept awake: %r" % (e,))
        try:
            state, message = self._erase()
        except Exception as e:                  # a bug must not leave the page saying "running" for ever
            self._say("unexpected: %r" % (e,))
            state = "failed"
            message = FAILED_WHILE % self._label.lower() if self._touched else SURPRISE_NOTHING
        finally:
            if awake is not None:
                try:
                    awake.terminate()
                    awake.wait(5)
                except Exception:
                    pass
        # The log and the record first: the tool may stop itself the moment no job is running.
        self._say("result: %s: %s" % (state, message))
        self._record(state, message)
        with self._lock:
            self._state, self._message = state, message
            self._done = None

    def _erase(self):
        d = self.disk
        self._say("job start: %s (%s), %d bytes, %s, id %d" % (d.name, d.bsd, d.size, d.medium, d.reg_id))
        if self._stop.is_set():
            return "stopped", STOPPED_NOTHING
        unmounted = self._command(self._words.unmount(d.bsd), UNMOUNT_SECONDS, retry_failed=False)
        if unmounted == "changed":
            return "failed", CHANGED
        try:
            ended_early = self._on_the_disk() if unmounted == "ok" else ("failed", IN_USE)
        except Exception:
            self._put_back()
            raise
        if ended_early:
            self._put_back()
            return ended_early
        return "done", self._finish()           # the data is gone: Stop no longer applies

    def _on_the_disk(self):
        """Ask for the open disk, write over it, check it. Returns None when all of it went
        through, or (state, message) when it ended early."""
        device = self._words.device(self.disk.bsd)
        if self._stop.is_set():
            return "stopped", STOPPED_NOTHING
        if not self._same_disk():
            return "failed", CHANGED
        self._show(0, self._words.OPENING)
        try:
            handle = self._open_device(device, should_stop=self._stop.is_set)
        except engine.Stopped:
            return "stopped", STOPPED_NOTHING
        except (engine.Refused, OSError) as e:
            self._say("the disk was not handed over: %s" % (e,))
            return "failed", self._words.NOT_OPENED
        try:
            return self._overwrite(handle, device)
        finally:
            try:
                handle.close()
            except OSError as e:
                self._say("closing the disk: %s" % (e,))

    def _put_back(self):
        """After an early end: when no byte was written, mount the disk's drives again."""
        if self._touched:
            return
        self._show(0, "Finishing")
        self._command(self._words.mount(self.disk.bsd), MOUNT_SECONDS, retry_failed=False)

    def _overwrite(self, handle, device):
        """The passes and the check. Returns None when all of it went through,
        or (state, message) when it ended early."""
        d = self.disk
        try:
            right_disk = handle.is_device(device) and handle.size() == d.size
        except OSError as e:
            self._say("the open disk could not be asked: %s" % (e,))
            right_disk = False
        if not right_disk or not self._same_disk():
            self._say("the open disk is not the chosen one; nothing written")
            return "failed", CHANGED
        flush = True
        try:
            handle.flush()                      # asked before any byte is written: a disk that refuses
        except OSError as e:                    # this command must not fail a pass at its very end
            self._say("the disk does not take the flush command (%s); going on without it" % (e,))
            flush = False
        for number, (kind, label) in enumerate(self._passes, 1):
            self._show(number, label, measured=True)
            try:
                engine.write_pass(handle, d.size, kind, progress=self._progress,
                                  should_stop=self._before_chunk, chunk=self._chunk, flush=flush)
            except engine.Stopped:
                return "stopped", (STOPPED if self._touched else STOPPED_NOTHING)
            except OSError as e:
                self._say("%s: %s" % (label, e))
                return "failed", FAILED_WHILE % label.lower()
        self._show(len(self._passes) + 1, CHECK_LABEL, measured=True)
        try:
            engine.check_blank(handle, d.size, progress=self._progress,
                               should_stop=self._stop.is_set, chunk=self._chunk)
        except engine.Stopped:
            return "stopped", STOPPED_CHECK
        except engine.NotBlank as e:
            self._say("check: %s" % (e,))
            return "failed", NOT_BLANK
        except OSError as e:
            self._say("check: %s" % (e,))
            return "failed", FAILED_WHILE % CHECK_LABEL.lower()
        return None

    def _finish(self):
        """Make the empty drive and eject. Returns the message for the page."""
        d = self.disk
        self._show(self._steps, "Making empty drive")
        formatted = self._command(self._words.make_drive(d.bsd), FORMAT_SECONDS, retry_failed=True) == "ok"
        self._show(0, "Finishing")
        ejected = self._command(self._words.eject(d.bsd), EJECT_SECONDS, retry_failed=True) == "ok"
        if not formatted:
            return NO_DRIVE
        if not ejected:
            return self._words.EJECT_BY_HAND
        return DONE
