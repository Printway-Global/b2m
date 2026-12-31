"""What the scripts of this kit share so that they behave the same on macOS, Linux and Windows. Standard library only, no command line."""
from __future__ import annotations

import contextlib
import errno
import os
import sys
import time
from pathlib import Path

WINDOWS = os.name == "nt"


def utf8_stdio() -> None:
    """Print and read UTF-8 with LF line ends whatever the console code page is (Windows: cp437, cp1252...)."""
    for stream, options in ((sys.stdin, {}), (sys.stdout, {"newline": "\n"}), (sys.stderr, {"newline": "\n"})):
        if hasattr(stream, "reconfigure") and (WINDOWS or (stream.encoding or "").lower().replace("-", "") != "utf8"):
            stream.reconfigure(encoding="utf-8", errors=stream.errors, **options)


def _try_lock(fd: int) -> bool:
    """Take the exclusive lock now. False = another process holds it. Any other failure raises: never go on without the lock."""
    if WINDOWS:
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)                # msvcrt locks from the current position: always the first byte
        try:
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            return True
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EDEADLK):
                return False
            raise
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def _unlock(fd: int) -> None:
    if WINDOWS:
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN)


@contextlib.contextmanager
def locked(path, wait: bool = True):
    """Hold the one exclusive lock on the file `path` (created if missing). Waits for the holder; with wait=False raises
    BlockingIOError instead. The system drops the lock when the process ends, also after a crash."""
    with open(path, "a+b") as fh:
        while not _try_lock(fh.fileno()):
            if not wait:
                raise BlockingIOError(errno.EAGAIN, "locked by another process", str(path))
            time.sleep(0.02)
        try:
            yield
        finally:
            _unlock(fh.fileno())


def replace(source, target) -> None:
    """os.replace. Windows refuses while another program (a reader, a virus scanner) has the target open: retry for two seconds."""
    deadline = time.monotonic() + 2
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not WINDOWS or time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def write_text(path, text: str) -> None:
    """UTF-8 with LF on every system."""
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def lf(data: bytes) -> bytes:
    """The bytes with LF line ends: git may check a file out with CRLF on Windows, the document is still the same."""
    return data.replace(b"\r\n", b"\n")


def is_link(path) -> bool:
    """A symbolic link, or a Windows junction (which os.path.islink does not report)."""
    if os.path.islink(path):
        return True
    if not WINDOWS:
        return False
    try:
        return getattr(os.lstat(path), "st_reparse_tag", 0) == 0xA0000003          # IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def inside(path, base) -> bool:
    """`path` is `base` or below it, compared as this system compares names (Windows: letter case and slash form do not count)."""
    path, base = os.path.normcase(str(path)), os.path.normcase(str(base))
    return path == base or path.startswith(base.rstrip(os.sep) + os.sep)


def not_on_windows(tool: str) -> str | None:
    """The one sentence a tool that has no Windows version prints before it stops, or None on other systems."""
    if not WINDOWS:
        return None
    return f"{tool} does not run on Windows yet: nothing was checked. Run it on macOS, Linux or WSL (install.md, section WSL)."
