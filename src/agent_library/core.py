"""Independent libraries with immutable, atomically activated generations."""
from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import sqlite3
import stat
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import protect, schema

# The library root is created owner-only (0o700) and must stay private while locked.
ROOT_LOCKED = 0o500
ROOT_UNLOCKED = 0o700


def now() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def write_json(path: Path, value) -> None:
    atomic_write(path, json.dumps(value, ensure_ascii=False, indent=2).encode("utf-8"))


def atomic_write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def safe_relative(root: Path, value: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or "\0" in value:
        raise ValueError("Invalid relative archive path.")
    relative = Path(value)
    reserved = {"CON", "PRN", "AUX", "NUL", *("COM" + str(i) for i in range(1, 10)), *("LPT" + str(i) for i in range(1, 10))}
    if (relative.is_absolute() or any(p in ("..", ".", "") for p in value.split("/")) or ":" in value
            or any(p.endswith((".", " ")) or p.split(".")[0].upper() in reserved for p in relative.parts)):
        raise ValueError("Archive path must stay inside its library.")
    result = root / relative
    if not result.resolve().is_relative_to(root.resolve()):
        raise ValueError("Archive path escaped its library.")
    current = root
    for part in relative.parts:
        current /= part
        if current.is_symlink():
            raise ValueError("Symlinks are not allowed inside an archive.")
    return result


def remove_library_tree(root: Path) -> None:
    """Delete a half-created library. The root keeps its owner-only mode while unlocked."""
    protect.unlock_file(root, ROOT_UNLOCKED)
    if root.is_dir() and not root.is_symlink():
        for child in root.iterdir():
            if child.is_dir() and not child.is_symlink():
                protect.unlock_tree(child)
            else:
                protect.unlock_file(child)  # unlock_tree walks folders only
    shutil.rmtree(root, ignore_errors=True)


def _copy_writable(path: Path, target: Path) -> None:
    # copyfile, not copy2: a copy must not inherit the source's lock.
    shutil.copyfile(path, target)
    protect.unlock_file(target)


def copy_generation(source: Path, destination: Path) -> None:
    """Copy a generation; hard-link the immutable sources/ and media/ files.

    A hard link shares its inode, and so its lock, with the published file. macOS
    refuses to link an immutable file, so a locked source is unlocked only for the link
    (an unlocked one, in a library that is not protected, stays unlocked)."""
    destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        target = destination / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif relative.parts[0] in ("sources", "media"):
            try:
                if protect.is_locked(path):
                    with protect.unlocked(path):
                        os.link(path, target)
                else:
                    os.link(path, target)
            except OSError:
                _copy_writable(path, target)
        else:
            _copy_writable(path, target)


class LibraryStore:
    def __init__(self, home: Path | str):
        self.home = Path(home).expanduser().resolve()
        self.libraries = self.home / "libraries"
        self.libraries.mkdir(parents=True, exist_ok=True)

    def root(self, library_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{32}", library_id or ""):
            raise ValueError("Unknown library ID.")
        root = self.libraries / library_id
        if root.is_symlink():
            raise ValueError("Library roots cannot be symlinks.")
        return root

    def create(self, name: str) -> dict:
        name = str(name).strip()
        if not name or len(name) > 100:
            raise ValueError("Library name must contain 1 to 100 characters.")
        ident = uuid.uuid4().hex
        root = self.root(ident)
        root.mkdir(mode=0o700)
        metadata = {"id": ident, "name": name, "created_at": now(), "format_version": 1}
        try:
            write_json(root / "library.json", metadata)
            (root / "generations").mkdir()
            with self.locked(ident), self.writable(ident, "generations"):
                staging = self.stage(ident)
                db = schema.create_database(staging / "archive.sqlite3")
                db.close()
                (staging / "sources").mkdir()
                (staging / "media").mkdir()
                write_json(staging / "imports.json", [])
                write_json(staging / "report.json", {"sessions": 0, "messages": 0, "warnings": []})
                self.publish(ident, staging)
                self._lock_records(root)  # a new library is protected
            return metadata
        except BaseException:
            remove_library_tree(root)
            raise

    def list(self) -> list[dict]:
        result = []
        for path in sorted(self.libraries.iterdir()):
            if path.is_dir() and not path.is_symlink() and re.fullmatch(r"[0-9a-f]{32}", path.name):
                try:
                    result.append(self.get(path.name))
                except (OSError, ValueError, KeyError):
                    continue
        return sorted(result, key=lambda x: (x["created_at"], x["id"]))

    def get(self, library_id: str) -> dict:
        root = self.root(library_id)
        try:
            result = json.loads((root / "library.json").read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ValueError("Unknown library ID.") from exc
        if result.get("id") != library_id or result.get("format_version") != 1:
            raise ValueError("Unsupported library metadata.")
        return result

    def generation(self, library_id: str) -> Path:
        self.get(library_id)
        root = self.root(library_id)
        value = (root / "CURRENT").read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[0-9a-f]{32}", value):
            raise ValueError("Library has an invalid generation pointer.")
        result = safe_relative(root / "generations", value)
        if not result.is_dir():
            raise ValueError("Library active generation is missing.")
        return result

    def connect(self, library_id: str) -> sqlite3.Connection:
        path = self.generation(library_id) / "archive.sqlite3"
        db = schema.readonly(path)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
        except BaseException:
            db.close()  # a damaged file must not stay open (Windows would keep it locked)
            raise
        if version != schema.VERSION:
            db.close()
            raise ValueError("Unsupported schema; upgrade Agent Library before opening this library.")
        return db

    @contextlib.contextmanager
    def locked(self, library_id: str, wait: float = 30):
        """Hold the library's writer lock, waiting at most ``wait`` seconds for another writer (then
        ``sqlite3.OperationalError``). The lock file stays writable inside the locked root."""
        self.get(library_id)
        root = self.root(library_id)
        path = root / ".write-lock.sqlite3"
        if not os.path.lexists(path):
            # A locked root refuses new entries: create the lock file during a brief unlock.
            relock = protect.is_locked(root)
            protect.unlock_file(root, ROOT_UNLOCKED)
            try:
                path.touch()
            finally:
                if relock:
                    protect.lock_file(root, ROOT_LOCKED)
        db = sqlite3.connect(path, timeout=wait)
        try:
            # On an empty lock file BEGIN EXCLUSIVE writes page 1, which needs a journal file
            # next to it; the root is read-only, so keep the (never committed) journal in memory.
            db.execute("PRAGMA journal_mode=MEMORY")
            db.execute("BEGIN EXCLUSIVE")
            yield
        finally:
            db.rollback()
            db.close()

    def _records(self, root: Path) -> list[Path]:
        """The fixed record paths: CURRENT, library.json, generations/, annotations/ and its files."""
        notes = root / "annotations"
        paths = [root / "CURRENT", root / "library.json", root / "generations", notes]
        if notes.is_dir() and not notes.is_symlink():
            paths.extend(sorted(notes.iterdir()))
        return paths

    def _protected(self, root: Path) -> bool:
        """Whether a library is protected: its library.json is read-only. create and protect lock it; unprotect and
        older app versions leave it writable; no app write unlocks it. So writes, and ``relock``, keep a library
        protected or not as it was."""
        try:
            return not os.lstat(root / "library.json").st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
        except FileNotFoundError:
            return False

    @contextlib.contextmanager
    def writable(self, library_id: str, *parts: str):
        """Unlock only ``parts`` of a library's records for one app write; on exit lock the library again.

        Use inside locked(). ``parts``: "generations" (the generations/ folder: staging, publishing, pruning),
        "annotations" (annotations/ and its files, and the root while annotations/ does not exist) and "root"
        (the library root, for a new file in it). publish() unlocks the root and CURRENT itself, only to switch
        the active generation. Generation trees stay locked: code that changes a published file unlocks just
        that path. The exit locks the records plus every published generation tree, because staging cleanup,
        pruning and Codex cleanup unlock inodes that kept generations share; the root (owner-only 0o700 while
        unlocked) is locked last (0o500). A library that is not protected (``_protected``) is left as it is.
        .write-lock.sqlite3 is never locked; ``relock`` removes leftover .staging-*/.restore-* work folders."""
        root = self.root(library_id)
        protected = self._protected(root)
        notes = root / "annotations"
        paths = [root] if "root" in parts or ("annotations" in parts and not notes.is_dir()) else []
        paths += [root / "generations"] if "generations" in parts else []
        if "annotations" in parts and notes.is_dir() and not notes.is_symlink():
            paths += [notes, *sorted(notes.iterdir())]
        try:
            for path in paths if protected else ():
                protect.unlock_file(path, ROOT_UNLOCKED if path == root else None)
            yield
        finally:
            if protected:
                self._lock_records(root)

    def activate(self, library_id: str, name: str) -> None:
        """Point CURRENT at a generation. The root and CURRENT are unlocked only for this (in a protected library).
        Call inside locked()."""
        root = self.root(library_id)
        protected = self._protected(root)
        try:
            if protected:
                protect.unlock_file(root, ROOT_UNLOCKED)
                protect.unlock_file(root / "CURRENT")
            atomic_write(root / "CURRENT", (name + "\n").encode("ascii"))
        finally:
            if protected:
                protect.lock_file(root / "CURRENT")
                protect.lock_file(root, ROOT_LOCKED)

    def relock(self, library_id: str) -> bool:
        """Lock a protected library with a manifest again, e.g. after a writer was killed: its leftover staged
        folders are removed and every record is locked. A library that is not protected is left as it is, and so
        is one whose writer lock another process holds (that writer locks it when it ends). Returns whether it
        relocked; cheap when nothing is unlocked (``protect.lock_file`` skips locked paths)."""
        root = self.root(library_id)
        if not self._protected(root) or not (self.generation(library_id) / schema.MANIFEST).exists():
            return False
        try:
            with self.locked(library_id, wait=0):
                generations = root / "generations"
                leftovers = [path for path in generations.iterdir() if path.name.startswith((".staging-", ".restore-"))
                             and path.is_dir() and not path.is_symlink()]
                if leftovers:
                    protect.unlock_file(generations)
                    for path in leftovers:
                        protect.unlock_tree(path)  # also unlocks inodes the kept generations share: locked again below
                        shutil.rmtree(path)
                self._lock_records(root)
        except sqlite3.OperationalError:  # another process is writing this library
            return False
        return True

    def relock_all(self) -> list[str]:
        """``relock`` every library, when the app or a command starts; returns a warning for each library that could
        not be locked (never raises)."""
        warnings = []
        for library in self.list():
            try:
                self.relock(library["id"])
            except (OSError, ValueError, sqlite3.Error) as exc:
                warnings.append(f"Could not lock the library {library['name']!r} again: {exc}")
        return warnings

    def _lock_records(self, root: Path) -> None:
        jobs = [(protect.lock_file, path) for path in self._records(root)]
        generations = root / "generations"
        if generations.is_dir() and not generations.is_symlink():
            jobs.extend((protect.lock_tree, path) for path in sorted(generations.iterdir())
                        if re.fullmatch(r"[0-9a-f]{32}", path.name) and not path.is_symlink())
        jobs.append((lambda path: protect.lock_file(path, ROOT_LOCKED), root))
        failures = []
        for lock, path in jobs:
            try:
                lock(path)
            except OSError as exc:
                failures.append(exc)
        if failures:
            raise failures[0]

    def protect(self, library_id: str) -> dict:
        """Lock a library written before locks existed.

        A missing manifest of the current or previous generation is written first (full
        hash), and so is one an older app version copied in from another generation; a
        generation's own manifest is never rewritten. Safe to run again."""
        from . import integrity
        baselined = []
        root = self.root(library_id)
        with self.locked(library_id):
            try:
                current = self.generation(library_id)
                for generation in (current, integrity.previous_generation(self, library_id)):
                    if generation is not None and integrity.needs_manifest(generation):
                        protect.unlock_file(generation)
                        protect.unlock_file(generation / schema.MANIFEST)
                        integrity.write_manifest(generation)
                        baselined.append(generation.name)
            finally:
                self._lock_records(root)
        checks = [root / "CURRENT", current / "archive.sqlite3", *([] if os.name == "nt" else [root])]
        locked = all(protect.is_locked(path) for path in checks)
        return {"id": library_id, "name": self.get(library_id)["name"], "generation": current.name,
                "baselined": baselined, "locked": locked}

    def unprotect(self, library_id: str) -> dict:
        """Remove every lock of a library: the root, every generation, CURRENT, library.json and annotations/.

        Integrity manifests stay. Older app versions, which do not know about locks, can then write into the
        library again; ``protect`` locks it again. Safe to run again."""
        with self.locked(library_id):
            root = self.root(library_id)
            protect.unlock_file(root, ROOT_UNLOCKED)  # the root stays owner-only
            for child in sorted(root.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    protect.unlock_tree(child)
                else:
                    protect.unlock_file(child)  # unlock_tree walks folders only
        current = self.generation(library_id)
        checks = [root, root / "CURRENT", root / "library.json", current / "archive.sqlite3"]
        return {"id": library_id, "name": self.get(library_id)["name"], "generation": current.name,
                "unlocked": not any(protect.is_locked(path) for path in checks)}

    def unlock_handoffs(self) -> None:
        """Unlock the handoff copies under ``<home>/handoffs`` (locked read-only when written), so that the home folder
        can be deleted after ``unprotect --all``. The folder stays owner-only."""
        folder = self.home / "handoffs"
        if folder.is_symlink() or not folder.is_dir():
            return
        protect.unlock_file(folder, 0o700)
        for child in sorted(folder.iterdir()):
            if child.is_dir() and not child.is_symlink():
                protect.unlock_tree(child)
            else:
                protect.unlock_file(child)

    def stage(self, library_id: str) -> Path:
        parent = self.root(library_id) / "generations"
        return Path(tempfile.mkdtemp(prefix=".staging-", dir=parent))

    def publish(self, library_id: str, staging: Path) -> None:
        """Activate a staged generation (``activate``), prune older ones and lock what is kept (in a protected
        library). Call inside writable(library_id, "generations")."""
        root = self.root(library_id)
        parent = root / "generations"
        if staging.parent.resolve() != parent.resolve() or staging.is_symlink():
            raise ValueError("Generation must be staged inside its library.")
        schema.validate_database(staging / "archive.sqlite3")
        for path in staging.rglob("*"):
            if path.is_symlink():
                raise ValueError("Generation cannot contain symlinks.")
        try:
            previous = (root / "CURRENT").read_text(encoding="ascii").strip()
        except OSError:
            previous = ""
        ident = uuid.uuid4().hex
        from . import integrity
        previous_path = parent / previous if re.fullmatch(r"[0-9a-f]{32}", previous) and (parent / previous).is_dir() else None
        integrity.write_manifest(staging, previous_path, ident)
        os.replace(staging, parent / ident)
        self.activate(library_id, ident)
        for old in parent.iterdir():
            if re.fullmatch(r"[0-9a-f]{32}", old.name) and old.name not in (ident, previous):
                # Unlocking also unlocks inodes the kept generations share; they are locked again below.
                protect.unlock_tree(old)
                shutil.rmtree(old, ignore_errors=True)
        if self._protected(root):
            protect.lock_tree(parent / ident)
            if previous_path is not None:
                protect.lock_tree(previous_path)

    def integrity_flag(self, library_id: str) -> dict | None:
        """The mismatch a full check saved (``full_check``), while it pauses imports; else None. An unreadable flag
        still pauses them."""
        try:
            value = json.loads((self.root(library_id) / schema.INTEGRITY_FLAG).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            value = None
        return value if isinstance(value, dict) else {"time": "", "missing": 0, "changed": 0, "extra": 0}

    def _save_flag(self, library_id: str, value: dict | None) -> None:
        """Write the integrity flag, or remove it (None). Call inside locked(); a protected root opens only for this."""
        root = self.root(library_id)
        path = root / schema.INTEGRITY_FLAG
        if value is None and not os.path.lexists(path):
            return
        protected = self._protected(root)
        try:
            if protected:
                protect.unlock_file(root, ROOT_UNLOCKED)
                protect.unlock_file(path)
            if value is None:
                path.unlink(missing_ok=True)
            else:
                write_json(path, value)
        finally:
            if protected:
                protect.lock_file(path)
                protect.lock_file(root, ROOT_LOCKED)

    def full_check(self, library_id: str, *, held: bool = False) -> dict:
        """Hash-check the active generation (``integrity.verify_generation``). A mismatch is saved as the integrity flag
        (``schema.INTEGRITY_FLAG``): imports pause until the owner rolls back, restores or accepts the files. A match
        removes the flag. ``held``: the caller holds the writer lock (else it is taken to write the flag)."""
        from . import integrity
        generation = self.generation(library_id)
        result = integrity.verify_generation(generation, full=True)
        if result["manifest"] == "present":
            value = None if result["ok"] else {"time": now(), "generation": generation.name,
                                               **{key: len(result[key]) for key in ("missing", "changed", "extra")}}
            if value is not None or self.integrity_flag(library_id) is not None:
                try:
                    with contextlib.nullcontext() if held else self.locked(library_id):
                        self._save_flag(library_id, value)
                except sqlite3.OperationalError as exc:
                    raise ValueError("The library is busy (an import or backup is running); check it again when that "
                                     "has finished.") from exc
        return result

    def verify(self, library_id: str, full: bool = False) -> dict:
        """Check the active generation against its manifest: sizes and times, or with ``full`` also hashes (which saves
        or clears the integrity flag) plus the previous generation. While a flag pauses imports, ``ok`` is false and
        ``flag`` holds it."""
        from . import integrity
        generation = self.generation(library_id)
        check = self.full_check(library_id) if full else integrity.verify_generation(generation)
        result = {**check, "generation": generation.name}
        flag = self.integrity_flag(library_id)
        if flag is not None:
            result.update(ok=False, flag=flag)
        if full:
            previous = integrity.previous_generation(self, library_id)
            result["previous"] = None if previous is None else {
                "generation": previous.name, **integrity.verify_generation(previous, True)}
        return result

    def doctor(self) -> dict:
        result = []
        for library in self.list():
            try:
                generation = self.generation(library["id"])
                schema.validate_database(generation / "archive.sqlite3")
                with contextlib.closing(self.connect(library["id"])) as db:
                    for row in db.execute("SELECT relative_path,size FROM media"):
                        media = safe_relative(generation, row["relative_path"])
                        if not media.is_file() or media.stat().st_size != row["size"]:
                            raise ValueError("A preserved media file is missing or has changed.")
                result.append({"id": library["id"], "name": library["name"], "ok": True})
            except (OSError, ValueError, sqlite3.Error) as exc:
                result.append({"id": library["id"], "name": library["name"], "ok": False, "error": str(exc)})
        return {"schema_version": schema.VERSION, "sqlite_version": sqlite3.sqlite_version,
                "libraries": result, "ok": all(item["ok"] for item in result)}
