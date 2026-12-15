"""Automatic backups, the settings API, the integrity status and the model-refine job (fictional data only).

Backup locations are temporary folders. No test contacts a real model or any host but 127.0.0.1.
"""
import contextlib
import http.client
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlencode

if str(Path(__file__).resolve().parent) not in sys.path:  # also run as `-m unittest tests.test_settings_backup`
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import fixtures_handoff as fixtures  # noqa: E402
from agent_library import backup, cli, protect, schema, settings  # noqa: E402
from agent_library.backup import verify_backup  # noqa: E402
from agent_library.core import LibraryStore  # noqa: E402
from agent_library.handoff import save_notes  # noqa: E402
from agent_library.server import make_server  # noqa: E402
from test_endpoint import KEY, MODEL, FakeModel, answers, stage_of  # noqa: E402

NAME = 'Fictional: field notes?'
STAMP = re.compile(r'\d{8}-\d{6}\.zip')
EMPTY = {'written': [], 'skipped': [], 'removed': []}


def remove_tree(base):
    protect.unlock_tree(base)  # libraries are locked
    shutil.rmtree(base, ignore_errors=True)


def write_source(root: Path, uuid: str, text: str = 'A fictional question about field notes.') -> Path:
    """A one-conversation Claude export in its own folder."""
    folder = root / ('source-' + uuid)
    folder.mkdir(parents=True)
    (folder / 'conversations.json').write_text(json.dumps([{
        'uuid': uuid, 'name': 'Task ' + uuid, 'updated_at': '2026-01-03T00:00:00Z',
        'chat_messages': [
            {'uuid': uuid + '-1', 'sender': 'human', 'text': text, 'created_at': '2026-01-01T00:00:00Z'},
            {'uuid': uuid + '-2', 'sender': 'assistant', 'text': 'A fictional answer.', 'created_at': '2026-01-02T00:00:00Z'}]}]),
        encoding='utf-8')
    return folder


def backup_config(locations, keep=5, enabled=True):
    return {**settings.DEFAULTS, 'backup': {'enabled': enabled, 'locations': [str(path) for path in locations], 'keep': keep}}


def zips(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.iterdir() if STAMP.fullmatch(path.name)) if folder.is_dir() else []


class AutoBackupTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='al auto backup ')).resolve()
        self.addCleanup(remove_tree, self.base)
        self.store = LibraryStore(self.base / 'home')
        self.lib = self.store.create(NAME)['id']
        self.folder_name = backup.folder_name(NAME, self.lib)

    def imported(self, uuid='session-a'):
        from agent_library.ingest import import_source
        return import_source(self.store, self.lib, write_source(self.base, uuid))

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(['--home', str(self.store.home), *args])
        return code, out.getvalue(), err.getvalue()

    def drive(self, name):
        path = self.base / name
        path.mkdir()
        return path

    def test_auto_backup_off_by_default(self):
        self.imported()
        drive = self.drive('external drive')
        loaded = settings.load(self.store.home)
        self.assertFalse(loaded['backup']['enabled'])
        self.assertEqual(backup.auto_backup(self.store, self.lib, loaded), EMPTY)
        # A configured location alone does not turn backups on.
        settings.save(self.store.home, {'backup': {'locations': [str(drive)]}})
        self.assertEqual(backup.auto_backup(self.store, self.lib, settings.load(self.store.home)), EMPTY)
        code, out, err = self.run_cli('import', self.lib, str(write_source(self.base, 'session-b')))
        self.assertEqual(code, 0, err)
        self.assertEqual(json.loads(out)['backups'], EMPTY)
        self.assertEqual(list(drive.iterdir()), [])
        self.assertFalse((self.store.home / 'backups').exists())  # <home>/backups is not implied

    def test_auto_backup_writes_and_rotates_keep(self):
        self.imported()
        first, second = self.drive('drive one'), self.drive('drive two')
        folder = first / self.folder_name
        folder.mkdir()
        # Only names of the exact pattern are rotated; an old one of the pattern goes first.
        (folder / '20000101-000000.zip').write_bytes(b'fictional old backup')
        others = ['notes.txt', 'manual.zip', '20000101-000000.zip.bak', '2000-01-01.zip', '20000101-000000 copy.zip']
        for name in others:
            (folder / name).write_text('fictional', encoding='utf-8')
        config = backup_config([first, second], keep=2)
        results = [backup.auto_backup(self.store, self.lib, config) for _ in range(3)]
        for result in results:
            self.assertEqual(result['skipped'], [])
            self.assertEqual([Path(path).parent for path in result['written']], [folder, second / self.folder_name])
        written = [Path(result['written'][0]).name for result in results]
        self.assertEqual(len(set(written)), 3)  # backups in the same second get distinct names
        self.assertEqual(zips(folder), sorted(written[1:]))
        self.assertEqual(zips(second / self.folder_name), sorted(Path(result['written'][1]).name for result in results[1:]))
        removed = [Path(path) for result in results for path in result['removed']]
        self.assertIn(folder / '20000101-000000.zip', removed)
        self.assertIn(folder / written[0], removed)
        self.assertEqual(sorted(path.name for path in folder.iterdir() if not STAMP.fullmatch(path.name)), sorted(others))
        checked = verify_backup(folder / written[-1])
        self.assertTrue(checked['verified'])
        self.assertEqual(checked['library']['id'], self.lib)
        # The CLI import runs it after an import that published, and only then.
        self.assertEqual(self.run_cli('settings', 'set', 'backup.locations', json.dumps([str(first)]))[0], 0)
        self.assertEqual(self.run_cli('settings', 'set', 'backup.enabled', 'true')[0], 0)
        source = write_source(self.base, 'session-b')
        code, out, err = self.run_cli('import', self.lib, str(source))
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(len(report['backups']['written']), 1)
        self.assertTrue(Path(report['backups']['written'][0]).is_file())
        before = zips(folder)
        code, out, _ = self.run_cli('import', self.lib, str(source))
        self.assertTrue(json.loads(out)['unchanged'])
        self.assertNotIn('backups', json.loads(out))
        self.assertEqual(zips(folder), before)
        # A note save never backs up.
        with contextlib.closing(self.store.connect(self.lib)) as db:
            session_id = db.execute('SELECT id FROM sessions LIMIT 1').fetchone()[0]
        save_notes(self.store, self.lib, session_id, {'goal': 'A fictional goal'})
        self.assertEqual(zips(folder), before)

    def test_unavailable_location_is_skipped_not_fatal(self):
        self.imported()
        missing = self.base / 'unplugged drive' / 'AgentLibrary-Backups'
        not_folder = self.base / 'a file'
        not_folder.write_text('fictional', encoding='utf-8')
        good = self.drive('good drive')
        locations = [missing, not_folder, good]
        if os.name != 'nt' and os.geteuid() != 0:
            read_only = self.drive('read-only drive')
            os.chmod(read_only, 0o500)
            self.addCleanup(os.chmod, read_only, 0o700)
            locations.insert(2, read_only)
        result = backup.auto_backup(self.store, self.lib, backup_config(locations))
        self.assertEqual(result['written'], [str(good / self.folder_name / Path(result['written'][0]).name)])
        reasons = {item['location']: item['reason'] for item in result['skipped']}
        expected = {str(missing): 'missing', str(not_folder): 'not_a_folder'}
        if len(locations) == 4:
            expected[str(locations[2])] = 'unwritable'
        self.assertEqual(reasons, expected)
        self.assertFalse(missing.parent.exists())  # a missing drive is never created
        # Any failure while writing is a skip, never an error.
        for error in (OSError(28, 'No space left on device'), RuntimeError('fictional failure')):
            with mock.patch.object(backup, 'backup_library', side_effect=error):
                result = backup.auto_backup(self.store, self.lib, backup_config([good]))
            self.assertEqual(result['written'], [])
            self.assertEqual([item['reason'] for item in result['skipped']], ['failed'])
        self.assertEqual(backup.auto_backup(self.store, self.lib, backup_config([]))['skipped'], [{'location': '', 'reason': 'no_location'}])
        # The CLI import succeeds and lists the skips as warnings.
        settings.save(self.store.home, backup_config(locations))
        code, out, err = self.run_cli('import', self.lib, str(write_source(self.base, 'session-b')))
        self.assertEqual(code, 0, err)
        report = json.loads(out)
        self.assertEqual(len(report['backups']['written']), 1)
        skipped = [item for item in report['warnings'] if item.get('code') == 'backup_skipped']
        self.assertEqual({item['location']: item['reason'] for item in skipped}, expected)
        self.assertTrue(all(item['message'] for item in skipped))

    def test_integrity_mismatch_skips_backup(self):
        self.imported()
        drive = self.drive('drive')
        generation = self.store.generation(self.lib)
        target = generation / 'imports.json'
        stat = target.stat()
        # The same size and time: only the full check (hashes) sees the change.
        with protect.unlocked(generation, target):
            data = target.read_bytes()
            target.write_bytes(data[:-1] + (b'X' if data[-1:] != b'X' else b'Y'))
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertTrue(self.store.verify(self.lib)['ok'])
        result = backup.auto_backup(self.store, self.lib, backup_config([drive]))
        self.assertEqual(result, {'written': [], 'skipped': [{'location': str(drive), 'reason': 'integrity'}], 'removed': []})
        self.assertEqual(list(drive.iterdir()), [])
        self.assertTrue((self.store.root(self.lib) / 'integrity-flag.json').is_file())  # imports pause until the owner acts
        self.assertFalse(self.store.verify(self.lib)['ok'])

    def test_folder_names_are_valid_on_exfat_and_ntfs(self):
        ident = self.lib
        self.assertEqual(self.folder_name, 'Fictional_ field notes_-' + ident[:8])
        reserved = {'CON', 'PRN', 'AUX', 'NUL', *('COM%d' % i for i in range(1, 10)), *('LPT%d' % i for i in range(1, 10))}
        for value in ('a\\b/c:d*e?f"g<h>i|j', 'Trailing dots... ', 'x' * 300, '资料' * 200, '', '...', 'CON', 'con.txt',
                      '.hidden', 'tab\tand\nnewline\x7f', ' spaced '):
            name = backup.folder_name(value, ident)
            with self.subTest(value=value[:20]):
                self.assertFalse(set(name) & set('\\/:*?"<>|'))
                self.assertFalse(name.endswith(('.', ' ')) or name.startswith(('.', ' ')))
                self.assertTrue(name.endswith('-' + ident[:8]))
                self.assertLessEqual(len(name), 80)
                self.assertLessEqual(len(name.encode('utf-8')), 255)
                self.assertNotIn(name.split('.')[0].upper(), reserved)
                self.assertTrue(all(ord(c) >= 32 and ord(c) != 127 for c in name))

    def test_restore_and_migrate_run_auto_backup(self):
        self.imported()
        drive = self.drive('drive')
        archive = self.base / 'manual.zip'
        backup.backup_library(self.store, self.lib, archive)
        settings.save(self.store.home, backup_config([drive]))
        code, out, err = self.run_cli('restore', str(archive), '--name', 'Restored fictional notes')
        self.assertEqual(code, 0, err)
        restored = json.loads(out)
        self.assertEqual([Path(path).parent.name for path in restored['backups']['written']],
                         [backup.folder_name('Restored fictional notes', restored['id'])])
        # migrate-legacy creates a new library too (the migration itself is tested elsewhere).
        created = self.store.create('Fictional legacy library')
        with mock.patch('agent_library.legacy.migrate_legacy_archive', return_value={**created, 'library_id': created['id']}):
            code, out, err = self.run_cli('migrate-legacy', str(self.base), '--source-root', str(self.base))
        self.assertEqual(code, 0, err)
        self.assertEqual(len(json.loads(out)['backups']['written']), 1)


class ServerTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='al control panel ')).resolve()
        self.addCleanup(remove_tree, self.base)
        self.store = LibraryStore(self.base / 'home')
        self.lib, self.sid = fixtures.build_session_library(self.store)
        # A library changed on disk and one written before manifests existed, both before the app starts.
        self.changed = self.store.create('Fictional changed library')['id']
        generation = self.store.generation(self.changed)
        with protect.unlocked(generation):
            (generation / 'stray.txt').write_text('fictional', encoding='utf-8')
        self.unprotected = self.store.create('Fictional unprotected library')['id']
        generation = self.store.generation(self.unprotected)
        with protect.unlocked(generation, generation / schema.MANIFEST):
            (generation / schema.MANIFEST).unlink()
        self.start()

    def start(self):
        import threading
        self.server = make_server(self.store)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.application.executor.shutdown, True)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, path, method='GET', data=None, token=True):
        connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        headers = {'Host': f'127.0.0.1:{self.port}'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
            if token:
                headers['X-Agent-Library-Token'] = self.server.application.token
        try:
            connection.request(method, path, body=json.dumps(data).encode() if data is not None else None, headers=headers)
            response = connection.getresponse()
            body = response.read()
            return response.status, json.loads(body) if body else None, body
        finally:
            connection.close()

    def wait(self, job_id):
        for _ in range(1200):
            job = self.request('/api/jobs/' + job_id)[1]
            if job['status'] in ('complete', 'failed'):
                return job
            time.sleep(0.05)
        self.fail('The job did not finish.')

    def libraries(self):
        return {item['id']: item for item in self.request('/api/state')[1]['libraries']}

    def panel_backups(self):
        return self.request('/api/settings')[1]['backups']

    def test_integrity_view_follows_the_flag_a_backup_sets(self):
        generation = self.store.generation(self.lib)
        target = generation / 'report.json'
        stat = target.stat()
        data = bytearray(target.read_bytes())
        data[-2] = ord('X') if data[-2] != ord('X') else ord('Y')
        with protect.unlocked(target):  # one byte changed, same size and time: only the backup's full check sees it
            target.write_bytes(bytes(data))
            os.utime(target, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertTrue(self.libraries()[self.lib]['integrity']['ok'])
        status, started, _ = self.request('/api/backup', 'POST', {'library_id': self.lib})
        self.assertEqual(self.wait(started['job_id'])['status'], 'failed')
        shown = self.libraries()[self.lib]['integrity']
        self.assertEqual((shown['ok'], shown['changed']), (False, 1))

    def test_settings_api_says_when_an_unreadable_file_was_kept(self):
        (self.store.home / 'settings.json').write_text('{not json', encoding='utf-8')
        status, shown, _ = self.request('/api/settings', 'PUT', {'ui': {'language': 'zh-CN'}})
        self.assertEqual(status, 200)
        self.assertTrue(any('settings.json could not be read, so it was kept as' in line for line in shown['warnings']))
        self.assertEqual(shown['ui'], {'language': 'zh-CN'})

    def test_settings_api_hides_key(self):
        status, shown, body = self.request('/api/settings')
        self.assertEqual(status, 200)
        self.assertEqual(shown['backup'], settings.DEFAULTS['backup'])
        self.assertEqual((shown['ui'], shown['warnings'], shown['endpoint']['api_key_set']), ({'language': 'en'}, [], False))
        self.assertNotIn('api_key', shown['endpoint'])
        self.assertFalse(shown['endpoint_remote'])
        update = {'ui': {'language': 'zh-CN'}, 'backup': {'enabled': True, 'locations': [str(self.base / 'drive')], 'keep': 3},
                  'endpoint': {'enabled': True, 'base_url': 'http://127.0.0.1:18080', 'model': MODEL, 'api_key': KEY}}
        self.assertEqual(self.request('/api/settings', 'PUT', update, token=False)[0], 403)
        self.assertFalse((self.store.home / 'settings.json').exists())
        status, shown, body = self.request('/api/settings', 'PUT', update)
        self.assertEqual(status, 200)
        self.assertNotIn(KEY.encode(), body)
        self.assertEqual((shown['ui']['language'], shown['backup']['keep'], shown['endpoint']['api_key_set']), ('zh-CN', 3, True))
        self.assertEqual(settings.load(self.store.home)['endpoint']['api_key'], KEY)
        # An empty key keeps the saved one; a partial update keeps the rest.
        status, shown, body = self.request('/api/settings', 'PUT', {'endpoint': {'api_key': '', 'model': 'other-model'}})
        self.assertEqual((status, shown['endpoint']['api_key_set'], shown['endpoint']['model'], shown['backup']['keep']),
                         (200, True, 'other-model', 3))
        self.assertEqual(settings.load(self.store.home)['endpoint']['api_key'], KEY)
        # A remote address is flagged.
        status, shown, _ = self.request('/api/settings', 'PUT', {'endpoint': {'base_url': 'https://models.example.invalid', 'allow_remote': True}})
        self.assertEqual((status, shown['endpoint_remote']), (200, True))
        for bad in ({'backup': {'keep': 0}}, {'endpoint': {'nope': 1}}, {'nope': {}}, {'backup': {'locations': ['relative/path']}},
                    {'clear_api_key': True, 'endpoint': {'api_key': 'fictional-new-key'}}, {'clear_api_key': 'yes'}):
            with self.subTest(bad=bad):
                before = (self.store.home / 'settings.json').read_bytes()
                status, error, body = self.request('/api/settings', 'PUT', bad)
                self.assertEqual(status, 400)
                self.assertNotIn(KEY.encode(), body)
                self.assertEqual((self.store.home / 'settings.json').read_bytes(), before)
        for path in ('/api/settings', '/api/state'):
            self.assertNotIn(KEY.encode(), self.request(path)[2])
        state = self.request('/api/state')[1]
        self.assertEqual((state['settings']['ui']['language'], state['settings']['endpoint']['api_key_set']), ('zh-CN', True))
        # The explicit flag clears the key.
        status, shown, _ = self.request('/api/settings', 'PUT', {'clear_api_key': True})
        self.assertEqual((status, shown['endpoint']['api_key_set']), (200, False))
        self.assertEqual(settings.load(self.store.home)['endpoint']['api_key'], '')

    def test_state_reports_quick_integrity(self):
        libraries = self.libraries()
        quick = {'ok': True, 'manifest': 'present', 'missing': 0, 'changed': 0, 'extra': 0, 'full': False}
        self.assertEqual(libraries[self.lib]['integrity'], quick)
        self.assertEqual(libraries[self.changed]['integrity'], {**quick, 'ok': False, 'extra': 1})
        self.assertEqual(libraries[self.unprotected]['integrity'], {**quick, 'manifest': 'missing'})
        # The status is remembered: a change after start-up shows after the next check, not on every state request.
        generation = self.store.generation(self.lib)
        with protect.unlocked(generation):
            (generation / 'stray.txt').write_text('fictional', encoding='utf-8')
        self.assertTrue(self.libraries()[self.lib]['integrity']['ok'])
        status, checked, _ = self.request(f'/api/integrity?library_id={self.lib}&full=0')
        self.assertEqual((status, checked['ok'], checked['extra']), (200, False, 1))
        self.assertFalse(self.libraries()[self.lib]['integrity']['ok'])
        with protect.unlocked(generation):
            (generation / 'stray.txt').unlink()
        # Verify now: a full check as a job.
        status, started, _ = self.request(f'/api/integrity?library_id={self.lib}&full=1')
        self.assertEqual(status, 202)
        job = self.wait(started['job_id'])
        self.assertEqual(job['status'], 'complete', job)
        self.assertTrue(job['result']['ok'])
        self.assertEqual(self.libraries()[self.lib]['integrity'], {**quick, 'full': True})
        # Protect now: writes the missing manifest and locks.
        self.assertEqual(self.request('/api/protect', 'POST', {'library_id': self.unprotected}, token=False)[0], 403)
        status, started, _ = self.request('/api/protect', 'POST', {'library_id': self.unprotected})
        self.assertEqual(status, 202)
        job = self.wait(started['job_id'])
        self.assertEqual(job['status'], 'complete', job)
        self.assertTrue(job['result']['locked'])
        self.assertEqual(self.libraries()[self.unprotected]['integrity'], quick)
        self.assertEqual(self.request('/api/integrity?library_id=' + '0' * 32)[0], 400)

    def test_backup_hint_is_for_the_panel_only(self):
        # /api/state never looks into backup locations: a sleeping external drive would delay every page load.
        with mock.patch.object(backup, 'has_backup', side_effect=AssertionError('/api/state scanned the backup locations')):
            status, state, _ = self.request('/api/state')
        self.assertEqual(status, 200)
        self.assertFalse(any('has_backup' in item for item in state['libraries']))
        self.assertNotIn('backups', state['settings'])
        # The control panel gets it, remembered: a second request scans nothing.
        with mock.patch.object(backup, 'has_backup', wraps=backup.has_backup) as scan:
            self.assertEqual(self.panel_backups(), {self.lib: False, self.changed: False, self.unprotected: False})
            self.assertEqual(scan.call_count, 3)
            self.assertEqual(self.panel_backups()[self.lib], False)
            self.assertEqual(scan.call_count, 3)
        # A backup job refreshes it: a manual backup in <home>/backups counts.
        status, started, _ = self.request('/api/backup', 'POST', {'library_id': self.lib})
        self.assertEqual(self.wait(started['job_id'])['status'], 'complete')
        self.assertTrue(self.panel_backups()[self.lib])
        # A settings change refreshes it: a ZIP of the automatic pattern in a configured folder counts, even with backups off.
        drive = self.base / 'drive'
        folder = drive / backup.folder_name('Fictional changed library', self.changed)
        folder.mkdir(parents=True)
        (folder / 'notes.zip').write_bytes(b'not of the pattern')
        status, shown, _ = self.request('/api/settings', 'PUT', {'backup': {'locations': [str(drive)]}})
        self.assertEqual((status, shown['backups'][self.changed]), (200, False))
        (folder / '20260101-000000.zip').write_bytes(b'fictional')
        self.assertFalse(self.panel_backups()[self.changed])  # remembered until something refreshes it
        status, shown, _ = self.request('/api/settings', 'PUT', {'backup': {'keep': 4}})
        self.assertTrue(shown['backups'][self.changed])

    def test_server_import_and_restore_run_auto_backup(self):
        drive = self.base / 'drive'
        drive.mkdir()
        settings.save(self.store.home, backup_config([drive, self.base / 'unplugged']))
        self.assertFalse(self.panel_backups()[self.unprotected])
        status, started, _ = self.request('/api/import', 'POST', {'library_id': self.unprotected, 'path': str(write_source(self.base, 'session-s'))})
        self.assertEqual(status, 202)
        job = self.wait(started['job_id'])
        self.assertEqual(job['status'], 'complete', job)
        report = job['result']
        self.assertEqual(len(report['backups']['written']), 1)
        self.assertEqual([item['reason'] for item in report['backups']['skipped']], ['missing'])
        self.assertIn('backup_skipped', [item.get('code') for item in report['warnings']])
        # The import refreshed the status: the new generation has a manifest.
        self.assertEqual(self.libraries()[self.unprotected]['integrity']['manifest'], 'present')
        self.assertTrue(self.panel_backups()[self.unprotected])  # the import job refreshed the remembered status
        archive = report['backups']['written'][0]
        status, started, _ = self.request('/api/restore', 'POST', {'path': archive, 'name': 'Fictional restored'})
        job = self.wait(started['job_id'])
        self.assertEqual(job['status'], 'complete', job)
        self.assertEqual(len(job['result']['backups']['written']), 1)
        self.assertTrue(self.libraries()[job['result']['id']]['integrity']['ok'])
        self.assertTrue(self.panel_backups()[job['result']['id']])

    def test_model_refine_job_returns_checks_and_saves_nothing(self):
        notes = self.store.root(self.lib) / 'annotations' / (self.sid + '.json')
        payload = {'library_id': self.lib, 'session_id': self.sid, 'request': fixtures_request(), 'mode': 'b', 'lang': 'en'}
        status, error, _ = self.request('/api/brief/endpoint', 'POST', payload)
        self.assertEqual(status, 400)
        self.assertIn('turned off', error['error'])
        model = FakeModel(self, answers())
        settings.save(self.store.home, {'endpoint': {'enabled': True, 'base_url': model.url, 'model': MODEL, 'api_key': KEY}})
        self.assertEqual(self.request('/api/brief/endpoint', 'POST', payload, token=False)[0], 403)
        status, started, _ = self.request('/api/brief/endpoint', 'POST', payload)
        self.assertEqual(status, 202)
        job = self.wait(started['job_id'])
        self.assertEqual(job['status'], 'complete', job)
        result = job['result']
        for key in ('text', 'diff', 'missing_refs', 'bad_refs', 'over_budget', 'chars', 'budget', 'unmasked_secrets',
                    'possibly_paraphrased', 'incomplete_blocks'):
            self.assertIn(key, result)
        self.assertIn('Re-sign demo.ipa', result['text'])
        self.assertEqual(result['budget'], 12000)
        self.assertNotIn(KEY, json.dumps(job))
        self.assertTrue(model.requests)
        self.assertFalse(notes.exists())  # nothing is saved until the owner confirms

    def test_model_refine_detail_and_plan(self):
        query = {'library_id': self.lib, 'session_id': self.sid, 'request': fixtures_request(), 'mode': 'b', 'lang': 'en'}
        model = FakeModel(self, answers())
        settings.save(self.store.home, {'endpoint': {'enabled': True, 'base_url': model.url, 'model': MODEL}})

        def plan(**extra):
            return self.request('/api/brief/endpoint/plan?' + urlencode({**query, **extra}))

        # The estimate: parts and characters for each detail; without one, the setting's (balanced by default).
        plans = {}
        for detail in settings.DETAILS:
            status, plans[detail], _ = plan(detail=detail)
            self.assertEqual(status, 200, plans[detail])
            self.assertEqual(set(plans[detail]), {'parts', 'chars', 'detail'})
            self.assertEqual(plans[detail]['detail'], detail)
        self.assertEqual(plan()[1], plans['balanced'])
        self.assertGreaterEqual(plans['full']['chars'], plans['balanced']['chars'])
        self.assertGreater(plans['balanced']['chars'], plans['fast']['chars'])
        status, error, _ = plan(detail='slow')
        self.assertEqual(status, 400)
        self.assertIn('fast, balanced or full', error['error'])
        self.assertEqual(model.requests, [])  # an estimate never calls the model
        # The job takes the choice; an unknown one is refused before anything is sent.
        status, error, _ = self.request('/api/brief/endpoint', 'POST', {**query, 'detail': 'slow'})
        self.assertEqual(status, 400)
        self.assertIn('fast, balanced or full', error['error'])
        self.assertEqual(model.requests, [])

        def run(**extra):
            start = len(model.requests)
            status, started, _ = self.request('/api/brief/endpoint', 'POST', {**query, **extra})
            self.assertEqual(status, 202, started)
            self.assertEqual(self.wait(started['job_id'])['status'], 'complete')
            maps = [request['body'] for request in model.requests[start:] if stage_of(request['body']) == 'map']
            return len(maps), {body['max_tokens'] for body in maps}

        self.assertEqual(run(detail='fast'), (plans['fast']['parts'], {1000}))
        self.assertEqual(run(), (plans['balanced']['parts'], {2000}))
        # The setting: shown in the panel, checked, and used when the job names no detail.
        status, shown, _ = self.request('/api/settings', 'PUT', {'endpoint': {'detail': 'full'}})
        self.assertEqual((status, shown['endpoint']['detail']), (200, 'full'))
        status, error, _ = self.request('/api/settings', 'PUT', {'endpoint': {'detail': 'slow'}})
        self.assertEqual(status, 400)
        self.assertEqual(settings.load(self.store.home)['endpoint']['detail'], 'full')
        self.assertEqual(run(), (plans['full']['parts'], {6000}))
        self.assertEqual(plan()[1]['detail'], 'full')


def fixtures_request():
    return 'update the demo ipa on my phone'


if __name__ == '__main__':
    unittest.main()
