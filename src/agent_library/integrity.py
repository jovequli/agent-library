"""Per-generation integrity manifests: write, verify, roll back, accept."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from . import protect, schema
from .core import atomic_write, now

FORMAT = "agent-library.manifest"
CHUNK = 1024 * 1024


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def _scan(generation: Path):
    """Yield (relative posix path, path) for every non-directory entry except the manifest.

    Symlinks and special files are yielded too, so verify can flag them."""
    for path in sorted(generation.rglob("*")):
        if not path.is_symlink() and path.is_dir():
            continue
        relative = path.relative_to(generation).as_posix()
        if relative != schema.MANIFEST:
            yield relative, path


def _load(generation: Path) -> dict | None:
    try:
        value = json.loads((generation / schema.MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict) or value.get("format") != FORMAT or not isinstance(value.get("files"), dict):
        return None
    return value


def _stale(manifest: dict, generation: Path) -> bool:
    """Whether a manifest was written for another generation. Manifests name their generation; older app versions,
    which do not know manifests, copy manifest.json into the generation they publish. Older manifests name none."""
    return "generation" in manifest and manifest["generation"] != generation.name


def needs_manifest(generation: Path) -> bool:
    """Whether a generation has no manifest of its own: none, or one copied from another generation."""
    if not (generation / schema.MANIFEST).exists():
        return True
    manifest = _load(generation)
    return manifest is not None and _stale(manifest, generation)


def write_manifest(generation: Path, previous: Path | None = None, name: str | None = None) -> dict:
    """Hash every file; reuse hashes from `previous` when path, size and mtime_ns match.

    The manifest names its generation: ``name``, else the folder's name (a staged folder gets its final name)."""
    known = _load(previous) if previous is not None else None
    old = known["files"] if known is not None and not _stale(known, previous) else {}
    files = {}
    for relative, path in _scan(generation):
        if path.is_symlink() or not path.is_file():
            raise ValueError("Generation contains a symlink or special file: " + relative)
        stat = path.stat()
        known = old.get(relative)
        if isinstance(known, dict) and known.get("size") == stat.st_size and known.get("mtime_ns") == stat.st_mtime_ns \
                and isinstance(known.get("sha256"), str):
            digest = known["sha256"]
        else:
            digest = _hash_file(path)
        files[relative] = {"size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "sha256": digest}
    manifest = {"format": FORMAT, "version": schema.MANIFEST_VERSION, "generation": name or generation.name, "files": files}
    atomic_write(generation / schema.MANIFEST, json.dumps(manifest, indent=2).encode("utf-8"))
    return manifest


def verify_generation(generation: Path, full: bool = False) -> dict:
    result = {"ok": True, "manifest": "present", "missing": [], "changed": [], "extra": [], "checked": 0, "full": full}
    if not (generation / schema.MANIFEST).exists():
        result["manifest"] = "missing"
        return result
    manifest = _load(generation)
    if manifest is None:
        result.update(ok=False, changed=[schema.MANIFEST])
        return result
    if _stale(manifest, generation):  # an older app copied it here: this generation has no manifest of its own
        result.update(manifest="missing", stale=True)
        return result
    expected = manifest["files"]
    present = dict(_scan(generation))
    irregular = {r for r, path in present.items() if path.is_symlink() or not path.is_file()}
    result["extra"] = sorted(set(present) - set(expected))
    for relative, entry in sorted(expected.items()):
        path = present.get(relative)
        if path is None:
            result["missing"].append(relative)
            continue
        result["checked"] += 1
        if relative in irregular:
            result["changed"].append(relative)
            continue
        stat = path.stat()
        if not isinstance(entry, dict) or stat.st_size != entry.get("size") or stat.st_mtime_ns != entry.get("mtime_ns") \
                or (full and _hash_file(path) != entry.get("sha256")):
            result["changed"].append(relative)
    result["ok"] = not (result["missing"] or result["changed"] or result["extra"])
    return result


def previous_generation(store, library_id: str) -> Path | None:
    """The newest generation directory other than the active one, if any."""
    current = store.generation(library_id)
    others = [p for p in current.parent.iterdir()
              if p.is_dir() and not p.is_symlink() and p != current and re.fullmatch(r"[0-9a-f]{32}", p.name)]
    return max(others, key=lambda p: (p.stat().st_mtime_ns, p.name), default=None)


def rollback(store, library_id: str) -> dict:
    with store.locked(library_id):
        current = store.generation(library_id)
        previous = previous_generation(store, library_id)
        if previous is not None:
            check = verify_generation(previous, full=True)
            if check["manifest"] == "missing":
                raise ValueError("Previous generation has no integrity manifest; restore a backup instead.")
        if previous is None or not check["ok"]:
            raise ValueError("Previous generation does not verify; restore a backup instead.")
        store.activate(library_id, previous.name)
        store._save_flag(library_id, None)  # imports may go on
        return {"generation": previous.name, "previous": current.name}


def accept_current(store, library_id: str, reason: str) -> dict:
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("A reason is required to accept the current files.")
    with store.locked(library_id), store.writable(library_id, "root"):  # the log is a new file in the root
        generation = store.generation(library_id)
        protect.unlock_file(generation)  # writable() locks the library again
        protect.unlock_file(generation / schema.MANIFEST)
        manifest = write_manifest(generation)
        entry = {"time": now(), "action": "accept", "reason": reason, "generation": generation.name}
        log = store.root(library_id) / "integrity-log.jsonl"
        with log.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, ensure_ascii=False) + "\n")
        store._save_flag(library_id, None)  # imports may go on
        return {"generation": generation.name, "files": len(manifest["files"]), "reason": reason}
