"""Read-only access to one conversation for receiving agents, and isolated handoff copies.

Queries open the library database read-only through ``store.connect``. ``export_copy``
writes only under ``<home>/handoffs/``; nothing here writes into ``libraries/``.
"""
from __future__ import annotations

import contextlib
import hashlib
import io
import os
import json
import re
import shlex
import shutil
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import __version__, protect
from .core import safe_relative
from .handoff import _notes_path, context_pack

SEARCH_LIMIT = 200
SHOW_LIMIT = 200
SNIPPET = 150
KEEP_COPIES = 3  # the newest copies are always kept
KEEP_DAYS = 7  # and so is every copy made or handed out again within this many days
LAST_USED = ".last-used"  # in a copy's inbox: its mtime is the last time a handoff reused the copy
COPY_FORMAT = "agent-library.handoff-copy"
COPY_VERSION = 1
COPY_NAME = re.compile(r"(\d{8}-\d{6})(?:-(\d+))?")
WRAPPER = "agent-library-read"
USAGE = "usage: agent-library-read outline | search TEXT [--kinds tool,text] | show [--from-record N | --start N] [--limit N]"
PACKAGE_PARENT = Path(__file__).resolve().parent.parent  # PYTHONPATH for the wrappers


def _session_id(value) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-f0-9]{64}", value):
        raise ValueError("Invalid conversation ID.")
    return value


def _require_session(db, session_id):
    row = db.execute("SELECT id,title,provider,project,kind,created_at,updated_at FROM sessions WHERE id=?",
                     (_session_id(session_id),)).fetchone()
    if row is None:
        raise ValueError("Conversation was not found in this library.")
    return dict(row)


def outline(store, library_id, session_id) -> dict:
    """Session facts, record counts by kind, and every user message (first 300 characters).

    Every record carries its 0-based ``ordinal`` and its 1-based ``record`` number (the ``#N`` of briefs)."""
    with contextlib.closing(store.connect(library_id)) as db:
        session = _require_session(db, session_id)
        counts = {row[0]: row[1] for row in db.execute(
            "SELECT kind, count(*) FROM messages WHERE session_id=? GROUP BY kind ORDER BY kind", (session_id,))}
        users = [{"ordinal": row["ordinal"], "record": row["ordinal"] + 1, "created_at": row["created_at"], "text": row["text"][:300]} for row in db.execute(
            "SELECT ordinal,created_at,text FROM messages WHERE session_id=? AND role='user' AND kind IN ('text','history') ORDER BY ordinal",
            (session_id,))]
    return {"session": session, "counts": counts, "user_messages": users}


def search(store, library_id, session_id, q: str, *, kinds: list[str] | None = None, limit: int = 50) -> list[dict]:
    """Case-insensitive substring search over every record's text, in record order."""
    if not isinstance(q, str) or not q:
        raise ValueError("Search text is empty.")
    limit = min(max(int(limit), 1), SEARCH_LIMIT)
    pattern = re.compile(re.escape(q), re.IGNORECASE)
    sql, values = "SELECT ordinal,role,kind,text FROM messages WHERE session_id=?", [session_id]
    if kinds:
        sql += " AND kind IN (" + ",".join("?" * len(kinds)) + ")"
        values.extend(kinds)
    hits = []
    with contextlib.closing(store.connect(library_id)) as db:
        _require_session(db, session_id)
        for row in db.execute(sql + " ORDER BY ordinal", values):
            match = pattern.search(row["text"])
            if match:
                snippet = row["text"][max(match.start() - SNIPPET, 0):match.end() + SNIPPET]
                hits.append({"ordinal": row["ordinal"], "record": row["ordinal"] + 1, "role": row["role"], "kind": row["kind"],
                             "snippet": snippet})
                if len(hits) == limit:
                    break
    return hits


def show(store, library_id, session_id, *, start: int = 0, limit: int = 40) -> list[dict]:
    """Full records from ordinal ``start`` on, at most ``limit`` (≤ 200)."""
    start, limit = max(int(start), 0), min(max(int(limit), 1), SHOW_LIMIT)
    with contextlib.closing(store.connect(library_id)) as db:
        _require_session(db, session_id)
        rows = db.execute("SELECT ordinal,role,kind,created_at,text,metadata_json FROM messages "
                          "WHERE session_id=? AND ordinal>=? ORDER BY ordinal LIMIT ?", (session_id, start, limit)).fetchall()
    return [{"ordinal": r["ordinal"], "record": r["ordinal"] + 1, "role": r["role"], "kind": r["kind"], "created_at": r["created_at"],
             "text": r["text"], "metadata": json.loads(r["metadata_json"])} for r in rows]


def _copies_folder(store, session_id) -> Path:
    folder = store.home / "handoffs" / _session_id(session_id)
    for path in (folder.parent, folder):
        if path.is_symlink():
            raise ValueError("Handoff folders cannot be symlinks.")
    return folder


def _copies(folder: Path) -> list[Path]:
    """Copy folders (not inboxes), newest first."""
    if not folder.is_dir():
        return []
    found = []
    for path in folder.iterdir():
        match = COPY_NAME.fullmatch(path.name)
        if match and path.is_dir() and not path.is_symlink():
            found.append(((match.group(1), int(match.group(2) or 1)), path))
    return [path for _, path in sorted(found, reverse=True)]


def _copy_time(copy: Path) -> datetime:
    """A copy's age is counted from the later of the UTC time in its folder name (``YYYYmmdd-HHMMSS[-n]``) and its last
    use (the time of ``<copy>-inbox/.last-used``, written when a handoff reuses it); the newest time if the name cannot
    be read."""
    try:
        made = datetime.strptime(COPY_NAME.fullmatch(copy.name).group(1), "%Y%m%d-%H%M%S").replace(tzinfo=timezone.utc)
    except (AttributeError, ValueError):
        return datetime.max.replace(tzinfo=timezone.utc)  # never deleted
    try:
        used = datetime.fromtimestamp((copy.with_name(copy.name + "-inbox") / LAST_USED).stat().st_mtime, timezone.utc)
    except (OSError, OverflowError, ValueError):
        return made
    return max(made, used)


def _copy_key(store, library_id, session_id, brief_text: str, wrappers: dict[str, bytes], request: str, lang: str) -> dict:
    """What a reusable copy must match: the generation, the brief, the request and language of its
    handoff text, the saved task notes, the wrappers (they embed the Python, package and home paths)
    and the app version."""
    notes = _notes_path(store, library_id, session_id)  # notes live outside generations
    return {"library_id": library_id, "generation": store.generation(library_id).name,
            "brief_sha256": hashlib.sha256(brief_text.encode("utf-8")).hexdigest(),
            "request_sha256": hashlib.sha256(request.strip().encode("utf-8")).hexdigest(), "lang": lang,
            "notes_sha256": hashlib.sha256(notes.read_bytes() if notes.is_file() else b"").hexdigest(),
            "wrappers_sha256": hashlib.sha256(b"".join(wrappers.values())).hexdigest(), "app_version": __version__}


def _matching_copy(folder: Path, key: dict) -> Path | None:
    for copy in _copies(folder):
        try:
            info = json.loads((copy / "copy.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(info, dict) and info.get("format") == COPY_FORMAT and info.get("version") == COPY_VERSION
                and all(info.get(name) == value for name, value in key.items()) and protect.is_locked(copy / "copy.json")):
            return copy
    return None


def latest_copy(store, library_id, session_id, *, brief_text: str = "", request: str = "", lang: str = "en") -> Path | None:
    """The newest locked copy that still matches (see ``_copy_key``), if any."""
    folder = _copies_folder(store, session_id)
    wrappers = _wrappers(store, library_id, session_id)
    return _matching_copy(folder, _copy_key(store, library_id, session_id, brief_text, wrappers, request, lang))


def _sh_wrapper(home: Path, library_id: str, session_id: str) -> str:
    q = shlex.quote
    return "\n".join([
        "#!/bin/sh",
        "# Agent Library: read-only access to one archived conversation. Generated; it cannot change records.",
        'case "$1" in',
        "  outline|search|show) ;;",
        f"  *) echo {q(USAGE)} >&2; exit 2 ;;",
        "esac",
        'sub=$1',
        "shift",
        f"PYTHONPATH={q(str(PACKAGE_PARENT))}",
        "export PYTHONPATH",
        f'exec {q(sys.executable)} -P -m agent_library --home {q(str(home))} read "$sub" {q(library_id)} {q(session_id)} "$@"',
        ""])


def _cmd_quote(value: str) -> str:
    """Quote one value for a cmd.exe batch line: inside quotes only % still expands."""
    return '"' + value.replace("%", "%%") + '"'


def _cmd_wrapper(home: Path, library_id: str, session_id: str) -> str:
    q = _cmd_quote
    return "\r\n".join([
        "@echo off",
        "rem Agent Library: read-only access to one archived conversation. Generated; it cannot change records.",
        "setlocal DisableDelayedExpansion",
        "rem Read the following lines (paths can contain non-ASCII characters) as UTF-8.",
        "chcp 65001 >nul 2>&1",
        'set "AL_SUB=%~1"',
        'if not "%AL_SUB%"=="outline" if not "%AL_SUB%"=="search" if not "%AL_SUB%"=="show" goto usage',
        "rem Pass every argument after the subcommand unchanged.",
        "set AL_REST=%*",
        "call set AL_REST=%%AL_REST:*%AL_SUB%=%%",
        "set " + q("PYTHONPATH=" + str(PACKAGE_PARENT)),
        f"{q(sys.executable)} -P -m agent_library --home {q(str(home))} read %AL_SUB% {q(library_id)} {q(session_id)} %AL_REST%",
        "exit /b %ERRORLEVEL%",
        ":usage",
        "echo " + USAGE.replace("|", "^|") + " 1>&2",
        "exit /b 2",
        ""])


def _wrappers(store, library_id, session_id) -> dict[str, bytes]:
    return {WRAPPER: _sh_wrapper(store.home, library_id, session_id).encode("utf-8"),
            WRAPPER + ".cmd": _cmd_wrapper(store.home, library_id, session_id).encode("utf-8")}


def _new_copy_folder(folder: Path) -> Path:
    """Create a new copy folder and its sibling inbox; a name whose inbox exists is never reused."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    for n in range(1, 1000):
        copy = folder / (stamp if n == 1 else f"{stamp}-{n}")
        try:
            copy.mkdir()
        except FileExistsError:
            continue
        try:
            copy.with_name(copy.name + "-inbox").mkdir()
        except FileExistsError:  # the kept inbox of a deleted copy
            copy.rmdir()
            continue
        return copy
    raise ValueError("Too many handoff copies in one second.")


def export_copy(store, library_id, session_id, *, brief_text: str = "", request: str = "", lang: str = "en") -> Path:
    """Write a locked, isolated copy of one conversation for a receiving agent; return its folder.

    ``brief_text`` becomes ``brief.md``; ``request`` and ``lang`` are those of the copy's context-pack
    handoff text (``handoff.md``), so it matches the prompt that names the copy.

    The newest matching copy (see ``_copy_key``) is reused. A writable sibling ``<copy>-inbox/``
    is created for the agent's output. The newest three copies of a conversation and every copy
    made or reused in the last ``KEEP_DAYS`` days are kept; older ones are deleted, their inboxes are kept."""
    folder = _copies_folder(store, session_id)
    wrappers = _wrappers(store, library_id, session_id)
    key = _copy_key(store, library_id, session_id, brief_text, wrappers, request, lang)  # read before the pack: a later change only looks stale
    existing = _matching_copy(folder, key)
    if existing is not None:
        inbox = existing.with_name(existing.name + "-inbox")
        inbox.mkdir(exist_ok=True)  # the agent may have removed it
        try:  # the copy is locked and stays as it is: the use is recorded beside it, so that pruning counts from it
            (inbox / LAST_USED).write_text("", encoding="utf-8")
            os.utime(inbox / LAST_USED, None)  # truncating an empty file may not change its time on every filesystem
        except OSError:
            pass  # an inbox the agent made read-only: the copy is then judged by its name time
        return existing
    pack = context_pack(store, library_id, session_id, lang=lang, request=request)
    (store.home / "handoffs").mkdir(mode=0o700, exist_ok=True)  # copies hold full conversations
    folder.mkdir(exist_ok=True)
    copy = _new_copy_folder(folder)
    with zipfile.ZipFile(io.BytesIO(pack)) as archive:
        for name in archive.namelist():
            target = safe_relative(copy, name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(archive.read(name))
    (copy / "brief.md").write_bytes(brief_text.encode("utf-8"))
    # The pack's checksums.json listed the pack's brief.md: count the files again as they are in the copy.
    listed = json.loads((copy / "checksums.json").read_text(encoding="utf-8"))
    (copy / "checksums.json").write_text(json.dumps({name: hashlib.sha256((copy / name).read_bytes()).hexdigest()
                                                      for name in listed}, indent=2), encoding="utf-8")
    for name, data in wrappers.items():
        (copy / name).write_bytes(data)
    info = {"format": COPY_FORMAT, "version": COPY_VERSION, "session_id": session_id, **key,
            "created_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}
    (copy / "copy.json").write_text(json.dumps(info, indent=2), encoding="utf-8")  # last: marks a complete copy
    protect.lock_tree(copy)
    protect.lock_file(copy / WRAPPER, 0o555)  # read-only but still executable
    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    for old in _copies(folder)[KEEP_COPIES:]:
        if _copy_time(old) < cutoff:  # a recent copy may be in use by an agent
            protect.unlock_tree(old)
            shutil.rmtree(old, ignore_errors=True)
    return copy
