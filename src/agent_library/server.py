"""Loopback-only HTTP application. No accounts, telemetry, CDN or cloud service."""
from __future__ import annotations

import contextlib
import json
import mimetypes
import re
import secrets
import signal
import sys
import threading
import uuid
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import __version__, backup, endpoint, harness, icons, query, settings
from .core import LibraryStore, safe_relative
from .handoff import context_pack, get_handoff, save_notes
from .ingest import import_source

WEB = Path(__file__).parent / "web"
PROVIDERS = [{"id": "claude", "name": "Claude"}, {"id": "claude_code", "name": "Claude Code"}, {"id": "cowork", "name": "Cowork"}, {"id": "codex", "name": "Codex"}]


def settings_view(value: dict) -> dict:
    """Settings to show (``settings.public``: never the API key) plus whether the endpoint address is not local."""
    shown = settings.public(value)
    url = shown["endpoint"]["base_url"]
    return {**shown, "endpoint_remote": bool(url) and not endpoint.is_local(url)}


def settings_update(data: dict) -> dict:
    """A ``PUT /api/settings`` body as a ``settings.save`` update: known keys only; an empty ``endpoint.api_key``
    keeps the saved key, and ``"clear_api_key": true`` removes it."""
    clear = data.get("clear_api_key", False)
    if not isinstance(clear, bool):
        raise ValueError("clear_api_key must be true or false.")
    update = {}
    for section, part in data.items():
        if section == "clear_api_key":
            continue
        if section not in settings.DEFAULTS or not isinstance(part, dict):
            raise ValueError("Unknown setting: " + str(section)[:80])
        unknown = [key for key in part if key not in settings.DEFAULTS[section]]
        if unknown:
            raise ValueError("Unknown setting: " + (section + "." + str(unknown[0]))[:80])
        update[section] = dict(part)
    key = update.get("endpoint", {}).get("api_key")
    if isinstance(key, str) and not key.strip():
        del update["endpoint"]["api_key"]
    if clear:
        if "api_key" in update.get("endpoint", {}):
            raise ValueError("Give a new API key or clear the saved one, not both.")
        update.setdefault("endpoint", {})["api_key"] = ""
    return update


def integrity_summary(result: dict) -> dict:
    """What ``/api/state`` shows of a check: ok, manifest, full, and the counts of missing, changed and extra files
    (those of the saved integrity flag when this check found none: a quick check after a full one cannot see them)."""
    flag = result.get("flag") or {}
    counts = {key: len(result[key]) or (flag.get(key) if isinstance(flag.get(key), int) else 0) for key in ("missing", "changed", "extra")}
    summary = {"ok": result["ok"], "manifest": result["manifest"], **counts, "full": result["full"]}
    return {**summary, "error": result["error"]} if "error" in result else summary


def local_path(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("A local source or destination path is required.")
    return Path(value.strip().strip('"').strip("'")).expanduser()


class Application:
    def __init__(self, store):
        self.store = store
        self.token = secrets.token_urlsafe(32)
        self.jobs = {}
        self.jobs_lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="agent-library")
        self.closing = False     # set when the app stops: no new job starts
        self.relock_warnings = []
        self.integrity = {}  # library id → integrity_summary of its last check
        self.backups = {}    # library id → whether it has a backup (backup.has_backup), for the control panel only
        self.status_lock = threading.Lock()

    def check_integrity(self, library_id, full=False) -> dict:
        """Check a library's active generation (``LibraryStore.verify``) and remember the result for ``/api/state``.

        A library that cannot be checked gives ``ok`` false with an ``error``."""
        try:
            result = self.store.verify(library_id, full)
        except (OSError, ValueError) as exc:
            result = {"ok": False, "manifest": "unknown", "missing": [], "changed": [], "extra": [], "full": full, "error": str(exc)}
        with self.status_lock:
            self.integrity[library_id] = integrity_summary(result)
        return result

    def icon_of(self, library) -> str | None:
        """Icon key of a library from its provider counts (read-only); any failure means no icon."""
        try:
            with contextlib.closing(self.store.connect(library["id"])) as db:
                counts = {row[0]: row[1] for row in db.execute("SELECT provider, COUNT(*) FROM sessions GROUP BY provider")}
        except Exception:
            counts = {}
        try:
            return icons.library_icon(counts, str(library.get("name", "")))
        except Exception:
            return None

    def integrity_of(self, library_id) -> dict:
        """The remembered integrity summary; a library not checked yet is checked now (quick)."""
        with self.status_lock:
            summary = self.integrity.get(library_id)
        return summary or integrity_summary(self.check_integrity(library_id))

    def backup_status(self, config: dict) -> dict:
        """``{library id: has a backup}`` for the control panel. ``backup.has_backup`` looks into the backup folders,
        which may be on a sleeping drive, so a known answer is remembered and only new libraries are looked up."""
        result = {}
        for library in self.store.list():
            with self.status_lock:
                known = self.backups.get(library["id"])
            if known is None:
                known = backup.has_backup(self.store, library, config)
                with self.status_lock:
                    self.backups[library["id"]] = known
            result[library["id"]] = known
        return result

    def refresh_backup(self, library_id) -> None:
        """Look up one library's backups again, after a job that wrote one (the drive is awake then); never raises."""
        try:
            found = backup.has_backup(self.store, self.store.get(library_id), settings.load(self.store.home))
        except (OSError, ValueError):
            found = None
        with self.status_lock:
            if found is None:
                self.backups.pop(library_id, None)
            else:
                self.backups[library_id] = found

    def panel_settings(self) -> dict:
        """The control panel's view of the settings: ``settings_view`` plus each library's backup status."""
        config = settings.load(self.store.home)
        return {**settings_view(config), "backups": self.backup_status(config)}

    def job(self, work):
        ident = uuid.uuid4().hex
        job = {"id": ident, "status": "queued", "phase": "queued", "progress": 0}
        with self.jobs_lock:
            if self.closing:
                raise ValueError("Agent Library is shutting down; start it again to do this.")
            self.jobs[ident] = job

        def update(phase, progress):
            with self.jobs_lock:
                job.update(phase=phase, progress=progress)

        def run():
            with self.jobs_lock:
                job.update(status="running", phase="running")
            try:
                result = work(update)
                if isinstance(result, dict) and "download_path" in result:
                    result = {**result, "download_url": "/api/backup/download?job_id=" + ident}
                with self.jobs_lock:
                    job.update(status="complete", phase="complete", progress=100, result=result)
            except Exception as exc:
                # File content, search terms and credentials never enter logs.
                if isinstance(exc, (ValueError, FileNotFoundError, FileExistsError)):
                    message = str(exc)
                else:
                    message = "Operation failed (" + type(exc).__name__ + "). Check the source format and available disk space."
                with self.jobs_lock:
                    job.update(status="failed", phase="failed", error=message, code="operation_failed")
        self.executor.submit(run)
        return {"job_id": ident}


class _PanelServer(ThreadingHTTPServer):
    """HTTP/1.0 opens one connection per file; a page load needs a deep listen backlog."""
    request_queue_size = 128


def make_server(store: LibraryStore, port=0):
    app = Application(store)
    app.relock_warnings = store.relock_all()  # a writer killed earlier may have left records unlocked
    for library in store.list():  # the quick integrity check at start-up, shown in /api/state
        app.check_integrity(library["id"])

    class Handler(BaseHTTPRequestHandler):
        server_version = "AgentLibrary/" + __version__
        sys_version = ""

        def log_message(self, format, *args):
            pass

        def headers_common(self):
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")

        def respond(self, content, mime="application/json; charset=utf-8", status=200, filename=None, headers=None):
            if not isinstance(content, bytes):
                content = json.dumps(content, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.headers_common()
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(content)))
            if filename:
                self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
            for name, value in (headers or {}).items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(content)

        def file(self, path, mime=None, filename=None):
            self.send_response(200)
            self.headers_common()
            self.send_header("Content-Type", mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream")
            self.send_header("Content-Length", str(path.stat().st_size))
            if filename:
                self.send_header("Content-Disposition", 'attachment; filename="' + filename + '"')
            self.end_headers()
            with path.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    self.wfile.write(chunk)

        def guard(self, mutation=False):
            port = self.server.server_address[1]
            allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
            host = self.headers.get("Host", "")
            if host not in allowed:
                raise PermissionError("Invalid local host.")
            origin = self.headers.get("Origin")
            if origin and origin not in {"http://" + h for h in allowed}:
                raise PermissionError("Cross-origin requests are blocked.")
            if self.headers.get("Sec-Fetch-Site") == "cross-site":
                raise PermissionError("Cross-site requests are blocked.")
            if mutation and not secrets.compare_digest(self.headers.get("X-Agent-Library-Token", ""), app.token):
                raise PermissionError("Reload this page before changing the library.")

        def dispatch(self, mutation=False):
            try:
                self.guard(mutation)
                url = urlsplit(self.path)
                args = {k: v[-1] for k, v in parse_qs(url.query, keep_blank_values=True).items()}
                if mutation:
                    if self.headers.get_content_type() != "application/json":
                        raise ValueError("Send JSON when changing the library.")
                    size = int(self.headers.get("Content-Length", "0"))
                    if size < 0 or size > 1024**2:
                        raise ValueError("Request is too large.")
                    data = json.loads(self.rfile.read(size))
                    if not isinstance(data, dict):
                        raise ValueError("Expected a JSON object.")
                    return self.mutate(url.path, args, data)
                return self.read(url.path, args)
            except (BrokenPipeError, ConnectionResetError):
                return
            except PermissionError as exc:
                self.respond({"error": str(exc), "code": "request_blocked"}, status=403)
            except (ValueError, KeyError, TypeError) as exc:
                self.respond({"error": str(exc), "code": "invalid_request"}, status=400)
            except FileNotFoundError:
                self.respond({"error": "File not found in this library.", "code": "not_found"}, status=404)
            except Exception as exc:
                self.respond({"error": "Unable to complete request (" + type(exc).__name__ + ").", "code": "internal_error"}, status=500)

        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch(True)

        def do_PUT(self):
            self.dispatch(True)

        def read(self, path, args):
            if path == "/api/state":  # never looks into the backup folders: the control panel asks for that (/api/settings)
                libraries = [{**library, "integrity": app.integrity_of(library["id"]), "icon": app.icon_of(library)} for library in store.list()]
                return self.respond({"version": __version__, "csrf_token": app.token, "libraries": libraries, "providers": PROVIDERS,
                                     "languages": ["zh-CN", "en"], "settings": settings_view(settings.load(store.home))})
            if path == "/api/settings":
                return self.respond(app.panel_settings())
            if path == "/api/integrity":  # full=1: the full check (hashes) runs as a job
                library_id, full = args["library_id"], args.get("full", "0")
                store.get(library_id)
                if full not in ("0", "1"):
                    raise ValueError("full must be 0 or 1.")
                if full == "0":
                    return self.respond({**integrity_summary(app.check_integrity(library_id)), "library_id": library_id})

                def work(update):
                    update("verify", 5)
                    result = app.check_integrity(library_id, True)
                    if "error" in result:
                        raise ValueError(result["error"])
                    return {**result, "library_id": library_id}
                return self.respond(app.job(work), status=202)
            if path.startswith("/api/jobs/"):
                with app.jobs_lock:
                    job = dict(app.jobs.get(path.rsplit("/", 1)[-1], {}))
                if not job:
                    raise ValueError("Unknown job.")
                if "result" in job and isinstance(job["result"], dict):
                    job["result"] = {k: v for k, v in job["result"].items() if k != "download_path"}
                return self.respond(job)
            if path == "/api/sessions":
                return self.respond(query.sessions(store, args["library_id"], q=args.get("q", ""), provider=args.get("provider", ""), project=args.get("project", ""), kind=args.get("kind", "main"), limit=args.get("limit", 50), offset=args.get("offset", 0)))
            if path == "/api/messages":
                return self.respond(query.session_messages(store, args["library_id"], args["session_id"], before=args.get("before"), around=args.get("around"), limit=args.get("limit", 40), details=args.get("details") == "1"))
            if path == "/api/preview":
                return self.respond(query.preview(store, args["library_id"], args["session_id"], limit=args.get("limit", 30)))
            if path == "/api/brief/endpoint/plan":  # the model-refine estimate (parts and characters); never calls the model
                library_id = args["library_id"]
                store.get(library_id)
                config = settings.load(store.home)["endpoint"]
                detail = endpoint._detail(config, args.get("detail") or None)
                planned = endpoint.plan(store, library_id, args["session_id"], request=args.get("request", ""), mode=args.get("mode", "b"),
                                        lang=args.get("lang", "en"), config=config, detail=detail)
                return self.respond({**planned, "detail": detail})
            if path == "/api/handoff":  # a preview: never exports a mode-A copy (POST /api/handoff/copy does)
                return self.respond(get_handoff(store, args["library_id"], args["session_id"], args.get("target", "generic"), args.get("lang", "en"),
                                                mode=args.get("mode", "b"), request=args.get("request", "")))
            if path == "/api/handoff/download":
                result = context_pack(store, args["library_id"], args["session_id"], args.get("target", "generic"), args.get("lang", "en"),
                                      request=args.get("request", ""))
                return self.respond(result, "application/zip", filename="agent-library-context.zip",
                                    headers={"X-Agent-Library-Unmasked-Content-Warning": "true"})
            if path == "/api/artifact":
                kind = args.get("kind")
                if kind not in {"handoff", "requirements", "transcript"}:
                    raise ValueError("Unknown preserved conversation document.")
                with contextlib.closing(store.connect(args["library_id"])) as db:
                    row = db.execute("SELECT metadata_json FROM sessions WHERE id=?", (args["session_id"],)).fetchone()
                if row is None:
                    raise ValueError("Conversation was not found in this library.")
                relative = json.loads(row["metadata_json"]).get("legacy_artifacts", {}).get(kind)
                if not isinstance(relative, str) or not relative.startswith("sources/"):
                    raise ValueError("Preserved document is unavailable.")
                return self.file(safe_relative(store.generation(args["library_id"]), relative), "text/markdown; charset=utf-8", "original-" + kind + ".md")
            if path.startswith("/api/media/"):
                mid = path.rsplit("/", 1)[-1]
                if not re.fullmatch(r"[a-f0-9]{64}", mid):
                    raise ValueError("Unknown media.")
                with contextlib.closing(store.connect(args["library_id"])) as db:
                    row = db.execute("SELECT relative_path,mime FROM media WHERE id=?", (mid,)).fetchone()
                if row is None or row["mime"] not in {"image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp", "image/avif"}:
                    raise ValueError("Media is unavailable.")
                return self.file(safe_relative(store.generation(args["library_id"]), row["relative_path"]), row["mime"])
            if path == "/api/backup/download":
                with app.jobs_lock:
                    job = app.jobs.get(args.get("job_id"), {})
                    result = job.get("result", {})
                if job.get("status") != "complete" or not result.get("download_path"):
                    raise ValueError("Backup download is not available.")
                return self.file(Path(result["download_path"]), "application/zip", "agent-library-backup.zip")
            if path.startswith("/api/"):
                return self.respond({"error": "Unknown endpoint.", "code": "not_found"}, status=404)
            relative = "index.html" if path in {"/", "/index.html"} else path.lstrip("/")
            file = safe_relative(WEB, relative)
            if not file.is_file():
                raise FileNotFoundError()
            return self.file(file)

        def mutate(self, path, args, data):
            if path == "/api/libraries" and self.command == "POST":
                return self.respond(store.create(data.get("name", "")), status=201)
            if path == "/api/import" and self.command == "POST":
                library_id = data["library_id"]
                store.get(library_id)
                source = local_path(data["path"])

                def work(update):
                    try:
                        report = import_source(store, library_id, source, data.get("provider", "auto"), data.get("dataset", "default"), update)
                    finally:
                        app.check_integrity(library_id)
                    if report.get("unchanged"):
                        return report
                    config = settings.load(store.home)
                    if config["backup"]["enabled"]:
                        update("backup", 95)
                    try:
                        report = backup.with_auto_backup(store, library_id, report, config)
                    finally:  # its full check may set the integrity flag
                        app.check_integrity(library_id)
                    if report["backups"]["written"]:
                        app.refresh_backup(library_id)
                    return report
                return self.respond(app.job(work), status=202)
            if path == "/api/handoff/copy" and self.command == "POST":  # the explicit copy action: mode A with its isolated copy
                return self.respond(get_handoff(store, data["library_id"], data["session_id"], data.get("target", "generic"), data.get("lang", "en"),
                                                mode="a", request=data.get("request", ""), export=True))
            if path == "/api/brief/prompt" and self.command == "POST":  # the owner's agent: writes or reuses an isolated copy
                return self.respond(harness.agent_prompt(store, data["library_id"], data["session_id"], request=data.get("request", ""),
                                                         mode=data.get("mode", "b"), lang=data.get("lang", "en")))
            if path == "/api/brief/check" and self.command == "POST":  # diff and checks of a refined brief; never saves
                return self.respond(harness.check_refined(store, data["library_id"], data["session_id"], data.get("text"),
                                                          request=data.get("request", ""), mode=data.get("mode", "b"), lang=data.get("lang", "en")))
            if path == "/api/brief/save" and self.command == "POST":  # the owner's confirmation
                notes = harness.save_brief(store, data["library_id"], data["session_id"], data.get("text"), producer=data.get("producer", "agent"),
                                           request=data.get("request", ""), mode=data.get("mode", "b"))
                return self.respond({"notes": notes, "saved": True})
            if path == "/api/brief/endpoint" and self.command == "POST":  # producer ③ as a job; the owner saves with /api/brief/save
                library_id, session_id = data["library_id"], data["session_id"]
                request, mode, lang = data.get("request", ""), data.get("mode", "b"), data.get("lang", "en")
                store.get(library_id)
                config = settings.load(store.home)["endpoint"]
                if not config["enabled"]:
                    raise ValueError("The model endpoint is turned off. Turn it on in the control panel first.")
                detail = endpoint._detail(config, data.get("detail"))  # None: the setting; checked before the job starts
                stages = {"map": (5, 75), "merge": (75, 90), "brief": (90, 99)}

                def work(update):
                    def progress(stage, done, total):
                        low, high = stages.get(stage, (5, 99))
                        update(stage, low + (high - low) * done // max(total, 1))
                    text = endpoint.refine(store, library_id, session_id, request=request, mode=mode, lang=lang, config=config, detail=detail,
                                           progress=progress)
                    return harness.check_refined(store, library_id, session_id, text, request=request, mode=mode, lang=lang)
                return self.respond(app.job(work), status=202)
            if path == "/api/settings" and self.command == "PUT":
                saved = settings.save(store.home, settings_update(data))
                with app.status_lock:  # backup folders may have changed: look again
                    app.backups.clear()
                shown = app.panel_settings()  # an unreadable file that was kept aside is reported once, here
                return self.respond({**shown, "warnings": [*saved.get("warnings", []), *shown["warnings"]]})
            if path == "/api/protect" and self.command == "POST":
                library_id = data["library_id"]
                store.get(library_id)

                def work(update):
                    update("protect", 10)
                    try:
                        return store.protect(library_id)
                    finally:
                        app.check_integrity(library_id)
                return self.respond(app.job(work), status=202)
            if path == "/api/handoff" and self.command == "PUT":
                library_id = args.get("library_id") or data.get("library_id")
                session_id = args.get("session_id") or data.get("session_id")
                notes = save_notes(store, library_id, session_id, data.get("notes", {}))
                return self.respond({"notes": notes, "saved": True})
            if path == "/api/backup" and self.command == "POST":
                from .backup import backup_library
                library_id = data["library_id"]
                store.get(library_id)
                destination = local_path(data["path"]) if data.get("path") else store.home / "backups" / (library_id + "-" + uuid.uuid4().hex[:8] + ".zip")

                def work(update):
                    update("backup", 10)
                    try:
                        result = backup_library(store, library_id, destination)
                    finally:  # the backup's full check may have set (or cleared) the integrity flag
                        app.check_integrity(library_id)
                    app.refresh_backup(library_id)
                    return {**result, "path": str(destination), "download_path": str(destination)}
                return self.respond(app.job(work), status=202)
            if path == "/api/restore" and self.command == "POST":
                from .backup import restore_library
                source = local_path(data["path"])

                def work(update):
                    library = restore_library(store, source, data.get("name"))
                    app.check_integrity(library["id"])
                    config = settings.load(store.home)
                    if config["backup"]["enabled"]:
                        update("backup", 95)
                    try:
                        result = backup.with_auto_backup(store, library["id"], library, config)
                    finally:
                        app.check_integrity(library["id"])
                    if result["backups"]["written"]:
                        app.refresh_backup(library["id"])
                    return result
                return self.respond(app.job(work), status=202)
            if path == "/api/demo" and self.command == "POST":
                from .importers import create_demo_source
                import tempfile

                def work(update):
                    library = store.create("Demo · 演示图书馆")
                    try:
                        with tempfile.TemporaryDirectory(prefix="agent-library-demo-") as temp:
                            source = create_demo_source(Path(temp))
                            report = import_source(store, library["id"], source, progress=update)
                        return {**library, **report, "library_id": library["id"]}
                    except BaseException:
                        from .core import remove_library_tree
                        remove_library_tree(store.root(library["id"]))
                        raise
                return self.respond(app.job(work), status=202)
            return self.respond({"error": "Unknown action.", "code": "not_found"}, status=404)

    server = _PanelServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    server.application = app
    return server


class _Stop(Exception):
    """SIGTERM or SIGHUP arrived: stop like Ctrl+C."""


def _stop_on_signals() -> list:
    """Make SIGTERM and SIGHUP (where they exist) raise ``_Stop`` in the main thread; returns the signals set."""
    if threading.current_thread() is not threading.main_thread():
        return []

    def stop(signum, frame):
        raise _Stop()

    numbers = [number for number in (getattr(signal, "SIGTERM", None), getattr(signal, "SIGHUP", None)) if number is not None]
    for number in numbers:
        signal.signal(number, stop)
    return numbers


def serve(store, port=0, open_browser=False):
    """Serve until Ctrl+C, SIGTERM or SIGHUP; then take no new job, cancel queued ones and wait for running ones."""
    server = make_server(store, port)
    app = server.application
    for warning in app.relock_warnings:
        print("Agent Library: " + warning, file=sys.stderr, flush=True)
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    print("Agent Library " + __version__ + " · " + url, flush=True)
    print("Local only. Press Ctrl+C to stop.", flush=True)
    if open_browser:
        webbrowser.open(url)
    stops = _stop_on_signals()
    try:
        server.serve_forever()
    except (KeyboardInterrupt, _Stop):
        pass
    finally:
        for number in stops:  # a second signal must not cut the wait for running jobs short
            signal.signal(number, signal.SIG_IGN)
        with app.jobs_lock:
            app.closing = True
            running = any(job["status"] == "running" for job in app.jobs.values())
        if running:
            print("Stopping: waiting for the running job to finish…", flush=True)
        server.server_close()
        app.executor.shutdown(wait=True, cancel_futures=True)
