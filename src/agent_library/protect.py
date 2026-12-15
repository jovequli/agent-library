"""Lock primitives for published library records.

A lock is a read-only mode plus the immutable flag where the platform has one
(macOS ``UF_IMMUTABLE``). Symlinks are never followed or changed.
"""

from __future__ import annotations

import os
import stat
from contextlib import contextmanager
from pathlib import Path

IMMUTABLE_SUPPORTED = hasattr(os, "chflags") and hasattr(stat, "UF_IMMUTABLE")

_WRITE_BITS = stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH


def _lstat(path: Path):
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    return None if stat.S_ISLNK(st.st_mode) else st


def _set_immutable(path: Path, st, on: bool) -> None:
    flags = getattr(st, "st_flags", 0)
    wanted = (flags | stat.UF_IMMUTABLE) if on else (flags & ~stat.UF_IMMUTABLE)
    if wanted != flags:
        os.chflags(path, wanted, follow_symlinks=False)


def lock_file(path: Path, mode: int | None = None) -> None:
    """Make a file or one directory read-only (and immutable where supported).

    ``mode`` replaces the POSIX default (0o444 files, 0o555 directories), e.g. 0o500
    keeps an owner-only directory private. Windows ignores it."""
    path = Path(path)
    st = _lstat(path)
    if st is None:
        return
    if os.name == "nt":
        if stat.S_ISREG(st.st_mode):
            os.chmod(path, stat.S_IREAD)
        return
    if mode is None:
        mode = 0o555 if stat.S_ISDIR(st.st_mode) else 0o444
    if stat.S_IMODE(st.st_mode) == mode and (not IMMUTABLE_SUPPORTED or getattr(st, "st_flags", 0) & stat.UF_IMMUTABLE):
        return  # Already locked; hard-linked generations share inodes, so relocking repeats this often.
    if IMMUTABLE_SUPPORTED:
        _set_immutable(path, st, False)  # chmod fails on an immutable path
    os.chmod(path, mode)
    if IMMUTABLE_SUPPORTED:
        _set_immutable(path, os.lstat(path), True)


def unlock_file(path: Path, mode: int | None = None) -> None:
    """Undo ``lock_file``. The immutable flag is cleared before ``chmod``.

    ``mode`` replaces the POSIX default (0o644 files, 0o755 directories)."""
    path = Path(path)
    st = _lstat(path)
    if st is None:
        return
    if os.name == "nt":
        if stat.S_ISREG(st.st_mode):
            os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
        return
    if IMMUTABLE_SUPPORTED:
        _set_immutable(path, st, False)
    if mode is None:
        mode = 0o755 if stat.S_ISDIR(st.st_mode) else 0o644
    os.chmod(path, mode)


def lock_tree(root: Path) -> None:
    """Lock every file, then every directory, bottom-up."""
    root = Path(root)
    if _lstat(root) is None:
        return
    for dirpath, _dirnames, filenames in os.walk(root, topdown=False):
        for name in filenames:
            lock_file(Path(dirpath, name))
        lock_file(Path(dirpath))


def unlock_tree(root: Path) -> None:
    """Unlock every directory first, then its files, top-down."""
    root = Path(root)
    if _lstat(root) is None:
        return
    for dirpath, _dirnames, filenames in os.walk(root, topdown=True):
        unlock_file(Path(dirpath))
        for name in filenames:
            unlock_file(Path(dirpath, name))


@contextmanager
def unlocked(*paths: Path):
    """Unlock the paths for a write and lock them again, even on error."""
    try:
        for path in paths:
            unlock_file(path)
        yield
    finally:
        for path in paths:
            lock_file(path)


def is_locked(path: Path) -> bool:
    """True when the path is read-only (and immutable where supported)."""
    st = _lstat(Path(path))
    if st is None:
        return False
    if st.st_mode & _WRITE_BITS:
        return False
    if IMMUTABLE_SUPPORTED and not getattr(st, "st_flags", 0) & stat.UF_IMMUTABLE:
        return False
    return True
