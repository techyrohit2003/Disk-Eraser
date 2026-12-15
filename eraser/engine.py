"""Writes over a whole disk through an open handle, and reads it back.

It knows nothing about which disk: it works on the handle it is given. Getting
the handle is the Mac's job: `open_with_permission` asks `/usr/libexec/authopen`,
which shows the Mac's own Touch ID or password box and hands back the open disk.
Nothing here runs as the administrator.

The two passes and the check are the same on Windows; there the open disk comes
from `eraser/windisks.py`.
"""
import errno
import os
import socket
import stat
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor

try:
    import fcntl
except ImportError:                 # Windows: its open disk is the one in eraser/windisks.py
    fcntl = None

CHUNK = 8 * 1024 * 1024
AUTHOPEN = "/usr/libexec/authopen"

# <sys/disk.h>
DKIOCGETBLOCKSIZE = 0x40046418
DKIOCGETBLOCKCOUNT = 0x40086419
DKIOCSYNCHRONIZECACHE = 0x20006416
NO_SUCH_COMMAND = (errno.ENOTTY, errno.ENOTSUP, errno.EINVAL, errno.ENODEV)


class Stopped(Exception):
    """Stop was pressed."""


class Refused(Exception):
    """The Mac did not hand over the open disk."""


class NotBlank(Exception):
    """The check read a byte that is not zero."""

    def __init__(self, offset):
        super().__init__("byte %d is not zero" % offset)
        self.offset = offset


class Handle:
    """An open disk that can be read and written at any position."""

    def __init__(self, fd):
        self.fd = fd

    def _is_device(self):
        mode = os.fstat(self.fd).st_mode
        return stat.S_ISCHR(mode) or stat.S_ISBLK(mode)

    def size(self):
        """How many bytes the open disk itself says it has."""
        if not self._is_device():
            return os.fstat(self.fd).st_size
        block = struct.unpack("I", fcntl.ioctl(self.fd, DKIOCGETBLOCKSIZE, bytes(4)))[0]
        count = struct.unpack("Q", fcntl.ioctl(self.fd, DKIOCGETBLOCKCOUNT, bytes(8)))[0]
        return block * count

    def is_device(self, path):
        """True when this handle is the raw device that `path` names right now."""
        try:
            mine, node = os.fstat(self.fd), os.stat(path)
        except OSError:
            return False
        return stat.S_ISCHR(mine.st_mode) and stat.S_ISCHR(node.st_mode) and mine.st_rdev == node.st_rdev

    def pread(self, n, offset):
        return os.pread(self.fd, n, offset)

    def pwrite(self, data, offset):
        return os.pwrite(self.fd, data, offset)

    def flush(self):
        """Have the disk put what it still holds in memory onto the medium."""
        if self._is_device():
            try:
                fcntl.ioctl(self.fd, DKIOCSYNCHRONIZECACHE)
            except OSError as e:
                if e.errno not in NO_SUCH_COMMAND:
                    raise
        else:
            os.fsync(self.fd)

    def close(self):
        os.close(self.fd)


def _write_all(handle, data, offset):
    view = memoryview(data)
    done = 0
    while done < len(view):
        n = handle.pwrite(view[done:], offset + done)
        if n <= 0:
            raise OSError(errno.EIO, "the disk took no data")
        done += n


def _read_all(handle, n, offset):
    data = handle.pread(n, offset)
    while len(data) < n:
        more = handle.pread(n - len(data), offset + len(data))
        if not more:
            raise OSError(errno.EIO, "the disk ended at byte %d" % (offset + len(data)))
        data += more
    return data


def write_pass(handle, size, kind, *, progress, should_stop, chunk=CHUNK, flush=True):
    """Write over bytes 0..size with random data or zeros, then flush.

    Stop is looked at before each chunk. Raises Stopped, or OSError when the
    disk refuses a write. `flush=False` leaves the flush out, for a disk that
    is known not to take that command.
    """
    if kind not in ("random", "zeros"):
        raise ValueError("unknown kind of pass: %r" % (kind,))
    zeros = memoryview(bytes(min(chunk, size))) if kind == "zeros" else None
    # Random data for the next chunk is made while the current one is being written.
    maker = ThreadPoolExecutor(max_workers=1) if kind == "random" else None
    try:
        ahead = maker.submit(os.urandom, min(chunk, size)) if maker and size else None
        offset = 0
        while offset < size:
            if should_stop():
                raise Stopped()
            n = min(chunk, size - offset)
            if maker:
                data = ahead.result()
                rest = size - offset - n
                ahead = maker.submit(os.urandom, min(chunk, rest)) if rest else None
            else:
                data = zeros[:n]
            _write_all(handle, data, offset)
            offset += n
            progress(offset)
        if flush:
            handle.flush()
    finally:
        if maker:
            maker.shutdown(wait=True)


def check_blank(handle, size, *, progress, should_stop, chunk=CHUNK):
    """Read bytes 0..size back; every one must be zero.

    Raises NotBlank with the position of the first byte that is not, Stopped,
    or OSError when the disk cannot be read.
    """
    zeros = bytes(min(chunk, size))
    offset = 0
    while offset < size:
        if should_stop():
            raise Stopped()
        n = min(chunk, size - offset)
        data = _read_all(handle, n, offset)
        if data != (zeros if n == len(zeros) else zeros[:n]):
            raise NotBlank(offset + len(data) - len(data.lstrip(b"\0")))
        offset += n
        progress(offset)


def open_with_permission(path, *, authopen=AUTHOPEN, should_stop=None):
    """Have the Mac open `path` for reading and writing and hand it over.

    The Mac shows its own Touch ID or password box. Raises Refused when no open
    disk comes back, Stopped when Stop is pressed while the box is up.
    """
    ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    proc = None
    try:
        try:
            proc = subprocess.Popen([authopen, "-stdoutpipe", "-o", str(os.O_RDWR), path],
                                    stdin=subprocess.DEVNULL, stdout=theirs.fileno(), stderr=subprocess.PIPE)
        except OSError as e:
            raise Refused("could not start %s: %s" % (authopen, e))
        theirs.close()
        ours.settimeout(0.25)
        fds = []
        while True:
            try:
                _, fds, _, _ = socket.recv_fds(ours, 16, 4)
                break
            except socket.timeout:
                if should_stop is not None and should_stop():
                    raise Stopped()
        for extra in fds[1:]:
            os.close(extra)
        if not fds:
            raise Refused(_last_words(proc) or "the Mac did not hand over the disk")
        os.set_inheritable(fds[0], False)
        return Handle(fds[0])
    finally:
        ours.close()
        theirs.close()
        if proc is not None:
            _put_away(proc)


def _last_words(proc):
    try:
        _, err = proc.communicate(timeout=5)
    except subprocess.TimeoutExpired:
        return ""
    return err.decode("utf-8", "replace").strip()


def _put_away(proc):
    """End the helper if it is still up (its box is then closed) and collect it."""
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass                    # it runs with the Mac's rights; it ends when its box is answered
    try:
        proc.communicate(timeout=5)
    except (subprocess.TimeoutExpired, ValueError, OSError):
        pass
