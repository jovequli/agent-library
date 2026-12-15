"""Select Codex session files from a Codex home and snapshot only new or changed ones."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from . import importers, protect
from .core import safe_relative

MANIFEST = "codex-manifest.json"
INDEX = "session_index.jsonl"
ARCHIVED = "archived_sessions"
HOME_FOLDERS = ("sessions", ARCHIVED)
CHUNK = 1024 * 1024


def _walk(base: Path, skip=()):
    """Yield (path, is_symlink) for files below base; symlinked and skipped folders are not entered."""
    for current, directories, names in os.walk(base, followlinks=False):
        directories[:] = sorted(d for d in directories if d.lower() not in skip and not (Path(current) / d).is_symlink())
        for name in sorted(names):
            path = Path(current) / name
            yield path, path.is_symlink()


def _files(base: Path, flat: bool, skip=()):
    """Yield (path, is_symlink) for files below base, or only its direct children when flat."""
    if not flat:
        yield from _walk(base, skip)
        return
    for path in sorted(base.iterdir()):
        if path.is_symlink() or not path.is_dir():
            yield path, path.is_symlink()


def _has_rollout(base: Path, flat: bool = False) -> bool:
    from .ingest import EXCLUDE_DIRS

    if not base.is_dir() or base.is_symlink():
        return False
    return any(not link and importers.ROLLOUT_NAME.match(path.name) for path, link in _files(base, flat, EXCLUDE_DIRS))


def _is_home(directory: Path) -> bool:
    index = directory / INDEX
    return (index.is_file() and not index.is_symlink()) or any(_has_rollout(directory / name, name == ARCHIVED) for name in HOME_FOLDERS)


def is_codex_source(path: Path) -> bool:
    """Whether "Detect automatically" imports path as Codex: a rollout file, a Codex home, or a
    home's sessions/ or archived_sessions/ folder or a folder inside one. Any other folder keeps
    the generic import even if it holds a rollout file; provider "codex" accepts such folders."""
    if path.is_file():
        return bool(importers.ROLLOUT_NAME.match(path.name))
    if not path.is_dir():
        return False
    path = path.resolve()
    return _is_home(path) or any(folder.name in HOME_FOLDERS and _is_home(folder.parent) for folder in (path, *path.parents))


def _select(source: Path) -> tuple[list[tuple[Path, str]], int]:
    from .ingest import MAX_FILES

    if source.is_file():
        return [(source, source.name)], 0
    files, skipped = [], 0
    home = _is_home(source)
    bases = [(source / name, name == ARCHIVED) for name in HOME_FOLDERS] if home else [(source, False)]
    for base, flat in bases:
        if not base.is_dir() or base.is_symlink():
            continue
        for path, link in _files(base, flat):
            if link:
                skipped += 1
            elif importers.ROLLOUT_NAME.match(path.name):
                files.append((path, path.relative_to(source).as_posix()))
                if len(files) > MAX_FILES:
                    raise ValueError("Source contains too many files.")
    if home:
        index = source / INDEX
        if index.is_symlink():
            skipped += 1
        elif index.is_file():
            files.append((index, INDEX))
    return files, skipped


def codex_files(source: Path) -> list[tuple[Path, str]]:
    return _select(source)[0]


def _session_id(path: Path) -> str | None:
    try:
        if path.name.endswith(".zst"):
            if importers._zstd is None:
                return None
            with importers._zstd.open(path, "rt", encoding="utf-8") as stream:
                line = stream.readline()
        else:
            with open(path, "rb") as stream:
                line = stream.readline().decode("utf-8")
        row = json.loads(line)
        value = row["payload"]["id"] if row["type"] == "session_meta" else None
    except (*importers._READ_ERRORS, ValueError, KeyError, TypeError):
        return None
    return value if isinstance(value, str) else None


def _copy(path: Path, target: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    # Open the source first: a file that vanished raises FileNotFoundError before anything is created.
    with open(path, "rb") as src:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "wb") as dst:
            for chunk in iter(lambda: src.read(CHUNK), b""):
                digest.update(chunk)
                dst.write(chunk)
                size += len(chunk)
    return digest.hexdigest(), size


def _drop(target: Path, stop: Path) -> None:
    target.unlink()
    for parent in target.parents:
        if parent == stop or not parent.is_relative_to(stop):
            break
        try:
            parent.rmdir()
        except OSError:
            break


def snapshot_codex(source: Path, destination: Path, previous: dict[str, dict]) -> tuple[dict, dict[str, dict]]:
    from .ingest import MAX_FILE, MAX_TOTAL

    destination.mkdir(parents=True, exist_ok=True)
    source = source.expanduser()
    if source.is_symlink():
        raise ValueError("Select the original source, not a symlink.")
    source = source.resolve(strict=True)
    if source.is_dir() and destination.resolve().is_relative_to(source):
        raise ValueError("Select a conversation export directory, not a parent of the library data directory.")
    files, skipped = _select(source)
    current, copied, total, zstd_skipped, changed = {}, [], 0, 0, 0
    for path, relative in files:
        if relative == INDEX and source.is_dir():
            continue
        if path.name.endswith(".zst") and importers._zstd is None:
            # Left out of the manifest, so it is copied once zstd support exists.
            zstd_skipped += 1
            continue
        # Codex may move, compress or delete a file after the listing. Such a file is left out
        # of the manifest, so its new path (or its next state) is picked up by the next import.
        try:
            stat = path.stat()
        except FileNotFoundError:
            changed += 1
            continue
        old = previous.get(relative)
        if old and old.get("size") == stat.st_size and old.get("mtime_ns") == stat.st_mtime_ns:
            current[relative] = dict(old)
            continue
        total += stat.st_size
        if stat.st_size > MAX_FILE or total > MAX_TOTAL:
            raise ValueError("Source exceeds import size limits.")
        target = safe_relative(destination, relative)
        try:
            sha, size = _copy(path, target)
        except FileNotFoundError:
            changed += 1
            continue
        entry = {"size": size, "mtime_ns": stat.st_mtime_ns, "sha256": sha}
        if old and old.get("sha256") == sha:
            _drop(target, destination)
            entry["session_id"] = old.get("session_id")
            if "stored" in old:
                entry["stored"] = old["stored"]
        else:
            entry["session_id"] = _session_id(target)
            copied.append(relative)
        current[relative] = entry
    if copied and source.is_dir():
        for path, relative in files:
            if relative == INDEX:
                try:
                    _copy(path, safe_relative(destination, INDEX))
                except FileNotFoundError:
                    pass  # Titles come back with the next import that copies the index.
    digest, count, size = hashlib.sha256(), 0, 0
    for path in sorted(destination.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(destination).as_posix().encode("utf-8") + b"\0")
            fdigest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(CHUNK), b""):
                    fdigest.update(chunk)
                    size += len(chunk)
            digest.update(fdigest.digest())
            count += 1
    details = {"sha256": digest.hexdigest(), "files": count, "bytes": size, "skipped": skipped, "copied": copied, "zstd_skipped": zstd_skipped, "source_changed": changed}
    return details, current


def plan_manifest(previous: dict, current: dict, copied: list[str], stored_prefix: str) -> tuple[dict, set[str]]:
    manifest = {relative: dict(entry) for relative, entry in current.items()}
    for relative in copied:
        manifest[relative]["stored"] = f"{stored_prefix}/{relative}"
    seen = {entry.get("session_id") for entry in current.values()} - {None}
    for relative, entry in previous.items():
        if relative not in current and entry.get("session_id") not in seen:
            manifest[relative] = dict(entry)
    kept = {entry.get("stored") for entry in manifest.values()}
    superseded = {entry["stored"] for entry in previous.values() if entry.get("stored")} - kept
    return manifest, superseded


def remove_unreferenced(generation: Path, candidates: set[str], referenced: set[str]) -> int:
    sources = generation / "sources"
    removed = 0
    for candidate in sorted(candidates - referenced):
        target = generation / candidate
        if not target.resolve().is_relative_to(sources.resolve()) or target.is_symlink() or not target.is_file():
            continue
        # A staged copy is a hard link to a locked published file: unlock it before unlinking.
        protect.unlock_file(target)
        _drop(target, sources)
        removed += 1
    return removed
