"""Read-only session access and isolated handoff copies (fictional data only)."""
import ast
import contextlib
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

if str(Path(__file__).resolve().parent) not in sys.path:  # also run as `-m unittest tests.test_reader`
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures_handoff as fixtures  # noqa: E402
from agent_library import cli, protect, reader
from agent_library.core import LibraryStore
from agent_library.handoff import save_notes
from agent_library.ingest import import_source
from test_codex import meta, user, write_rollout

COPY_FILES = {'conversation.md', 'requirements.md', 'handoff.md', 'handoff.json', 'conversation.json',
              'checksums.json', 'brief.md', 'copy.json', 'agent-library-read', 'agent-library-read.cmd'}


class ReaderTests(unittest.TestCase):
    def setUp(self):
        # A space in every path checks the wrapper quoting.
        self.base = Path(tempfile.mkdtemp(prefix='al reader ')).resolve()
        self.addCleanup(self._cleanup)
        self.store = LibraryStore(self.base / 'home dir')
        self.lib, self.sid = fixtures.build_session_library(self.store)

    def _cleanup(self):
        # Libraries and copies are locked; unlock first, even when an assertion failed.
        protect.unlock_tree(self.base)
        shutil.rmtree(self.base, ignore_errors=True)

    def library_state(self):
        root = self.store.root(self.lib)
        return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns)
                for p in root.rglob('*') if p.is_file()}

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(['--home', str(self.store.home), *args])
        return code, out.getvalue()

    def copies(self):
        return sorted(p for p in (self.store.home / 'handoffs' / self.sid).iterdir() if not p.name.endswith('-inbox'))

    def test_fixture_ordinals_name_the_key_records(self):
        expected = {
            'referenced_block': '## Referenced ChatGPT conversation', 'task1_request': 'ideviceinstaller',
            'brew_call': 'brew install ideviceinstaller', 'brew_output': '"exit_code": 0',
            'task2_request': 'uid=abc123secret&topic=x', 'install_call': '-i /demo/Downloads/demo.ipa',
            'install_output': '"exit_code": 1', 'correction': '改成 com.demo.mine',
            'sign_script_write': "cat > work/sign.py <<'EOF'", 'sign_script_write_output': 'Script completed',
            'sign_run_call': 'python3 work/sign.py', 'sign_run_output': 'Installed on', 'task2_outcome': '2026-03-10 到期',
            'task3_request': '再帮我重签一下', 'task3_first_reply': '按上次的 Demo 处理', 'device_check_call': 'idevice_id -l',
            'device_check_output': '"exit_code": 1', 'task3_followup': '好了，已经连上了', 'resign_call': 'python3 work/sign.py',
            'resign_output': 'Script completed', 'task3_outcome': '还需要你', 'task4_request': '新建一个快捷指令',
            'task4_outcome': '还需要你'}
        self.assertEqual(set(expected), set(fixtures.ORDINALS))
        records = reader.show(self.store, self.lib, self.sid, limit=200)
        for name, ordinal in fixtures.ORDINALS.items():
            self.assertIn(expected[name], records[ordinal]['text'], name)
        self.assertTrue(records[fixtures.ORDINALS['referenced_block']]['text'].startswith('## Referenced ChatGPT conversation'))

    def test_outline_lists_user_messages(self):
        result = reader.outline(self.store, self.lib, self.sid)
        self.assertEqual(result['session'], {
            'id': self.sid, 'title': fixtures.TITLE, 'provider': 'codex', 'project': fixtures.CWD, 'kind': 'main',
            'created_at': '2026-03-02T09:00:00Z', 'updated_at': '2026-03-11T10:02:00Z'})
        self.assertEqual(result['counts'], {'context': 2, 'text': 17, 'tool': 12})
        users = result['user_messages']
        self.assertEqual([m['ordinal'] for m in users], [2, 3, 8, 13, 20, 25, 29])
        self.assertTrue(all(set(m) == {'ordinal', 'record', 'created_at', 'text'} for m in users))
        self.assertGreater(len(fixtures.REFERENCED), 300)
        self.assertEqual(users[0]['text'], fixtures.REFERENCED[:300])
        self.assertEqual(users[0]['created_at'], '2026-03-02T09:04:00Z')
        self.assertTrue(users[4]['text'].startswith('再帮我重签一下'))
        with self.assertRaises(ValueError):
            reader.outline(self.store, self.lib, '0' * 64)

    def test_search_and_show_return_full_tool_text(self):
        hits = reader.search(self.store, self.lib, self.sid, 'CAT > WORK/SIGN.PY')
        self.assertEqual([h['ordinal'] for h in hits], [fixtures.ORDINALS['sign_script_write']])
        self.assertEqual(set(hits[0]), {'ordinal', 'record', 'role', 'kind', 'snippet'})
        self.assertEqual((hits[0]['role'], hits[0]['kind']), ('assistant', 'tool'))
        self.assertIn('cat > work/sign.py', hits[0]['snippet'])
        self.assertLessEqual(len(hits[0]['snippet']), len('cat > work/sign.py') + 300)
        self.assertEqual([h['ordinal'] for h in reader.search(self.store, self.lib, self.sid, 'work/sign.py')], [12, 15, 17, 19, 21, 26])
        self.assertEqual([h['ordinal'] for h in reader.search(self.store, self.lib, self.sid, 'work/sign.py', kinds=['tool'])], [15, 17, 26])
        self.assertEqual([h['ordinal'] for h in reader.search(self.store, self.lib, self.sid, 'work/sign.py', limit=2)], [12, 15])
        # Read commands stay exact: secrets are masked only in briefs.
        (secret,) = reader.search(self.store, self.lib, self.sid, 'UID=ABC123SECRET')
        self.assertIn('uid=abc123secret&topic=x', secret['snippet'])

        (record,) = reader.show(self.store, self.lib, self.sid, start=fixtures.ORDINALS['sign_script_write'], limit=1)
        self.assertEqual(set(record), {'ordinal', 'record', 'role', 'kind', 'created_at', 'text', 'metadata'})
        with contextlib.closing(self.store.connect(self.lib)) as db:
            stored = db.execute('SELECT text FROM messages WHERE session_id=? AND ordinal=?', (self.sid, record['ordinal'])).fetchone()[0]
        self.assertEqual(record['text'], stored)
        self.assertGreater(len(record['text']), 600)
        self.assertIn(json.dumps(fixtures.SIGN_SCRIPT, ensure_ascii=False)[1:-1], record['text'])  # the whole script
        self.assertEqual(record['metadata'], {'tool_id': 'call-write', 'tool_name': 'exec_command'})
        self.assertEqual([m['ordinal'] for m in reader.show(self.store, self.lib, self.sid, start=10, limit=3)], [10, 11, 12])
        self.assertEqual(len(reader.show(self.store, self.lib, self.sid, limit=10_000)), 31)
        with self.assertRaises(ValueError):
            reader.show(self.store, self.lib, '0' * 64)

    def test_reader_works_on_locked_library(self):
        generation = self.store.generation(self.lib)
        self.assertTrue(protect.is_locked(generation / 'archive.sqlite3'))
        before = self.library_state()
        reader.outline(self.store, self.lib, self.sid)
        reader.search(self.store, self.lib, self.sid, '签名')
        reader.show(self.store, self.lib, self.sid, start=5, limit=200)
        reader.export_copy(self.store, self.lib, self.sid)
        self.assertEqual(self.library_state(), before)
        self.assertTrue(protect.is_locked(generation / 'archive.sqlite3'))
        self.assertTrue(self.store.verify(self.lib, full=True)['ok'])

    def test_reader_module_has_no_write_imports(self):
        tree = ast.parse(Path(reader.__file__).read_text(encoding='utf-8'))
        modules, names = set(), set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules.update(alias.name.split('.')[-1] for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                if node.module:
                    modules.add(node.module.split('.')[-1])
                    names.update((node.module.split('.')[-1], alias.name) for alias in node.names)
                else:  # from . import x
                    modules.update(alias.name for alias in node.names)
        writers = {'ingest', 'backup', 'legacy', 'integrity', 'importers', 'codex_source', 'server', 'cli', 'sqlite3'}
        self.assertFalse(modules & writers, modules & writers)
        writer_names = {'copy_generation', 'atomic_write', 'write_json', 'remove_library_tree', 'create_database',
                        'save_notes', 'import_source', 'LibraryStore'}
        self.assertFalse({name for _, name in names} & writer_names)
        self.assertEqual({name for module, name in names if module == 'handoff'}, {'context_pack', '_notes_path'})

    def test_export_copy_is_locked_and_inbox_writable(self):
        before = self.library_state()
        brief = '# 交接说明\n继续 demo.ipa 的自签。\n'
        copy = reader.export_copy(self.store, self.lib, self.sid, brief_text=brief)
        self.assertEqual(copy.parent, self.store.home / 'handoffs' / self.sid)
        self.assertRegex(copy.name, r'^\d{8}-\d{6}$')
        self.assertTrue(COPY_FILES <= {p.name for p in copy.iterdir()}, {p.name for p in copy.iterdir()})
        self.assertEqual((copy / 'brief.md').read_text(encoding='utf-8'), brief)
        info = json.loads((copy / 'copy.json').read_text(encoding='utf-8'))
        self.assertEqual(info['generation'], self.store.generation(self.lib).name)
        self.assertEqual(info['brief_sha256'], hashlib.sha256(brief.encode('utf-8')).hexdigest())
        self.assertTrue(info['created_at'])
        # The copy is exact (context-pack content, no masking), and its checksums match its files, brief.md included.
        self.assertIn('uid=abc123secret&topic=x', (copy / 'conversation.md').read_text(encoding='utf-8'))
        checksums = json.loads((copy / 'checksums.json').read_text(encoding='utf-8'))
        self.assertIn('brief.md', checksums)
        for name, digest in checksums.items():
            self.assertEqual(hashlib.sha256((copy / name).read_bytes()).hexdigest(), digest, name)
        for path in [copy, *copy.rglob('*')]:
            if os.name == 'nt' and path.is_dir():
                continue  # Windows locks files only.
            self.assertTrue(protect.is_locked(path), path)
        with self.assertRaises(OSError):
            (copy / 'brief.md').write_text('changed', encoding='utf-8')
        if os.name != 'nt':
            with self.assertRaises(OSError):
                (copy / 'new.md').write_text('new', encoding='utf-8')
        inbox = copy.with_name(copy.name + '-inbox')
        self.assertTrue(inbox.is_dir())
        self.assertFalse(protect.is_locked(inbox))
        (inbox / 'result.md').write_text('agent output', encoding='utf-8')
        self.assertEqual(self.library_state(), before)
        self.assertTrue(self.store.verify(self.lib, full=True)['ok'])

    def test_export_copy_reuses_matching_copy(self):
        self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid, brief_text='A'))
        first = reader.export_copy(self.store, self.lib, self.sid, brief_text='A')
        first.with_name(first.name + '-inbox').rmdir()  # an agent removed its inbox
        self.assertEqual(reader.export_copy(self.store, self.lib, self.sid, brief_text='A'), first)
        self.assertTrue(first.with_name(first.name + '-inbox').is_dir())
        self.assertEqual(reader.latest_copy(self.store, self.lib, self.sid, brief_text='A'), first)
        self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid, brief_text='B'))
        second = reader.export_copy(self.store, self.lib, self.sid, brief_text='B')
        self.assertNotEqual(second, first)
        self.assertEqual(reader.latest_copy(self.store, self.lib, self.sid, brief_text='A'), first)
        self.assertEqual(self.copies(), sorted([first, second]))
        # A new generation makes earlier copies stale.
        other = '01b00000-0000-7000-8000-0000000000f2'
        source = self.base / 'other codex'
        write_rollout(source, 'sessions/2026/03/12', other, [meta(other), user(1, 'Fictional other task')])
        import_source(self.store, self.lib, source, 'codex')
        self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid, brief_text='A'))
        third = reader.export_copy(self.store, self.lib, self.sid, brief_text='A')
        self.assertNotIn(third, (first, second))
        self.assertEqual(json.loads((third / 'copy.json').read_text(encoding='utf-8'))['generation'], self.store.generation(self.lib).name)

    def test_saved_notes_make_a_new_copy(self):
        first = reader.export_copy(self.store, self.lib, self.sid, brief_text='A')
        self.assertEqual(json.loads((first / 'copy.json').read_text(encoding='utf-8'))['notes_sha256'], hashlib.sha256(b'').hexdigest())
        save_notes(self.store, self.lib, self.sid, {'goal': '新的目标：给 demo.ipa 续签', 'pending': 'Fictional next step'})
        self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid, brief_text='A'))
        second = reader.export_copy(self.store, self.lib, self.sid, brief_text='A')
        self.assertNotEqual(second, first)
        handoff_md = (second / 'handoff.md').read_text(encoding='utf-8')
        self.assertIn('新的目标：给 demo.ipa 续签', handoff_md)
        self.assertIn('Fictional next step', handoff_md)
        self.assertNotIn('新的目标', (first / 'handoff.md').read_text(encoding='utf-8'))
        notes = self.store.root(self.lib) / 'annotations' / (self.sid + '.json')
        self.assertEqual(json.loads((second / 'copy.json').read_text(encoding='utf-8'))['notes_sha256'], hashlib.sha256(notes.read_bytes()).hexdigest())
        self.assertEqual(reader.export_copy(self.store, self.lib, self.sid, brief_text='A'), second)

    def test_moved_app_makes_a_new_copy(self):
        first = reader.export_copy(self.store, self.lib, self.sid)
        python = '/demo/moved app/bin/python3'
        with mock.patch.object(reader.sys, 'executable', python):
            self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid))
            second = reader.export_copy(self.store, self.lib, self.sid)
        self.assertNotEqual(second, first)
        self.assertIn(shlex.quote(python) + ' -P -m agent_library', (second / 'agent-library-read').read_text(encoding='utf-8'))
        self.assertIn(f'"{python}" -P -m agent_library', (second / 'agent-library-read.cmd').read_text(encoding='utf-8'))
        with mock.patch.object(reader, 'PACKAGE_PARENT', Path('/demo/moved app/src')):
            third = reader.export_copy(self.store, self.lib, self.sid)
        self.assertNotIn(third, (first, second))
        # The wrapper writes the platform's own path form (backslashes on Windows).
        self.assertIn('PYTHONPATH=' + shlex.quote(str(Path('/demo/moved app/src'))), (third / 'agent-library-read').read_text(encoding='utf-8'))
        with mock.patch.object(reader, '__version__', '0.0.0-fictional'):
            fourth = reader.export_copy(self.store, self.lib, self.sid)
        self.assertNotIn(fourth, (first, second, third))
        self.assertEqual(json.loads((fourth / 'copy.json').read_text(encoding='utf-8'))['app_version'], '0.0.0-fictional')

    def test_copy_with_other_format_version_is_not_reused(self):
        first = reader.export_copy(self.store, self.lib, self.sid)
        info_path = first / 'copy.json'
        info = json.loads(info_path.read_text(encoding='utf-8'))
        for field, value in (('version', info['version'] + 1), ('format', 'agent-library.other-copy')):
            with protect.unlocked(info_path):
                info_path.write_text(json.dumps({**info, field: value}), encoding='utf-8')
            self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid), field)
        with protect.unlocked(info_path):
            info_path.write_text(json.dumps(info), encoding='utf-8')
        self.assertEqual(reader.latest_copy(self.store, self.lib, self.sid), first)
        with protect.unlocked(info_path):
            info_path.write_text(json.dumps({**info, 'version': 0}), encoding='utf-8')
        self.assertNotEqual(reader.export_copy(self.store, self.lib, self.sid), first)

    def test_unlocked_copy_is_not_reused(self):
        first = reader.export_copy(self.store, self.lib, self.sid)
        protect.unlock_file(first / 'copy.json')
        self.assertIsNone(reader.latest_copy(self.store, self.lib, self.sid))
        self.assertNotEqual(reader.export_copy(self.store, self.lib, self.sid), first)

    def test_recent_copies_survive_many_new_handoffs(self):
        first = reader.export_copy(self.store, self.lib, self.sid, brief_text='0')
        (first.with_name(first.name + '-inbox') / 'notes.md').write_text('agent work', encoding='utf-8')
        copies = [first] + [reader.export_copy(self.store, self.lib, self.sid, brief_text=str(n)) for n in range(1, 6)]
        self.assertEqual(len(set(copies)), 6)
        self.assertEqual(self.copies(), sorted(copies))
        for copy in copies:
            self.assertTrue((copy / 'copy.json').is_file(), copy)
            self.assertTrue(copy.with_name(copy.name + '-inbox').is_dir(), copy)
        self.assertEqual((first.with_name(first.name + '-inbox') / 'notes.md').read_text(encoding='utf-8'), 'agent work')
        self.assertEqual(reader.latest_copy(self.store, self.lib, self.sid, brief_text='0'), first)

    def _old_copy(self, days: int, suffix: str = '') -> Path:
        """A minimal complete copy whose folder name says it was made ``days`` days ago, with its inbox."""
        folder = self.store.home / 'handoffs' / self.sid
        folder.mkdir(parents=True, exist_ok=True)
        when = datetime.now(timezone.utc) - timedelta(days=days)
        copy = folder / (when.strftime('%Y%m%d-%H%M%S') + suffix)
        copy.mkdir()
        (copy / 'copy.json').write_text('{}', encoding='utf-8')
        (folder / (copy.name + '-inbox')).mkdir()
        protect.lock_tree(copy)
        return copy

    def test_old_copies_are_pruned_but_newest_three_kept(self):
        old = {days: self._old_copy(days) for days in (30, 20, 10, 9, 8)}
        new = reader.export_copy(self.store, self.lib, self.sid)
        self.assertEqual(self.copies(), sorted([old[9], old[8], new]))
        for copy in old.values():  # inboxes are kept
            self.assertTrue(copy.with_name(copy.name + '-inbox').is_dir(), copy)

    def _age(self, copy: Path, days: int, suffix: str = '') -> Path:
        """Rename a real copy and its inbox as if it had been made ``days`` days ago; return the new folder."""
        when = datetime.now(timezone.utc) - timedelta(days=days)
        target = copy.with_name(when.strftime('%Y%m%d-%H%M%S') + suffix)
        protect.unlock_tree(copy)
        copy.rename(target)
        copy.with_name(copy.name + '-inbox').rename(target.with_name(target.name + '-inbox'))
        protect.lock_tree(target)
        return target

    def test_a_reused_old_copy_survives_later_exports_but_an_unused_one_is_pruned(self):
        used = self._age(reader.export_copy(self.store, self.lib, self.sid, brief_text='used'), 10)
        unused = self._age(reader.export_copy(self.store, self.lib, self.sid, brief_text='unused'), 10, '-2')
        self.assertEqual(reader.export_copy(self.store, self.lib, self.sid, brief_text='used'), used)  # handed out again now
        self.assertTrue((used.with_name(used.name + '-inbox') / '.last-used').is_file())
        self.assertFalse((used / '.last-used').exists())  # the locked copy itself is unchanged
        for n in range(4):
            reader.export_copy(self.store, self.lib, self.sid, brief_text=f'new{n}')
        self.assertTrue((used / 'copy.json').is_file())
        self.assertFalse(unused.exists())
        self.assertTrue(unused.with_name(unused.name + '-inbox').is_dir())

    def test_a_second_reuse_refreshes_an_existing_last_used_file(self):
        used = self._age(reader.export_copy(self.store, self.lib, self.sid, brief_text='used'), 10)
        reader.export_copy(self.store, self.lib, self.sid, brief_text='used')
        marker = used.with_name(used.name + '-inbox') / '.last-used'
        old = (datetime.now(timezone.utc) - timedelta(days=reader.KEEP_DAYS + 3)).timestamp()
        os.utime(marker, (old, old))  # the first use was long ago
        self.assertEqual(reader.export_copy(self.store, self.lib, self.sid, brief_text='used'), used)
        self.assertGreater(marker.stat().st_mtime, old + 86400)
        for n in range(4):
            reader.export_copy(self.store, self.lib, self.sid, brief_text=f'new{n}')
        self.assertTrue((used / 'copy.json').is_file())

    def test_copy_age_uses_folder_name_time(self):
        old = [self._old_copy(days) for days in (30, 20)]
        within = self._old_copy(6, '-2')  # newer than the cutoff, not among the newest 3 once more arrive
        unreadable = self.store.home / 'handoffs' / self.sid / '20269999-999999'  # not a real time
        unreadable.mkdir()
        keep = [reader.export_copy(self.store, self.lib, self.sid, brief_text=str(n)) for n in range(3)]
        self.assertEqual(self.copies(), sorted([*keep, within, unreadable]))
        self.assertTrue(all(not copy.exists() for copy in old))

    def test_export_rejects_bad_ids(self):
        for bad in ('../' + self.sid, self.sid.upper(), ''):
            with self.assertRaises(ValueError):
                reader.export_copy(self.store, self.lib, bad)
        with self.assertRaises(ValueError):
            reader.export_copy(self.store, self.lib, '0' * 64)  # well-formed but unknown
        self.assertFalse((self.store.home / 'handoffs' / ('0' * 64)).exists())

    @unittest.skipIf(os.name == 'nt', 'POSIX wrapper')
    def test_wrapper_script_runs_read_outline(self):
        copy = reader.export_copy(self.store, self.lib, self.sid)
        wrapper = copy / 'agent-library-read'
        self.assertTrue(protect.is_locked(wrapper))
        self.assertTrue(os.access(wrapper, os.X_OK))
        # The agent's working folder may hold its own agent_library package; it must not be imported.
        work = self.base / 'agent work'
        (work / 'agent_library').mkdir(parents=True)
        (work / 'agent_library' / '__init__.py').write_text('raise SystemExit("decoy package imported")\n', encoding='utf-8')
        env = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}

        def run(*args):
            return subprocess.run([str(wrapper), *args], cwd=work, env=env, capture_output=True, encoding='utf-8')

        result = run('outline')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['session']['title'], fixtures.TITLE)
        result = run('search', '签名', '--kinds', 'text')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual({h['kind'] for h in json.loads(result.stdout)}, {'text'})
        result = run('show', '--start', str(fixtures.ORDINALS['sign_script_write']), '--limit', '1')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('cat > work/sign.py', json.loads(result.stdout)[0]['text'])
        # Only the read commands are offered; export (or anything else) is refused.
        for args in (('export',), ()):
            result = run(*args)
            self.assertEqual(result.returncode, 2, args)
            self.assertEqual(result.stdout, '')
        self.assertEqual(self.copies(), [copy])

    def test_cmd_wrapper_quotes_paths(self):
        copy = reader.export_copy(self.store, self.lib, self.sid)
        data = (copy / 'agent-library-read.cmd').read_bytes()
        self.assertNotIn(b'\n', data.replace(b'\r\n', b''))  # CRLF line endings for cmd.exe
        text = data.decode('utf-8')
        self.assertIn(f'"{sys.executable}" -P -m agent_library --home "{self.store.home}" read', text)
        self.assertIn(f'"{self.lib}" "{self.sid}"', text)
        self.assertIn('home dir', text)
        self.assertEqual(reader._cmd_quote('C:\\Agent Data\\50% done'), '"C:\\Agent Data\\50%% done"')

    def test_cli_read_commands(self):
        code, out = self.run_cli('read', 'outline', self.lib, self.sid)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)['session']['id'], self.sid)
        code, out = self.run_cli('read', 'search', self.lib, self.sid, 'WORK/SIGN.PY', '--kinds', 'tool,text')
        self.assertEqual(code, 0)
        self.assertEqual([h['ordinal'] for h in json.loads(out)], [12, 15, 17, 19, 21, 26])
        code, out = self.run_cli('read', 'search', self.lib, self.sid, 'work/sign.py', '--kinds', 'tool')
        self.assertEqual({h['kind'] for h in json.loads(out)}, {'tool'})
        code, out = self.run_cli('read', 'show', self.lib, self.sid, '--start', '10', '--limit', '3')
        self.assertEqual(code, 0)
        self.assertEqual([m['ordinal'] for m in json.loads(out)], [10, 11, 12])
        code, out = self.run_cli('read', 'export', self.lib, self.sid)
        self.assertEqual(code, 0)
        path = Path(out.strip())
        self.assertEqual(out, str(path) + '\n')  # a plain path, not JSON
        self.assertEqual(path.parent, self.store.home / 'handoffs' / self.sid)
        self.assertTrue((path / 'conversation.md').is_file())
        code, out = self.run_cli('read', 'outline', self.lib, '0' * 64)
        self.assertEqual((code, out), (1, ''))


if __name__ == '__main__':
    unittest.main()
