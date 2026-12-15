"""Integrity manifests, verification, pre-import check and recovery (fictional data only)."""
from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from agent_library import cli, integrity, protect, schema
from agent_library.core import LibraryStore
from agent_library.backup import backup_library
from agent_library.ingest import import_source
from agent_library.server import make_server


class IntegrityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="agent-library-integrity-")
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / "home"
        self.store = LibraryStore(self.home)
        self.ident = self.store.create("Synthetic integrity library")["id"]

    def tearDown(self):
        self.temporary.cleanup()

    def source(self, name, uuid="session-a", text="A fictional question about notes."):
        directory = self.root / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "conversations.json").write_text(json.dumps([{
            "uuid": uuid, "name": "Task " + uuid, "updated_at": "2026-01-03T00:00:00Z",
            "chat_messages": [
                {"uuid": uuid + "-1", "sender": "human", "text": text, "created_at": "2026-01-01T00:00:00Z"},
                {"uuid": uuid + "-2", "sender": "assistant", "text": "A fictional answer.", "created_at": "2026-01-02T00:00:00Z"}]}]),
            encoding="utf-8")
        return directory

    def imported(self, name="one", **kwargs):
        import_source(self.store, self.ident, self.source(name, **kwargs))
        return self.store.generation(self.ident)

    def manifest(self, generation):
        return json.loads((generation / schema.MANIFEST).read_text(encoding="utf-8"))

    def files(self, generation):
        return {p.relative_to(generation).as_posix() for p in generation.rglob("*")
                if p.is_file() and p.relative_to(generation).as_posix() != schema.MANIFEST}

    def test_publish_writes_manifest_covering_all_files(self):
        empty = self.manifest(self.store.generation(self.ident))
        self.assertEqual(empty["format"], "agent-library.manifest")
        self.assertEqual(empty["version"], schema.MANIFEST_VERSION)
        generation = self.imported()
        manifest = self.manifest(generation)
        self.assertEqual(set(manifest["files"]), self.files(generation))
        self.assertNotIn("manifest.json", manifest["files"])
        entry = manifest["files"]["imports.json"]
        self.assertEqual(set(entry), {"size", "mtime_ns", "sha256"})
        self.assertTrue(any(k.startswith("sources/") for k in manifest["files"]))
        self.assertTrue(integrity.verify_generation(generation, full=True)["ok"])

    def test_a_manifest_copied_from_another_generation_counts_as_missing(self):
        # Older app versions copy manifest.json into the generation they publish, where it describes the wrong files.
        first = self.imported("one")
        second = self.imported("two", uuid="session-b")
        self.assertEqual(self.manifest(second)["generation"], second.name)
        with protect.unlocked(second, second / schema.MANIFEST):
            (second / schema.MANIFEST).write_bytes((first / schema.MANIFEST).read_bytes())
        for full in (False, True):
            result = integrity.verify_generation(second, full=full)
            self.assertEqual((result["ok"], result["manifest"], result.get("stale")), (True, "missing", True))
        self.assertEqual(self.store.protect(self.ident)["baselined"], [second.name])
        self.assertEqual(self.manifest(second)["generation"], second.name)
        full = self.store.verify(self.ident, full=True)
        self.assertEqual((full["ok"], full["manifest"], full["previous"]["ok"]), (True, "present", True))

    def test_manifest_reuses_hashes_for_linked_files(self):
        first = self.imported("one")
        old = self.manifest(first)["files"]
        calls = []
        real = integrity.hashlib.sha256

        def counting(*args, **kwargs):
            calls.append(1)
            return real(*args, **kwargs)

        fake = SimpleNamespace(sha256=counting)
        with mock.patch.object(integrity, "hashlib", fake):
            second = self.imported("two", uuid="session-b")
        new = self.manifest(second)["files"]
        fresh = [p for p, e in new.items()
                 if p not in old or old[p]["size"] != e["size"] or old[p]["mtime_ns"] != e["mtime_ns"]]
        self.assertTrue(fresh)
        self.assertLess(len(fresh), len(new))
        self.assertEqual(len(calls), len(fresh))

    def test_quick_verify_detects_size_change_and_extra_file(self):
        generation = self.imported()
        self.assertEqual(integrity.verify_generation(generation)["manifest"], "present")
        with protect.unlocked(generation, generation / "report.json", generation / "imports.json"):
            (generation / "report.json").write_text("{}", encoding="utf-8")
            (generation / "stray.txt").write_text("x", encoding="utf-8")
            (generation / "imports.json").unlink()
        result = integrity.verify_generation(generation)
        self.assertFalse(result["ok"])
        self.assertIn("report.json", result["changed"])
        self.assertIn("stray.txt", result["extra"])
        self.assertIn("imports.json", result["missing"])
        self.assertFalse(result["full"])

    def test_full_verify_detects_same_size_content_change(self):
        generation = self.imported()
        target = generation / "report.json"
        stat = target.stat()
        data = bytearray(target.read_bytes())
        data[-2] = ord("X") if data[-2] != ord("X") else ord("Y")
        import os
        with protect.unlocked(target):
            target.write_bytes(bytes(data))
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertTrue(integrity.verify_generation(generation)["ok"])
        result = integrity.verify_generation(generation, full=True)
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed"], ["report.json"])
        self.assertTrue(result["full"])

    def test_mismatch_blocks_import_and_keeps_generation(self):
        generation = self.imported("one")
        with protect.unlocked(generation):
            (generation / "stray.txt").write_text("x", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Library integrity check failed. Run: agent-library verify"):
            import_source(self.store, self.ident, self.source("two", uuid="session-b"))
        self.assertEqual(self.store.generation(self.ident), generation)
        self.assertFalse(any(p.name.startswith(".staging-") for p in generation.parent.iterdir()))

    def test_missing_manifest_warns_but_allows_import(self):
        generation = self.imported("one")
        with protect.unlocked(generation, generation / schema.MANIFEST):
            (generation / schema.MANIFEST).unlink()
        self.assertEqual(integrity.verify_generation(generation)["manifest"], "missing")
        report = import_source(self.store, self.ident, self.source("two", uuid="session-b"))
        self.assertIn("manifest_missing", [w["code"] for w in report["warnings"]])
        new = self.store.generation(self.ident)
        self.assertNotEqual(new, generation)
        self.assertTrue((new / schema.MANIFEST).is_file())

    def test_rollback_only_when_previous_verifies(self):
        first = self.imported("one")
        second = self.imported("two", uuid="session-b")
        self.assertEqual(self.store.generation(self.ident), second)
        with protect.unlocked(first / "report.json"):
            (first / "report.json").write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Previous generation does not verify; restore a backup instead."):
            integrity.rollback(self.store, self.ident)
        self.assertEqual(self.store.generation(self.ident), second)

    def test_rollback_refuses_previous_without_manifest(self):
        first = self.imported("one")
        second = self.imported("two", uuid="session-b")
        with protect.unlocked(first, first / schema.MANIFEST):
            (first / schema.MANIFEST).unlink()
        with self.assertRaisesRegex(ValueError, "Previous generation has no integrity manifest; restore a backup instead."):
            integrity.rollback(self.store, self.ident)
        self.assertEqual(self.store.generation(self.ident), second)

    def test_rollback_switches_current(self):
        first = self.imported("one")
        second = self.imported("two", uuid="session-b")
        result = integrity.rollback(self.store, self.ident)
        self.assertEqual(self.store.generation(self.ident), first)
        self.assertEqual(result["generation"], first.name)
        self.assertEqual(result["previous"], second.name)

    def test_accept_requires_reason_and_logs(self):
        generation = self.imported()
        with protect.unlocked(generation):
            (generation / "stray.txt").write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            integrity.accept_current(self.store, self.ident, "  ")
        self.assertFalse(integrity.verify_generation(generation)["ok"])
        result = integrity.accept_current(self.store, self.ident, "Added a fictional note file")
        self.assertEqual(result["generation"], generation.name)
        self.assertTrue(integrity.verify_generation(generation, full=True)["ok"])
        lines = (self.store.root(self.ident) / "integrity-log.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["action"], "accept")
        self.assertEqual(entry["reason"], "Added a fictional note file")
        self.assertEqual(entry["generation"], generation.name)
        self.assertIn("time", entry)

    def tamper(self, generation, name="report.json"):
        """Change one byte of a file and keep its size and time: only a full (hash) check sees it."""
        import os
        target = generation / name
        stat = target.stat()
        data = bytearray(target.read_bytes())
        data[-2] = ord("X") if data[-2] != ord("X") else ord("Y")
        with protect.unlocked(target):
            target.write_bytes(bytes(data))
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    def flag(self):
        path = self.store.root(self.ident) / "integrity-flag.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def test_a_full_check_mismatch_pauses_imports_until_the_owner_acts(self):
        generation = self.imported("one")
        self.tamper(generation)
        self.assertTrue(self.store.verify(self.ident)["ok"])  # the quick check cannot see it
        self.assertFalse(self.store.verify(self.ident, full=True)["ok"])
        flag = self.flag()
        self.assertEqual((flag["missing"], flag["changed"], flag["extra"], flag["generation"]), (0, 1, 0, generation.name))
        self.assertTrue(flag["time"])
        # The flag outlives the app: after a restart the quick check and the control panel still show the mismatch.
        restarted = LibraryStore(self.home)
        quick = restarted.verify(self.ident)
        self.assertEqual((quick["ok"], quick["flag"]["changed"]), (False, 1))
        server = make_server(restarted)
        server.server_close()
        server.application.executor.shutdown(wait=True)
        self.assertEqual(server.application.integrity_of(self.ident),
                         {"ok": False, "manifest": "present", "missing": 0, "changed": 1, "extra": 0, "full": False})
        code, out, _ = self.run_cli("verify", self.ident)
        self.assertEqual((code, json.loads(out)["flag"]["changed"]), (1, 1))
        with self.assertRaisesRegex(ValueError, "Imports into this library are paused"):
            import_source(restarted, self.ident, self.source("two", uuid="session-b"))
        self.assertEqual(self.store.generation(self.ident), generation)
        integrity.accept_current(self.store, self.ident, "Checked the fictional change")
        self.assertIsNone(self.flag())
        self.assertTrue(self.store.verify(self.ident)["ok"])
        import_source(self.store, self.ident, self.source("two", uuid="session-b"))

    def test_rollback_clears_the_flag(self):
        first = self.imported("one")
        second = self.imported("two", uuid="session-b")
        self.tamper(second)
        self.assertFalse(self.store.verify(self.ident, full=True)["ok"])
        self.assertIsNotNone(self.flag())
        integrity.rollback(self.store, self.ident)
        self.assertEqual(self.store.generation(self.ident), first)
        self.assertIsNone(self.flag())
        self.assertTrue(self.store.verify(self.ident)["ok"])

    def test_manual_backup_checks_every_file_first(self):
        generation = self.imported("one")
        (source,) = [p.relative_to(generation).as_posix() for p in (generation / "sources").rglob("*.json")]
        self.tamper(generation, source)
        target = self.root / "manual-backup.zip"
        with self.assertRaisesRegex(ValueError, "do not match their integrity record; no backup was made"):
            backup_library(self.store, self.ident, target)
        self.assertFalse(target.exists())
        self.assertEqual(self.flag()["changed"], 1)  # a mismatch found before a backup pauses imports too
        # Without a manifest there is nothing to check against: warn and back up.
        integrity.accept_current(self.store, self.ident, "Checked the fictional change")
        with protect.unlocked(generation, generation / schema.MANIFEST):
            (generation / schema.MANIFEST).unlink()
        result = backup_library(self.store, self.ident, target)
        self.assertTrue(result["verified"])
        self.assertIn("no integrity manifest", result["warnings"][0])

    def test_store_verify_reports_generation_and_previous(self):
        self.imported("one")
        second = self.imported("two", uuid="session-b")
        quick = self.store.verify(self.ident)
        self.assertTrue(quick["ok"])
        self.assertNotIn("previous", quick)
        full = self.store.verify(self.ident, full=True)
        self.assertEqual(full["generation"], second.name)
        self.assertTrue(full["previous"]["ok"])

    def test_rollback_and_accept_wait_for_the_write_lock(self):
        import sqlite3
        self.imported("one")
        self.imported("two", uuid="session-b")
        before = self.store.generation(self.ident)
        real = sqlite3.connect
        holder = real(self.store.root(self.ident) / ".write-lock.sqlite3")
        holder.execute("PRAGMA journal_mode=MEMORY")  # As store.locked(): the locked root takes no journal file.
        holder.execute("BEGIN EXCLUSIVE")
        try:
            with mock.patch("agent_library.core.sqlite3.connect", lambda path, timeout=30: real(path, timeout=0.2)):
                with self.assertRaises(sqlite3.OperationalError):
                    integrity.rollback(self.store, self.ident)
                with self.assertRaises(sqlite3.OperationalError):
                    integrity.accept_current(self.store, self.ident, "reason")
        finally:
            holder.rollback()
            holder.close()
        self.assertEqual(self.store.generation(self.ident), before)
        self.assertFalse((self.store.root(self.ident) / "integrity-log.jsonl").exists())

    def test_symlink_is_reported_and_blocks_import(self):
        generation = self.imported("one")
        outside = self.root / "outside.png"
        outside.write_bytes(b"outside")
        try:
            with protect.unlocked(generation / "media"):
                (generation / "media" / "x.png").symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks unavailable")
        result = integrity.verify_generation(generation)
        self.assertFalse(result["ok"])
        self.assertEqual(result["extra"], ["media/x.png"])
        with self.assertRaisesRegex(ValueError, "integrity check failed"):
            import_source(self.store, self.ident, self.source("two", uuid="session-b"))
        # A manifest entry replaced by a symlink is reported as changed.
        target = generation / "report.json"
        with protect.unlocked(generation, target):
            target.unlink()
            target.symlink_to(outside)
        self.assertIn("report.json", integrity.verify_generation(generation)["changed"])

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(["--home", str(self.home), *args])
        return code, out.getvalue(), err.getvalue()

    def test_cli_verify_exit_code_nonzero_on_mismatch(self):
        generation = self.imported()
        code, out, _ = self.run_cli("verify", self.ident)
        self.assertEqual(code, 0)
        self.assertTrue(json.loads(out)["ok"])
        with protect.unlocked(generation):
            (generation / "stray.txt").write_text("x", encoding="utf-8")
        code, out, _ = self.run_cli("verify", self.ident, "--full")
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(out)["extra"], ["stray.txt"])
        code, _, err = self.run_cli("accept-integrity", self.ident, "--reason", "")
        self.assertEqual(code, 1)
        self.assertTrue(err)
        code, _, _ = self.run_cli("accept-integrity", self.ident, "--reason", "fictional change")
        self.assertEqual(code, 0)
        self.assertEqual(self.run_cli("verify", self.ident)[0], 0)
        code, out, _ = self.run_cli("rollback", self.ident)
        self.assertEqual(code, 0)
        self.assertNotEqual(json.loads(out)["generation"], generation.name)


if __name__ == "__main__":
    unittest.main()
