"""Icon keys for libraries and clients (fictional records only)."""
from __future__ import annotations

from contextlib import closing
import hashlib
import http.client
import json
from pathlib import Path
import re
import sqlite3
import tempfile
import threading
import unittest

from agent_library import agent_sources, core, icons, protect, query
from agent_library.core import LibraryStore
from agent_library.server import make_server

ICONS = Path(core.__file__).parent / "web" / "vendor" / "icons"
# Keys the panel shows as our own neutral lettermark instead of a logo (Anthropic and Google products).
LETTERMARKS = {"claude": "Cl", "claudecode": "CC", "anthropic": "A", "gemini": "Ge", "geminicli": "GC", "antigravity": "AG"}


def panel_lettermarks():
    """The panel's lettermark table (``const lettermarks={key:'Letters',...}`` in web/app.js)."""
    source = (ICONS.parents[1] / "app.js").read_text(encoding="utf-8")
    table = re.search(r"const lettermarks=\{([^}]*)\}", source)
    return dict(re.findall(r"(\w+):'([^']*)'", table.group(1))) if table else {}


class MappingTests(unittest.TestCase):
    def test_provider_table(self):
        expected = {"claude": "claude", "cowork": "claude", "claude_code": "claudecode", "codex": "codex", "deepseek": "deepseek",
                    "dsh": "deepseek", "kimi": "kimi", "kimi_desktop": "kimi", "gemini": "geminicli", "qwen": "qwen", "agent_library": None}
        self.assertEqual(icons.PROVIDER_ICONS, expected)
        for provider, key in expected.items():
            self.assertEqual(icons.provider_icon(provider), key)
        self.assertIsNone(icons.provider_icon("unknown_client"))

    def test_every_provider_has_an_entry(self):
        for provider in ("claude", "claude_code", "cowork", "codex", *agent_sources.NAMES):
            self.assertIn(provider, icons.PROVIDER_ICONS)

    def test_every_key_is_a_vendored_file_or_a_lettermark(self):
        keys = {key for key in icons.PROVIDER_ICONS.values() if key} | {key for _, key in icons.NAME_KEYWORDS}
        self.assertEqual(panel_lettermarks(), LETTERMARKS)
        self.assertLessEqual(set(LETTERMARKS), keys)
        for key in keys:
            self.assertTrue((ICONS / (key + ".svg")).is_file() or key in LETTERMARKS, key)
        for key in LETTERMARKS:  # the panel draws these; their logo files are not shipped
            self.assertFalse((ICONS / (key + ".svg")).exists(), key)

    def test_majority_wins_and_families_add_up(self):
        self.assertEqual(icons.library_icon({"codex": 5, "claude": 2}, "x"), "codex")
        self.assertEqual(icons.library_icon({"claude": 2, "cowork": 2, "codex": 3}, "x"), "claude")
        self.assertEqual(icons.library_icon({"agent_library": 9, "qwen": 1}, "x"), "qwen")

    def test_tie_follows_table_order(self):
        self.assertEqual(icons.library_icon({"qwen": 3, "codex": 3, "kimi": 3}, "x"), "codex")

    def test_mixed_clients_of_one_brand_show_the_brand(self):
        self.assertEqual(icons.BRAND_ICONS, {"claudecode": "claude"})
        cases = [({"claude": 150, "claude_code": 474, "cowork": 181}, "claude"),  # Claude Code alone is the largest, the brand is larger
                 ({"claude_code": 9}, "claudecode"), ({"cowork": 3}, "claude"),  # one client: its own icon
                 ({"claude_code": 5, "codex": 4}, "claudecode"), ({"claude_code": 3, "claude": 1, "codex": 3}, "claude"),
                 ({"claude_code": 3, "codex": 3}, "claudecode"),  # tie: PROVIDER_ICONS order
                 ({"dsh": 2, "deepseek": 1}, "deepseek"), ({"kimi_desktop": 1, "kimi": 1}, "kimi")]  # one key already
        for counts, expected in cases:
            self.assertEqual(icons.library_icon(counts, "Fictional Alpha"), expected, counts)

    def test_empty_or_unknown_falls_back_to_name(self):
        self.assertEqual(icons.library_icon({}, "My Claude Code notes"), "claudecode")
        self.assertEqual(icons.library_icon({}, "Claude Database"), "claude")
        self.assertEqual(icons.library_icon({"mystery": 4}, "Gemini CLI"), "geminicli")
        self.assertEqual(icons.library_icon({}, "豆包 记录"), "doubao")
        self.assertEqual(icons.library_icon({}, "通义千问"), "qwen")
        self.assertEqual(icons.library_icon({}, "Ollama box"), "ollama")
        self.assertEqual(icons.library_icon({}, "LM Studio"), "lmstudio")

    def test_no_match_is_none(self):
        self.assertIsNone(icons.library_icon({}, "Fictional Alpha"))
        self.assertIsNone(icons.library_icon({"agent_library": 2}, ""))
        self.assertIsNone(icons.library_icon({}, "Example sample"))  # "amp" inside a word is not Amp


class ServerIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.store = LibraryStore(Path(cls.temporary.name) / "home")
        cls.codex = cls.store.create("Fictional Alpha")
        cls.empty = cls.store.create("Fictional Cursor Notes")
        cls.broken = cls.store.create("Fictional Broken")
        generation = cls.store.generation(cls.codex["id"])
        with protect.unlocked(generation, generation / "archive.sqlite3"):
            with closing(sqlite3.connect(generation / "archive.sqlite3")) as db:
                for n, provider in enumerate(("codex", "codex", "qwen")):
                    sid = hashlib.sha256(str(n).encode()).hexdigest()
                    db.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?)", (sid, "native" + str(n), "fixture", provider, "Fictional " + str(n), "", "", "", "main", None, "{}"))
                db.commit()
        broken = cls.store.generation(cls.broken["id"])
        with protect.unlocked(broken, broken / "archive.sqlite3"):
            (broken / "archive.sqlite3").write_bytes(b"not a database")
        cls.server = make_server(cls.store)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.server.application.executor.shutdown(wait=True)
        cls.thread.join(timeout=5)
        with protect.unlocked(Path(cls.temporary.name)):
            pass
        cls.temporary.cleanup()

    def state(self):
        port = self.server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            connection.request("GET", "/api/state", headers={"Host": f"127.0.0.1:{port}"})
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            return json.loads(response.read())
        finally:
            connection.close()

    def test_state_libraries_carry_icon(self):
        icons_by_id = {library["id"]: library for library in self.state()["libraries"]}
        self.assertEqual(icons_by_id[self.codex["id"]]["icon"], "codex")
        self.assertEqual(icons_by_id[self.empty["id"]]["icon"], "cursor")
        for library in icons_by_id.values():
            self.assertIn("integrity", library)
            self.assertIn("name", library)

    def test_unreadable_library_still_lists_without_icon(self):
        libraries = {library["id"]: library for library in self.state()["libraries"]}
        self.assertIn(self.broken["id"], libraries)
        self.assertIsNone(libraries[self.broken["id"]]["icon"])

    def test_session_providers_carry_icon(self):
        providers = query.sessions(self.store, self.codex["id"])["providers"]
        self.assertEqual({p["id"]: p["icon"] for p in providers}, {"codex": "codex", "qwen": "qwen"})
        self.assertEqual({p["id"] for p in providers}, {"codex", "qwen"})
        self.assertTrue(all("name" in p for p in providers))


if __name__ == "__main__":
    unittest.main()
