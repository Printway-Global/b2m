#!/usr/bin/env python3
"""sha256 of an installed brief-to-merge skill tree — the value pinned in `.brief-to-merge.yml` as `kit.sha256`.

Usage: python3 kit-hash.py [<skill dir>]        (default: the folder this script lives in, i.e. skills/brief-to-merge)
  Prints 64 lowercase hex. Exit 0 = ok, 2 = folder missing / any folder or file unreadable (never a hash of a partial tree).

Definition (stable; changing it is a major version):
  files  = every regular file and symlink under <skill dir>, walked without following symlinked folders,
           EXCEPT names `.DS_Store` and anything inside a `__pycache__` folder (local by-products, never shipped by `git archive`)
  entry  = <posix relative path> NUL <kind> NUL <sha256 hex of content>  LF
           kind "f" = regular file (content = bytes), "l" = symlink (content = link target text)
  hash   = sha256 over the entries sorted by relative path (byte order of the UTF-8 path)
"""
import hashlib
import os
import sys
import tarfile
from pathlib import Path

SKIP_NAMES = {".DS_Store"}
SKIP_DIRS = {"__pycache__"}


def kit_hash(root: Path) -> str:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"not a folder: {root}")
    entries = []
    def fail(err: OSError):   # an unreadable folder must not hash as if it were empty
        raise err

    for dirpath, dirnames, filenames in os.walk(root, onerror=fail, followlinks=False):
        d = Path(dirpath)
        keep = []
        for name in dirnames:
            p = d / name
            if name in SKIP_DIRS:
                continue
            if p.is_symlink():  # a symlinked folder is hashed as a link, never followed
                filenames.append(name)
                continue
            keep.append(name)
        dirnames[:] = keep
        for name in filenames:
            if name in SKIP_NAMES:
                continue
            p = d / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                kind, data = "l", os.readlink(p).encode()
            elif p.is_file():
                kind, data = "f", p.read_bytes()
            else:
                continue
            entries.append((rel.encode(), kind, hashlib.sha256(data).hexdigest()))
    h = hashlib.sha256()
    for rel, kind, digest in sorted(entries):
        h.update(rel + b"\0" + kind.encode() + b"\0" + digest.encode() + b"\n")
    return h.hexdigest()


def extract(archive: tarfile.TarFile, dest: Path) -> None:
    """Unpack a `git archive` of the kit. Python < 3.9.17 has no extraction filter: there, anything but plain files and folders
    with a relative path is refused before the first write (a link could lead a later entry out of dest)."""
    if hasattr(tarfile, "data_filter"):
        archive.extractall(dest, filter="data")
        return
    for m in archive.getmembers():
        if not (m.isreg() or m.isdir()) or m.name.startswith("/") or ".." in m.name.split("/"):
            raise ValueError(f"unsafe entry in the kit archive: {m.name!r} (this Python has no tarfile extraction filter)")
    archive.extractall(dest)


def main(argv: list[str]) -> int:
    root = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parents[1]
    try:
        print(kit_hash(root))
    except OSError as e:
        print(f"cannot hash: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
