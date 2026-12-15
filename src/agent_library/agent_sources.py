"""Read-only adapters for DeepSeek TUI, DeepSeek Harness, Kimi CLI, Kimi Desktop, Gemini CLI and Qwen Code histories.

These tools keep credentials next to their chats (DeepSeek TUI: ``secrets/secrets.json`` and the
``api_key`` in ``config.toml``; DeepSeek Harness: ``.credentials.yaml``; Kimi Desktop: ``bridge-store/token-store.json``,
cookies and browser storage), so an import copies and reads
only the chat files that ``select`` lists for the provider (an allowlist), never a symlink, and never
runs the tools' programs. Each provider adds a branch to ``_CHAT_FILES`` and ``_PARSERS``.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any

from . import importers

# deepseek is the older DeepSeek TUI store (~/.deepseek); dsh is the current DeepSeek Harness store (~/.dsh, web and terminal).
# kimi_desktop is the agent of the Kimi desktop app (its home is kimi-desktop in ~/Library/Application Support).
PROVIDERS = ("deepseek", "dsh", "kimi", "kimi_desktop", "gemini", "qwen")
NAMES = {"deepseek": "DeepSeek TUI", "dsh": "DeepSeek Harness", "kimi": "Kimi CLI", "kimi_desktop": "Kimi Desktop", "gemini": "Gemini CLI", "qwen": "Qwen Code"}
HOMES = {"deepseek": ".deepseek", "dsh": ".dsh", "kimi": ".kimi", "kimi_desktop": "kimi-desktop", "gemini": ".gemini", "qwen": ".qwen"}
# The folder inside each home that holds the conversations.
FOLDERS = {"deepseek": "sessions", "dsh": "sessions", "kimi": "sessions", "kimi_desktop": "daimon-share", "gemini": "tmp", "qwen": "projects"}


def folder_provider(path: Path) -> str | None:
    """The provider whose home folder, or conversation folder inside the home, ``path`` is by name."""
    path = Path(path).expanduser()
    if path.is_symlink() or not path.is_dir():
        return None
    path = path.resolve()
    for provider in PROVIDERS:
        if path.name == HOMES[provider] or (path.name == FOLDERS[provider] and path.parent.name == HOMES[provider]):
            return provider
    return None


def home_provider(path: Path) -> str | None:
    """The provider whose home folder ``path`` is or lies inside, by folder name (``..`` removed, and again
    with links resolved); only that provider's adapter may read it."""
    path = Path(path).expanduser()
    candidates = [Path(os.path.abspath(path))]
    try:
        candidates.append(path.resolve())
    except (OSError, RuntimeError):  # a symlink loop: only the names as given are checked (the copy refuses links)
        pass
    for candidate in candidates:
        for part in reversed(candidate.parts):
            for provider in PROVIDERS:
                if part.lower() == HOMES[provider]:
                    return provider
    return None


def detect(path: Path) -> str | None:
    """The provider when ``path`` is its home or conversation folder and holds its chat files."""
    provider = folder_provider(path)
    return provider if provider and select(path, provider) else None


def _home(path: Path, provider: str) -> Path:
    """The home of a selected home or conversation folder; a library snapshot is laid out as a home."""
    return path.parent if path.name == FOLDERS[provider] else path


def _direct_files(folder: Path, suffix: str) -> list[Path]:
    """Regular files ending in ``suffix`` directly inside ``folder``; symlinks are neither listed nor entered."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    return [path for path in sorted(folder.iterdir()) if path.name.endswith(suffix) and not path.is_symlink() and path.is_file()]


def _deepseek_files(home: Path) -> list[Path]:
    # Not sessions/checkpoints/ or sessions/<id>/artifacts/: only the session files themselves.
    return _direct_files(home / "sessions", ".json")


def _regular(path: Path) -> bool:
    return path.is_file() and not path.is_symlink()


def _folders(folder: Path) -> list[Path]:
    """Real sub-folders of ``folder``; a symlinked folder is neither listed nor entered."""
    if folder.is_symlink() or not folder.is_dir():
        return []
    return [path for path in sorted(folder.iterdir()) if path.is_dir() and not path.is_symlink()]


def _dsh_files(home: Path) -> list[Path]:
    # sessions/<cwd folder>/session-<id>/session.jsonl.zstd (v3) and session.v4.jsonl.zstd (v4) only: never .credentials.yaml,
    # .anonymous-user-id, settings.yaml*, profiles/, cache/, attachments/, storages/, llm-deepseek/ or session.lock.
    return [path for project in _folders(home / "sessions") for session in _folders(project) if session.name.startswith("session-")
            for path in (session / "session.jsonl.zstd", session / "session.v4.jsonl.zstd") if _regular(path)]


def _kimi_files(home: Path) -> list[Path]:
    # sessions/<hash>/<uuid>/{context,wire}.jsonl, plus kimi.json (project paths) only next to chats.
    files = []
    for project in _folders(home / "sessions"):
        for session in _folders(project):
            files.extend(path for path in (session / "context.jsonl", session / "wire.jsonl") if _regular(path))
    if files and _regular(home / "kimi.json"):
        files.append(home / "kimi.json")
    return files


# The folder of the Kimi desktop app's home that holds its agent's conversations, one <work dir>/<session> folder each.
_KIMI_DESKTOP_SESSIONS = ("daimon-share", "daimon", "runtime", "kimi-code", "home", "sessions")


def _real_folder(folder: Path, *names: str) -> Path | None:
    """``folder`` joined with ``names`` when each step is a real folder; a symlinked step is never entered."""
    for name in names:
        folder = folder / name
        if folder.is_symlink() or not folder.is_dir():
            return None
    return folder


def _kimi_desktop_files(home: Path) -> list[Path]:
    # In the sessions folder, <wd>/conv-<id>/agents/main/wire.jsonl and <wd>/conv-<id>/state.json only: never the ctitle-* title
    # helpers, a session's logs/, media/, notify/, blobs or tasks, nor config.toml, device_id, bridge-store/, cookies, browser
    # storage, remote-control/, sentry/ or the bundled runtime.
    sessions = _real_folder(home, *_KIMI_DESKTOP_SESSIONS)
    files = []
    for project in _folders(sessions) if sessions else []:
        for session in _folders(project):
            if session.name.startswith("conv-"):
                main = _real_folder(session, "agents", "main")
                files += [path for path in (main / "wire.jsonl" if main else None, session / "state.json") if path and _regular(path)]
    return files


def _gemini_files(home: Path) -> list[Path]:
    # tmp/<hash>/chats/*.json only: not tmp/<hash>/logs.json, not tmp/bin, never antigravity/ or the home's settings.
    return [path for project in _folders(home / "tmp") if project.name != "bin" for path in _direct_files(project / "chats", ".json")]


def _qwen_files(home: Path) -> list[Path]:
    # projects/<dir>/chats/*.jsonl only: never settings.json, installation_id, tmp/, debug/, usage/ or extensions/.
    return [path for project in _folders(home / "projects") for path in _direct_files(project / "chats", ".jsonl")]


def select(path: Path, provider: str) -> list[tuple[Path, str]]:
    """(file, path relative to the provider's home) of the allowlisted chat files; never a symlink."""
    if provider not in PROVIDERS:
        raise ValueError("Unsupported source provider.")
    path = Path(path).expanduser()
    chat_files = _CHAT_FILES.get(provider)
    if not chat_files or path.is_symlink() or not path.is_dir():
        return []
    home = _home(path.resolve(), provider)
    if home.name in HOMES.values() and home.name != HOMES[provider]:
        return []  # another tool's home is never read with this provider's allowlist (Gemini's would list ~/.qwen/tmp)
    return [(file, file.relative_to(home).as_posix()) for file in chat_files(home)]


_ROTATED = re.compile(r"context_[0-9]+\.jsonl")  # Kimi renames context.jsonl to this on /clear and compaction


def _has_wire_events(path: Path) -> bool:
    """Whether a Kimi wire log holds at least one event (read-only; stops at the first)."""
    try:
        with path.open("r", encoding="utf-8-sig", errors="replace") as stream:
            for raw in stream:
                try:
                    row = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("message"), dict) and isinstance(row["message"].get("type"), str):
                    return True
    except OSError:
        pass
    return False


def notices(path: Path, provider: str) -> list[dict]:
    """Warnings about the source folder that its copied chat files cannot show: for Kimi, a rotated
    ``context_<N>.jsonl`` (by file name only) in a session folder whose history comes from context.jsonl because
    it has no wire log, so that earlier history is not imported."""
    if provider != "kimi" or not select(path, provider):
        return []
    home = _home(Path(path).expanduser().resolve(), provider)
    found = []
    for project in _folders(home / "sessions"):
        for session in _folders(project):
            wire = session / "wire.jsonl"
            if _regular(wire) and _has_wire_events(wire):
                continue
            found += [{"code": "kimi_rotated_context", "file": rotated.relative_to(home).as_posix(),
                       "message": "Earlier Kimi history in this rotated file was not imported (the session has no wire.jsonl log)."}
                      for rotated in _direct_files(session, ".jsonl") if _ROTATED.fullmatch(rotated.name)]
    return found


class _Reader(importers._Reader):
    """The importers reader limited to the allowlisted files: nothing else is listed, read or linked as an image."""
    def __init__(self, home: Path, files: list[Path]):
        self._allowed = files
        super().__init__(home)

    def _files(self) -> list[Path]:
        return list(self._allowed)


def _content_id(record: dict, seen: dict[str, int]) -> str:
    """A native id from a record's content (role, kind, block type, then its tool id, else its text and images) and
    how often that same content came earlier in the file: a rewritten file keeps the ids of what it kept."""
    metadata = record["metadata"]
    basis = metadata.get("tool_id") or [record["text"], record["media_keys"]]
    key = importers._hash(json.dumps([record["role"], record["kind"], metadata.get("block_type", ""), basis], ensure_ascii=False))[:24]
    seen[key] = seen.get(key, 0) + 1
    return f"content:{key}:{seen[key]}"


def _deepseek(reader: _Reader) -> list[dict]:
    """One session per file: {metadata, messages[{role, content}], system_prompt}; no per-message time."""
    sessions = []
    for path in reader.files:
        data = reader.json(path)
        if data is None:  # reader.json warned (a half-written file)
            continue
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            reader.warn("unrecognized_session_file", path)
            continue
        meta = data["metadata"] if isinstance(data.get("metadata"), dict) else {}
        created = meta.get("created_at")
        relative = reader.relative(path)
        session = importers._session("deepseek:" + str(meta.get("id") or path.stem), "deepseek", str(meta.get("title") or ""), str(meta.get("workspace") or ""))
        session["created_at"], session["updated_at"] = importers._date(created), importers._date(meta.get("updated_at"))
        session["metadata"] = {"model": str(meta.get("model") or ""), "mode": str(meta.get("mode") or ""), "historical": True, "preserve_source_order": True}
        collector, seen = importers._Collector(), {}
        if data.get("system_prompt"):
            collector.add(importers._message("system-prompt", "system", "context", importers._text(data["system_prompt"]), relative, timestamp=created))
        for index, message in enumerate(data["messages"]):
            if not isinstance(message, dict):
                reader.warn("invalid_chat_message", path)
                continue
            role = message.get("role") if message.get("role") in ("user", "assistant", "tool", "system") else "system"
            for record in importers._blocks(reader, message.get("content", ""), role, f"message:{index}", path, timestamp=created):
                record["id"] = _content_id(record, seen)  # not the list position: the tool may rewrite the list shorter
                collector.add(record)
        sessions.append(importers._finish(session, collector))
    return sessions


def _kimi_projects(reader: _Reader) -> dict[str, str]:
    """{session folder name: work dir} from kimi.json. Kimi names a session folder by the md5 hex of the
    work-dir path (``<kaos>_<md5>`` for a non-local one); no match leaves the project empty."""
    path = reader.root / "kimi.json"
    data = reader.json(path) if path in reader.file_set else None
    projects = {}
    for entry in (data.get("work_dirs") if isinstance(data, dict) and isinstance(data.get("work_dirs"), list) else []):
        if isinstance(entry, dict) and isinstance(entry.get("path"), str):
            projects[hashlib.md5(entry["path"].encode("utf-8"), usedforsecurity=False).hexdigest()] = entry["path"]
    return projects


def _kimi_wire(reader: _Reader, path: Path) -> list[tuple[int, Any, str, dict]]:
    events = []
    for line, row in reader.jsonl(path):
        message = row.get("message")
        if isinstance(message, dict) and isinstance(message.get("type"), str):
            events.append((line, row.get("timestamp"), message["type"], message["payload"] if isinstance(message.get("payload"), dict) else {}))
    return events


def _kimi_call(call: Any) -> dict | None:
    """A Kimi tool call (arguments are a JSON string) as a tool_use block."""
    function = call.get("function") if isinstance(call, dict) else None
    if not isinstance(function, dict):
        return None
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments) if arguments.strip() else {}
        except json.JSONDecodeError:
            pass
    return {"type": "tool_use", "id": str(call.get("id", "")), "name": str(function.get("name") or "tool"), "input": arguments if arguments is not None else {}}


def _kimi_result(call_id: str, content: Any, is_error: bool) -> list[dict]:
    """A tool_result block for the text parts, plus an image block for each image part."""
    parts = content if isinstance(content, list) else [content]
    text = [part for part in parts if not (isinstance(part, dict) and part.get("type") == "image_url")]
    blocks = [{"type": "tool_result", "tool_use_id": call_id, "content": text, "is_error": is_error}]
    return blocks + [part for part in parts if isinstance(part, dict) and part.get("type") == "image_url"]


def _kimi_context(reader: _Reader, path: Path, collector: importers._Collector) -> None:
    """The session from context.jsonl, used only when there is no wire log. Every record is dated by the file's
    modification time; ids come from content because Kimi rewrites this file (and rotates it on /clear)."""
    try:
        stamp = importers._date(path.stat().st_mtime)
    except OSError:
        stamp = ""
    seen: dict[str, int] = {}
    for line, row in reader.jsonl(path):
        role, content, ident = row.get("role"), row.get("content", ""), f"context:{line}"
        if role == "_system_prompt":
            records = [importers._message(ident, "system", "context", importers._text(content), reader.relative(path), line, stamp)]
        elif role == "user":
            records = importers._blocks(reader, content, "user", ident, path, line, stamp)
        elif role == "assistant":
            parts = content if isinstance(content, list) else [content]
            parts = [{"type": "thinking", "thinking": part.get("think", "")} if isinstance(part, dict) and part.get("type") == "think" else part for part in parts]
            calls = [block for block in map(_kimi_call, row.get("tool_calls") or []) if block]
            records = importers._blocks(reader, parts + calls, "assistant", ident, path, line, stamp)
        elif role == "tool":
            records = importers._blocks(reader, _kimi_result(str(row.get("tool_call_id", "")), content, False), "tool", ident, path, line, stamp)
        else:
            records = []
        for record in records:
            record["id"] = _content_id(record, seen)
            collector.add(record)


def _add_parts(reader: _Reader, path: Path, parts: list, collector: importers._Collector, empty_thinking: bool = True) -> None:
    """Adds the (line, time, "thinking" or "text", text) content parts of a Kimi wire log seen since its last other line, then
    empties ``parts``. A step's text arrives in parts: consecutive parts of one kind make one record, with the id, line and time
    of the first. Without ``empty_thinking``, a thinking run with no text makes no record (not a placeholder)."""
    merged = []
    for line, stamp, kind, text in parts:
        if merged and merged[-1][2] == kind:
            merged[-1][3] += text
        else:
            merged.append([line, stamp, kind, text])
    for line, stamp, kind, text in merged:
        if kind == "thinking" and not empty_thinking and not text.strip():
            continue
        block = {"type": "thinking", "thinking": text} if kind == "thinking" else {"type": "text", "text": text}
        for record in importers._blocks(reader, [block], "assistant", f"wire:{line}", path, line, stamp):
            collector.add(record)
    parts.clear()


def _kimi_rebuild(reader: _Reader, path: Path, wire: list, collector: importers._Collector) -> None:
    """The session from wire events: a user turn per TurnBegin (slash commands included), thinking and text per
    step, each final ToolCall and its ToolResult. The log is append-only, so its line ids stay stable."""
    relative, parts = reader.relative(path), []
    for line, stamp, kind, payload in wire:
        if kind == "ContentPart":
            if payload.get("type") == "think":
                parts.append((line, stamp, "thinking", str(payload.get("think") or "")))
            elif payload.get("type") == "text":
                parts.append((line, stamp, "text", str(payload.get("text") or "")))
            continue
        _add_parts(reader, path, parts, collector)
        ident = f"wire:{line}"
        if kind == "TurnBegin":
            records = importers._blocks(reader, payload.get("user_input", ""), "user", ident, path, line, stamp)
        elif kind == "ToolCall":
            block = _kimi_call(payload)
            records = importers._blocks(reader, [block], "assistant", ident, path, line, stamp) if block else []
        elif kind == "ToolResult" and isinstance(payload.get("return_value"), dict):
            value = payload["return_value"]
            records = importers._blocks(reader, _kimi_result(str(payload.get("tool_call_id", "")), value.get("output") or value.get("message") or "", bool(value.get("is_error"))), "tool", ident, path, line, stamp)
        else:
            records = []
        for record in records:
            collector.add(record)
    _add_parts(reader, path, parts, collector)


def _kimi(reader: _Reader) -> list[dict]:
    """One session per ``sessions/<hash>/<uuid>`` folder, built from its wire.jsonl when that has events (the
    append-only log of the whole history, with times). context.jsonl is rewritten on slash commands and compaction
    and rotated to context_<N>.jsonl on /clear, so it is read only when the wire log gives no conversation."""
    projects = _kimi_projects(reader)
    folders = sorted({path.parent for path in reader.files if path.name in ("context.jsonl", "wire.jsonl")})
    sessions = []
    for folder in folders:
        context, wire_path = folder / "context.jsonl", folder / "wire.jsonl"
        wire = _kimi_wire(reader, wire_path) if wire_path in reader.file_set else []
        project = projects.get(folder.parent.name.rsplit("_", 1)[-1], "")
        session = importers._session("kimi:" + folder.name, "kimi", "", project)
        session["metadata"] = {"historical": True, "preserve_source_order": True}
        collector = importers._Collector()
        if wire:
            _kimi_rebuild(reader, wire_path, wire, collector)
        if not any(m["role"] != "system" for m in collector.messages) and context in reader.file_set:
            collector = importers._Collector()
            _kimi_context(reader, context, collector)
        if any(m["role"] != "system" for m in collector.messages):
            sessions.append(importers._finish(session, collector))
    return sessions


def _kimi_desktop_output(output: Any) -> list:
    """The parts of a desktop tool output, with each image part (``imageUrl`` or ``image_url``) as a Kimi CLI image part when its
    url is a data: URI, else as the text note "[image not imported]": the app keeps such an image as a blob reference (``blobref:``,
    ``kimi-file:``), and blobs are never copied."""
    parts = []
    for part in output if isinstance(output, list) else [output]:
        if isinstance(part, dict) and part.get("type") == "image_url":
            image = part.get("imageUrl") or part.get("image_url")
            url = image.get("url") if isinstance(image, dict) else image
            if isinstance(url, str) and url.startswith("data:"):
                part = {"type": "image_url", "image_url": {"url": url}}
            else:
                part = {"type": "text", "text": "[image not imported]"}
        parts.append(part)
    return parts


def _kimi_desktop_rebuild(reader: _Reader, path: Path, collector: importers._Collector) -> None:
    """Records from a desktop wire log (flat lines {type, time, …}), in file order: the owner's prompts (``turn.prompt`` from origin
    kind "user"), and from ``context.append_loop_event`` its thinking and text parts (a thinking run with no text is skipped), tool
    calls and tool results. Every other line and event (the system prompt, tool registrations, requests, usage, settings, step and
    turn markers, forks, compaction) is skipped. The log is append-only, so its line ids stay stable."""
    parts = []
    for line, row in reader.jsonl(path):
        kind, stamp = row.get("type"), row.get("time")
        event = row["event"] if kind == "context.append_loop_event" and isinstance(row.get("event"), dict) else {}
        if event.get("type") == "content.part":
            part = event["part"] if isinstance(event.get("part"), dict) else {}
            if part.get("type") == "think":
                parts.append((line, stamp, "thinking", str(part.get("think") or "")))
            elif part.get("type") == "text":
                parts.append((line, stamp, "text", str(part.get("text") or "")))
            continue
        _add_parts(reader, path, parts, collector, empty_thinking=False)
        ident, records = f"wire:{line}", []
        if kind == "turn.prompt":
            origin = row["origin"] if isinstance(row.get("origin"), dict) else {}
            if origin.get("kind") == "user":
                records = importers._blocks(reader, row.get("input", ""), "user", ident, path, line, stamp)
        elif event.get("type") == "tool.call":  # args are an object; the call is shaped as a Kimi CLI call
            block = _kimi_call({"id": event.get("toolCallId") or "", "function": {"name": event.get("name"), "arguments": event.get("args")}})
            records = importers._blocks(reader, [block], "assistant", ident, path, line, stamp)
        elif event.get("type") == "tool.result":
            result = event["result"] if isinstance(event.get("result"), dict) else {}
            blocks = _kimi_result(str(event.get("toolCallId") or ""), _kimi_desktop_output(result.get("output", "")), bool(result.get("isError")))
            records = importers._blocks(reader, blocks, "tool", ident, path, line, stamp)
        for record in records:
            collector.add(record)
    _add_parts(reader, path, parts, collector, empty_thinking=False)


def _kimi_desktop(reader: _Reader) -> list[dict]:
    """One session per ``conv-<id>`` folder, from its wire log ``agents/main/wire.jsonl`` and its ``state.json``: {title, workDir
    (older) or cwd (newer), createdAt (an ISO time, or ms), forkedFrom?}. A folder whose log has no record gives no session.
    Without a readable state.json the title is the first prompt, the project is empty and the start is the first record's time.
    A conversation id already imported from another work-dir folder is skipped with a warning (never merged, never renamed)."""
    sessions, imported = [], set()
    for wire in [path for path in reader.files if path.name == "wire.jsonl"]:
        folder = wire.parents[2]  # conv-<id>/agents/main/wire.jsonl
        if "kimi_desktop:" + folder.name in imported:
            reader.warn("duplicate_session_id", wire)
            continue
        state_path = folder / "state.json"
        state = reader.json(state_path) if state_path in reader.file_set else None
        state = state if isinstance(state, dict) else {}
        session = importers._session("kimi_desktop:" + folder.name, "kimi_desktop", str(state.get("title") or ""),
                                     str(state.get("workDir") or state.get("cwd") or ""))
        session["created_at"] = importers._date(state.get("createdAt"))
        session["metadata"] = {"historical": True, "preserve_source_order": True}
        if state.get("forkedFrom"):
            session["metadata"]["forked_from"] = str(state["forkedFrom"])
        collector = importers._Collector()
        _kimi_desktop_rebuild(reader, wire, collector)
        if any(m["role"] != "system" for m in collector.messages):
            sessions.append(importers._finish(session, collector))
            imported.add(session["id"])
    return sessions


_FAILED = ("error", "cancelled")  # tool-call statuses of Gemini CLI and Qwen Code that mean the call did not succeed


def _response_text(response: Any) -> Any:
    """A function response's ``output`` and ``error`` text, else the whole response (shown as JSON)."""
    if isinstance(response, dict):
        texts = [response[key] for key in ("output", "error") if isinstance(response.get(key), str)]
        if texts:
            return "\n".join(texts)
    return response


def _parts(content: Any, failed: bool = False, call_id: str = "") -> list:
    """Gemini-style parts (Gemini CLI and Qwen Code) as importers blocks: ``text`` → text (thinking when
    ``thought`` is true), ``functionCall`` → tool call, ``functionResponse`` → tool result (``failed``;
    ``call_id`` when the part has no id). A string is text; any other part is kept as a metadata record."""
    blocks = []
    for part in content if isinstance(content, list) else [content]:
        if not isinstance(part, dict):
            blocks.append(part)
        elif isinstance(part.get("functionCall"), dict):
            call = part["functionCall"]
            blocks.append({"type": "tool_use", "id": str(call.get("id") or call_id), "name": str(call.get("name") or "tool"),
                           "input": call["args"] if call.get("args") is not None else {}})
        elif isinstance(part.get("functionResponse"), dict):
            response = part["functionResponse"]
            blocks.append({"type": "tool_result", "tool_use_id": str(response.get("id") or call_id),
                           "content": _response_text(response.get("response")), "is_error": failed})
        elif isinstance(part.get("text"), str):
            blocks.append({"type": "thinking", "thinking": part["text"]} if part.get("thought") is True else {"type": "text", "text": part["text"]})
        else:
            blocks.append(part)
    return blocks


def _gemini_records(reader: _Reader, path: Path, message: dict, index: int) -> list[dict]:
    """The records of one Gemini CLI message: thoughts, content, then each tool call and its result."""
    ident, stamp, kind = f"message:{message.get('id') or index}", message.get("timestamp"), message.get("type")
    if kind == "user":
        return importers._blocks(reader, _parts(message.get("content")), "user", ident, path, 0, stamp)
    if kind != "gemini":  # info, error and other notices
        records = importers._blocks(reader, _parts(message.get("content")), "system", ident, path, 0, stamp)
        for record in records:
            record["kind"] = "metadata"
        return records
    records = []
    for n, thought in enumerate(message["thoughts"] if isinstance(message.get("thoughts"), list) else []):
        text = "\n\n".join(str(thought[key]) for key in ("subject", "description") if thought.get(key)) if isinstance(thought, dict) else ""
        if text:
            records += importers._blocks(reader, [{"type": "thinking", "thinking": text}], "assistant", f"{ident}:thought:{n}", path, 0, thought.get("timestamp") or stamp)
    records += importers._blocks(reader, _parts(message.get("content")), "assistant", ident, path, 0, stamp)
    for n, call in enumerate(message["toolCalls"] if isinstance(message.get("toolCalls"), list) else []):
        if not isinstance(call, dict):
            continue
        call_id, when = str(call.get("id") or n), call.get("timestamp") or stamp
        records += importers._blocks(reader, _parts([{"functionCall": call}], call_id=call_id), "assistant", f"{ident}:call:{call_id}", path, 0, when)
        result = call.get("result") or [{"functionResponse": {"response": call.get("resultDisplay")}}]
        records += importers._blocks(reader, _parts(result, call.get("status") in _FAILED, call_id), "tool", f"{ident}:result:{call_id}", path, 0, when)
    return records


def _gemini(reader: _Reader) -> list[dict]:
    """One session per ``tmp/<hash>/chats/*.json``: {sessionId, projectHash, startTime, lastUpdated, summary,
    messages[{id, timestamp, type, content, thoughts?, toolCalls?}]}. A file without a conversation gives no session."""
    try:
        home = str(Path.home())
    except RuntimeError:  # no home folder known: the project stays empty
        home = ""
    home_hash = hashlib.sha256(home.encode("utf-8")).hexdigest()  # Gemini names a project by the sha256 of its folder
    sessions = []
    for path in reader.files:
        data = reader.json(path)
        if data is None:  # reader.json warned (a half-written file)
            continue
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            reader.warn("unrecognized_session_file", path)
            continue
        project = home if home and data.get("projectHash") == home_hash else ""
        session = importers._session("gemini:" + str(data.get("sessionId") or path.stem), "gemini", str(data.get("summary") or ""), project)
        session["created_at"], session["updated_at"] = importers._date(data.get("startTime")), importers._date(data.get("lastUpdated"))
        session["metadata"] = {"historical": True, "preserve_source_order": True}
        collector = importers._Collector()
        for index, message in enumerate(data["messages"]):
            if not isinstance(message, dict):
                reader.warn("invalid_chat_message", path)
                continue
            for record in _gemini_records(reader, path, message, index):
                collector.add(record)
        if any(m["role"] != "system" for m in collector.messages):
            sessions.append(importers._finish(session, collector))
    return sessions


def _qwen(reader: _Reader) -> list[dict]:
    """One session per ``projects/<dir>/chats/<id>.jsonl``, one record per line: {uuid, sessionId, timestamp, cwd,
    type: user|assistant|tool_result|system, message{role, parts}, toolCallResult?{callId, status}}. System records
    (slash commands, telemetry, compression) are skipped; a file with no other record gives no session."""
    roles = {"user": "user", "assistant": "assistant", "tool_result": "tool"}
    sessions = []
    for path in reader.files:
        session, collector = None, importers._Collector()
        for line, row in reader.jsonl(path):
            role = roles.get(row["type"]) if isinstance(row.get("type"), str) else None
            if role is None:
                continue
            if session is None:
                session = importers._session("qwen:" + str(row.get("sessionId") or path.stem), "qwen")
                session["metadata"] = {"historical": True, "preserve_source_order": True}
            if row.get("cwd") and not session["project"]:
                session["project"] = str(row["cwd"])
            message = row["message"] if isinstance(row.get("message"), dict) else {}
            result = row["toolCallResult"] if isinstance(row.get("toolCallResult"), dict) else {}
            parts = _parts(message.get("parts"), result.get("status") in _FAILED, str(result.get("callId") or ""))
            for record in importers._blocks(reader, parts, role, str(row.get("uuid") or f"line:{line}"), path, line, row.get("timestamp")):
                collector.add(record)
        if session and collector.messages:
            sessions.append(importers._finish(session, collector))
    return sessions


def _dsh_parts(content: Any) -> list:
    """DeepSeek Harness content blocks as importers blocks: ``reasoning`` → thinking, ``tool-call`` (arguments are a JSON string)
    → tool call, ``tool-result`` → tool result (failed when ``isError``), ``image`` → an "[image]" note (the attachment is not
    copied). Text blocks and strings stay as they are; any other block is kept as a metadata record."""
    blocks = []
    for part in content if isinstance(content, list) else [content]:
        kind = part.get("type") if isinstance(part, dict) else None
        if kind == "reasoning":
            blocks.append({"type": "thinking", "thinking": part.get("text") or ""})
        elif kind == "tool-call":  # the same shape as a Kimi call once its fields are named alike
            blocks.append(_kimi_call({"id": part.get("id") or "", "function": {"name": part.get("name"), "arguments": part.get("arguments")}}))
        elif kind == "tool-result":
            blocks.append({"type": "tool_result", "tool_use_id": str(part.get("toolCallId") or ""), "content": part.get("content"), "is_error": bool(part.get("isError"))})
        elif kind == "image":
            blocks.append({"type": "text", "text": "[image]"})
        else:
            blocks.append(part)
    return blocks


def _dsh(reader: _Reader) -> list[dict]:
    """One session per ``sessions/<folder>/session-<id>/session[.v4].jsonl.zstd``: a header line {type: "session", id, createdAt,
    cwd, …}, then events {type, seq, time, data}. Kept in file order: the system prompt, the owner's messages (``source.kind``
    "user"; goal, context, skill-catalog, approval and plugin messages are injected, not the owner's words), messages spliced in
    from the inbox (once per message id), the assistant's text, reasoning and tool calls, tool results (v3: tool-result blocks of
    a user-role message; v4: a tool-role message) and the last title. Streaming chunk lines (``seq0``) and all other events are
    skipped. The project is the header's cwd: the folder name is a lossy encoding of it and is not decoded."""
    sessions, imported = [], set()
    for path in reader.files:
        rows = reader.jsonl(path)
        first = next(rows, None)
        if first is None:  # empty, or unreadable (reader.jsonl warned)
            continue
        header = first[1]
        if header.get("type") != "session":
            reader.warn("unrecognized_session_file", path)
            continue
        # Without a header id, the folder session-<id> gives the same id a header would.
        native = str(header.get("id") or path.parent.name.removeprefix("session-"))
        if "dsh:" + native in imported:  # the same id in another file: skipped, never merged or renamed
            reader.warn("duplicate_session_id", path)
            continue
        session = importers._session("dsh:" + native, "dsh", "", str(header.get("cwd") or ""))
        session["created_at"] = importers._date(header.get("createdAt"))
        session["metadata"] = {"historical": True, "preserve_source_order": True}
        collector, seen = importers._Collector(), set()
        for line, row in rows:
            if "seq0" in row:  # a v3 streaming chunk; its final message is a line of its own
                continue
            kind, stamp = row.get("type"), row.get("time")
            data = row["data"] if isinstance(row.get("data"), dict) else {}
            message = data["message"] if isinstance(data.get("message"), dict) else {}
            records = []
            if kind in ("user/message", "agent/inbox/spliced"):
                inserted = data["inserted"] if isinstance(data.get("inserted"), list) else []
                for n, item in enumerate([data] if kind == "user/message" else [item for item in inserted if isinstance(item, dict)]):
                    ident = str(item.get("id") or f"line:{line}:{n}")
                    source = item["source"] if isinstance(item.get("source"), dict) else {}
                    # A user/message is the owner's by its source kind; a spliced item must also have the user role.
                    owner = source.get("kind") == "user" and (kind == "user/message" or item.get("role") == "user")
                    if ident not in seen and owner:
                        records += importers._blocks(reader, _dsh_parts(item.get("content")), "user", ident, path, line, stamp)
                    seen.add(ident)
            elif kind == "assistant/message":
                ident = str(message.get("id") or f"line:{line}")
                records = importers._blocks(reader, _dsh_parts(message.get("content")), "assistant", ident, path, line, stamp)
            elif kind == "tool/result":
                results = [{**message, "type": "tool-result"}] if message.get("role") == "tool" else message.get("content")  # v4, else v3
                for n, block in enumerate(_dsh_parts(results)):
                    if isinstance(block, dict) and block.get("type") == "tool_result":
                        ident = "tool-result:" + block["tool_use_id"] if block["tool_use_id"] else f"line:{line}:{n}"
                        records += importers._blocks(reader, [block], "tool", ident, path, line, stamp)
            elif kind == "system/message":
                text = importers._text(data.get("content"))
                if text:
                    records = [importers._message(f"system:{row.get('seq', line)}", "system", "context", text, reader.relative(path), line, stamp)]
            elif kind == "session/title" and isinstance(data.get("title"), str) and data["title"].strip():
                session["title"] = data["title"]  # the last one wins
            for record in records:
                collector.add(record)
        if any(m["role"] != "system" for m in collector.messages):
            sessions.append(importers._finish(session, collector))
            imported.add(session["id"])
    return sessions


_CHAT_FILES = {"deepseek": _deepseek_files, "dsh": _dsh_files, "kimi": _kimi_files, "kimi_desktop": _kimi_desktop_files, "gemini": _gemini_files,
               "qwen": _qwen_files}
_PARSERS = {"deepseek": _deepseek, "dsh": _dsh, "kimi": _kimi, "kimi_desktop": _kimi_desktop, "gemini": _gemini, "qwen": _qwen}


def parse(base: Path, provider: str) -> dict:
    """{"sessions", "warnings", "media"} from the allowlisted chat files of ``base`` (a home, its
    conversation folder or a library snapshot of either), in the importers' session/message shape."""
    files = select(base, provider)
    if not files:
        return {"sessions": [], "warnings": [], "media": {}}
    reader = _Reader(_home(Path(base).expanduser().resolve(), provider), [path for path, _ in files])
    return {"sessions": _PARSERS[provider](reader), "warnings": reader.warnings, "media": reader.media}
