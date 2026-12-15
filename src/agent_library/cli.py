"""One portable command-line entry point for the same local library as the UI."""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

from . import __version__, agent_sources, endpoint, harness, query, reader, settings
from .backup import backup_library, restore_library, verify_backup, with_auto_backup
from .brief import build_brief, home_as_tilde, render_brief
from .core import LibraryStore
from .handoff import context_pack, get_handoff
from .ingest import import_source


LANG_HELP = "Language of the brief and prompt (default: the settings' ui.language, else en)"
# Commands that open libraries first lock protected libraries again (a writer may have been killed). Not `read`: it is
# the receiving agent's read-only path. `serve` does it in the app; protect and unprotect change the locks themselves.
RELOCK_COMMANDS = {"libraries", "import", "search", "show", "handoff", "brief", "brief-save", "backup", "verify", "rollback",
                   "accept-integrity", "doctor"}


def build_parser():
    parser = argparse.ArgumentParser(prog="agent-library", description="Read, search and continue agent conversations locally.")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--home", type=Path, default=Path(os.environ.get("AGENT_LIBRARY_HOME", "~/.agent-library")).expanduser(), help="Private data directory, outside the source repository")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Open the local reading application")
    serve.add_argument("--port", type=int, default=0)
    serve.add_argument("--open", action="store_true", help="Open the local address in a browser")
    commands.add_parser("libraries", help="List independent libraries")
    create = commands.add_parser("create", help="Create an empty library")
    create.add_argument("name")
    ingest = commands.add_parser("import", help="Snapshot and import history without changing the source")
    ingest.add_argument("library_id")
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--provider", choices=["auto", "claude", "claude_code", "cowork", "codex", "agent_library", *agent_sources.PROVIDERS], default="auto")
    ingest.add_argument("--dataset", default="default")
    legacy = commands.add_parser("migrate-legacy", help="Copy an existing normalized archive into a new independent library")
    legacy.add_argument("archive", type=Path)
    legacy.add_argument("--source-root", type=Path, required=True, help="Explicit root containing the preserved raw sources")
    legacy.add_argument("--name", default="Claude Database")
    search = commands.add_parser("search", help="Search visible messages, titles and projects")
    search.add_argument("library_id")
    search.add_argument("query")
    search.add_argument("--provider", default="")
    search.add_argument("--all", action="store_true", help="Include subagents, partial histories and context records")
    show = commands.add_parser("show", help="Read a bounded message window")
    show.add_argument("library_id")
    show.add_argument("session_id")
    show.add_argument("--before", type=int)
    show.add_argument("--limit", type=int, default=40)
    show.add_argument("--details", action="store_true")
    handoff = commands.add_parser("handoff", help="Create a portable context pack or print a handoff prompt")
    handoff.add_argument("library_id")
    handoff.add_argument("session_id")
    handoff.add_argument("--target", choices=["generic", "codex", "claude"], default="generic")
    handoff.add_argument("--lang", choices=settings.LANGUAGES, help=LANG_HELP)
    handoff.add_argument("--output", type=Path)
    handoff.add_argument("--mode", choices=["a", "b"], default="b",
                         help="a: local agent (short brief, isolated read-only copy and commands); b: web chat (masked, self-contained)")
    handoff.add_argument("--request", default="", help="What you want next, in one line (optional)")
    brief = commands.add_parser("brief", help="Print the rules brief, or a prompt that lets your own agent refine it")
    brief.add_argument("library_id")
    brief.add_argument("session_id")
    brief.add_argument("--producer", choices=["rules", "agent", "endpoint"], default="rules",
                       help="rules: print the rules brief; agent: print a prompt for your own agent (on stdout; the isolated "
                            "read-only copy it reads and the file it writes are listed on stderr); endpoint: let the model "
                            "endpoint in the settings refine the brief (the brief on stdout; progress and checks on stderr; not saved)")
    brief.add_argument("--detail", choices=list(endpoint.DETAILS),
                       help="With --producer endpoint: how much the model reads. fast: with a request, the related task and "
                            "the latest 100 records; without one, only messages and commands; least detail. balanced "
                            "(recommended): with a request, the related task, the records the rules brief cites and the "
                            "latest 300 records; skips read-only command output. full: every record (slowest). Default: the "
                            "setting endpoint.detail (balanced unless changed)")
    brief_save = commands.add_parser("brief-save", help="Compare a refined brief with the rules skeleton; save it with --confirm")
    brief_save.add_argument("library_id")
    brief_save.add_argument("session_id")
    brief_save.add_argument("file", type=Path, help="The refined brief (UTF-8 Markdown), e.g. <inbox>/brief.md")
    brief_save.add_argument("--producer", choices=["rules", "agent", "endpoint"], default="agent")
    brief_save.add_argument("--confirm", action="store_true", help="Save the brief; without it only the diff and checks are printed")
    for sub in (brief, brief_save):
        sub.add_argument("--mode", choices=["a", "b"], default="b", help="a: local agent; b: web chat")
        sub.add_argument("--request", default="", help="What you want next, in one line (optional)")
        sub.add_argument("--lang", choices=settings.LANGUAGES, help=LANG_HELP)
    read = commands.add_parser("read", help="Read-only access to one conversation for a receiving agent")
    reads = read.add_subparsers(dest="read_command", required=True)
    read_outline = reads.add_parser("outline", help="Print conversation facts, record counts and all user messages (JSON)")
    read_search = reads.add_parser("search", help="Find records containing a text, case-insensitive (JSON)")
    read_show = reads.add_parser("show", help="Print full records from an ordinal on (JSON)")
    read_export = reads.add_parser("export", help="Write a locked, isolated copy and print its folder")
    for sub in (read_outline, read_search, read_show, read_export):
        sub.add_argument("library_id")
        sub.add_argument("session_id")
    read_search.add_argument("query")
    read_search.add_argument("--kinds", default="", help="Comma-separated record kinds, e.g. tool,text")
    show_from = read_show.add_mutually_exclusive_group()
    show_from.add_argument("--from-record", type=int, help="First record number (1-based, the #N of briefs)")
    show_from.add_argument("--start", type=int, default=0, help="First ordinal (0-based)")
    read_show.add_argument("--limit", type=int, default=40, help="At most 200")
    setting = commands.add_parser("settings", help="Show or change the settings (<home>/settings.json)")
    setting_commands = setting.add_subparsers(dest="settings_command", required=True)
    setting_commands.add_parser("show", help="Print the settings (never the API key)")
    setting_set = setting_commands.add_parser("set", help="Change one setting, e.g. endpoint.base_url http://127.0.0.1:18080")
    setting_set.add_argument("key", help="Dotted name, e.g. ui.language, backup.keep or endpoint.enabled")
    setting_set.add_argument("value", help='Text as it is; true/false, numbers and lists as JSON, e.g. true, 65536 or ["/Volumes/Backup"]')
    backup = commands.add_parser("backup", help="Create and verify a new private backup ZIP")
    backup.add_argument("library_id")
    backup.add_argument("output", type=Path)
    verify = commands.add_parser("verify-backup", help="Verify checksums and database in a backup")
    verify.add_argument("archive", type=Path)
    restore = commands.add_parser("restore", help="Restore into a new independent library")
    restore.add_argument("archive", type=Path)
    restore.add_argument("--name")
    verify = commands.add_parser("verify", help="Check a library's files against its integrity manifest")
    verify.add_argument("library_id")
    verify.add_argument("--full", action="store_true", help="Also compare SHA-256 hashes (slower)")
    rollback = commands.add_parser("rollback", help="Switch to the previous generation if it verifies")
    rollback.add_argument("library_id")
    accept = commands.add_parser("accept-integrity", help="Accept the current files and rewrite the manifest")
    accept.add_argument("library_id")
    accept.add_argument("--reason", required=True)
    protect = commands.add_parser("protect", help="Lock a library's records; first write any missing integrity manifest")
    protect.add_argument("library_id", nargs="?")
    protect.add_argument("--all", action="store_true", help="Protect every library")
    unprotect = commands.add_parser("unprotect", help="Remove a library's locks (manifests stay), e.g. before going back to an "
                                                      "older Agent Library version, which cannot write into protected libraries")
    unprotect.add_argument("library_id", nargs="?")
    unprotect.add_argument("--all", action="store_true", help="Unprotect every library")
    commands.add_parser("demo", help="Create a library with fictional mixed-agent records")
    doctor = commands.add_parser("doctor", help="Check environment, schema and preserved attachments")
    doctor.add_argument("library_id", nargs="?")
    return parser


_SHOWN_WARNINGS = set()


def _settings(home) -> dict:
    """``settings.load`` with its warnings printed on stderr (once per run)."""
    loaded = settings.load(home)
    for warning in loaded["warnings"]:
        if warning not in _SHOWN_WARNINGS:
            _SHOWN_WARNINGS.add(warning)
            print("Agent Library: " + warning, file=sys.stderr)
    return loaded


def _brief_report(checked: dict) -> str:
    """The diff and the checks of a refined brief, for the terminal."""
    def listed(items):
        return ["    " + line for item in items for line in item.split("\n")]

    lines = [checked["diff"] or "(No changes from the rules skeleton.)", "", "Checks:"]
    chars, budget = checked["chars"], checked["budget"]
    lines.append(f"- Too long: {chars:,} characters, but this handoff mode allows {budget:,}. A brief over the limit is saved but not used."
                 if checked["over_budget"] else f"- Length: {chars:,} of {budget:,} characters.")
    missing = checked["missing_refs"]
    lines += [f"- Lines without a record number (#N): {len(missing)}", *listed(missing)] if missing else \
             ["- Every fact line cites a record number (#N)."]
    bad = checked["bad_refs"]
    lines.append("- Record numbers not in this conversation: " + ", ".join(f"#{n}" for n in bad) if bad else
                 "- Every record number is in this conversation.")
    lines.append("- Unmasked secrets were found; they are saved as ****." if checked["unmasked_secrets"] else "- No unmasked secrets.")
    commands, partial = checked["possibly_paraphrased"], checked["incomplete_blocks"]
    if commands:
        lines += [f"- Commands not found word for word in the records (possibly paraphrased): {len(commands)}", *listed(commands)]
    if partial:
        lines += ["- Code blocks that copy only part of a script or command the rules recovered (lines may be missing): "
                  f"{len(partial)}", *listed(partial)]
    if not commands and not partial:
        lines.append("- Every quoted command appears word for word in the records.")
    stale = checked["stale_values"]  # shown only when found: the check cannot show that a brief has no stale value
    if stale:
        lines += [f"- Lines that use an older or corrected value (check them): {len(stale)}",
                  *(f"    {item['line']} — {item['value']}: newer at #{item['at']}" for item in stale)]
    return "\n".join(lines)


def _endpoint_brief(store, args) -> str:
    """Let the model endpoint refine the brief: progress and the brief-save checks go to stderr; returns the brief."""
    config = _settings(store.home)["endpoint"]
    if config["enabled"] and config["allow_remote"] and not endpoint.is_local(config["base_url"]):
        print("Warning: the model endpoint is not on this computer; the conversation is sent to it.", file=sys.stderr)
    text = endpoint.refine(store, args.library_id, args.session_id, request=args.request, mode=args.mode, lang=args.lang, config=config,
                           detail=args.detail,
                           progress=lambda stage, done, total: print(f"Model endpoint: {stage} {done}/{total}", file=sys.stderr, flush=True))
    checked = harness.check_refined(store, args.library_id, args.session_id, text, request=args.request, mode=args.mode, lang=args.lang)
    print("\n" + _brief_report(checked) + "\n\nNot saved. Review the brief and the checks; to save it, write it to a file and run "
          "brief-save with the same --mode, --request and --lang, plus --producer endpoint --confirm.", file=sys.stderr)
    return checked["text"]


def main(argv=None):
    # Windows pipes otherwise inherit a legacy code page, which cannot represent
    # many conversation texts. Keep command output and diagnostics portable UTF-8.
    # Embedded callers may replace these streams with StringIO-like objects.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors=stream.errors)
    argv = list(sys.argv[1:] if argv is None else argv)
    _SHOWN_WARNINGS.clear()  # settings warnings are printed once per run
    # Accept --home at either end, so the desktop and documented CLI agree.
    for index, item in enumerate(argv):
        if item == "--home" and index > 0 and index + 1 < len(argv):
            argv = argv[index:index + 2] + argv[:index] + argv[index + 2:]
            break
        if item.startswith("--home=") and index > 0:
            argv = [item] + argv[:index] + argv[index + 1:]
            break
    args = build_parser().parse_args(argv)
    if getattr(args, "lang", "") is None:  # commands with --lang default to the settings' interface language
        args.lang = _settings(args.home)["ui"]["language"]
    try:
        if args.command == "verify-backup":
            result = verify_backup(args.archive)
        else:
            store = LibraryStore(args.home)
            if args.command in RELOCK_COMMANDS:
                for warning in store.relock_all():
                    print("Agent Library: " + warning, file=sys.stderr)
            if args.command == "serve":
                from .server import serve
                serve(store, args.port, args.open)
                return 0
            if args.command == "create":
                result = store.create(args.name)
            elif args.command == "libraries":
                result = store.list()
            elif args.command == "import":
                result = import_source(store, args.library_id, args.source, args.provider, args.dataset)
                if not result.get("unchanged"):  # an import that published: back it up when the settings say so
                    result = with_auto_backup(store, args.library_id, result, _settings(store.home))
            elif args.command == "migrate-legacy":
                from .legacy import migrate_legacy_archive
                result = migrate_legacy_archive(store, args.archive, args.source_root, name=args.name,
                    progress=lambda phase, percent: print(json.dumps({"phase": phase, "progress": percent}), file=sys.stderr, flush=True))
                result = with_auto_backup(store, result["id"], result, _settings(store.home))
            elif args.command == "search":
                result = query.sessions(store, args.library_id, q=args.query, provider=args.provider, kind="all" if args.all else "main")
            elif args.command == "show":
                result = query.session_messages(store, args.library_id, args.session_id, before=args.before, limit=args.limit, details=args.details)
            elif args.command == "handoff":
                if args.output:
                    output = args.output.expanduser()
                    content = context_pack(store, args.library_id, args.session_id, args.target, args.lang, request=args.request)
                    output.parent.mkdir(parents=True, exist_ok=True)
                    with output.open("xb") as stream:
                        stream.write(content)
                    result = {"path": str(output.resolve()), "format": "agent-library.conversation", "version": 1,
                              "unmasked_content_warning": True}
                else:  # printing a mode-A prompt is the explicit action that exports its copy
                    print(get_handoff(store, args.library_id, args.session_id, args.target, args.lang, mode=args.mode,
                                      request=args.request, export=args.mode == "a")["prompt"])
                    return 0
            elif args.command == "brief":
                if args.detail and args.producer != "endpoint":
                    raise ValueError("--detail is only for --producer endpoint.")
                if args.producer == "rules":
                    rules = build_brief(store, args.library_id, args.session_id, request=args.request.strip(), lang=args.lang)
                    text = render_brief(rules, mode=args.mode)
                    print(home_as_tilde(text) if args.mode == "b" else text)
                elif args.producer == "endpoint":
                    print(_endpoint_brief(store, args))
                    return 0
                else:  # printing the agent prompt is the explicit action that exports its copy
                    result = harness.agent_prompt(store, args.library_id, args.session_id, request=args.request, mode=args.mode, lang=args.lang)
                    print(result["prompt"])
                    print("Isolated copy (read-only): " + result["copy"] + "\nInbox: " + result["inbox"]
                          + "\nThe agent writes: " + result["brief_file"] + "\nCheck it with brief-save; save it with brief-save --confirm.",
                          file=sys.stderr)
                return 0
            elif args.command == "brief-save":
                checked = harness.import_refined(store, args.library_id, args.session_id, args.file.expanduser(), request=args.request,
                                                 mode=args.mode, lang=args.lang)
                print(_brief_report(checked))
                if not args.confirm:
                    print("\nNot saved. Review the diff and checks, then run again with --confirm to save this brief.")
                    return 0
                notes = harness.save_brief(store, args.library_id, args.session_id, checked["text"], producer=args.producer,
                                           request=args.request, mode=args.mode)
                print(f"\nSaved as the mode-{args.mode.upper()} brief for " + (f"the request “{notes['request']}”" if notes["request"] else "no request")
                      + f" (producer: {args.producer}).")
                return 0
            elif args.command == "read":
                if args.read_command == "outline":
                    result = reader.outline(store, args.library_id, args.session_id)
                elif args.read_command == "search":
                    kinds = [kind.strip() for kind in args.kinds.split(",") if kind.strip()]
                    result = reader.search(store, args.library_id, args.session_id, args.query, kinds=kinds or None)
                elif args.read_command == "show":
                    if args.from_record is not None and args.from_record < 1:
                        raise ValueError("--from-record starts at 1.")
                    start = args.start if args.from_record is None else args.from_record - 1
                    result = reader.show(store, args.library_id, args.session_id, start=start, limit=args.limit)
                else:
                    print(reader.export_copy(store, args.library_id, args.session_id))
                    return 0
            elif args.command == "settings":
                if args.settings_command == "set":
                    section, _, key = args.key.partition(".")
                    if key not in settings.DEFAULTS.get(section, {}):
                        raise ValueError("Unknown setting: " + args.key[:80])
                    value = args.value
                    if not isinstance(settings.DEFAULTS[section][key], str):
                        try:
                            value = json.loads(value)
                        except ValueError:
                            raise ValueError(f'{args.key} needs a JSON value, e.g. true, 5 or ["/path"].') from None
                    for warning in settings.save(store.home, {section: {key: value}}).get("warnings", []):
                        print("Agent Library: " + warning, file=sys.stderr)
                result = settings.public(_settings(store.home))
            elif args.command == "backup":
                result = backup_library(store, args.library_id, args.output)
            elif args.command == "restore":
                result = restore_library(store, args.archive, args.name)
                result = with_auto_backup(store, result["id"], result, _settings(store.home))
            elif args.command == "verify":
                result = store.verify(args.library_id, args.full)
            elif args.command == "rollback":
                from .integrity import rollback
                result = rollback(store, args.library_id)
            elif args.command == "accept-integrity":
                from .integrity import accept_current
                result = accept_current(store, args.library_id, args.reason)
            elif args.command in ("protect", "unprotect"):
                if args.all == bool(args.library_id):
                    raise ValueError("Give one library ID or --all.")
                change, done = (store.protect, "locked") if args.command == "protect" else (store.unprotect, "unlocked")
                if args.library_id:
                    result = change(args.library_id)
                    result["ok"] = bool(result[done])
                else:  # a busy or broken library is reported and the others are still done
                    libraries = []
                    for library in store.list():
                        try:
                            libraries.append(change(library["id"]))
                        except (OSError, ValueError, sqlite3.OperationalError) as exc:
                            libraries.append({"id": library["id"], "name": library["name"], done: False, "error": str(exc)})
                    result = {"libraries": libraries, "ok": all(item[done] for item in libraries)}
                    if args.command == "unprotect":  # the handoff copies too, so that the home folder can be deleted
                        try:
                            store.unlock_handoffs()
                            result["handoff_copies_unlocked"] = True
                        except OSError as exc:
                            result.update(handoff_copies_unlocked=False, handoff_copies_error=str(exc), ok=False)
            elif args.command == "demo":
                from .importers import create_demo_source
                library = store.create("Demo · 演示图书馆")
                with tempfile.TemporaryDirectory(prefix="agent-library-demo-") as temporary:
                    report = import_source(store, library["id"], create_demo_source(Path(temporary)))
                result = {**library, **report}
            elif args.command == "doctor":
                result = store.doctor()
                if args.library_id:
                    store.get(args.library_id)
                    result["libraries"] = [x for x in result["libraries"] if x["id"] == args.library_id]
                    result["ok"] = all(x["ok"] for x in result["libraries"])
            else:
                raise ValueError("Unknown command.")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        ok = result.get("ok", True) if isinstance(result, dict) else True
        return 0 if ok else 1
    except (OSError, ValueError, KeyError, sqlite3.OperationalError) as exc:  # e.g. a library another process is writing
        print("Agent Library: " + str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
