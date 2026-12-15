"""Snapshot, parse and validate inputs before atomically updating a library."""
from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import shutil
import sqlite3
import stat
import zipfile
from pathlib import Path, PurePosixPath

from . import __version__, agent_sources, codex_source, importers, integrity, protect, schema
from .core import LibraryStore, copy_generation, now, safe_relative, write_json

MAX_FILES = 100_000
MAX_FILE = 2 * 1024**3
MAX_TOTAL = 20 * 1024**3
SUFFIXES = {".json", ".jsonl", ".md", ".txt", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif"}
AGENT_SUFFIXES = SUFFIXES | {".zstd"}  # allowlisted chat files only: DeepSeek Harness compresses its sessions
# The homes of DeepSeek, Kimi, Gemini and Qwen are read only by their own adapters (agent_sources), and
# agent tools' credential folders and files are never copied by the generic copy.
EXCLUDE_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "plugins", "cache", "caches", "debug", "telemetry", "statsig",
                "secrets", "credentials", "antigravity", "bridge-store", "remote-control", *agent_sources.HOMES.values()}
EXCLUDE_FILES = {".credentials.json", "credentials.json", "auth.json", "settings.json", "settings.local.json", "config.json", ".env",
                 "secrets.json", "oauth_creds.json", "google_accounts.json", "mcp-oauth-tokens.json", ".credentials.yaml", "token-store.json"}


def _eligible(parts) -> bool:
    return not any(p.lower() in EXCLUDE_DIRS for p in parts[:-1]) and parts[-1].lower() not in EXCLUDE_FILES


def extract_zip(source: Path, destination: Path) -> None:
    """Extract supported history files with strict cross-platform path checks."""
    with zipfile.ZipFile(source) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_FILES:
            raise ValueError("Archive contains too many files.")
        seen, total = set(), 0
        for item in entries:
            name = item.filename
            parts = PurePosixPath(name).parts
            if (not parts or name.startswith(("/", "\\")) or "\\" in name or ":" in name
                    or any(p in ("..", ".") for p in parts) or "\0" in name):
                raise ValueError("Unsafe ZIP path.")
            key = name.rstrip("/").casefold()
            if key in seen:
                raise ValueError("Duplicate ZIP paths are not supported.")
            seen.add(key)
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError("ZIP symlinks are not supported.")
            total += item.file_size
            if item.file_size > MAX_FILE or total > MAX_TOTAL or (item.file_size > 1024**2 and item.file_size > max(item.compress_size, 1) * 1000):
                raise ValueError("Archive exceeds safe import limits.")
        for item in entries:
            parts = PurePosixPath(item.filename).parts
            if item.is_dir() or not _eligible(parts) or Path(item.filename).suffix.lower() not in SUFFIXES:
                continue
            target = safe_relative(destination, item.filename)
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(item) as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst, 1024 * 1024)


def snapshot(source: Path, destination: Path, provider: str | None = None) -> dict:
    """Copy the source's history files. For a provider of ``agent_sources`` only its allowlisted chat
    files are copied, keeping their modification times; zstd-compressed ones are skipped (and counted)
    when this Python cannot read them, so a later import on Python 3.14 or newer copies them."""
    destination.mkdir(parents=True, exist_ok=True)
    source = source.expanduser()
    if source.is_symlink():
        raise ValueError("Select the original source, not a symlink.")
    source = source.resolve(strict=True)
    if source.is_dir() and destination.resolve().is_relative_to(source):
        raise ValueError("Select a conversation export directory, not a parent of the library data directory.")
    skipped, vanished, excluded, zstd_skipped = 0, 0, 0, 0
    if source.is_file() and source.suffix.lower() == ".zip" and not provider:
        extract_zip(source, destination)
    else:
        files = []
        if provider:
            files = agent_sources.select(source, provider)
            if len(files) > MAX_FILES:
                raise ValueError("Source contains too many files.")
        elif source.is_file():
            files = [(source, source.name)]
        else:
            for current, directories, names in os.walk(source, followlinks=False):
                base = Path(current)
                directories[:] = sorted(d for d in directories if d.lower() not in EXCLUDE_DIRS and not (base / d).is_symlink())
                for name in sorted(names):
                    path = base / name
                    rel = path.relative_to(source)
                    if path.is_symlink() or not _eligible(rel.parts) or path.suffix.lower() not in SUFFIXES:
                        skipped += 1
                        continue
                    files.append((path, rel.as_posix()))
                    if len(files) > MAX_FILES:
                        raise ValueError("Source contains too many files.")
        total = 0
        for path, relative in files:
            if provider and path.suffix.lower() == ".zstd" and importers._zstd is None:
                zstd_skipped += 1
                continue
            if path.suffix.lower() not in (AGENT_SUFFIXES if provider else SUFFIXES) or not _eligible(Path(relative).parts):
                if provider:  # an allowlisted chat file whose path holds a never-copy name (e.g. a project folder named cache)
                    excluded += 1
                    continue
                raise ValueError("Select supported JSON, JSONL, ZIP or a history directory.")
            try:
                info = path.stat()
                size = info.st_size
                if size > MAX_FILE or total + size > MAX_TOTAL:  # checked before anything is copied
                    raise ValueError("Source exceeds import size limits.")
                target = safe_relative(destination, relative)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, target, follow_symlinks=False)
            except FileNotFoundError:
                if not provider:
                    raise
                vanished += 1  # a chat file that disappears after listing is skipped; the next import picks up the rest
                continue
            total += size
            if target.is_symlink():
                target.unlink()
                raise ValueError("Source changed to a symlink during import.")
            if provider:  # a parser may date records by the file's time
                os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
    digest, count, size = hashlib.sha256(), 0, 0
    for path in sorted(destination.rglob("*")):
        if path.is_file():
            relative = path.relative_to(destination).as_posix()
            digest.update(relative.encode("utf-8") + b"\0")
            fdigest = hashlib.sha256()
            with path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    fdigest.update(chunk)
                    size += len(chunk)
            digest.update(fdigest.digest())
            count += 1
    return {"sha256": digest.hexdigest(), "files": count, "bytes": size, "skipped": skipped, "vanished": vanished, "excluded": excluded,
            "zstd_skipped": zstd_skipped}


def image_type(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif", ".gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp", ".webp"
    if data.startswith(b"BM"):
        return "image/bmp", ".bmp"
    if len(data) > 16 and data[4:8] == b"ftyp" and b"avif" in data[8:32]:
        return "image/avif", ".avif"
    return None


def stable_id(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()


def merge_messages(old: list[dict], incoming: list[dict], stale: bool) -> tuple[list[dict], int]:
    """Union native blocks, retaining source order and expanded response snapshots."""
    existing = {m["native_id"]: m for m in old}
    # The order is a doubly linked list of nodes (node 0 marks the end), so an insert costs O(1)
    # instead of list.index() + list.insert(). A key's node is its first position, as index() finds.
    keys = [None, *(m["native_id"] for m in old)]
    after = [*range(1, len(keys)), 0]
    before = [len(keys) - 1, *range(len(keys) - 1)]
    node = {}
    for position in range(1, len(keys)):
        node.setdefault(keys[position], position)

    def walk():
        current = after[0]
        while current:
            yield current
            current = after[current]

    retained = 0
    cursor = None
    for index, message in enumerate(incoming):
        key = message["native_id"]
        previous = existing.get(key)
        if previous:
            older_snapshot = previous["text"].startswith(message["text"]) and len(previous["text"]) > len(message["text"])
            if older_snapshot or (stale and not message["text"].startswith(previous["text"])):
                retained += 1
            else:
                message["id"] = previous["id"]
                if previous["text"] != message["text"] and not message["text"].startswith(previous["text"]):
                    metadata = json.loads(message["metadata_json"])
                    versions = json.loads(previous["metadata_json"]).get("previous_versions", [])
                    metadata["previous_versions"] = [*versions[-15:], {"text": previous["text"], "source_path": previous["source_path"], "source_line": previous["source_line"]}]
                    message["metadata_json"] = json.dumps(metadata, ensure_ascii=False)
                existing[key] = message
        else:
            # Find the node to insert before (0 = at the end).
            if cursor is not None:
                place = after[node[cursor]]
            else:
                following = next((m["native_id"] for m in incoming[index + 1:] if m["native_id"] in existing), None)
                if following:
                    place = node[following]
                elif message["created_at"]:
                    place = next((n for n in walk() if existing[keys[n]]["created_at"] and existing[keys[n]]["created_at"] > message["created_at"]), 0)
                else:
                    place = 0
            new = len(keys)
            keys.append(key)
            after.append(place)
            before.append(before[place])
            after[before[place]] = new
            before[place] = new
            node[key] = new
            existing[key] = message
        cursor = key
    result = [existing[keys[n]] for n in walk()]
    for ordinal, message in enumerate(result):
        message["ordinal"] = ordinal
    return result, retained


def import_source(store: LibraryStore, library_id: str, path: Path | str, provider: str = "auto", dataset: str = "default", progress=None) -> dict:
    from .importers import parse_source
    if provider not in {"auto", "claude", "claude_code", "cowork", "codex", "agent_library", *agent_sources.PROVIDERS}:
        raise ValueError("Unsupported source provider.")
    dataset = str(dataset or "default").strip()
    if not dataset or len(dataset) > 120:
        raise ValueError("Dataset label must contain 1 to 120 characters.")
    # These tools' folders (a home, found by its name, or anything inside one) are read only by their own adapter,
    # which copies only the allowlisted chat files: auto mode takes that adapter, and every other importer is refused
    # (another tool's adapter too: the Kimi desktop app's runtime folder is laid out like a Kimi CLI home).
    tool = agent_sources.home_provider(Path(path).expanduser())
    if tool and provider not in ("auto", tool):
        name = agent_sources.NAMES[tool]
        raise ValueError(f"This is a {name} folder (or inside one); import the {agent_sources.HOMES[tool]} folder with the {name} option.")
    agent = provider if provider in agent_sources.PROVIDERS else (tool if provider == "auto" else None)
    codex_mode = not agent and (provider == "codex" or (provider == "auto" and codex_source.is_codex_source(Path(path).expanduser())))
    update = progress or (lambda phase, percent: None)
    with store.locked(library_id), store.writable(library_id, "generations"):  # library.json, CURRENT and notes stay locked
        active = store.generation(library_id)
        flag = store.integrity_flag(library_id)
        if flag is not None:
            raise ValueError("Imports into this library are paused: a full integrity check" + (" on " + str(flag["time"]) if flag.get("time") else "")
                             + " found files that differ from the integrity record. Run: agent-library verify " + library_id
                             + " --full, then roll back, restore a backup or accept the current files (accept-integrity).")
        check = integrity.verify_generation(active)
        if not check["ok"]:
            raise ValueError("Library integrity check failed. Run: agent-library verify " + library_id + " --full")
        staging = store.stage(library_id)
        try:
            update("snapshot", 5)
            copy_generation(active, staging)
            incoming = staging / "sources" / ".incoming"
            codex_warnings, source_notices = [], []
            if codex_mode:
                manifest_path = staging / codex_source.MANIFEST
                manifests = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
                previous = manifests.get(dataset, {})
                details, current = codex_source.snapshot_codex(Path(path), incoming, previous)
                zstd_message = "Compressed Codex sessions need Python 3.14 or newer."
                if details["zstd_skipped"]:
                    codex_warnings.append({"code": "zstd_unsupported", "count": details["zstd_skipped"], "message": zstd_message})
                if details["source_changed"]:
                    codex_warnings.append({"code": "source_changed", "count": details["source_changed"],
                                           "message": "Some Codex files moved or disappeared during import; they will be picked up next time."})
                if not current:
                    raise ValueError(zstd_message if details["zstd_skipped"] else "No supported conversations found in this source.")
                if not details["copied"]:
                    return {"sessions": 0, "messages": 0, "warnings": codex_warnings, "unchanged": True}
            else:
                details = snapshot(Path(path), incoming, agent)
                if details["zstd_skipped"]:  # not a failed import: the files are copied by an import on Python 3.14 or newer
                    source_notices.append({"code": "zstd_unsupported", "count": details["zstd_skipped"],
                                           "message": f"Compressed {agent_sources.NAMES[agent]} sessions need Python 3.14 or newer."})
                if agent and not details["files"]:
                    if details["zstd_skipped"]:
                        return {"sessions": 0, "messages": 0, "warnings": source_notices, "unchanged": True}
                    if tool == agent and agent_sources.folder_provider(Path(path).expanduser()) != agent:
                        # A folder or file inside the home, below the home and its conversation folder: name what to import.
                        name = agent_sources.NAMES[agent]
                        raise ValueError(f"This is inside a {name} folder; import the {agent_sources.HOMES[agent]} folder itself.")
                    raise ValueError("No supported conversations found in this source.")
                if agent:
                    source_notices += agent_sources.notices(Path(path), agent)
            receipts = json.loads((staging / "imports.json").read_text(encoding="utf-8"))
            if any(r.get("sha256") == details["sha256"] and r.get("dataset") == dataset and r.get("requested_provider") == provider for r in receipts):
                return {"sessions": 0, "messages": 0, "warnings": [], "unchanged": True}
            receipt_id = stable_id(dataset, provider, details["sha256"])[:32]
            source_dir = staging / "sources" / receipt_id
            if source_dir.exists():
                shutil.rmtree(incoming)
            else:
                incoming.rename(source_dir)
            update("parse", 25)
            selected = Path(path).expanduser()
            parse_path = source_dir / selected.name if selected.is_file() and selected.suffix.lower() != ".zip" else source_dir
            parsed = parse_source(parse_path, "codex" if codex_mode else (agent or provider), allow_empty=codex_mode)
            sessions = parsed.get("sessions", [])
            if not sessions and codex_mode:
                # Codex has only begun writing these files; nothing is published, so the next import retries them.
                return {"sessions": 0, "messages": 0, "warnings": [*codex_warnings, {"code": "no_complete_sessions", "count": len(details["copied"])}], "unchanged": True}
            if not sessions:
                raise ValueError("No supported conversations found in this source.")
            warnings = list(parsed.get("warnings", []))
            if check["manifest"] == "missing":
                warnings.append({"code": "manifest_missing", "message": "The active generation had no integrity manifest; a new one was written."})
            if details["skipped"]:
                warnings.append({"code": "files_skipped", "count": details["skipped"], "message": "Unrelated files, credentials and symlinks were excluded."})
            if details.get("vanished"):
                warnings.append({"code": "source_changed", "count": details["vanished"], "message": "Some chat files disappeared during import; they will be picked up next time."})
            if details.get("excluded"):
                warnings.append({"code": "chat_files_excluded", "count": details["excluded"],
                                 "message": "Some chat files were not copied because their path holds a name that is never copied (such as cache or debug)."})
            warnings.extend(source_notices)
            warnings.extend(codex_warnings)
            update("index", 55)
            db = sqlite3.connect(staging / "archive.sqlite3")
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            media_ids = {}
            try:
                for key, value in parsed.get("media", {}).items():
                    if isinstance(value, bytes):
                        data, name = value, str(key)
                    elif isinstance(value, str):
                        media_path = safe_relative(source_dir, value)
                        if not media_path.is_file() or media_path.stat().st_size > 64 * 1024**2:
                            warnings.append({"code": "missing_media", "file": value})
                            continue
                        data, name = media_path.read_bytes(), media_path.name
                    else:
                        continue
                    mime = image_type(data)
                    if not mime or len(data) > 64 * 1024**2:
                        warnings.append({"code": "unsupported_media", "file": name})
                        continue
                    media_id = hashlib.sha256(data).hexdigest()
                    relative = "media/" + media_id + mime[1]
                    if not (staging / relative).exists():
                        (staging / relative).write_bytes(data)
                    db.execute("INSERT OR REPLACE INTO media VALUES (?,?,?,?,?)", (media_id, relative, mime[0], Path(name).name, len(data)))
                    media_ids[str(key)] = media_id
                inserted_messages = 0
                reported = 55
                for done, session in enumerate(sessions, 1):
                    native = str(session["id"])
                    actual_provider = str(session.get("provider", parsed.get("provider", "claude")))
                    ident = stable_id(dataset, actual_provider, native)
                    parent = stable_id(dataset, actual_provider, str(session["parent_id"])) if session.get("parent_id") else None
                    old_session = db.execute("SELECT * FROM sessions WHERE id=?", (ident,)).fetchone()
                    old_messages = [dict(row) for row in db.execute("SELECT * FROM messages WHERE session_id=? ORDER BY ordinal", (ident,))]
                    stale = bool(old_session and old_session["updated_at"] and session.get("updated_at") and session["updated_at"] < old_session["updated_at"])
                    old_metadata = json.loads(old_session["metadata_json"]) if old_session else {}
                    incoming_metadata = dict(session.get("metadata", {}))
                    if isinstance(incoming_metadata.get("session_attachments"), list):
                        incoming_metadata["session_attachments"] = [{**item, "id": media_ids[item["id"]]} for item in incoming_metadata["session_attachments"]
                            if isinstance(item, dict) and item.get("id") in media_ids]
                    if isinstance(incoming_metadata.get("legacy_artifacts"), dict):
                        incoming_metadata["legacy_artifacts"] = {key: "sources/" + receipt_id + "/" + value
                            for key, value in incoming_metadata["legacy_artifacts"].items() if isinstance(value, str) and safe_relative(source_dir, value).is_file()}
                    metadata = {**incoming_metadata, **old_metadata} if stale else {**old_metadata, **incoming_metadata}
                    created = old_session["created_at"] if stale else str(session.get("created_at") or "")
                    if not stale and old_session and old_session["created_at"] and created:
                        # A later file of a paginated thread must not move the thread's start.
                        created = min(created, old_session["created_at"])
                    db.execute("DELETE FROM messages WHERE session_id=?", (ident,))
                    db.execute("INSERT OR REPLACE INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)", (
                        ident, native, dataset, actual_provider, old_session["title"] if stale else str(session.get("title") or "Untitled conversation"),
                        old_session["project"] if stale else str(session.get("project") or ""), created, max(str(session.get("updated_at") or ""), old_session["updated_at"] if old_session else ""),
                        old_session["kind"] if stale else str(session.get("kind") or "main"), parent, json.dumps(metadata, ensure_ascii=False)))
                    incoming_messages = []
                    seen_native = {}
                    for ordinal, message in enumerate(session.get("messages", [])):
                        role = str(message.get("role", "system"))
                        kind = str(message.get("kind", "text"))
                        if role not in {"user", "assistant", "tool", "system"}:
                            role = "system"
                        message_native = str(message.get("id") or ordinal)
                        occurrence = seen_native.get(message_native, 0)
                        seen_native[message_native] = occurrence + 1
                        if occurrence:
                            message_native += ":occurrence:" + str(occurrence)
                        source = str(message.get("source_path") or "")
                        source_relative = ""
                        if source:
                            safe_relative(source_dir, source)
                            source_relative = "sources/" + receipt_id + "/" + source
                        mids = list(dict.fromkeys(media_ids[k] for k in message.get("media_keys", []) if k in media_ids))
                        message_meta = dict(message.get("metadata", {}))
                        if isinstance(message_meta.get("image_references"), dict):
                            message_meta["image_references"] = {ref: media_ids[key] for ref, key in message_meta["image_references"].items() if key in media_ids}
                        incoming_messages.append(dict(id=stable_id(ident, message_native), session_id=ident, ordinal=ordinal, native_id=message_native,
                            role=role, kind=kind, text=str(message.get("text") or ""), created_at=str(message.get("created_at") or ""),
                            source_path=source_relative, source_line=int(message.get("source_line") or 0), parent_id=message.get("parent_id"),
                            media_json=json.dumps(mids), metadata_json=json.dumps(message_meta, ensure_ascii=False)))
                    merged, retained = merge_messages(old_messages, incoming_messages, stale)
                    if retained:
                        warnings.append({"code": "older_snapshots_retained", "session": native, "count": retained})
                    for message in merged:
                        db.execute("INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", tuple(message[k] for k in (
                            "id", "session_id", "ordinal", "native_id", "role", "kind", "text", "created_at", "source_path", "source_line", "parent_id", "media_json", "metadata_json")))
                    inserted_messages += len(merged)
                    # Rise toward 89 as sessions are indexed; report whole-percent steps only.
                    percent = 55 + 34 * done // len(sessions)
                    if percent > reported:
                        update("index", percent)
                        reported = percent
                schema.rebuild_search(db)
                codex_report = {}
                if codex_mode:
                    referenced = {row["source_path"] for row in db.execute("SELECT DISTINCT source_path FROM messages WHERE source_path != ''")}
                    manifests[dataset], superseded = codex_source.plan_manifest(previous, current, details["copied"], "sources/" + receipt_id)
                    codex_report["superseded_removed"] = codex_source.remove_unreferenced(staging, superseded, referenced)
                    write_json(manifest_path, manifests)
                db.commit()
                counts = {"total_sessions": db.execute("SELECT count(*) FROM sessions").fetchone()[0], "total_messages": db.execute("SELECT count(*) FROM messages").fetchone()[0]}
            finally:
                db.close()
            report = {"sessions": len(sessions), "messages": inserted_messages, "warnings": warnings,
                      "unchanged": False, "provider": parsed.get("provider"), **counts, **codex_report}
            receipts.append({"id": receipt_id, "dataset": dataset, "requested_provider": provider, "provider": parsed.get("provider"),
                             "imported_at": now(), "parser_version": __version__,
                             **{key: details[key] for key in ("sha256", "files", "bytes", "skipped")}, **codex_report})
            write_json(staging / "imports.json", receipts)
            write_json(staging / "report.json", report)
            update("validate", 90)
            schema.validate_database(staging / "archive.sqlite3")
            store.publish(library_id, staging)
            update("complete", 100)
            return report
        finally:
            if staging.exists():
                # Staged hard links share locked inodes; writable() locks the kept generations again.
                protect.unlock_tree(staging)
                shutil.rmtree(staging)
