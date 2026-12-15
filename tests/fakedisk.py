"""Test helper: a pretend disk.

A temp file stands in for the disk, read and written through the real engine
handle. Faults a real disk can show are switched on by attributes.
"""
import errno
import os
import tempfile

from eraser import engine

OLD = b"OLD SECRET DATA "


class FileHandle(engine.Handle):
    """A plain file read and written at any position, also on Windows, which has no pread and pwrite."""

    def pread(self, n, offset):
        if hasattr(os, "pread"):
            return super().pread(n, offset)
        os.lseek(self.fd, offset, os.SEEK_SET)
        return os.read(self.fd, n)

    def pwrite(self, data, offset):
        if hasattr(os, "pwrite"):
            return super().pwrite(data, offset)
        os.lseek(self.fd, offset, os.SEEK_SET)
        return os.write(self.fd, data)


class FakeDisk(FileHandle):
    def __init__(self, size, *, old=OLD):
        fd, self.path = tempfile.mkstemp(prefix="fakedisk-")
        os.write(fd, (old * (size // len(old) + 1))[:size])
        super().__init__(fd)
        self.claims_size = None        # the size the open disk reports; None = its real size
        self.is_that_device = True     # what it answers when asked "are you the device at this path?"
        self.fail_write_at = None      # a write touching this offset raises EIO, as an unplugged disk does
        self.fail_read_at = None
        self.forgets = None            # (start, end): writes there are dropped, as a faulty disk would
        self.short_writes = False      # takes only half of what it is given
        self.takes_nothing = False     # a write returns 0
        self.fail_flush = False
        self.on_write = None           # called as on_write(offset) before each write
        self.on_read = None            # called as on_read(offset) before each read
        self.on_close = None           # called once when the disk is closed
        self.writes = []               # (offset, length) of every write that was accepted
        self.flushes = 0
        self.asked_path = None
        self.closed = False

    def size(self):
        return self.claims_size if self.claims_size is not None else super().size()

    def is_device(self, path):
        self.asked_path = path
        return self.is_that_device

    def pwrite(self, data, offset):
        if self.on_write:
            self.on_write(offset)
        if self.fail_write_at is not None and offset <= self.fail_write_at < offset + len(data):
            raise OSError(errno.EIO, "Input/output error")
        if self.takes_nothing:
            return 0
        if self.short_writes and len(data) > 1:
            data = data[:len(data) // 2]
        self.writes.append((offset, len(data)))
        if self.forgets and offset < self.forgets[1] and offset + len(data) > self.forgets[0]:
            return len(data)
        return super().pwrite(data, offset)

    def pread(self, n, offset):
        if self.on_read:
            self.on_read(offset)
        if self.fail_read_at is not None and offset <= self.fail_read_at < offset + n:
            raise OSError(errno.EIO, "Input/output error")
        return super().pread(n, offset)

    def flush(self):
        if self.fail_flush:
            raise OSError(errno.EIO, "Input/output error")
        self.flushes += 1
        super().flush()

    def close(self):
        if not self.closed:
            self.closed = True
            super().close()
            if self.on_close:
                self.on_close()

    def content(self):
        with open(self.path, "rb") as f:
            return f.read()

    def remove(self):
        self.close()
        try:
            os.unlink(self.path)
        except OSError:
            pass
