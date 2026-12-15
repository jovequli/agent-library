import contextlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from agent_library import cli, core, importers, integrity, protect, reader, schema
from agent_library.backup import backup_library, restore_library
from agent_library.core import LibraryStore
from agent_library.handoff import save_notes
from agent_library.ingest import import_source
from agent_library.legacy import migrate_legacy_archive
from agent_library.server import make_server


class ProtectTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='al-protect-'))
        self.addCleanup(self._cleanup)
        self.gen = self.root / 'gen'
        (self.gen / 'sources').mkdir(parents=True)
        self.db = self.gen / 'archive.sqlite3'
        con = sqlite3.connect(self.db)
        con.execute('create table t (x)')
        con.execute('insert into t values (1)')
        con.commit()
        con.close()
        self.file = self.gen / 'sources' / 'a.txt'
        self.file.write_text('record')

    def _cleanup(self):
        # Always clear locks, even when an assertion failed.
        protect.unlock_tree(self.root)
        shutil.rmtree(self.root, ignore_errors=True)

    @unittest.skipIf(os.name == 'nt', 'POSIX shell commands')
    def test_locked_tree_blocks_rm_sqlite_write_and_mv(self):
        protect.lock_tree(self.gen)
        cmds = [['rm', '-rf', str(self.gen)],
                ['mv', str(self.gen / 'sources'), str(self.root / 'moved')]]
        if shutil.which('sqlite3'):
            cmds.insert(1, ['sqlite3', str(self.db), 'delete from t'])
        for cmd in cmds:
            self.assertNotEqual(subprocess.run(cmd, capture_output=True).returncode, 0, cmd)
        self.assertEqual(self.file.read_text(), 'record')
        con = sqlite3.connect(self.db.as_uri() + '?mode=ro', uri=True)
        try:
            self.assertEqual(con.execute('select count(*) from t').fetchone(), (1,))
        finally:
            con.close()

    def test_unlock_tree_allows_cleanup(self):
        protect.lock_tree(self.gen)
        self.assertTrue(protect.is_locked(self.file))
        if os.name != 'nt':  # Windows locks files only.
            self.assertTrue(protect.is_locked(self.gen))
        protect.unlock_tree(self.gen)
        self.assertFalse(protect.is_locked(self.file))
        self.assertFalse(protect.is_locked(self.gen))
        shutil.rmtree(self.gen)
        self.assertFalse(self.gen.exists())

    def test_lock_and_unlock_are_idempotent(self):
        for _ in range(2):
            protect.lock_tree(self.gen)
        self.assertTrue(protect.is_locked(self.file))
        for _ in range(2):
            protect.unlock_tree(self.gen)
        self.assertFalse(protect.is_locked(self.file))

    @unittest.skipIf(os.name == 'nt', 'POSIX modes')
    def test_lock_file_leaves_an_already_locked_path_alone(self):
        protect.lock_file(self.file)
        with mock.patch.object(protect.os, 'chmod') as chmod:
            protect.lock_file(self.file)
        chmod.assert_not_called()
        # A read-only file without the exact locked mode is still normalized.
        protect.unlock_file(self.file)
        os.chmod(self.file, 0o400)
        protect.lock_file(self.file)
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o444)
        self.assertTrue(protect.is_locked(self.file))

    @unittest.skipIf(os.name == 'nt', 'POSIX modes')
    def test_lock_and_unlock_accept_an_owner_only_mode(self):
        protect.lock_file(self.gen, 0o500)
        self.assertTrue(protect.is_locked(self.gen))
        self.assertEqual(self.gen.stat().st_mode & 0o777, 0o500)
        with self.assertRaises(OSError):
            (self.gen / 'new.txt').write_text('x')
        protect.unlock_file(self.gen, 0o700)
        self.assertFalse(protect.is_locked(self.gen))
        self.assertEqual(self.gen.stat().st_mode & 0o777, 0o700)

    def test_unlocked_context_relocks_after_exception(self):
        protect.lock_file(self.file)
        with self.assertRaises(RuntimeError):
            with protect.unlocked(self.file):
                self.assertFalse(protect.is_locked(self.file))
                self.file.write_text('changed')
                raise RuntimeError
        self.assertTrue(protect.is_locked(self.file))
        self.assertEqual(self.file.read_text(), 'changed')

    def test_readonly_sqlite_open_works_when_locked(self):
        protect.lock_tree(self.gen)
        con = sqlite3.connect(self.db.as_uri() + '?mode=ro', uri=True)
        try:
            self.assertEqual(con.execute('select x from t').fetchall(), [(1,)])
        finally:
            con.close()

    @unittest.skipIf(os.name == 'nt', 'symlinks need privileges on Windows')
    def test_symlinks_are_skipped(self):
        outside = self.root / 'outside.txt'
        outside.write_text('target')
        outside_dir = self.root / 'outside_dir'
        outside_dir.mkdir()
        (outside_dir / 'f.txt').write_text('inner')
        (self.gen / 'link.txt').symlink_to(outside)
        (self.gen / 'linkdir').symlink_to(outside_dir)
        protect.lock_tree(self.gen)
        self.assertFalse(protect.is_locked(outside))
        self.assertFalse(protect.is_locked(outside_dir))
        self.assertFalse(protect.is_locked(outside_dir / 'f.txt'))
        self.assertTrue((self.gen / 'link.txt').is_symlink())
        protect.unlock_tree(self.gen)
        self.assertEqual(outside.read_text(), 'target')

    def test_missing_paths_are_ignored(self):
        missing = self.root / 'nope'
        protect.lock_file(missing)
        protect.unlock_file(missing)
        protect.lock_tree(missing)
        protect.unlock_tree(missing)
        with protect.unlocked(missing):
            pass

    @unittest.skipIf(os.name == 'nt', 'POSIX modes')
    def test_fallback_without_chflags(self):
        with mock.patch.object(protect, 'IMMUTABLE_SUPPORTED', False):
            protect.lock_tree(self.gen)
            self.assertTrue(protect.is_locked(self.file))
            self.assertEqual(self.file.stat().st_mode & 0o777, 0o444)
            self.assertEqual(self.gen.stat().st_mode & 0o777, 0o555)
            protect.unlock_tree(self.gen)
            self.assertFalse(protect.is_locked(self.file))
            self.file.write_text('writable again')


CODEX_ID = '01a00000-0000-7000-8000-0000000000aa'
MAIN_COMMIT = 'b5521e7'  # the released app before record protection existed


def export_main_source(target):
    """Export the pre-protection app's src/ into ``target``; None when git or the commit is not available."""
    repo = Path(__file__).resolve().parents[1]
    if shutil.which('git') is None:
        return None
    archive = subprocess.run(['git', '-C', str(repo), 'archive', MAIN_COMMIT, 'src'], capture_output=True)
    if archive.returncode != 0:
        return None
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(target, filter='data')
    return Path(target) / 'src'


def codex_rows(*texts):
    """A fictional Codex rollout: session_meta, then alternating user/assistant messages."""
    rows = [{'timestamp': '2026-01-05T10:00:00Z', 'type': 'session_meta', 'payload': {
        'id': CODEX_ID, 'timestamp': '2026-01-05T10:00:00Z', 'cwd': '/demo/fictional', 'source': 'vscode', 'originator': 'Codex Desktop'}}]
    for n, text in enumerate(texts, 1):
        role, kind = ('user', 'input_text') if n % 2 else ('assistant', 'output_text')
        rows.append({'timestamp': f'2026-01-05T10:{n:02d}:00Z', 'type': 'response_item', 'payload': {
            'type': 'message', 'role': role, 'id': f'm{n}', 'content': [{'type': kind, 'text': text}]}})
    return ''.join(json.dumps(row) + '\n' for row in rows)


class LockedLibraryTests(unittest.TestCase):
    """Published records stay locked; only the app's own writes unlock them (fictional data only)."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='al-locked-')).resolve()
        self.addCleanup(self._cleanup)
        self.store = LibraryStore(self.base / 'home')
        self.ident = self.store.create('Fictional locked library')['id']
        self.root = self.store.root(self.ident)

    def _cleanup(self):
        # Locked trees cannot be deleted; unlock first, even when an assertion failed.
        protect.unlock_tree(self.base)
        shutil.rmtree(self.base, ignore_errors=True)

    def source(self, name, uuid='session-a'):
        directory = self.base / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / 'conversations.json').write_text(json.dumps([{
            'uuid': uuid, 'name': 'Task ' + uuid, 'updated_at': '2026-01-03T00:00:00Z',
            'chat_messages': [
                {'uuid': uuid + '-1', 'sender': 'human', 'text': 'A fictional question about ' + name + '.', 'created_at': '2026-01-01T00:00:00Z'},
                {'uuid': uuid + '-2', 'sender': 'assistant', 'text': 'A fictional answer.', 'created_at': '2026-01-02T00:00:00Z'}]}]),
            encoding='utf-8')
        return directory

    def legacy_archive(self):
        source = self.base / 'old-export'
        archive = source / 'record_library'
        (archive / 'data').mkdir(parents=True)
        with contextlib.closing(sqlite3.connect(archive / 'data/archive.sqlite')) as db, db:
            db.executescript('''
            CREATE TABLE sessions(id TEXT PRIMARY KEY,source TEXT,title TEXT,created_at TEXT,updated_at TEXT,project TEXT,kind TEXT,parent_id TEXT,source_paths TEXT,message_count INTEGER,handoff_path TEXT,transcript_path TEXT);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT NOT NULL,seq INTEGER NOT NULL,role TEXT,kind TEXT,text TEXT,created_at TEXT,uuid TEXT,source_path TEXT,line INTEGER);''')
            db.execute('INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?,?,?,?)', ('chat:fictional', 'chat', 'Fictional legacy session',
                       '2026-01-01T00:00:00Z', '2026-01-01T00:01:00Z', '/fictional', 'main', None, '[]', 1, None, None))
            db.execute('INSERT INTO messages VALUES (?,?,?,?,?,?,?,?,?,?)', (1, 'chat:fictional', 0, 'user', 'text',
                       'A fictional legacy question.', '2026-01-01T00:00:00Z', 'u1', '', 0))
        return archive

    def session_id(self):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return db.execute('SELECT id FROM sessions').fetchone()[0]

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(['--home', str(self.store.home), *args])
        return code, out.getvalue()

    def assert_library_locked(self, ident=None, store=None):
        """Every published record and the library root are locked; the writer lock file is not."""
        store = store or self.store
        ident = ident or self.ident
        root = store.root(ident)
        paths = [root, root / 'CURRENT', root / 'library.json', root / 'generations']
        notes = root / 'annotations'
        if notes.exists():
            paths += [notes, *notes.iterdir()]
        generations = [store.generation(ident), integrity.previous_generation(store, ident)]
        for generation in generations:
            if generation is not None:
                paths += [generation, *generation.rglob('*')]
        for path in paths:
            if os.name == 'nt' and path.is_dir():
                continue  # Windows locks files only.
            self.assertTrue(protect.is_locked(path), path)
        if os.name != 'nt':
            self.assertEqual(root.stat().st_mode & 0o777, 0o500)  # The root stays owner-only.
        self.assertTrue((root / '.write-lock.sqlite3').is_file())
        self.assertFalse(protect.is_locked(root / '.write-lock.sqlite3'))
        self.assertEqual([p.name for p in (root / 'generations').iterdir() if p.name.startswith('.')], [])

    def assert_root_locked(self, locked=True):
        if os.name != 'nt':  # Windows locks files only; a folder always reports unlocked there.
            self.assertEqual(protect.is_locked(self.root), locked)

    def test_new_library_is_locked(self):
        self.assert_library_locked()
        self.assertTrue(self.store.verify(self.ident, full=True)['ok'])
        with self.assertRaises(OSError):
            (self.root / 'CURRENT').write_text('0' * 32)

    def test_write_lock_works_in_locked_root(self):
        self.assert_root_locked()
        before = sorted(os.listdir(self.root))
        real = sqlite3.connect
        with self.store.locked(self.ident):
            # A second writer waits and then gives up; neither creates a journal in the root.
            with mock.patch('agent_library.core.sqlite3.connect', lambda path, timeout=30: real(path, timeout=0.2)):
                with self.assertRaises(sqlite3.OperationalError):
                    with self.store.locked(self.ident):
                        pass
            self.assertEqual(sorted(os.listdir(self.root)), before)
        with self.store.locked(self.ident):
            self.assertEqual(sorted(os.listdir(self.root)), before)
        self.assert_root_locked()
        import_source(self.store, self.ident, self.source('one'))
        self.assert_library_locked()

    def test_failed_create_leaves_no_locked_library(self):
        with mock.patch.object(LibraryStore, 'publish', side_effect=RuntimeError('Synthetic publish failure')):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic publish failure'):
                self.store.create('Fictional failed library')
        self.assertEqual([p.name for p in self.store.libraries.iterdir()], [self.ident])

    def test_missing_write_lock_file_is_created_and_root_relocked(self):
        lock = self.root / '.write-lock.sqlite3'
        protect.unlock_file(self.root, 0o700)
        lock.unlink()
        protect.lock_file(self.root, 0o500)
        with self.store.locked(self.ident):
            self.assertTrue(lock.is_file())
        self.assert_root_locked()
        import_source(self.store, self.ident, self.source('one'))
        self.assert_library_locked()

    def test_import_into_locked_library_succeeds_and_hard_links(self):
        import_source(self.store, self.ident, self.source('one'))
        first = self.store.generation(self.ident)
        report = import_source(self.store, self.ident, self.source('two', 'session-b'))
        second = self.store.generation(self.ident)
        self.assertEqual(report['total_sessions'], 2)
        self.assertNotEqual(first, second)
        shared = [p.relative_to(first) for p in (first / 'sources').rglob('*') if p.is_file()]
        self.assertTrue(shared)
        for relative in shared:
            self.assertTrue(os.path.samefile(first / relative, second / relative), relative)
        self.assertFalse(os.path.samefile(first / 'archive.sqlite3', second / 'archive.sqlite3'))
        self.assert_library_locked()
        full = self.store.verify(self.ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])

    def test_after_three_imports_current_and_previous_are_fully_locked(self):
        for n, name in enumerate(('one', 'two', 'three')):
            import_source(self.store, self.ident, self.source(name, f'session-{n}'))
        kept = [p for p in (self.root / 'generations').iterdir() if re.fullmatch(r'[0-9a-f]{32}', p.name)]
        self.assertEqual(len(kept), 2)
        self.assert_library_locked()
        full = self.store.verify(self.ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])

    def test_failed_import_relocks_library(self):
        import_source(self.store, self.ident, self.source('one'))
        before = self.store.generation(self.ident)
        with mock.patch('agent_library.importers.parse_source', side_effect=RuntimeError('Synthetic parse failure')):
            with self.assertRaisesRegex(RuntimeError, 'Synthetic parse failure'):
                import_source(self.store, self.ident, self.source('two', 'session-b'))
        self.assertEqual(self.store.generation(self.ident), before)
        self.assert_library_locked()
        full = self.store.verify(self.ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])

    def test_save_notes_works_and_relocks(self):
        import_source(self.store, self.ident, self.source('one'))
        session = self.session_id()
        save_notes(self.store, self.ident, session, {'goal': 'First fictional goal'})
        save_notes(self.store, self.ident, session, {'goal': 'Second fictional goal'})
        note = self.root / 'annotations' / (session + '.json')
        self.assertEqual(json.loads(note.read_text(encoding='utf-8'))['goal'], 'Second fictional goal')
        self.assertTrue(protect.is_locked(note))
        self.assert_library_locked()

    def test_restore_and_legacy_produce_locked_libraries(self):
        import_source(self.store, self.ident, self.source('one'))
        save_notes(self.store, self.ident, self.session_id(), {'goal': 'A fictional goal'})
        archive = self.base / 'backup.zip'
        backup_library(self.store, self.ident, archive)
        restored = restore_library(self.store, archive, 'Restored fictional library')
        self.assertTrue(any((self.store.root(restored['id']) / 'annotations').iterdir()))
        self.assert_library_locked(restored['id'])
        self.assertTrue(self.store.verify(restored['id'], full=True)['ok'])
        legacy = self.legacy_archive()
        migrated = migrate_legacy_archive(self.store, legacy, legacy.parent, name='Fictional legacy library')
        self.assertEqual(migrated['sessions'], 1)
        self.assert_library_locked(migrated['id'])
        self.assertTrue(self.store.verify(migrated['id'], full=True)['ok'])

    def test_codex_cleanup_unlinks_locked_shared_copy(self):
        home = self.base / 'codex-home'
        rollout = home / 'sessions/2026/01/05' / f'rollout-2026-01-05T10-00-00-{CODEX_ID}.jsonl'
        rollout.parent.mkdir(parents=True)
        rollout.write_text(codex_rows('A fictional question.'), encoding='utf-8')
        import_source(self.store, self.ident, home, 'codex')
        first = self.store.generation(self.ident)
        (old,) = (first / 'sources').rglob(rollout.name)
        self.assertTrue(protect.is_locked(old))
        rollout.write_text(codex_rows('A fictional question.', 'A fictional answer.'), encoding='utf-8')
        report = import_source(self.store, self.ident, home, 'codex')
        self.assertEqual(report['superseded_removed'], 1)
        current = self.store.generation(self.ident)
        self.assertEqual(integrity.previous_generation(self.store, self.ident), first)
        self.assertFalse((current / old.relative_to(first)).exists())
        self.assertTrue(old.is_file())
        self.assert_library_locked()
        full = self.store.verify(self.ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])

    def test_protect_existing_library_creates_baseline_and_locks(self):
        import_source(self.store, self.ident, self.source('one'))
        import_source(self.store, self.ident, self.source('two', 'session-b'))
        current = self.store.generation(self.ident)
        previous = integrity.previous_generation(self.store, self.ident)
        # A library written before locks and manifests existed.
        protect.unlock_tree(self.root)
        (self.root / '.write-lock.sqlite3').unlink()
        for generation in (current, previous):
            (generation / schema.MANIFEST).unlink()
        self.assert_root_locked(False)
        result = self.store.protect(self.ident)
        self.assertEqual(sorted(result['baselined']), sorted([current.name, previous.name]))
        self.assertTrue(result['locked'])
        self.assert_library_locked()
        full = self.store.verify(self.ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])
        manifest = current / schema.MANIFEST
        before = (manifest.read_bytes(), manifest.stat().st_mtime_ns)
        self.assertEqual(self.store.protect(self.ident)['baselined'], [])
        self.assertEqual((manifest.read_bytes(), manifest.stat().st_mtime_ns), before)
        code, out = self.run_cli('protect', self.ident)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['baselined'], [])
        other = self.store.create('Second fictional library')['id']
        code, out = self.run_cli('protect', '--all')
        self.assertEqual(code, 0)
        listed = json.loads(out)['libraries']
        self.assertEqual({item['id'] for item in listed}, {self.ident, other})
        self.assertTrue(all(item['locked'] for item in listed))
        self.assert_library_locked(other)

    def run_main_app(self, main_src, *args):
        """Run the pre-protection app (its exported src/) against this test's home."""
        env = {**os.environ, 'PYTHONPATH': str(main_src)}
        return subprocess.run([sys.executable, '-P', *args], capture_output=True, text=True, env=env, cwd=str(self.base))

    def assert_library_unlocked(self, ident=None):
        root = self.store.root(ident or self.ident)
        locked = [path for path in [root, *root.rglob('*')] if protect.is_locked(path)]
        self.assertEqual(locked, [])

    @unittest.skipIf(os.name == 'nt', 'POSIX locks')
    def test_unprotect_lets_the_previous_app_write_and_protect_again(self):
        main_src = export_main_source(self.base / 'main-app')
        if main_src is None:
            self.skipTest('git or commit ' + MAIN_COMMIT + ' is not available')
        import_source(self.store, self.ident, self.source('one'))
        save_notes(self.store, self.ident, self.session_id(), {'goal': 'A fictional goal'})
        home = str(self.store.home)
        refused = self.run_main_app(main_src, '-m', 'agent_library', '--home', home, 'import', self.ident, str(self.source('two', 'session-b')))
        self.assertNotEqual(refused.returncode, 0)  # the previous app cannot write into a protected library

        result = self.store.unprotect(self.ident)
        self.assertEqual((result['id'], result['unlocked']), (self.ident, True))
        self.assert_library_unlocked()
        self.assertEqual(self.store.unprotect(self.ident)['unlocked'], True)  # idempotent
        full = self.store.verify(self.ident, full=True)  # manifests stay
        self.assertEqual((full['ok'], full['manifest'], full['previous']['ok']), (True, 'present', True))

        for args in (['-m', 'agent_library', '--home', home, 'import', self.ident, str(self.source('two', 'session-b'))],
                     ['-m', 'agent_library', '--home', home, 'backup', self.ident, str(self.base / 'previous-app-backup.zip')],
                     ['-c', 'import sys; from agent_library.core import LibraryStore; from agent_library.handoff import save_notes; '
                            'save_notes(LibraryStore(sys.argv[1]), sys.argv[2], sys.argv[3], {"goal": "Saved by the previous app"})',
                      home, self.ident, self.session_id()]):
            done = self.run_main_app(main_src, *args)
            self.assertEqual(done.returncode, 0, done.stderr)
        with contextlib.closing(self.store.connect(self.ident)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 2)
        # The previous app copied the older generation's manifest into its new one; it does not describe that
        # generation, so this app treats it as missing instead of reporting damage.
        current = self.store.generation(self.ident)
        self.assertTrue((current / schema.MANIFEST).is_file())
        quick = self.store.verify(self.ident)
        self.assertEqual((quick['ok'], quick['manifest']), (True, 'missing'))

        for _ in range(2):  # protect → unprotect → protect round-trips
            protected = self.store.protect(self.ident)
            self.assertTrue(protected['locked'])
            self.assert_library_locked()
            full = self.store.verify(self.ident, full=True)
            self.assertEqual((full['ok'], full['manifest']), (True, 'present'))
            self.assertTrue(full['previous']['ok'])
            self.store.unprotect(self.ident)
            self.assert_library_unlocked()
        self.assertEqual(self.store.protect(self.ident)['baselined'], [])
        import_source(self.store, self.ident, self.source('three', 'session-c'))  # this app writes into it too
        self.assert_library_locked()
        self.assertTrue(self.store.verify(self.ident, full=True)['ok'])

    def test_protect_and_unprotect_single_library_exit_codes(self):
        for command, key in (('protect', 'locked'), ('unprotect', 'unlocked')):
            code, out = self.run_cli(command, self.ident)
            self.assertEqual((code, json.loads(out)['ok'], json.loads(out)[key]), (0, True, True), command)
            with mock.patch.object(self.store.__class__, command, return_value={'id': self.ident, key: False}):
                code, out = self.run_cli(command, self.ident)
            self.assertEqual((code, json.loads(out)['ok']), (1, False), command)

    def test_unprotect_command_reports_each_library(self):
        other = self.store.create('Second fictional library')['id']
        code, out = self.run_cli('unprotect', self.ident)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['unlocked'], True)
        code, out = self.run_cli('unprotect', '--all')
        self.assertEqual(code, 0)
        listed = json.loads(out)['libraries']
        self.assertEqual({item['id']: item['unlocked'] for item in listed}, {self.ident: True, other: True})
        self.assert_library_unlocked(other)
        code, _ = self.run_cli('unprotect')
        self.assertEqual(code, 1)  # one library ID or --all

    @unittest.skipIf(os.name == 'nt', 'POSIX rm')
    def test_after_unprotect_all_the_home_folder_can_be_deleted(self):
        import_source(self.store, self.ident, self.source('one'))
        copy = reader.export_copy(self.store, self.ident, self.session_id())  # handoff copies are locked too
        self.assertTrue(protect.is_locked(copy / 'copy.json'))
        code, out = self.run_cli('unprotect', '--all')
        self.assertEqual(code, 0)
        self.assertIs(json.loads(out)['handoff_copies_unlocked'], True)
        self.assertEqual((self.store.home / 'handoffs').stat().st_mode & 0o777, 0o700)  # still private
        done = subprocess.run(['rm', '-rf', str(self.store.home)], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertFalse(self.store.home.exists())

    def test_protect_all_and_unprotect_all_continue_past_a_busy_library(self):
        other = self.store.create('Second fictional library')['id']
        real = sqlite3.connect
        with self.store.locked(self.ident):  # another writer holds this library
            with mock.patch('agent_library.core.sqlite3.connect', lambda path, timeout=30: real(path, timeout=0.2)):
                for command, done in (('unprotect', 'unlocked'), ('protect', 'locked')):
                    code, out = self.run_cli(command, '--all')
                    self.assertEqual(code, 1, command)
                    result = json.loads(out)
                    self.assertFalse(result['ok'])
                    listed = {item['id']: item for item in result['libraries']}
                    self.assertIn('error', listed[self.ident])
                    self.assertNotIn('error', listed[other])
                    self.assertTrue(listed[other][done], command)

    def lock_states(self):
        names = ('CURRENT', 'library.json', 'generations', 'annotations')
        return {'root': protect.is_locked(self.root),
                **{name: protect.is_locked(self.root / name) for name in names if (self.root / name).exists()}}

    @unittest.skipIf(os.name == 'nt', 'Windows locks files only')
    def test_writes_unlock_only_what_they_change(self):
        import_source(self.store, self.ident, self.source('one'))
        save_notes(self.store, self.ident, self.session_id(), {'goal': 'A fictional goal'})  # annotations/ exists now
        seen = {}
        real_parse, real_write = importers.parse_source, core.atomic_write

        def parse(*args, **kwargs):
            seen['parse'] = self.lock_states()
            return real_parse(*args, **kwargs)

        def write(path, content):
            seen.setdefault(Path(path).parent.name if Path(path).name != 'CURRENT' else 'CURRENT', self.lock_states())
            return real_write(path, content)

        with mock.patch('agent_library.importers.parse_source', parse), mock.patch('agent_library.core.atomic_write', write):
            import_source(self.store, self.ident, self.source('two', 'session-b'))
            save_notes(self.store, self.ident, self.session_id(), {'goal': 'Another fictional goal'})
        locked = {'root': True, 'CURRENT': True, 'library.json': True, 'generations': True, 'annotations': True}
        self.assertEqual(seen['parse'], {**locked, 'generations': False})  # staging and parsing: generations/ only
        self.assertEqual(seen['CURRENT'], {**locked, 'root': False, 'CURRENT': False, 'generations': False})  # the switch
        self.assertEqual(seen['annotations'], {**locked, 'annotations': False})  # a note save: annotations/ only
        self.assert_library_locked()

    def run_killed(self, kill_at, source):
        """Import ``source`` in another process that is killed (os._exit) at ``kill_at``: "prune" right after a
        published generation was unlocked for pruning, or "staging" right after the staged copy was made."""
        script = '\n'.join([
            'import os, shutil, sys',
            'from agent_library import core, ingest, protect',
            f'protect.IMMUTABLE_SUPPORTED = {protect.IMMUTABLE_SUPPORTED!r}  # as in this process',
            'store = core.LibraryStore(sys.argv[1])',
            'real_rmtree, real_copy = shutil.rmtree, ingest.copy_generation',
            'def rmtree(path, *args, **kwargs):',
            '    if sys.argv[4] == "prune" and ".staging-" not in str(path): os._exit(9)',
            '    return real_rmtree(path, *args, **kwargs)',
            'def copy(*args):',
            '    real_copy(*args)',
            '    if sys.argv[4] == "staging": os._exit(9)',
            'shutil.rmtree, ingest.copy_generation = rmtree, copy',
            'ingest.import_source(store, sys.argv[2], sys.argv[3])'])
        env = {**os.environ, 'PYTHONPATH': str(Path(core.__file__).resolve().parents[1])}
        done = subprocess.run([sys.executable, '-c', script, str(self.store.home), self.ident, str(source), kill_at],
                              capture_output=True, text=True, env=env)
        self.assertEqual(done.returncode, 9, done.stderr)

    def unlocked_paths(self):
        root = self.root
        return [path for path in [root, root / 'CURRENT', root / 'library.json', root / 'generations',
                                  *(p for g in (root / 'generations').iterdir() for p in [g, *g.rglob('*')])]
                if not protect.is_locked(path)]

    @unittest.skipIf(os.name == 'nt', 'POSIX locks')
    def test_a_killed_writer_is_relocked_when_the_app_or_a_command_starts(self):
        for n, name in enumerate(('one', 'two')):
            import_source(self.store, self.ident, self.source(name, f'session-{n}'))
        for kill_at, start in (('prune', 'command'), ('staging', 'command'), ('prune', 'app'), ('staging', 'app')):
            self.run_killed(kill_at, self.source(kill_at + start, 'session-' + kill_at + start))
            self.assertTrue(self.unlocked_paths(), kill_at)  # the killed process left records unlocked
            self.assertTrue(self.store.verify(self.ident)['ok'])  # and the quick check cannot see it
            if start == 'command':
                code, _ = self.run_cli('verify', self.ident)
                self.assertEqual(code, 0)
            else:
                server = make_server(self.store)
                server.server_close()
                server.application.executor.shutdown(wait=True)
            self.assert_library_locked()  # relocked, and the staged leftovers are gone
            full = self.store.verify(self.ident, full=True)
            self.assertTrue(full['ok'] and full['previous']['ok'], (kill_at, start))
        import_source(self.store, self.ident, self.source('after', 'session-after'))
        self.assert_library_locked()

    def test_an_interrupted_publish_relocks(self):
        import_source(self.store, self.ident, self.source('one'))
        real = core.atomic_write

        def interrupted(path, content):
            real(path, content)
            if Path(path).name == 'CURRENT':
                raise KeyboardInterrupt

        with mock.patch('agent_library.core.atomic_write', interrupted), self.assertRaises(KeyboardInterrupt):
            import_source(self.store, self.ident, self.source('two', 'session-b'))
        self.assert_library_locked()

    def test_an_unprotected_library_stays_unprotected(self):
        import_source(self.store, self.ident, self.source('one'))
        self.store.unprotect(self.ident)
        self.assert_library_unlocked()
        code, _ = self.run_cli('verify', self.ident)  # a command start relocks only protected libraries
        self.assertEqual(code, 0)
        server = make_server(self.store)  # so does the app start
        server.server_close()
        server.application.executor.shutdown(wait=True)
        self.assert_library_unlocked()
        import_source(self.store, self.ident, self.source('two', 'session-b'))  # and this app's own writes
        save_notes(self.store, self.ident, self.session_id(), {'goal': 'A fictional goal'})
        self.assert_library_unlocked()
        self.assertTrue(self.store.verify(self.ident, full=True)['ok'])
        self.store.protect(self.ident)
        self.assert_library_locked()

    def check_raw_shell_commands(self, store, ident):
        import_source(store, ident, self.source('one'))
        root = store.root(ident)
        current = store.generation(ident)
        with contextlib.closing(store.connect(ident)) as db:
            messages = db.execute('SELECT count(*) FROM messages').fetchone()[0]
        commands = [['rm', '-rf', str(root)],
                    ['mv', str(current), str(self.base / 'moved')],
                    ['sh', '-c', 'printf "%s\\n" "$2" > "$1"', 'sh', str(root / 'CURRENT'), '0' * 32]]
        if shutil.which('sqlite3'):
            commands.insert(1, ['sqlite3', str(current / 'archive.sqlite3'), 'delete from messages'])
        for command in commands:
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0, command)
        for name in ('CURRENT', 'library.json', '.write-lock.sqlite3'):
            self.assertTrue((root / name).is_file(), name)
        self.assertEqual(store.generation(ident), current)
        with contextlib.closing(store.connect(ident)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM messages').fetchone()[0], messages)
        full = store.verify(ident, full=True)
        self.assertTrue(full['ok'])
        self.assertTrue(full['previous']['ok'])
        self.assertTrue(store.doctor()['ok'])
        import_source(store, ident, self.source('two', 'session-b'))  # The app can still write.
        self.assert_library_locked(ident, store)

    @unittest.skipIf(os.name == 'nt', 'POSIX shell commands')
    def test_raw_shell_commands_cannot_change_records(self):
        self.check_raw_shell_commands(self.store, self.ident)

    @unittest.skipIf(os.name == 'nt', 'POSIX shell commands')
    def test_raw_shell_commands_cannot_change_records_without_immutable_flag(self):
        # Linux has no immutable flag: read-only modes alone (root included) must hold.
        with mock.patch.object(protect, 'IMMUTABLE_SUPPORTED', False):
            store = LibraryStore(self.base / 'mode-only-home')
            self.check_raw_shell_commands(store, store.create('Fictional mode-only library')['id'])


if __name__ == '__main__':
    unittest.main()
