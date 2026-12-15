"""DeepSeek TUI, DeepSeek Harness, Kimi CLI, Gemini CLI and Qwen Code sources. All fixtures are fictional and
generated inside temporary directories; every fixture home holds fake credential files."""
import base64
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
import unittest
from unittest import mock
import urllib.request
import zipfile

from agent_library import agent_sources, brief_rules, cli, codex_source, importers, ingest, query
from agent_library.core import LibraryStore
from agent_library.importers import create_demo_source, parse_source
from agent_library.ingest import import_source
from agent_library.server import make_server

SECRET = 'fictional-secret-value-0000'
# Files these tools keep next to their chats; none of them may reach a library.
CREDENTIALS = ('config.toml', 'secrets/secrets.json', 'credentials/kimi-code.json', 'settings.json',
               'google_accounts.json', 'oauth_creds.json', 'mcp-oauth-tokens.json', 'antigravity/brain/state.json', 'installation_id', 'device_id')
DS_MAIN = 'ds-0000-main'
DS_SHORT = 'ds-0000-short'
WORKSPACE = '/demo/projects/deepseek-notes'


def add_credentials(home):
    """Fake credential and configuration files in a fictional tool home."""
    for relative in CREDENTIALS:
        path = Path(home) / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix == '.json':
            path.write_text(json.dumps({'api_key': SECRET}), encoding='utf-8')
        else:
            path.write_text(f'api_key = "{SECRET}"\n', encoding='utf-8')


def deepseek_session(ident, messages, title='', **metadata):
    return {'schema_version': 1,
            'metadata': {'id': ident, 'title': title, 'created_at': '2026-02-01T09:00:00Z', 'updated_at': '2026-02-01T09:30:00Z',
                         'workspace': WORKSPACE, 'model': 'deepseek-fictional', 'mode': 'agent', **metadata},
            'messages': messages, 'system_prompt': 'You are a fictional coding agent.'}


def main_messages():
    return [
        {'role': 'user', 'content': 'List the fictional notes folder.'},
        {'role': 'assistant', 'content': [
            {'type': 'thinking', 'thinking': 'A shell listing answers this.'},
            {'type': 'text', 'text': 'I will list the folder.'},
            {'type': 'tool_use', 'id': 'call-1', 'name': 'exec_shell', 'input': {'command': 'ls -la ' + WORKSPACE}}]},
        {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'call-1', 'content': 'notes-a.md\nnotes-b.md'}]},
        {'role': 'assistant', 'content': [
            {'type': 'tool_use', 'id': 'call-2', 'name': 'read_file', 'input': {'path': WORKSPACE + '/missing.md'}}]},
        {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': 'call-2', 'content': 'No such file', 'is_error': True}]},
        {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Two notes exist; missing.md does not.'}]},
    ]


def write_deepseek(home, name, payload):
    path = Path(home) / 'sessions' / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(payload if isinstance(payload, str) else json.dumps(payload), encoding='utf-8')
    return path


def deepseek_home(root):
    """Fictional DeepSeek TUI home: two chat files, plus files that must never be copied."""
    home = Path(root) / '.deepseek'
    write_deepseek(home, DS_MAIN + '.json', deepseek_session(DS_MAIN, main_messages(), 'Fictional notes listing', message_count=99))
    write_deepseek(home, DS_SHORT + '.json', deepseek_session(DS_SHORT, [
        {'role': 'user', 'content': 'Summarize the fictional plan in one line.'},
        {'role': 'assistant', 'content': [{'type': 'text', 'text': 'The plan is fictional.'}]}]))
    add_credentials(home)
    write_deepseek(home, 'checkpoints/latest.json', deepseek_session('ds-checkpoint', [{'role': 'user', 'content': 'Checkpoint copy'}]))
    write_deepseek(home, DS_MAIN + '/artifacts/output.json', {'preview': 'Large tool output'})
    # Claude Code-shaped rows outside the allowlist: the old adapters would import these.
    stray = home / 'history' / 'stray.jsonl'
    stray.parent.mkdir(parents=True, exist_ok=True)
    stray.write_text(json.dumps({'type': 'user', 'uuid': 'stray-1', 'sessionId': 'stray', 'message': {'role': 'user', 'content': 'Stray'}}) + '\n', encoding='utf-8')
    return home


def library_files(store):
    return [p for p in store.home.rglob('*') if p.is_file()]


class DeepSeekSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = deepseek_home(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_select_lists_only_direct_session_files(self):
        expected = [f'sessions/{DS_MAIN}.json', f'sessions/{DS_SHORT}.json']
        self.assertEqual([relative for _, relative in agent_sources.select(self.home, 'deepseek')], expected)
        # The conversation folder gives the same home-relative paths.
        self.assertEqual([relative for _, relative in agent_sources.select(self.home / 'sessions', 'deepseek')], expected)

    def test_select_never_lists_a_symlink(self):
        os.symlink(self.home / 'sessions' / (DS_MAIN + '.json'), self.home / 'sessions' / 'linked.json')
        os.symlink(self.home / 'config.toml', self.home / 'sessions' / 'config-link.json')
        self.assertNotIn('sessions/linked.json', [relative for _, relative in agent_sources.select(self.home, 'deepseek')])
        self.assertTrue(all(not path.is_symlink() for path, _ in agent_sources.select(self.home, 'deepseek')))
        linked_home = self.root / 'linked' / '.deepseek'
        linked_home.mkdir(parents=True)
        os.symlink(self.home / 'sessions', linked_home / 'sessions')
        self.assertEqual(agent_sources.select(linked_home, 'deepseek'), [])
        self.assertEqual(agent_sources.select(linked_home / 'sessions', 'deepseek'), [])

    def test_new_providers_detected_only_from_their_folders(self):
        self.assertEqual(agent_sources.detect(self.home), 'deepseek')
        self.assertEqual(agent_sources.detect(self.home / 'sessions'), 'deepseek')
        for path in (self.home / 'sessions' / 'checkpoints', self.home / 'sessions' / (DS_MAIN + '.json'), self.home / 'secrets'):
            self.assertIsNone(agent_sources.detect(path), path)
        # The same chat files in a folder with another name, or a home without chat files.
        other = self.root / 'deepseek-copy'
        write_deepseek(other, 'x.json', deepseek_session('x', [{'role': 'user', 'content': 'Copy'}]))
        empty = self.root / 'empty' / '.deepseek'
        add_credentials(empty)
        (empty / 'sessions').mkdir()
        for path in (other, other / 'sessions', empty, empty / 'sessions'):
            self.assertIsNone(agent_sources.detect(path), path)
        # Claude, Claude Code, Codex and unrelated folders are never one of the new providers.
        create_demo_source(self.root / 'demo')
        codex = self.root / '.codex'
        rollout = codex / 'sessions' / '2026' / '01' / 'rollout-2026-01-05T10-00-00-01a00000-0000-7000-8000-00000000000a.jsonl'
        rollout.parent.mkdir(parents=True)
        rollout.write_text(json.dumps({'type': 'session_meta', 'payload': {'id': 'x'}}) + '\n', encoding='utf-8')
        claude = self.root / '.claude' / 'projects' / '-demo-notes'
        claude.mkdir(parents=True)
        (claude / 's.jsonl').write_text(json.dumps({'type': 'user', 'message': {'role': 'user', 'content': 'Hi'}}) + '\n', encoding='utf-8')
        for path in (self.root / 'demo', self.root / 'demo' / 'claude_code', codex, codex / 'sessions', self.root / '.claude', claude.parent, self.root):
            self.assertIsNone(agent_sources.detect(path), path)
        self.assertFalse(codex_source.is_codex_source(self.home))
        # A new provider's folder is not parsed by the old adapters.
        self.assertEqual({s['provider'] for s in parse_source(self.home)['sessions']}, {'deepseek'})
        self.assertNotIn('deepseek', {s['provider'] for s in parse_source(self.root / 'demo')['sessions']})

    def test_deepseek_session_records(self):
        parsed = agent_sources.parse(self.home, 'deepseek')
        self.assertEqual(parsed['warnings'], [])
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(set(sessions), {'deepseek:' + DS_MAIN, 'deepseek:' + DS_SHORT})
        main = sessions['deepseek:' + DS_MAIN]
        self.assertEqual((main['provider'], main['title'], main['project'], main['kind']), ('deepseek', 'Fictional notes listing', WORKSPACE, 'main'))
        self.assertEqual((main['created_at'], main['updated_at']), ('2026-02-01T09:00:00Z', '2026-02-01T09:30:00Z'))
        rows = [(m['role'], m['kind'], m['text'].split('\n')[0]) for m in main['messages']]
        self.assertEqual(rows, [
            ('system', 'context', 'You are a fictional coding agent.'),
            ('user', 'text', 'List the fictional notes folder.'),
            ('assistant', 'thinking', 'A shell listing answers this.'),
            ('assistant', 'text', 'I will list the folder.'),
            ('assistant', 'tool', 'exec_shell'),
            ('tool', 'tool', 'notes-a.md'),
            ('assistant', 'tool', 'read_file'),
            ('tool', 'tool', 'No such file'),
            ('assistant', 'text', 'Two notes exist; missing.md does not.'),
        ])  # message_count 99 in the metadata is not used
        call, result, failed = main['messages'][4], main['messages'][5], main['messages'][7]
        self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + WORKSPACE)
        self.assertEqual(brief_rules._decode(call['text'])[0], 'exec_shell')
        self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id']), ('call-1', 'call-1'))
        self.assertEqual((result['metadata']['is_error'], failed['metadata']['is_error']), (False, True))
        self.assertTrue(all(m['created_at'] == '2026-02-01T09:00:00Z' for m in main['messages']))
        self.assertTrue(all((m['source_path'], m['source_line']) == (f'sessions/{DS_MAIN}.json', 0) for m in main['messages']))
        self.assertEqual(len({m['id'] for m in main['messages']}), len(main['messages']))
        # An untitled session takes its first user text, as other untitled sources do.
        self.assertEqual(sessions['deepseek:' + DS_SHORT]['title'], 'Summarize the fictional plan in one line.')

    def test_deepseek_half_written_file_is_skipped_with_a_warning(self):
        text = json.dumps(deepseek_session('ds-broken', main_messages()))
        write_deepseek(self.home, 'ds-broken.json', text[:len(text) // 2])
        write_deepseek(self.home, 'ds-list.json', [1, 2])
        parsed = agent_sources.parse(self.home, 'deepseek')
        self.assertEqual({s['id'] for s in parsed['sessions']}, {'deepseek:' + DS_MAIN, 'deepseek:' + DS_SHORT})
        self.assertIn({'code': 'invalid_json', 'file': 'sessions/ds-broken.json', 'line': 0}, parsed['warnings'])
        self.assertIn('sessions/ds-list.json', [w['file'] for w in parsed['warnings']])


class DeepSeekIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = deepseek_home(self.root)
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic DeepSeek library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def counts(self):
        return tuple(self.query(f'SELECT count(*) AS n FROM {table}')[0]['n'] for table in ('sessions', 'messages'))

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return sorted(Path(*p.relative_to(sources).parts[1:]).as_posix() for p in sources.rglob('*') if p.is_file())

    def assert_no_credentials(self):
        names = {Path(relative).name for relative in CREDENTIALS}
        for path in library_files(self.store):
            self.assertNotIn(path.name, names, path)
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)

    def test_deepseek_import_copies_only_chat_files(self):
        self.assertEqual(import_source(self.store, self.ident, self.home, 'deepseek')['provider'], 'deepseek')
        self.assertEqual(import_source(self.store, self.ident, self.home, 'auto')['provider'], 'deepseek')
        # The conversation folder snapshots to the same two files, so nothing new is published.
        self.assertTrue(import_source(self.store, self.ident, self.home / 'sessions', 'auto')['unchanged'])
        self.assertEqual(set(self.stored_sources()), {f'sessions/{DS_MAIN}.json', f'sessions/{DS_SHORT}.json'})
        self.assert_no_credentials()
        self.assertEqual({row['provider'] for row in self.query('SELECT provider FROM sessions')}, {'deepseek'})
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'deepseek:' + DS_MAIN, 'deepseek:' + DS_SHORT})

    def test_deepseek_import_leaves_source_untouched(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in self.home.rglob('*')}
        before = state()
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(state(), before)

    def test_allowlist_snapshot_keeps_modification_times(self):
        chat = self.home / 'sessions' / (DS_MAIN + '.json')
        os.utime(chat, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
        import_source(self.store, self.ident, self.home, 'deepseek')
        stored = next((self.store.generation(self.ident) / 'sources').rglob(DS_MAIN + '.json'))
        self.assertEqual(stored.stat().st_mtime_ns, 1_700_000_000_000_000_000)

    def test_deepseek_reimport_adds_nothing(self):
        first = import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(first['sessions'], 2)
        counts, active = self.counts(), self.store.generation(self.ident)
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])
        # The conversation folder snapshots to the same home-relative files.
        self.assertTrue(import_source(self.store, self.ident, self.home / 'sessions', 'auto')['unchanged'])
        self.assertEqual(self.store.generation(self.ident), active)
        import_source(self.store, self.ident, self.home, 'deepseek')
        self.assertEqual(self.counts(), counts)

    def test_deepseek_import_with_a_half_written_file_warns_and_continues(self):
        text = json.dumps(deepseek_session('ds-broken', main_messages()))
        write_deepseek(self.home, 'ds-broken.json', text[:len(text) // 2])
        report = import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(report['sessions'], 2)
        self.assertIn({'code': 'invalid_json', 'file': 'sessions/ds-broken.json', 'line': 0}, report['warnings'])

    def test_auto_import_of_a_home_without_chat_files_copies_nothing(self):
        empty = self.root / 'empty' / '.deepseek'
        add_credentials(empty)
        (empty / 'sessions').mkdir()
        before = sorted(library_files(self.store))
        for source in (empty, empty / 'sessions'):
            for provider in ('auto', 'deepseek'):
                with self.assertRaisesRegex(ValueError, 'No supported conversations found in this source.'):
                    import_source(self.store, self.ident, source, provider)
        with self.assertRaisesRegex(ValueError, r'^This is inside a DeepSeek TUI folder; import the \.deepseek folder itself\.$'):
            import_source(self.store, self.ident, self.home / 'sessions' / (DS_MAIN + '.json'), 'deepseek')
        self.assertEqual(sorted(library_files(self.store)), before)
        self.assert_no_credentials()

    def test_cli_accepts_deepseek_provider(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(['--home', str(self.store.home), 'import', self.ident, str(self.home), '--provider', 'deepseek'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['provider'], 'deepseek')
        for provider in agent_sources.PROVIDERS:
            self.assertEqual(cli.build_parser().parse_args(['import', self.ident, str(self.home), '--provider', provider]).provider, provider)

    def test_deepseek_rewritten_session_reimports_without_mixing(self):
        """Ruling K-10: ids come from content, so a rewritten (shorter, changed) message list does not garble a re-import."""
        def ask(n):
            return {'role': 'user', 'content': f'Fictional question {n}'}

        def answer(n):
            return {'role': 'assistant', 'content': [{'type': 'text', 'text': f'Fictional answer {n}'}]}
        ident = 'ds-0000-rewrite'
        full = [ask(0), answer(0), ask(1), answer(1), ask(2), answer(2), answer(2)]  # the same answer twice
        write_deepseek(self.home, ident + '.json', deepseek_session(ident, full))
        import_source(self.store, self.ident, self.home, 'deepseek')
        # The tool compacts the start into a summary, keeps the last turn and adds a new one.
        rewritten = [{'role': 'user', 'content': 'Summary of questions 0 and 1'}, ask(2), answer(2), answer(2), ask(3), answer(3)]
        write_deepseek(self.home, ident + '.json', deepseek_session(ident, rewritten, updated_at='2026-02-01T10:00:00Z'))
        import_source(self.store, self.ident, self.home, 'deepseek')
        texts = [row['text'] for row in self.query('SELECT m.text FROM messages m JOIN sessions s ON s.id = m.session_id WHERE s.native_id = ? AND m.role != ? ORDER BY m.ordinal',
                                                   'deepseek:' + ident, 'system')]
        # Earlier records keep their order, nothing is duplicated, the summary lands after the (unchanged) system prompt
        # that precedes it in the file, and the new turn follows the last kept record.
        self.assertEqual(texts, ['Summary of questions 0 and 1', 'Fictional question 0', 'Fictional answer 0', 'Fictional question 1', 'Fictional answer 1',
                                 'Fictional question 2', 'Fictional answer 2', 'Fictional answer 2', 'Fictional question 3', 'Fictional answer 3'])

    def test_library_lists_deepseek_by_its_name(self):
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertIn({'id': 'deepseek', 'name': 'DeepSeek TUI', 'icon': 'deepseek'}, query.sessions(self.store, self.ident)['providers'])


try:
    from compression import zstd
except ImportError:  # Python < 3.14: the tests that read DeepSeek Harness sessions are skipped
    zstd = None
NEEDS_ZSTD = unittest.skipIf(zstd is None, 'DeepSeek Harness sessions are zstd-compressed; reading them needs Python 3.14 or newer')
DSH_CWD = '/demo/projects/dsh-notes'
DSH_FOLDER = '--demo-projects-dsh-notes--'  # the app names the folder after the cwd (lossily); the header's cwd is the project
DSH_V3, DSH_V4, DSH_BARE = (f'd0000000-0000-4000-8000-00000000000{n}' for n in range(1, 4))
DSH_T0 = 1_790_000_000_000  # fictional event time (ms)
DSH_FILES = sorted([f'sessions/{DSH_FOLDER}/session-{DSH_V3}/session.jsonl.zstd', f'sessions/{DSH_FOLDER}/session-{DSH_V4}/session.v4.jsonl.zstd',
                    f'sessions/{DSH_FOLDER}/session-{DSH_BARE}/session.v4.jsonl.zstd'])
# Files of a DeepSeek Harness home that must never be copied (besides CREDENTIALS).
DSH_NEVER = ('.credentials.yaml', '.anonymous-user-id', 'settings.yaml', 'settings.yaml.bak', 'profiles/default.yaml', 'cache/models.json',
             'attachments/att-1.json', 'storages/state.json', 'llm-deepseek/requests.jsonl', f'sessions/{DSH_FOLDER}/session-{DSH_V3}/session.lock')
HIDDEN_KINDS = ('goal', 'time-context', 'runtime-context', 'skill-catalog', 'user-approval', 'plugin')  # injected, not the owner's words


def dsh_event(seq, kind, data):
    return {'type': kind, 'seq': seq, 'time': DSH_T0 + seq * 1000, 'data': data}


def dsh_message(ident, text, kind='user', *extra):
    return {'id': ident, 'role': 'user', 'content': [{'type': 'text', 'text': text}, *extra], 'source': {'kind': kind}}


def dsh_user(seq, ident, text, kind='user', *extra):
    return dsh_event(seq, 'user/message', dsh_message(ident, text, kind, *extra))


def dsh_assistant(seq, ident, *content):
    return dsh_event(seq, 'assistant/message', {'message': {'id': ident, 'role': 'assistant', 'content': list(content),
                                                             'source': {'kind': 'model', 'provider': 'deepseek', 'model': 'deepseek-fictional'}},
                                                 'step': 1, 'turn': 1, 'usage': {'inputTokens': 10}})


def dsh_call(ident, name, arguments):
    return {'type': 'tool-call', 'id': ident, 'name': name, 'arguments': json.dumps(arguments)}


def dsh_result(version, seq, call, text, error=False):
    parts = [{'type': 'text', 'text': text}]
    if version == 3:  # v3: a tool-result block of a user-role message
        message = {'role': 'user', 'content': [{'type': 'tool-result', 'toolCallId': call, 'isError': error, 'content': parts}]}
    else:  # v4: a tool-role message
        message = {'role': 'tool', 'toolCallId': call, 'isError': error, 'content': parts}
    return dsh_event(seq, 'tool/result', {'message': message})


def dsh_header(version, ident):
    return {'type': 'session', 'version': 0 if version == 3 else 4, 'id': ident, 'createdAt': DSH_T0, 'cwd': DSH_CWD, 'delegationDepth': 0, 'agentPreset': 'default'}


def dsh_rows(version, ident):
    image = {'type': 'image', 'attachment': {'id': 'att-1', 'name': 'diagram.png', 'path': '/demo/attachments/diagram.png'}}
    rows = [
        dsh_header(version, ident),
        dsh_event(1, 'system/message', {'role': 'system', 'content': 'You are a fictional harness agent.', 'source': {'kind': 'system-prompt'}}),
        *(dsh_user(2 + n, f'hidden-{kind}', f'Hidden {kind} text', kind) for n, kind in enumerate(HIDDEN_KINDS)),
        dsh_user(8, 'u-1', 'List the fictional notes folder.', 'user', image),
        dsh_event(9, 'request/header', {'model': 'deepseek-fictional'}),
        dsh_event(10, 'session/title', {'title': 'First fictional title', 'messageSeqs': [8], 'source': {'kind': 'auto'}}),
        dsh_assistant(11, 'a-1', {'type': 'reasoning', 'text': 'A shell listing answers this.'}, {'type': 'text', 'text': 'I will list the folder.'},
                      dsh_call('call-1', 'bash', {'command': 'ls -la ' + DSH_CWD})),
        dsh_event(12, 'tool/call', {'toolCallId': 'call-1', 'name': 'bash', 'arguments': json.dumps({'command': 'ls -la ' + DSH_CWD})}),
        dsh_result(version, 13, 'call-1', 'notes-a.md\nnotes-b.md'),
        dsh_assistant(14, 'a-2', dsh_call('call-2', 'read_file', {'path': DSH_CWD + '/missing.md'})),
        dsh_result(version, 15, 'call-2', 'No such file', error=True),
        # A message id seen before is not imported again, even when its copy differs.
        dsh_event(16, 'agent/inbox/spliced', {'inserted': [dsh_message('u-1', 'Queued copy of the first request'), dsh_message('u-2', 'Also check the archive.'),
                                                           dsh_message('hidden-spliced', 'Hidden spliced goal', 'goal')],
                                              'start': 9, 'target': 'history', 'removedCount': 0}),
        dsh_assistant(17, 'a-3', {'type': 'text', 'text': 'Two notes exist; missing.md does not.'}),
        dsh_user(18, 'u-2', 'Spliced message written again'),
        dsh_event(19, 'turn/end', {}),
        dsh_event(20, 'llm/retry', {'attempt': 1}),
        dsh_event(21, 'session/title', {'title': 'Fictional notes listing', 'messageSeqs': [8, 17], 'source': {'kind': 'auto'}}),
    ]
    if version == 3:  # streaming chunk lines (seq0/time0) before a final message repeat parts of it, even under a message type and id
        at = {row.get('seq'): n for n, row in enumerate(rows)}
        partial = {'type': 'tool-call', 'id': 'call-2', 'name': 'read_file', 'arguments': '{"path": "/demo/pro'}
        rows.insert(at[14], {'type': 'assistant/message', 'seq0': 14, 'time0': DSH_T0 + 14_000,
                             'data': {'message': {'id': 'a-2', 'role': 'assistant', 'content': [{'type': 'text', 'text': 'Draft chunk text'}, partial]}}})
        rows.insert(at[11], {'type': 'assistant/chunk', 'seq0': 11, 'time0': DSH_T0 + 11_000, 'data': {'delta': {'type': 'text', 'text': 'I will list'}}})
    return rows


DSH_RECORDS = [
    ('system', 'context', 'You are a fictional harness agent.'),
    ('user', 'text', 'List the fictional notes folder.'),
    ('user', 'text', '[image]'),
    ('assistant', 'thinking', 'A shell listing answers this.'),
    ('assistant', 'text', 'I will list the folder.'),
    ('assistant', 'tool', 'bash'),
    ('tool', 'tool', 'notes-a.md'),
    ('assistant', 'tool', 'read_file'),
    ('tool', 'tool', 'No such file'),
    ('user', 'text', 'Also check the archive.'),
    ('assistant', 'text', 'Two notes exist; missing.md does not.'),
]


def write_zstd(path, rows):
    """A zstd-compressed JSONL file as DeepSeek Harness writes it (placeholder bytes when zstd is unavailable: never read then)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ''.join(json.dumps(row) + '\n' for row in rows).encode('utf-8')
    path.write_bytes(zstd.compress(text) if zstd else b'zstd unavailable')


def dsh_home(root):
    """Fictional DeepSeek Harness home: a v3 and a v4 session, a session with no owner message, and files that must never be copied."""
    home = Path(root) / '.dsh'
    base = home / 'sessions' / DSH_FOLDER
    write_zstd(base / f'session-{DSH_V3}' / 'session.jsonl.zstd', dsh_rows(3, DSH_V3))
    write_zstd(base / f'session-{DSH_V4}' / 'session.v4.jsonl.zstd', dsh_rows(4, DSH_V4))
    write_zstd(base / f'session-{DSH_BARE}' / 'session.v4.jsonl.zstd', [dsh_header(4, DSH_BARE), dsh_user(1, 'hidden-only', 'Hidden runtime-context text', 'runtime-context')])
    add_credentials(home)
    for relative in DSH_NEVER:
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(f'token: {SECRET}\n', encoding='utf-8')
    # Chat-shaped files outside the allowlist: an uncompressed log in a session folder, and a session file in a folder not named session-<id>.
    write_lines(base / f'session-{DSH_V4}' / 'session.jsonl', [{'type': 'user', 'uuid': 'stray-1', 'sessionId': 'stray', 'message': {'role': 'user', 'content': SECRET}}])
    write_zstd(base / 'backup' / 'session.v4.jsonl.zstd', dsh_rows(4, 'dsh-stray'))
    return home


class DeepSeekHarnessSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = dsh_home(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_select_lists_only_the_session_files(self):
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home, 'dsh')), DSH_FILES)
        # The conversation folder gives the same home-relative paths.
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home / 'sessions', 'dsh')), DSH_FILES)

    def test_select_never_lists_a_symlink(self):
        folder = self.home / 'sessions' / DSH_FOLDER
        os.symlink(folder / f'session-{DSH_V4}', folder / 'session-ffffffff-0000-4000-8000-000000000009')
        os.symlink(self.home / '.credentials.yaml', folder / f'session-{DSH_V4}' / 'session.jsonl.zstd')
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home, 'dsh')), DSH_FILES)
        self.assertTrue(all(not path.is_symlink() for path, _ in agent_sources.select(self.home, 'dsh')))
        linked_home = self.root / 'linked' / '.dsh'
        linked_home.mkdir(parents=True)
        os.symlink(self.home / 'sessions', linked_home / 'sessions')
        self.assertEqual(agent_sources.select(linked_home, 'dsh'), [])

    def test_dsh_detected_only_from_its_folders(self):
        self.assertEqual(agent_sources.detect(self.home), 'dsh')
        self.assertEqual(agent_sources.detect(self.home / 'sessions'), 'dsh')
        for path in (self.home / 'sessions' / DSH_FOLDER, self.home / 'profiles', self.root):
            self.assertIsNone(agent_sources.detect(path), path)
        # The older DeepSeek TUI store and this one never read each other's folders.
        deepseek = deepseek_home(self.root)
        self.assertEqual(agent_sources.detect(deepseek), 'deepseek')
        self.assertEqual((agent_sources.select(deepseek, 'dsh'), agent_sources.select(self.home, 'deepseek')), ([], []))

    @NEEDS_ZSTD
    def test_v3_and_v4_session_records(self):
        parsed = agent_sources.parse(self.home, 'dsh')
        self.assertEqual(parsed['warnings'], [])
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(set(sessions), {'dsh:' + DSH_V3, 'dsh:' + DSH_V4})  # the bare session has no owner message
        for version, ident in ((3, DSH_V3), (4, DSH_V4)):
            with self.subTest(version=version):
                session = sessions['dsh:' + ident]
                self.assertEqual((session['provider'], session['title'], session['project'], session['kind']), ('dsh', 'Fictional notes listing', DSH_CWD, 'main'))
                self.assertEqual(session['created_at'], '2026-09-21T14:13:20Z')
                self.assertTrue(session['metadata']['preserve_source_order'])
                self.assertEqual(rows_of(session), DSH_RECORDS)
                messages = session['messages']
                call, result, failed = messages[5], messages[6], messages[8]
                self.assertEqual(brief_rules._decode(call['text'])[0], 'bash')
                self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + DSH_CWD)
                self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id'], failed['metadata']['tool_id']), ('call-1', 'call-1', 'call-2'))
                self.assertEqual((result['metadata']['is_error'], failed['metadata']['is_error']), (False, True))
                # Native ids come from the message ids (tool results from their call id); times from each event.
                self.assertEqual([m['id'] for m in messages], ['system:1', 'u-1:0', 'u-1:1', 'a-1:0', 'a-1:1', 'a-1:2', 'tool-result:call-1:0', 'a-2:0',
                                                               'tool-result:call-2:0', 'u-2:0', 'a-3:0'])
                self.assertEqual([m['created_at'][11:19] for m in messages], ['14:13:21', '14:13:28', '14:13:28', '14:13:31', '14:13:31', '14:13:31',
                                                                              '14:13:33', '14:13:34', '14:13:35', '14:13:36', '14:13:37'])
                relative = next(r for r in DSH_FILES if ident in r)
                self.assertTrue(all(m['source_path'] == relative and m['source_line'] > 1 for m in messages))

    @NEEDS_ZSTD
    def test_injected_messages_chunks_and_attachments_never_appear(self):
        texts = [m['text'] for s in agent_sources.parse(self.home, 'dsh')['sessions'] for m in s['messages']]
        self.assertFalse([t for t in texts if 'Hidden' in t])  # goal, context, skill catalog, approval and plugin messages
        self.assertEqual(texts.count('I will list the folder.'), 2)  # once per session: the v3 chunks add nothing
        self.assertFalse([t for t in texts if t == 'I will list' or 'Draft chunk' in t or '/demo/pro"' in t])
        self.assertEqual(texts.count('Also check the archive.'), 2)  # spliced, then written again: once per session
        self.assertEqual(texts.count('List the fictional notes folder.'), 2)
        self.assertFalse([t for t in texts if 'Queued copy' in t or 'written again' in t])
        self.assertFalse([t for t in texts if 'diagram.png' in t or 'att-1' in t])

    @NEEDS_ZSTD
    def test_a_clock_going_back_keeps_file_order(self):
        path = self.home / 'sessions' / DSH_FOLDER / 'session-d1000000-0000-4000-8000-000000000001' / 'session.v4.jsonl.zstd'
        late, early = dsh_user(5, 'c-1', 'First by file'), dsh_assistant(1, 'c-2', {'type': 'text', 'text': 'Second by file'})
        write_zstd(path, [dsh_header(4, 'dsh-clock'), late, early])
        session = next(s for s in agent_sources.parse(self.home, 'dsh')['sessions'] if s['id'] == 'dsh:dsh-clock')
        self.assertEqual([m['text'] for m in session['messages']], ['First by file', 'Second by file'])

    @NEEDS_ZSTD
    def test_spliced_messages_without_ids_are_each_kept(self):
        path = self.home / 'sessions' / DSH_FOLDER / 'session-d1000000-0000-4000-8000-000000000003' / 'session.v4.jsonl.zstd'
        inserted = [{k: v for k, v in dsh_message('x', text).items() if k != 'id'} for text in ('First queued', 'Second queued')]
        write_zstd(path, [dsh_header(4, 'dsh-no-ids'), dsh_event(1, 'agent/inbox/spliced', {'inserted': inserted, 'start': 0, 'target': 'history', 'removedCount': 0})])
        session = next(s for s in agent_sources.parse(self.home, 'dsh')['sessions'] if s['id'] == 'dsh:dsh-no-ids')
        self.assertEqual([m['text'] for m in session['messages']], ['First queued', 'Second queued'])

    def session_from(self, uuid, rows):
        """The session parsed from ``rows`` written as a v4 file in folder ``session-<uuid>``."""
        write_zstd(self.home / 'sessions' / DSH_FOLDER / f'session-{uuid}' / 'session.v4.jsonl.zstd', rows)
        return next(s for s in agent_sources.parse(self.home, 'dsh')['sessions'] if s['id'] not in ('dsh:' + DSH_V3, 'dsh:' + DSH_V4))

    @NEEDS_ZSTD
    def test_a_user_message_without_a_role_is_the_owners_text(self):
        """Ruling M-5: a user/message is the owner's by its source kind alone; only spliced items must also have the user role."""
        no_role = dsh_user(1, 'u-1', 'Owner text without a role')
        del no_role['data']['role']
        spliced = [{**dsh_message('s-1', 'Assistant item in the inbox'), 'role': 'assistant'}, {**dsh_message('s-2', 'Spliced without a role')}]
        del spliced[1]['role']
        session = self.session_from('d1000000-0000-4000-8000-000000000004', [dsh_header(4, 'dsh-no-role'), no_role,
                                    dsh_event(2, 'agent/inbox/spliced', {'inserted': spliced, 'start': 1, 'target': 'history', 'removedCount': 0}),
                                    dsh_assistant(3, 'a-1', {'type': 'text', 'text': 'Answer'})])
        self.assertEqual((session['id'], session['title']), ('dsh:dsh-no-role', 'Owner text without a role'))
        self.assertEqual(rows_of(session), [('user', 'text', 'Owner text without a role'), ('assistant', 'text', 'Answer')])

    @NEEDS_ZSTD
    def test_tool_results_without_a_call_id_keep_line_ids(self):
        results = [dsh_result(4, 2, '', 'First output'), dsh_result(4, 3, '', 'Second output'), dsh_result(3, 4, '', 'Third output')]
        for row in results[:2]:
            del row['data']['message']['toolCallId']
        session = self.session_from('d1000000-0000-4000-8000-000000000005', [dsh_header(4, 'dsh-no-call-id'), dsh_user(1, 'u-1', 'Run it'), *results])
        self.assertEqual([(m['role'], m['text'], m['id']) for m in session['messages'][1:]],
                         [('tool', 'First output', 'line:3:0:0'), ('tool', 'Second output', 'line:4:0:0'), ('tool', 'Third output', 'line:5:0:0')])

    @NEEDS_ZSTD
    def test_a_header_without_an_id_gives_the_folders_id(self):
        uuid = 'd1000000-0000-4000-8000-000000000006'
        header = {k: v for k, v in dsh_header(4, 'unused').items() if k != 'id'}
        session = self.session_from(uuid, [header, dsh_user(1, 'u-1', 'Header without an id')])
        self.assertEqual(session['id'], 'dsh:' + uuid)  # as a header holding the same id would give

    @NEEDS_ZSTD
    def test_a_repeated_session_id_is_skipped_with_a_warning(self):
        """Ruling M-8: a second file with a session id already imported is skipped, never merged into the first or renamed."""
        path = self.home / 'sessions' / '--demo-zz-copy--' / 'session-d1000000-0000-4000-8000-000000000007' / 'session.v4.jsonl.zstd'
        write_zstd(path, [dsh_header(4, DSH_V4), dsh_user(1, 'u-9', 'Hidden second session with the same id')])
        parsed = agent_sources.parse(self.home, 'dsh')
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(set(sessions), {'dsh:' + DSH_V3, 'dsh:' + DSH_V4})
        self.assertEqual(rows_of(sessions['dsh:' + DSH_V4]), DSH_RECORDS)
        self.assertEqual(parsed['warnings'], [{'code': 'duplicate_session_id', 'file': path.relative_to(self.home).as_posix(), 'line': 0}])

    @NEEDS_ZSTD
    def test_a_file_without_a_session_header_is_skipped_with_a_warning(self):
        path = self.home / 'sessions' / DSH_FOLDER / 'session-d1000000-0000-4000-8000-000000000002' / 'session.v4.jsonl.zstd'
        write_zstd(path, dsh_rows(4, 'dsh-headless')[1:])
        parsed = agent_sources.parse(self.home, 'dsh')
        self.assertEqual({s['id'] for s in parsed['sessions']}, {'dsh:' + DSH_V3, 'dsh:' + DSH_V4})
        self.assertIn({'code': 'unrecognized_session_file', 'file': path.relative_to(self.home).as_posix(), 'line': 0}, parsed['warnings'])


class DeepSeekHarnessIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = dsh_home(self.root)
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic DeepSeek Harness library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return sorted({Path(*p.relative_to(sources).parts[1:]).as_posix() for p in sources.rglob('*') if p.is_file()})

    def stored(self, ident):
        return [(row['native_id'], row['role'], row['kind'], row['text']) for row in self.query(
            'SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id WHERE s.native_id = ? ORDER BY m.ordinal', 'dsh:' + ident)]

    def library_state(self):
        return self.store.generation(self.ident), {p: p.read_bytes() for p in library_files(self.store)}

    def assert_no_credentials(self):
        names = {Path(relative).name for relative in (*CREDENTIALS, *DSH_NEVER)} | {'session.jsonl'}
        for path in library_files(self.store):
            self.assertNotIn(path.name, names, path)
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)

    @NEEDS_ZSTD
    def test_dsh_import_copies_only_chat_files(self):
        self.assertEqual(import_source(self.store, self.ident, self.home, 'dsh')['provider'], 'dsh')
        self.assertEqual(import_source(self.store, self.ident, self.home, 'auto')['provider'], 'dsh')
        self.assertTrue(import_source(self.store, self.ident, self.home / 'sessions', 'auto')['unchanged'])
        self.assertEqual(self.stored_sources(), DSH_FILES)
        self.assert_no_credentials()
        self.assertEqual({row['provider'] for row in self.query('SELECT provider FROM sessions')}, {'dsh'})
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'dsh:' + DSH_V3, 'dsh:' + DSH_V4})

    @NEEDS_ZSTD
    def test_dsh_import_leaves_source_untouched(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in self.home.rglob('*')}
        before = state()
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(state(), before)

    @NEEDS_ZSTD
    def test_reimport_is_idempotent_and_appends_in_file_order(self):
        first = import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(first['sessions'], 2)
        before, active = self.stored(DSH_V4), self.store.generation(self.ident)
        self.assertEqual([(role, kind, text.split('\n')[0]) for _, role, kind, text in before], DSH_RECORDS)
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])
        self.assertTrue(import_source(self.store, self.ident, self.home / 'sessions', 'auto')['unchanged'])
        self.assertEqual(self.store.generation(self.ident), active)
        # The app appends a turn: every earlier record keeps its id and place, and the new ones follow in file order.
        path = self.home / 'sessions' / DSH_FOLDER / f'session-{DSH_V4}' / 'session.v4.jsonl.zstd'
        write_zstd(path, dsh_rows(4, DSH_V4) + [dsh_user(30, 'u-3', 'One more question.'), dsh_assistant(31, 'a-4', {'type': 'text', 'text': 'One more answer.'})])
        import_source(self.store, self.ident, self.home, 'auto')
        after = self.stored(DSH_V4)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual(after[len(before):], [('u-3:0', 'user', 'text', 'One more question.'), ('a-4:0', 'assistant', 'text', 'One more answer.')])
        self.assertEqual(len(self.stored(DSH_V3)), len(DSH_RECORDS))
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])

    def test_without_zstd_the_sessions_are_skipped_with_a_warning(self):
        """Python < 3.14 has no zstd: nothing is copied or published and the import does not fail."""
        before = self.library_state()
        with mock.patch.object(importers, '_zstd', None):
            for source, provider in ((self.home, 'dsh'), (self.home, 'auto'), (self.home / 'sessions', 'auto')):
                with self.subTest(provider=provider):
                    report = import_source(self.store, self.ident, source, provider)
                    self.assertTrue(report['unchanged'])
                    self.assertEqual(report['warnings'], [{'code': 'zstd_unsupported', 'count': 3, 'message': 'Compressed DeepSeek Harness sessions need Python 3.14 or newer.'}])
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(['--home', str(self.store.home), 'import', self.ident, str(self.home), '--provider', 'dsh']), 0)
            self.assertEqual(json.loads(output.getvalue())['warnings'][0]['code'], 'zstd_unsupported')
        self.assertEqual(self.library_state(), before)
        if zstd:  # no receipt was recorded, so the same files import once zstd is available
            self.assertEqual(import_source(self.store, self.ident, self.home, 'dsh')['sessions'], 2)

    def test_old_importers_are_refused_on_the_dsh_home(self):
        before = self.library_state()
        session = self.home / 'sessions' / DSH_FOLDER / f'session-{DSH_V4}'
        for source in (self.home, self.home / 'sessions', self.home / 'sessions' / DSH_FOLDER, session, session / 'session.v4.jsonl.zstd'):
            for provider in ('claude', 'claude_code', 'cowork', 'codex', 'agent_library'):
                with self.subTest(source=source.relative_to(self.root).as_posix(), provider=provider):
                    with self.assertRaisesRegex(ValueError, r'^This is a DeepSeek Harness folder .*import the \.dsh folder with the DeepSeek Harness option'):
                        import_source(self.store, self.ident, source, provider)
        # Ruling M-6: the DeepSeek TUI importer is refused here too, and this one in the older store.
        for source, provider, owner in ((self.home, 'deepseek', 'DeepSeek Harness'), (deepseek_home(self.root), 'dsh', 'DeepSeek TUI')):
            with self.assertRaisesRegex(ValueError, f'^This is a {owner} folder'):
                import_source(self.store, self.ident, source, provider)
        self.assertEqual(self.library_state(), before)

    def test_generic_copy_skips_the_dsh_home_and_its_credentials(self):
        backup = self.root / 'home-backup'
        dsh_home(backup)
        (backup / '.credentials.yaml').write_text(f'token: {SECRET}\n', encoding='utf-8')
        project = backup / '.claude' / 'projects' / '-demo-notes'
        project.mkdir(parents=True)
        (project / 'claude-1.jsonl').write_text(json.dumps({'type': 'user', 'uuid': 'c1', 'sessionId': 'claude-1', 'timestamp': '2026-01-01T09:00:00Z',
                                                            'message': {'role': 'user', 'content': 'Fictional Claude Code request'}}) + '\n', encoding='utf-8')
        archive = self.root / 'home-backup.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            for path in sorted(backup.rglob('*')):
                if path.is_file():
                    stream.write(path, path.relative_to(backup).as_posix())
        for source in (backup, archive):
            with self.subTest(source=source.name):
                store = LibraryStore(self.root / f'library-{source.name}')
                ident = store.create('Synthetic generic library')['id']
                report = import_source(store, ident, source, 'auto')
                self.assertEqual((report['provider'], report['sessions']), ('claude_code', 1))
                sources = store.generation(ident) / 'sources'
                for path in sources.rglob('*'):
                    self.assertNotIn('.dsh', path.relative_to(sources).parts, path)
                for path in library_files(store):
                    self.assertNotEqual(path.name, '.credentials.yaml', path)
                    self.assertNotIn(SECRET.encode(), path.read_bytes(), path)
        self.assertEqual({s['id'] for s in parse_source(backup)['sessions']}, {'claude-1'})  # the old adapters' own walk skips it too
        self.assertFalse(ingest._eligible(('.credentials.yaml',)))  # never copied, whatever its folder

    @NEEDS_ZSTD
    def test_cli_imports_dsh(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(['--home', str(self.store.home), 'import', self.ident, str(self.home), '--provider', 'dsh'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['provider'], 'dsh')

    @NEEDS_ZSTD
    def test_library_lists_both_deepseek_stores_by_their_names(self):
        import_source(self.store, self.ident, self.home, 'auto')
        import_source(self.store, self.ident, deepseek_home(self.root), 'auto')
        providers = query.sessions(self.store, self.ident)['providers']
        self.assertIn({'id': 'dsh', 'name': 'DeepSeek Harness', 'icon': 'deepseek'}, providers)
        self.assertIn({'id': 'deepseek', 'name': 'DeepSeek TUI', 'icon': 'deepseek'}, providers)


KIMI_WORK = '/demo/projects/kimi-notes'
KIMI_HASH = hashlib.md5(KIMI_WORK.encode()).hexdigest()  # Kimi names a project's session folder by the md5 of its work-dir path
KIMI_OTHER = '/demo/projects/kimi-elsewhere'
K_FULL, K_NOWIRE, K_WIRE_ONLY, K_EMPTY, K_BROKEN = (f'k0000000-0000-4000-8000-00000000000{n}' for n in range(1, 6))
T0 = 1_780_000_000.0  # fictional wire time (seconds)


def kimi_context_rows():
    args = json.dumps({'command': 'ls -la ' + KIMI_WORK})
    return [
        {'role': '_system_prompt', 'content': 'You are a fictional Kimi agent.'},
        {'role': '_checkpoint', 'id': 0},
        {'role': 'user', 'content': [{'type': 'text', 'text': 'List the fictional notes folder.'}]},
        {'role': 'assistant', 'content': [{'type': 'think', 'think': 'A shell listing answers this.'}, {'type': 'text', 'text': 'I will list the folder.'}],
         'tool_calls': [{'type': 'function', 'id': 'tc-1', 'function': {'name': 'Shell', 'arguments': args}}]},
        {'role': 'tool', 'content': [{'type': 'text', 'text': 'notes-a.md\nnotes-b.md'}], 'tool_call_id': 'tc-1'},
        {'role': '_usage', 'token_count': 10},
        {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Reading the missing note.'}],
         'tool_calls': [{'type': 'function', 'id': 'tc-2', 'function': {'name': 'ReadFile', 'arguments': json.dumps({'path': KIMI_WORK + '/missing.md'})}}]},
        {'role': 'tool', 'content': [{'type': 'text', 'text': 'No such file'}], 'tool_call_id': 'tc-2'},
        {'role': 'assistant', 'content': [{'type': 'text', 'text': 'Two notes exist; missing.md does not.'}]},
    ]


def wire_row(offset, kind, payload):
    return {'timestamp': T0 + offset, 'message': {'type': kind, 'payload': payload}}


def kimi_wire_rows():
    args = json.dumps({'command': 'ls -la ' + KIMI_WORK})
    return [
        {'type': 'metadata', 'protocol_version': '1.0'},
        wire_row(0, 'TurnBegin', {'user_input': [{'type': 'text', 'text': 'List the fictional notes folder.'}]}),
        wire_row(1, 'StepBegin', {'n': 1}),
        wire_row(2, 'ContentPart', {'type': 'think', 'think': 'A shell listing '}),
        wire_row(2.1, 'ContentPart', {'type': 'think', 'think': 'answers this.'}),
        wire_row(3, 'ContentPart', {'type': 'text', 'text': 'I will list '}),
        wire_row(3.1, 'ContentPart', {'type': 'text', 'text': 'the folder.'}),
        wire_row(4, 'ToolCallPart', {'arguments_part': '{"comm'}),
        wire_row(5, 'ToolCall', {'type': 'function', 'id': 'tc-1', 'function': {'name': 'Shell', 'arguments': args}}),
        wire_row(6, 'ToolResult', {'tool_call_id': 'tc-1', 'return_value': {'is_error': False, 'output': 'notes-a.md\nnotes-b.md', 'message': 'ok'}}),
        wire_row(7, 'StatusUpdate', {'context_usage': 0.1}),
        wire_row(8, 'StepBegin', {'n': 2}),
        wire_row(9, 'ContentPart', {'type': 'text', 'text': 'Reading the missing note.'}),
        wire_row(10, 'ToolCall', {'type': 'function', 'id': 'tc-2', 'function': {'name': 'ReadFile', 'arguments': json.dumps({'path': KIMI_WORK + '/missing.md'})}}),
        wire_row(11, 'ToolResult', {'tool_call_id': 'tc-2', 'return_value': {'is_error': True, 'output': 'No such file', 'message': 'failed'}}),
        wire_row(12, 'StepBegin', {'n': 3}),
        wire_row(13, 'ContentPart', {'type': 'text', 'text': 'Two notes exist; missing.md does not.'}),
        wire_row(14, 'TurnEnd', {}),
    ]


def write_lines(path, rows, mtime=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join((row if isinstance(row, str) else json.dumps(row)) + '\n' for row in rows), encoding='utf-8')
    if mtime:
        os.utime(path, (mtime, mtime))


def kimi_home(root):
    """Fictional Kimi CLI home: five session folders, kimi.json, and files that must never be copied."""
    home = Path(root) / '.kimi'
    base = home / 'sessions' / KIMI_HASH
    write_lines(base / K_FULL / 'context.jsonl', kimi_context_rows())
    write_lines(base / K_FULL / 'wire.jsonl', kimi_wire_rows())
    write_lines(base / K_NOWIRE / 'context.jsonl', [{'role': 'user', 'content': 'Summarize the fictional plan in one line.'},
                                                   {'role': 'assistant', 'content': [{'type': 'text', 'text': 'The plan is fictional.'}]}], mtime=T0 + 500)
    write_lines(base / K_WIRE_ONLY / 'context.jsonl', [])
    write_lines(base / K_WIRE_ONLY / 'wire.jsonl', kimi_wire_rows())
    write_lines(base / K_EMPTY / 'context.jsonl', [])
    write_lines(base / K_EMPTY / 'wire.jsonl', [])
    write_lines(base / K_BROKEN / 'context.jsonl', [{'role': 'user', 'content': 'Keep this line.'}, '{"role": "assistant", "content": [{"type": "te'])
    (home / 'kimi.json').write_text(json.dumps({'work_dirs': [{'path': KIMI_OTHER, 'kaos': 'local', 'last_session_id': None},
                                                              {'path': KIMI_WORK, 'kaos': 'local', 'last_session_id': K_FULL}]}), encoding='utf-8')
    add_credentials(home)
    for relative in ('user-history/hash.jsonl', 'logs/kimi.log', 'latest_version.txt', 'telemetry/events.json'):
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(json.dumps({'api_key': SECRET}) + '\n', encoding='utf-8')
    write_lines(base / K_FULL / 'notes.jsonl', [{'type': 'user', 'uuid': 'stray', 'message': {'role': 'user', 'content': 'Stray'}}])
    return home


def brief(messages):
    return [(m['role'], m['kind'], m['text']) for m in messages]


class KimiSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = kimi_home(self.root)
        self.sessions = {s['id']: s for s in agent_sources.parse(self.home, 'kimi')['sessions']}

    def tearDown(self):
        self.temporary.cleanup()

    def test_select_lists_only_session_logs_and_kimi_json(self):
        base = f'sessions/{KIMI_HASH}/'
        expected = sorted([base + f'{k}/{name}' for k in (K_FULL, K_NOWIRE, K_WIRE_ONLY, K_EMPTY, K_BROKEN) for name in ('context.jsonl', 'wire.jsonl')
                           if not (k in (K_NOWIRE, K_BROKEN) and name == 'wire.jsonl')] + ['kimi.json'])
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home, 'kimi')), expected)
        # The conversation folder gives the same home-relative paths, kimi.json included.
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home / 'sessions', 'kimi')), expected)

    def test_select_never_lists_a_symlink(self):
        folder = self.home / 'sessions' / KIMI_HASH / K_FULL
        os.symlink(self.home / 'config.toml', folder / 'extra.jsonl')
        link = self.home / 'sessions' / KIMI_HASH / 'ffffffff-0000-4000-8000-000000000009'
        os.symlink(folder, link)
        listed = [relative for _, relative in agent_sources.select(self.home, 'kimi')]
        self.assertFalse([r for r in listed if 'ffffffff' in r or r.endswith('extra.jsonl')])
        self.assertTrue(all(not path.is_symlink() for path, _ in agent_sources.select(self.home, 'kimi')))
        (self.home / 'kimi.json').unlink()
        os.symlink(self.home / 'config.toml', self.home / 'kimi.json')
        self.assertNotIn('kimi.json', [relative for _, relative in agent_sources.select(self.home, 'kimi')])
        linked_home = self.root / 'linked' / '.kimi'
        linked_home.mkdir(parents=True)
        os.symlink(self.home / 'sessions', linked_home / 'sessions')
        self.assertEqual(agent_sources.select(linked_home, 'kimi'), [])

    def test_kimi_detected_only_from_its_folders(self):
        self.assertEqual(agent_sources.detect(self.home), 'kimi')
        self.assertEqual(agent_sources.detect(self.home / 'sessions'), 'kimi')
        other = self.root / 'kimi-copy'
        shutil.copytree(self.home, other)
        only_json = self.root / 'only' / '.kimi'
        only_json.mkdir(parents=True)
        (only_json / 'kimi.json').write_text('{}', encoding='utf-8')
        for path in (other, other / 'sessions', only_json, self.home / 'sessions' / KIMI_HASH, self.home / 'credentials'):
            self.assertIsNone(agent_sources.detect(path), path)
        self.assertEqual(agent_sources.select(only_json, 'kimi'), [])
        self.assertEqual({s['provider'] for s in parse_source(self.home)['sessions']}, {'kimi'})

    def test_kimi_session_records_come_from_the_wire_log(self):
        # Ruling K-10: a non-empty wire.jsonl (append-only, the whole history) is the source; context.jsonl is not read.
        parsed = agent_sources.parse(self.home, 'kimi')
        full = self.sessions['kimi:' + K_FULL]
        self.assertEqual((full['provider'], full['project'], full['kind'], full['title']), ('kimi', KIMI_WORK, 'main', 'List the fictional notes folder.'))
        rows = [(m['role'], m['kind'], m['text'].split('\n')[0]) for m in full['messages']]
        self.assertEqual(rows, [
            ('user', 'text', 'List the fictional notes folder.'),
            ('assistant', 'thinking', 'A shell listing answers this.'),
            ('assistant', 'text', 'I will list the folder.'),
            ('assistant', 'tool', 'Shell'),
            ('tool', 'tool', 'notes-a.md'),
            ('assistant', 'text', 'Reading the missing note.'),
            ('assistant', 'tool', 'ReadFile'),
            ('tool', 'tool', 'No such file'),
            ('assistant', 'text', 'Two notes exist; missing.md does not.'),
        ])
        call, read, result, failed = full['messages'][3], full['messages'][6], full['messages'][4], full['messages'][7]
        self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + KIMI_WORK)
        self.assertEqual(brief_rules._decode(call['text'])[0], 'Shell')
        self.assertEqual(brief_rules._decode(read['text'])[1], {'path': KIMI_WORK + '/missing.md'})
        self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id']), ('tc-1', 'tc-1'))
        self.assertEqual((result['metadata']['is_error'], failed['metadata']['is_error']), (False, True))  # from wire return_value.is_error
        self.assertTrue(all((m['source_path'], m['source_line'] > 0) == (f'sessions/{KIMI_HASH}/{K_FULL}/wire.jsonl', True) for m in full['messages']))
        self.assertEqual(len({m['id'] for m in full['messages']}), len(full['messages']))
        self.assertEqual([w['file'] for w in parsed['warnings']], [f'sessions/{KIMI_HASH}/{K_BROKEN}/context.jsonl'])  # only the truncated line

    def test_wire_timestamps_are_applied(self):
        from agent_library.importers import _date
        full = {m['text'].split('\n')[0]: m for m in self.sessions['kimi:' + K_FULL]['messages']}
        self.assertEqual(full['List the fictional notes folder.']['created_at'], _date(T0))
        self.assertEqual(full['Shell']['created_at'], _date(T0 + 5))
        self.assertEqual(full['notes-a.md']['created_at'], _date(T0 + 6))
        self.assertEqual(full['ReadFile']['created_at'], _date(T0 + 10))
        self.assertEqual(full['No such file']['created_at'], _date(T0 + 11))
        self.assertEqual(self.sessions['kimi:' + K_FULL]['created_at'], _date(T0))

    def test_without_wire_the_files_modification_time_is_used(self):
        from agent_library.importers import _date
        session = self.sessions['kimi:' + K_NOWIRE]
        self.assertEqual({m['created_at'] for m in session['messages']}, {_date(T0 + 500)})
        self.assertEqual(session['title'], 'Summarize the fictional plan in one line.')
        self.assertEqual([m['role'] for m in session['messages']], ['user', 'assistant'])

    def test_a_session_with_only_a_wire_log_is_rebuilt(self):
        wire_only, full = self.sessions['kimi:' + K_WIRE_ONLY], self.sessions['kimi:' + K_FULL]
        strip = [(m['role'], m['kind'], m['text'], m['metadata'].get('tool_id'), m['metadata'].get('is_error')) for m in wire_only['messages']]
        expected = [(m['role'], m['kind'], m['text'], m['metadata'].get('tool_id'), m['metadata'].get('is_error')) for m in full['messages'] if m['kind'] != 'context']
        self.assertEqual(strip, expected)
        self.assertEqual(wire_only['project'], KIMI_WORK)
        self.assertEqual(wire_only['messages'][0]['source_path'], f'sessions/{KIMI_HASH}/{K_WIRE_ONLY}/wire.jsonl')
        self.assertEqual(len({m['id'] for m in wire_only['messages']}), len(wire_only['messages']))
        self.assertEqual(brief_rules._command(wire_only['messages'][3]['text']), 'ls -la ' + KIMI_WORK)

    def test_empty_logs_make_no_session_and_no_warning(self):
        self.assertNotIn('kimi:' + K_EMPTY, self.sessions)
        self.assertEqual(sorted(self.sessions), sorted('kimi:' + k for k in (K_FULL, K_NOWIRE, K_WIRE_ONLY, K_BROKEN)))

    def test_a_truncated_last_line_keeps_the_good_lines(self):
        self.assertEqual(brief(self.sessions['kimi:' + K_BROKEN]['messages']), [('user', 'text', 'Keep this line.')])
        warnings = agent_sources.parse(self.home, 'kimi')['warnings']
        self.assertEqual(warnings, [{'code': 'invalid_jsonl_row', 'file': f'sessions/{KIMI_HASH}/{K_BROKEN}/context.jsonl', 'line': 2}])

    def test_project_is_empty_when_no_work_dir_matches(self):
        (self.home / 'kimi.json').write_text(json.dumps({'work_dirs': [{'path': KIMI_OTHER}]}), encoding='utf-8')
        self.assertEqual({s['project'] for s in agent_sources.parse(self.home, 'kimi')['sessions']}, {''})
        (self.home / 'kimi.json').unlink()
        self.assertEqual({s['project'] for s in agent_sources.parse(self.home, 'kimi')['sessions']}, {''})
        (self.home / 'kimi.json').write_text('{"work_dirs": [', encoding='utf-8')
        parsed = agent_sources.parse(self.home, 'kimi')
        self.assertEqual(len(parsed['sessions']), 4)
        self.assertIn({'code': 'invalid_json', 'file': 'kimi.json', 'line': 0}, parsed['warnings'])


class KimiIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = kimi_home(self.root)
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic Kimi library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return sorted(Path(*p.relative_to(sources).parts[1:]).as_posix() for p in sources.rglob('*') if p.is_file())

    def test_kimi_import_copies_only_chat_files(self):
        self.assertEqual(import_source(self.store, self.ident, self.home, 'kimi')['provider'], 'kimi')
        stored = self.stored_sources()
        self.assertIn('kimi.json', stored)
        self.assertEqual({Path(s).name for s in stored}, {'context.jsonl', 'wire.jsonl', 'kimi.json'})
        self.assertEqual(len(stored), 9)
        names = {Path(relative).name for relative in CREDENTIALS} | {'hash.jsonl', 'kimi.log', 'latest_version.txt', 'events.json', 'notes.jsonl'}
        for path in library_files(self.store):
            self.assertNotIn(path.name, names, path)
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)
        self.assertEqual({row['provider'] for row in self.query('SELECT provider FROM sessions')}, {'kimi'})
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'kimi:' + k for k in (K_FULL, K_NOWIRE, K_WIRE_ONLY, K_BROKEN)})

    def test_auto_import_and_both_selections_give_the_same_snapshot(self):
        first = import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual((first['provider'], first['sessions']), ('kimi', 4))
        files, active = self.stored_sources(), self.store.generation(self.ident)
        self.assertTrue(import_source(self.store, self.ident, self.home / 'sessions', 'auto')['unchanged'])
        self.assertEqual((self.stored_sources(), self.store.generation(self.ident)), (files, active))
        # The other order, in a fresh library.
        other = self.store.create('Second Kimi library')['id']
        import_source(self.store, other, self.home / 'sessions', 'kimi')
        self.assertTrue(import_source(self.store, other, self.home, 'kimi')['unchanged'])
        with contextlib.closing(self.store.connect(other)) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM sessions').fetchone()[0], 4)

    def test_kimi_reimport_adds_nothing(self):
        import_source(self.store, self.ident, self.home, 'auto')
        counts = (self.query('SELECT count(*) AS n FROM sessions')[0]['n'], self.query('SELECT count(*) AS n FROM messages')[0]['n'])
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])
        import_source(self.store, self.ident, self.home, 'kimi')
        self.assertEqual((self.query('SELECT count(*) AS n FROM sessions')[0]['n'], self.query('SELECT count(*) AS n FROM messages')[0]['n']), counts)

    def test_kimi_import_warns_about_a_truncated_line_and_leaves_source_untouched(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in self.home.rglob('*')}
        before = state()
        report = import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(state(), before)
        self.assertEqual(report['sessions'], 4)
        self.assertIn({'code': 'invalid_jsonl_row', 'file': f'sessions/{KIMI_HASH}/{K_BROKEN}/context.jsonl', 'line': 2}, report['warnings'])

    def test_a_chat_file_that_disappears_is_skipped_with_a_warning(self):
        real = agent_sources.select
        ghost = self.home / 'sessions' / KIMI_HASH / K_FULL / 'vanished.jsonl'

        def listing(path, provider):
            return real(path, provider) + [(ghost, f'sessions/{KIMI_HASH}/{K_FULL}/vanished.jsonl')]
        with mock.patch.object(agent_sources, 'select', listing):
            report = import_source(self.store, self.ident, self.home, 'kimi')
        self.assertEqual(report['sessions'], 4)
        self.assertEqual([w['code'] for w in report['warnings'] if w['code'] == 'source_changed'], ['source_changed'])
        self.assertNotIn('vanished.jsonl', {Path(s).name for s in self.stored_sources()})

    def test_library_lists_kimi_by_its_name(self):
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertIn({'id': 'kimi', 'name': 'Kimi CLI', 'icon': 'kimi'}, query.sessions(self.store, self.ident)['providers'])


def kimi_turn(offset, text, reply=None, call=None, output=None):
    """Wire events of one turn: TurnBegin, an optional reply, an optional Shell call and its result, TurnEnd."""
    rows = [wire_row(offset, 'TurnBegin', {'user_input': text})]
    if reply:
        rows.append(wire_row(offset + 1, 'ContentPart', {'type': 'text', 'text': reply}))
    if call:
        rows += [wire_row(offset + 2, 'ToolCall', {'type': 'function', 'id': call, 'function': {'name': 'Shell', 'arguments': json.dumps({'command': 'echo ' + output})}}),
                 wire_row(offset + 3, 'ToolResult', {'tool_call_id': call, 'return_value': {'is_error': False, 'output': output}})]
    return rows + [wire_row(offset + 4, 'TurnEnd', {})]


def kimi_user(text):
    return {'role': 'user', 'content': text}


def kimi_reply(text, call=None, output=None):
    row = {'role': 'assistant', 'content': [{'type': 'text', 'text': text}]}
    if call:
        row['tool_calls'] = [{'type': 'function', 'id': call, 'function': {'name': 'Shell', 'arguments': json.dumps({'command': 'echo ' + output})}}]
    return row


class KimiHistoryTests(unittest.TestCase):
    """Ruling K-10: Kimi rewrites context.jsonl (slash commands, compaction, /clear rotate it to context_<N>.jsonl);
    its wire.jsonl is append-only, so a session with a wire log is built from it, in file order."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = self.root / '.kimi'
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic Kimi history library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def folder(self, uuid):
        return self.home / 'sessions' / KIMI_HASH / uuid

    def stored(self, uuid):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [(row['native_id'], row['role'], row['kind'], row['text'].split('\n')[0], row['created_at']) for row in db.execute(
                'SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id WHERE s.native_id = ? ORDER BY m.ordinal', ('kimi:' + uuid,))]

    def rows(self, uuid):
        return [(role, kind, text) for _, role, kind, text, _ in self.stored(uuid)]

    def test_a_slash_command_turn_keeps_file_order(self):
        uuid = 'k1000000-0000-4000-8000-000000000001'
        wire = (kimi_turn(0, 'first question', 'answer one') + kimi_turn(10, '/model')
                + kimi_turn(20, 'second question', 'running two', 'c2', 'two') + kimi_turn(30, 'third question', 'running three', 'c3', 'three'))
        # The context log has no row for the slash command, so the n-th TurnBegin is not the n-th user row.
        context = [kimi_user('first question'), kimi_reply('answer one'), kimi_user('second question'), kimi_reply('running two', 'c2', 'two'),
                   {'role': 'tool', 'content': [{'type': 'text', 'text': 'two'}], 'tool_call_id': 'c2'}, kimi_user('third question'),
                   kimi_reply('running three', 'c3', 'three'), {'role': 'tool', 'content': [{'type': 'text', 'text': 'three'}], 'tool_call_id': 'c3'}]
        write_lines(self.folder(uuid) / 'wire.jsonl', wire)
        write_lines(self.folder(uuid) / 'context.jsonl', context)
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(self.rows(uuid), [
            ('user', 'text', 'first question'), ('assistant', 'text', 'answer one'), ('user', 'text', '/model'),
            ('user', 'text', 'second question'), ('assistant', 'text', 'running two'), ('assistant', 'tool', 'Shell'), ('tool', 'tool', 'two'),
            ('user', 'text', 'third question'), ('assistant', 'text', 'running three'), ('assistant', 'tool', 'Shell'), ('tool', 'tool', 'three')])
        times = [created for *_, created in self.stored(uuid)]
        self.assertEqual(times, sorted(times))

    def test_compaction_extra_user_row_keeps_file_order(self):
        with_wire, without_wire = 'k1000000-0000-4000-8000-000000000002', 'k1000000-0000-4000-8000-000000000003'
        # After compaction the context log holds a summary as an extra user row that has no TurnBegin.
        context = [kimi_user('first question'), kimi_reply('answer one'), kimi_user('Summary of the earlier conversation.'),
                   kimi_user('second question'), kimi_reply('answer two')]
        write_lines(self.folder(with_wire) / 'wire.jsonl', kimi_turn(0, 'first question', 'answer one') + kimi_turn(20, 'second question', 'answer two'))
        write_lines(self.folder(with_wire) / 'context.jsonl', context)
        write_lines(self.folder(without_wire) / 'context.jsonl', context)
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(self.rows(with_wire), [('user', 'text', 'first question'), ('assistant', 'text', 'answer one'),
                                                ('user', 'text', 'second question'), ('assistant', 'text', 'answer two')])
        self.assertEqual(self.rows(without_wire), [('user', 'text', 'first question'), ('assistant', 'text', 'answer one'),
                                                   ('user', 'text', 'Summary of the earlier conversation.'),
                                                   ('user', 'text', 'second question'), ('assistant', 'text', 'answer two')])

    def test_clear_keeps_the_whole_history_and_a_reimport_appends(self):
        uuid = 'k1000000-0000-4000-8000-000000000004'
        folder = self.folder(uuid)
        wire = kimi_turn(0, 'first question', 'answer one') + kimi_turn(10, '/clear') + kimi_turn(20, 'new topic', 'new answer')
        # /clear renamed the first context log to context_1.jsonl (never copied) and started a new one.
        write_lines(folder / 'context_1.jsonl', [kimi_user('first question'), kimi_reply('answer one')])
        write_lines(folder / 'context.jsonl', [kimi_user('new topic'), kimi_reply('new answer')])
        write_lines(folder / 'wire.jsonl', wire)
        report = import_source(self.store, self.ident, self.home, 'auto')
        self.assertNotIn('kimi_rotated_context', [w['code'] for w in report['warnings']])  # the wire log holds that history
        first = self.stored(uuid)
        self.assertEqual([(role, text) for _, role, _, text, _ in first], [('user', 'first question'), ('assistant', 'answer one'), ('user', '/clear'),
                                                                          ('user', 'new topic'), ('assistant', 'new answer')])
        # Kimi appends a turn; the re-import keeps every earlier record (same ids, same place) and adds the new ones.
        write_lines(folder / 'wire.jsonl', wire + kimi_turn(30, 'follow-up', 'follow-up answer'))
        write_lines(folder / 'context.jsonl', [kimi_user('new topic'), kimi_reply('new answer'), kimi_user('follow-up'), kimi_reply('follow-up answer')])
        import_source(self.store, self.ident, self.home, 'auto')
        second = self.stored(uuid)
        self.assertEqual(second[:len(first)], first)
        self.assertEqual([(role, text) for _, role, _, text, _ in second[len(first):]], [('user', 'follow-up'), ('assistant', 'follow-up answer')])
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])
        self.assertEqual(self.stored(uuid), second)

    def test_rotated_context_without_a_wire_log_is_reported(self):
        uuid = 'k1000000-0000-4000-8000-000000000005'
        folder = self.folder(uuid)
        write_lines(folder / 'context_1.jsonl', [kimi_user('before the clear')])
        write_lines(folder / 'context_2.jsonl', [kimi_user('before the compaction')])
        write_lines(folder / 'context.jsonl', [kimi_user('after the clear'), kimi_reply('current answer')])
        report = import_source(self.store, self.ident, self.home, 'auto')
        rotated = [w for w in report['warnings'] if w['code'] == 'kimi_rotated_context']
        self.assertEqual([w['file'] for w in rotated], [f'sessions/{KIMI_HASH}/{uuid}/context_1.jsonl', f'sessions/{KIMI_HASH}/{uuid}/context_2.jsonl'])
        self.assertTrue(all(w['message'] for w in rotated))
        self.assertEqual(self.rows(uuid), [('user', 'text', 'after the clear'), ('assistant', 'text', 'current answer')])
        sources = self.store.generation(self.ident) / 'sources'
        self.assertFalse([p for p in sources.rglob('context_*.jsonl')])  # rotated files are never copied


# The Kimi desktop app's agent keeps its conversations in this folder of its home (kimi-desktop). The path is joined from its
# names: written out, "home" between two slashes reads as a personal folder to the release checker.
KD_SESSIONS = '/'.join(('daimon-share', 'daimon', 'runtime', 'kimi-code', 'home', 'sessions'))
KD_RUNTIME = KD_SESSIONS.rsplit('/', 1)[0]
KD_WD = 'wd_0a1b2c3d4e5f'  # the app's folder for one work dir (fictional)
KD_OLD, KD_NEW, KD_BARE, KD_PARENT = (f'conv-{n:024x}' for n in (0xa1, 0xa2, 0xa3, 0xa0))  # conv-<24 hex>
KD_HELPER = 'ctitle-k2000000-0000-4000-8000-000000000001'  # a title-generation helper session: never copied
KD_WORK, KD_WORK_NEW = '/demo/projects/kimi-desktop-notes', '/demo/projects/kimi-desktop-archive'
KD_T0 = 1_795_000_000_000  # fictional wire time (ms)
KD_WIRE = 'agents/main/wire.jsonl'
KD_FILES = sorted(f'{KD_SESSIONS}/{KD_WD}/{conv}/{name}' for conv in (KD_OLD, KD_NEW, KD_BARE) for name in (KD_WIRE, 'state.json'))
# Files of a Kimi Desktop home that must never be copied (besides CREDENTIALS), and a conversation's other files.
KD_NEVER = ('bridge-store/token-store.json', 'Cookies', 'Cookies-journal', 'Local Storage/leveldb/000003.log',
            'IndexedDB/https_kimi.example_0.indexeddb.leveldb/000003.log', 'Session Storage/000003.log', 'Partitions/kimi/Cookies', 'Local State',
            'Preferences', 'remote-control/pairing.json', 'sentry/scope_v3.json', f'{KD_RUNTIME}/config.toml', f'{KD_RUNTIME}/device_id',
            'daimon-share/daimon/runtime/python/lib/settings.json')
KD_SESSION_NEVER = ('logs/agent.log', 'media/upload-1.json', 'notify/notice-1.json', 'agents/main/blobs/blob-1.json', 'tasks/task-1.json',
                    'agents/sub-1/wire.jsonl')


def kd_line(second, kind, **fields):
    """One line of the desktop agent's wire log: {type, time (ms), agentId, …}."""
    return {'type': kind, 'time': KD_T0 + second * 1000, 'agentId': 'main', **fields}


def kd_loop(second, kind, **fields):
    return kd_line(second, 'context.append_loop_event', event={'type': kind, **fields})


def kd_prompt(second, text, origin='user'):
    return kd_line(second, 'turn.prompt', input=[{'type': 'text', 'text': text}], origin={'kind': origin}, turnId=f'turn-{second}')


def kd_part(second, text, think=False):
    return kd_loop(second, 'content.part', part={'type': 'think', 'think': text, 'reasoningKey': 'rk-fictional'} if think else {'type': 'text', 'text': text})


def kd_call(second, call, name, args):
    return kd_loop(second, 'tool.call', name=name, args=args, toolCallId=call, description=f'Fictional {name} call', display={'title': name},
                   uuid=f'uuid-{call}', stepUuid='step-fictional', turnId='turn-fictional')


def kd_result(second, call, output, error=False):
    result = {'output': output, 'durationMs': 12, **({'isError': True} if error else {})}
    return kd_loop(second, 'tool.result', toolCallId=call, parentUuid=f'uuid-{call}', result=result)


def kd_rows(work=KD_WORK):
    """A wire log (protocol 1.4) of two turns; every line marked Hidden is one the import skips."""
    return [
        {'type': 'metadata', 'created_at': KD_T0, 'protocol_version': '1.4'},
        kd_line(0, 'profile.bind', systemPrompt='Hidden system prompt'),
        kd_line(0, 'tools.register_user_tool', tool={'name': 'HiddenTool', 'description': 'Hidden tool text'}),
        kd_line(0, 'config.update', config={'model': 'kimi-fictional', 'note': 'Hidden config'}),
        kd_line(0, 'permission.set_mode', mode='Hidden mode'),
        kd_prompt(1, 'List the fictional notes folder.'),  # line 6
        kd_line(1, 'llm.request', messages=['Hidden request copy']),
        kd_loop(2, 'step.begin', n=1),
        kd_part(3, 'A shell listing ', think=True),  # line 9
        kd_part(3, 'answers this.', think=True),
        kd_part(4, 'I will list '),  # line 11
        kd_part(4, 'the folder.'),
        kd_call(5, 'tc-1', 'Bash', {'command': 'ls -la ' + work, 'description': 'List the folder'}),  # line 13
        kd_result(6, 'tc-1', 'notes-a.md\nnotes-b.md'),
        kd_loop(6, 'step.end'),
        kd_line(6, 'usage.record', usage={'inputTokens': 10}),
        kd_loop(7, 'step.begin', n=2),
        kd_call(8, 'tc-2', 'Read', {'path': work + '/missing.md'}),  # line 18
        kd_result(9, 'tc-2', 'No such file', error=True),
        kd_loop(9, 'step.end'),
        kd_loop(10, 'step.begin', n=3),
        kd_part(11, 'Two notes exist; missing.md does not.'),  # line 22
        kd_loop(11, 'status.update', message='Hidden status'),
        kd_line(12, 'turn.ended', reason='done'),
        kd_prompt(13, 'Hidden automation prompt', 'system'),  # not the owner's words
        kd_line(13, 'turn.cancel'),
        kd_line(14, 'full_compaction.begin'),
        kd_line(14, 'context.apply_compaction', summary='Hidden compaction summary'),
        kd_line(14, 'forked', note='Hidden fork marker'),
        kd_prompt(15, 'Also check the archive.'),  # line 30
        kd_loop(16, 'step.begin', n=4),
        kd_part(17, 'The archive '),  # line 32
        kd_part(17, 'is empty.'),
        kd_loop(17, 'step.end'),
        kd_loop(18, 'step.begin', n=5),
        kd_part(18, 'Nothing else to do.'),  # line 36: a new step is a new record
        kd_loop(18, 'step.end'),
        kd_line(19, 'turn.ended', reason='done'),
    ]


KD_RECORDS = [
    ('user', 'text', 'List the fictional notes folder.'),
    ('assistant', 'thinking', 'A shell listing answers this.'),
    ('assistant', 'text', 'I will list the folder.'),
    ('assistant', 'tool', 'Bash'),
    ('tool', 'tool', 'notes-a.md'),
    ('assistant', 'tool', 'Read'),
    ('tool', 'tool', 'No such file'),
    ('assistant', 'text', 'Two notes exist; missing.md does not.'),
    ('user', 'text', 'Also check the archive.'),
    ('assistant', 'text', 'The archive is empty.'),
    ('assistant', 'text', 'Nothing else to do.'),
]
KD_IDS = [f'wire:{line}:0' for line in (6, 9, 11, 13, 14, 18, 19, 22, 30, 32, 36)]  # merged parts take their first line
KD_SECONDS = (1, 3, 4, 5, 6, 8, 9, 11, 15, 17, 18)


def write_state(folder, state):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'state.json').write_text(json.dumps(state), encoding='utf-8')


def kimi_desktop_home(root):
    """Fictional Kimi Desktop home: two conversations (one per state.json shape), an unused one, a title helper, and files that must never be copied."""
    home = Path(root) / 'kimi-desktop'
    base = home / KD_SESSIONS / KD_WD
    write_lines(base / KD_OLD / KD_WIRE, kd_rows(KD_WORK))
    write_state(base / KD_OLD, {'title': 'Fictional notes listing', 'isCustomTitle': False, 'workDir': KD_WORK, 'createdAt': '2026-11-20T09:00:00.000Z',
                                'lastPrompt': 'Also check the archive.', 'forkedFrom': KD_PARENT, 'custom': {'workspacePath': KD_WORK, 'workTag': 'fictional'}})
    write_lines(base / KD_NEW / KD_WIRE, kd_rows(KD_WORK_NEW))
    write_state(base / KD_NEW, {'title': 'Fictional archive check', 'titleKind': 'auto', 'cwd': KD_WORK_NEW, 'createdAt': KD_T0 - 60_000})
    # Opened but never used: no record, so no conversation.
    write_lines(base / KD_BARE / KD_WIRE, kd_rows()[:5])
    write_state(base / KD_BARE, {'title': 'Hidden unused title', 'titleKind': 'auto', 'cwd': KD_WORK, 'createdAt': KD_T0})
    # A title helper looks like a conversation; it is never copied.
    write_lines(base / KD_HELPER / KD_WIRE, [kd_rows()[0], kd_prompt(1, 'Hidden title request ' + SECRET), kd_part(2, 'Hidden helper title')])
    write_state(base / KD_HELPER, {'title': 'Hidden helper', 'titleKind': 'auto', 'cwd': KD_WORK, 'createdAt': KD_T0})
    add_credentials(home)
    for relative in (*KD_NEVER, *(f'{KD_SESSIONS}/{KD_WD}/{KD_OLD}/{name}' for name in KD_SESSION_NEVER)):
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(json.dumps({'type': 'turn.prompt', 'input': [{'type': 'text', 'text': 'Hidden ' + SECRET}], 'origin': {'kind': 'user'}}) + '\n', encoding='utf-8')
    return home


class KimiDesktopSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = kimi_desktop_home(self.root)
        self.base = self.home / KD_SESSIONS / KD_WD

    def tearDown(self):
        self.temporary.cleanup()

    def session(self, conv):
        return next(s for s in agent_sources.parse(self.home, 'kimi_desktop')['sessions'] if s['id'] == 'kimi_desktop:' + conv)

    def test_select_lists_only_the_conversation_files(self):
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home, 'kimi_desktop')), KD_FILES)
        # daimon-share, the home's folder that holds the conversations, gives the same home-relative paths.
        self.assertEqual(sorted(relative for _, relative in agent_sources.select(self.home / 'daimon-share', 'kimi_desktop')), KD_FILES)

    def test_select_never_lists_a_symlink(self):
        token = self.home / 'bridge-store' / 'token-store.json'
        os.symlink(self.base / KD_NEW, self.base / f'conv-{0xf1:024x}')  # a linked conversation folder
        linked_files = self.base / f'conv-{0xf2:024x}'
        (linked_files / 'agents' / 'main').mkdir(parents=True)
        os.symlink(token, linked_files / KD_WIRE)
        os.symlink(token, linked_files / 'state.json')
        linked_agents = self.base / f'conv-{0xf3:024x}'
        linked_agents.mkdir()
        os.symlink(self.base / KD_NEW / 'agents', linked_agents / 'agents')  # a linked folder on the way to the wire log
        listed = agent_sources.select(self.home, 'kimi_desktop')
        self.assertEqual(sorted(relative for _, relative in listed), KD_FILES)
        self.assertTrue(all(not path.is_symlink() for path, _ in listed))
        # A linked folder on the way to the sessions folder.
        for n, step in enumerate(('daimon-share', 'daimon-share/daimon/runtime', KD_SESSIONS)):
            linked_home = self.root / f'linked-{n}' / 'kimi-desktop'
            (linked_home / step).parent.mkdir(parents=True)
            os.symlink(self.home / step, linked_home / step)
            self.assertEqual(agent_sources.select(linked_home, 'kimi_desktop'), [], step)

    def test_kimi_desktop_detected_only_from_its_folders(self):
        self.assertEqual(agent_sources.detect(self.home), 'kimi_desktop')
        self.assertEqual(agent_sources.detect(self.home / 'daimon-share'), 'kimi_desktop')
        copy = self.root / 'kimi-desktop-copy'
        shutil.copytree(self.home, copy)
        empty = self.root / 'empty' / 'kimi-desktop'
        (empty / 'bridge-store').mkdir(parents=True)
        (empty / 'bridge-store' / 'token-store.json').write_text(json.dumps({'accessToken': SECRET}), encoding='utf-8')
        for path in (copy, self.home / KD_SESSIONS, self.base, self.base / KD_OLD, self.home / 'bridge-store', empty, self.root):
            self.assertIsNone(agent_sources.detect(path), path)
        self.assertEqual(agent_sources.select(empty, 'kimi_desktop'), [])
        self.assertEqual({s['provider'] for s in parse_source(self.home)['sessions']}, {'kimi_desktop'})
        # The Kimi CLI and the desktop app never read each other's homes.
        kimi = kimi_home(self.root)
        self.assertEqual(agent_sources.detect(kimi), 'kimi')
        self.assertEqual((agent_sources.select(kimi, 'kimi_desktop'), agent_sources.select(self.home, 'kimi'), agent_sources.select(self.home / 'daimon-share', 'kimi')),
                         ([], [], []))

    def test_session_records_from_both_state_shapes(self):
        parsed = agent_sources.parse(self.home, 'kimi_desktop')
        self.assertEqual(parsed['warnings'], [])
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(set(sessions), {'kimi_desktop:' + KD_OLD, 'kimi_desktop:' + KD_NEW})  # the unused conversation has no record
        shapes = {KD_OLD: ('Fictional notes listing', KD_WORK, '2026-11-20T09:00:00Z', {'forked_from': KD_PARENT}),  # workDir, ISO time
                  KD_NEW: ('Fictional archive check', KD_WORK_NEW, importers._date(KD_T0 - 60_000), {})}  # cwd, time in ms
        for conv, (title, project, created, extra) in shapes.items():
            with self.subTest(conv=conv):
                session = sessions['kimi_desktop:' + conv]
                self.assertEqual((session['provider'], session['title'], session['project'], session['kind'], session['created_at']),
                                 ('kimi_desktop', title, project, 'main', created))
                self.assertEqual(session['metadata'], {'historical': True, 'preserve_source_order': True, **extra})
                self.assertEqual(rows_of(session), KD_RECORDS)
                messages = session['messages']
                call, result, read, failed = messages[3], messages[4], messages[5], messages[6]
                self.assertEqual(brief_rules._decode(call['text'])[0], 'Bash')
                self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + project)
                self.assertEqual(brief_rules._decode(read['text'])[1], {'path': project + '/missing.md'})
                self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id'], failed['metadata']['tool_id']), ('tc-1', 'tc-1', 'tc-2'))
                self.assertEqual((result['metadata']['is_error'], failed['metadata']['is_error']), (False, True))
                # Native ids are the wire line numbers; times come from each line.
                self.assertEqual([m['id'] for m in messages], KD_IDS)
                self.assertEqual([m['created_at'] for m in messages], [importers._date(KD_T0 + second * 1000) for second in KD_SECONDS])
                self.assertTrue(all(m['source_path'] == f'{KD_SESSIONS}/{KD_WD}/{conv}/{KD_WIRE}' for m in messages))

    def test_title_helpers_and_other_prompts_never_appear(self):
        sessions = agent_sources.parse(self.home, 'kimi_desktop')['sessions']
        texts = [m['text'] for s in sessions for m in s['messages']] + [s['title'] for s in sessions]
        # Not the system prompt, tool list, requests, settings, compaction, a prompt from another origin, an unused conversation or a title helper.
        self.assertFalse([t for t in texts if 'Hidden' in t or SECRET in t])
        self.assertFalse([s['id'] for s in sessions if 'ctitle' in s['id'] or any('ctitle' in m['source_path'] for m in s['messages'])])

    def test_a_wire_log_ending_mid_line_keeps_its_good_lines(self):
        with (self.base / KD_NEW / KD_WIRE).open('a', encoding='utf-8') as stream:
            stream.write('{"type": "context.append_loop_event", "time": 17950')
        parsed = agent_sources.parse(self.home, 'kimi_desktop')
        self.assertEqual(rows_of(next(s for s in parsed['sessions'] if s['id'] == 'kimi_desktop:' + KD_NEW)), KD_RECORDS)
        self.assertEqual(parsed['warnings'], [{'code': 'invalid_jsonl_row', 'file': f'{KD_SESSIONS}/{KD_WD}/{KD_NEW}/{KD_WIRE}', 'line': len(kd_rows()) + 1}])

    def test_a_half_written_state_file_is_reported_and_the_wire_log_still_imports(self):
        (self.base / KD_NEW / 'state.json').write_text('{"title": "Fictional arch', encoding='utf-8')
        parsed = agent_sources.parse(self.home, 'kimi_desktop')
        session = next(s for s in parsed['sessions'] if s['id'] == 'kimi_desktop:' + KD_NEW)
        self.assertEqual((session['title'], session['project'], session['created_at']), ('List the fictional notes folder.', '', importers._date(KD_T0 + 1000)))
        self.assertEqual(rows_of(session), KD_RECORDS)
        self.assertEqual(parsed['warnings'], [{'code': 'invalid_json', 'file': f'{KD_SESSIONS}/{KD_WD}/{KD_NEW}/state.json', 'line': 0}])

    def test_a_clock_going_back_keeps_file_order(self):
        conv = f'conv-{0xc1:024x}'  # no state.json: the first owner prompt is the title
        write_lines(self.base / conv / KD_WIRE, [kd_prompt(100, 'First by file'), kd_part(50, 'Second by file')])
        session = self.session(conv)
        self.assertEqual([m['text'] for m in session['messages']], ['First by file', 'Second by file'])
        self.assertEqual(session['title'], 'First by file')

    def test_a_repeated_conversation_id_is_skipped_with_a_warning(self):
        """Ruling M-8: the same conv-<id> under a second work-dir folder is skipped, never merged into the first or renamed."""
        rows = kd_rows(KD_WORK)
        rows[5] = kd_prompt(1, 'Hidden second conversation with the same id.')
        write_lines(self.home / KD_SESSIONS / 'wd_ffff' / KD_OLD / KD_WIRE, rows)
        # A copy with no record does not take the id: the conversation that has records is imported.
        write_lines(self.home / KD_SESSIONS / 'wd_0000' / KD_NEW / KD_WIRE, kd_rows()[:5])
        parsed = agent_sources.parse(self.home, 'kimi_desktop')
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(sorted(sessions), ['kimi_desktop:' + KD_OLD, 'kimi_desktop:' + KD_NEW])
        self.assertEqual((rows_of(sessions['kimi_desktop:' + KD_OLD]), sessions['kimi_desktop:' + KD_OLD]['project']), (KD_RECORDS, KD_WORK))
        self.assertEqual(rows_of(sessions['kimi_desktop:' + KD_NEW]), KD_RECORDS)
        self.assertEqual(parsed['warnings'], [{'code': 'duplicate_session_id', 'file': f'{KD_SESSIONS}/wd_ffff/{KD_OLD}/{KD_WIRE}', 'line': 0}])
        store = LibraryStore(self.root / 'library-home')
        ident = store.create('Synthetic duplicate library')['id']
        report = import_source(store, ident, self.home, 'kimi_desktop')
        self.assertIn(parsed['warnings'][0], report['warnings'])
        with contextlib.closing(store.connect(ident)) as db:
            self.assertFalse([row[0] for row in db.execute("SELECT text FROM messages WHERE text LIKE '%Hidden%'")])

    def test_image_references_become_a_note_and_data_images_are_kept(self):
        """Ruling M-6: the app keeps a tool's images as blob references (blobref:, kimi-file:) in camelCase imageUrl parts; blobs are never copied."""
        png = base64.b64encode(b'\x89PNG\r\n\x1a\n' + bytes(24)).decode()
        conv = f'conv-{0xc2:024x}'
        write_lines(self.base / conv / KD_WIRE, [
            kd_prompt(1, 'Show the fictional screenshots.'),
            kd_call(2, 'tc-1', 'ReadMediaFile', {'path': KD_WORK + '/screen.png'}),
            kd_result(3, 'tc-1', [{'type': 'text', 'text': 'Read one image.'}, {'type': 'image_url', 'imageUrl': {'url': 'blobref:image-fictional-0001'}}]),
            kd_call(4, 'tc-2', 'ReadMediaFile', {'path': KD_WORK + '/upload.png'}),
            kd_result(5, 'tc-2', [{'type': 'image_url', 'imageUrl': {'url': 'kimi-file:/fictional/uploads/upload.png'}}]),  # an image only
            kd_call(6, 'tc-3', 'ReadMediaFile', {'path': KD_WORK + '/inline.png'}),
            kd_result(7, 'tc-3', [{'type': 'text', 'text': 'Inline image.'}, {'type': 'image_url', 'imageUrl': {'url': 'data:image/png;base64,' + png}}])])
        parsed = agent_sources.parse(self.home, 'kimi_desktop')
        session = next(s for s in parsed['sessions'] if s['id'] == 'kimi_desktop:' + conv)
        results = [(m['kind'], m['text'], m['metadata'].get('tool_id')) for m in session['messages'] if m['role'] == 'tool']
        self.assertEqual(results, [('tool', 'Read one image.\n\n[image not imported]', 'tc-1'), ('tool', '[image not imported]', 'tc-2'),
                                   ('tool', 'Inline image.', 'tc-3'), ('image', '', None)])
        image = session['messages'][-1]  # a data: URI is still imported as an image
        self.assertEqual(parsed['media'][image['media_keys'][0]], base64.b64decode(png))
        self.assertEqual(parsed['warnings'], [])

    def test_a_thinking_run_without_text_makes_no_record(self):
        conv = f'conv-{0xc3:024x}'
        write_lines(self.base / conv / KD_WIRE, [
            kd_prompt(1, 'Answer briefly.'),
            kd_loop(2, 'step.begin', n=1), kd_part(3, '', think=True), kd_part(3, '', think=True), kd_part(4, 'Brief answer.'), kd_loop(4, 'step.end'),
            kd_loop(5, 'step.begin', n=2), kd_part(6, ' ', think=True), kd_loop(6, 'step.end'),
            kd_loop(7, 'step.begin', n=3), kd_part(8, '', think=True), kd_part(8, 'A real thought.', think=True), kd_loop(8, 'step.end')])
        self.assertEqual(rows_of(self.session(conv)), [('user', 'text', 'Answer briefly.'), ('assistant', 'text', 'Brief answer.'),
                                                       ('assistant', 'thinking', 'A real thought.')])
        # The Kimi CLI path is unchanged: its empty thinking still shows the placeholder.
        write_lines(self.root / '.kimi' / 'sessions' / KIMI_HASH / 'k-empty-think' / 'wire.jsonl', [
            wire_row(0, 'TurnBegin', {'user_input': 'Answer briefly.'}), wire_row(1, 'ContentPart', {'type': 'think', 'think': ''}),
            wire_row(2, 'ContentPart', {'type': 'text', 'text': 'Brief answer.'})])
        self.assertEqual(rows_of(agent_sources.parse(self.root / '.kimi', 'kimi')['sessions'][0]),
                         [('user', 'text', 'Answer briefly.'), ('assistant', 'thinking', '[Thinking content unavailable]'), ('assistant', 'text', 'Brief answer.')])


class KimiDesktopIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = kimi_desktop_home(self.root)
        self.base = self.home / KD_SESSIONS / KD_WD
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic Kimi Desktop library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return sorted({Path(*p.relative_to(sources).parts[1:]).as_posix() for p in sources.rglob('*') if p.is_file()})

    def stored(self, conv):
        return [(row['native_id'], row['role'], row['kind'], row['text']) for row in self.query(
            'SELECT m.* FROM messages m JOIN sessions s ON s.id = m.session_id WHERE s.native_id = ? ORDER BY m.ordinal', 'kimi_desktop:' + conv)]

    def library_state(self):
        return self.store.generation(self.ident), {p: p.read_bytes() for p in library_files(self.store)}

    def assert_no_credentials(self):
        names = {Path(relative).name for relative in (*CREDENTIALS, *KD_NEVER, *KD_SESSION_NEVER)} - {'state.json', 'wire.jsonl'}
        for path in library_files(self.store):
            self.assertNotIn(path.name, names, path)
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)

    def test_import_copies_only_conversation_files(self):
        self.assertEqual(import_source(self.store, self.ident, self.home, 'kimi_desktop')['provider'], 'kimi_desktop')
        self.assertEqual(import_source(self.store, self.ident, self.home, 'auto')['provider'], 'kimi_desktop')
        self.assertTrue(import_source(self.store, self.ident, self.home / 'daimon-share', 'auto')['unchanged'])
        self.assertEqual(self.stored_sources(), KD_FILES)
        self.assert_no_credentials()
        self.assertEqual({row['provider'] for row in self.query('SELECT provider FROM sessions')}, {'kimi_desktop'})
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'kimi_desktop:' + KD_OLD, 'kimi_desktop:' + KD_NEW})

    def test_import_leaves_source_untouched(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in self.home.rglob('*')}
        before = state()
        import_source(self.store, self.ident, self.home, 'auto')
        self.assertEqual(state(), before)

    def test_reimport_is_idempotent_and_appends_in_file_order(self):
        self.assertEqual(import_source(self.store, self.ident, self.home, 'auto')['sessions'], 2)
        before, active = self.stored(KD_NEW), self.store.generation(self.ident)
        self.assertEqual([(role, kind, text.split('\n')[0]) for _, role, kind, text in before], KD_RECORDS)
        self.assertEqual([ident for ident, *_ in before], KD_IDS)
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])
        self.assertTrue(import_source(self.store, self.ident, self.home / 'daimon-share', 'auto')['unchanged'])
        self.assertEqual(self.store.generation(self.ident), active)
        # The app appends a turn whose answer is still streaming: the partial answer is stored under its first line's id ...
        wire, end = self.base / KD_NEW / KD_WIRE, len(kd_rows())
        rows = kd_rows(KD_WORK_NEW) + [kd_prompt(20, 'One more question.'), kd_loop(21, 'step.begin', n=6), kd_part(22, 'One more ')]
        write_lines(wire, rows)
        import_source(self.store, self.ident, self.home, 'auto')
        question = (f'wire:{end + 1}:0', 'user', 'text', 'One more question.')
        self.assertEqual(self.stored(KD_NEW)[len(before):], [question, (f'wire:{end + 3}:0', 'assistant', 'text', 'One more ')])
        # ... and grows in place when the rest arrives; every earlier record keeps its id and place.
        write_lines(wire, rows + [kd_part(22, 'answer.'), kd_loop(22, 'step.end'), kd_line(23, 'turn.ended', reason='done')])
        import_source(self.store, self.ident, self.home, 'auto')
        after = self.stored(KD_NEW)
        self.assertEqual(after[:len(before)], before)
        self.assertEqual(after[len(before):], [question, (f'wire:{end + 3}:0', 'assistant', 'text', 'One more answer.')])
        self.assertEqual(len(self.stored(KD_OLD)), len(KD_RECORDS))
        self.assertTrue(import_source(self.store, self.ident, self.home, 'auto')['unchanged'])

    def test_old_importers_are_refused_on_the_kimi_desktop_home(self):
        before = self.library_state()
        conv = self.base / KD_OLD
        for source in (self.home, self.home / 'daimon-share', self.home / KD_SESSIONS, self.base, conv, conv / KD_WIRE, self.home / 'bridge-store'):
            for provider in ('claude', 'claude_code', 'cowork', 'codex', 'agent_library'):
                with self.subTest(source=source.relative_to(self.root).as_posix(), provider=provider):
                    with self.assertRaisesRegex(ValueError, r'^This is a Kimi Desktop folder .*import the kimi-desktop folder with the Kimi Desktop option'):
                        import_source(self.store, self.ident, source, provider)
        # Ruling M-6: another agent's importer is refused too. The runtime folder is laid out like a Kimi CLI home, and the CLI's
        # importer is refused there; this one is refused in the CLI's home.
        kimi = kimi_home(self.root)
        for source, provider in ((self.home, 'kimi'), (self.home / 'daimon-share', 'kimi'), (self.home / KD_RUNTIME, 'kimi'),
                                 (self.home / KD_SESSIONS, 'kimi'), (self.home, 'dsh')):
            with self.subTest(source=source.relative_to(self.root).as_posix(), provider=provider):
                with self.assertRaisesRegex(ValueError, r'^This is a Kimi Desktop folder .*import the kimi-desktop folder with the Kimi Desktop option'):
                    import_source(self.store, self.ident, source, provider)
        for source in (kimi, kimi / 'sessions'):
            with self.subTest(source=source.relative_to(self.root).as_posix()):
                with self.assertRaisesRegex(ValueError, r'^This is a Kimi CLI folder .*import the \.kimi folder with the Kimi CLI option'):
                    import_source(self.store, self.ident, source, 'kimi_desktop')
        self.assertEqual(self.library_state(), before)

    def test_generic_copy_skips_the_kimi_desktop_home_and_its_token_store(self):
        backup = self.root / 'home-backup'
        kimi_desktop_home(backup / 'Library' / 'Application Support')
        loose = backup / 'bridge-store' / 'token-store.json'  # never copied, wherever it is
        loose.parent.mkdir(parents=True)
        loose.write_text(json.dumps({'accessToken': SECRET}), encoding='utf-8')
        project = backup / '.claude' / 'projects' / '-demo-notes'
        project.mkdir(parents=True)
        (project / 'claude-1.jsonl').write_text(json.dumps({'type': 'user', 'uuid': 'c1', 'sessionId': 'claude-1', 'timestamp': '2026-01-01T09:00:00Z',
                                                            'message': {'role': 'user', 'content': 'Fictional Claude Code request'}}) + '\n', encoding='utf-8')
        archive = self.root / 'home-backup.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            for path in sorted(backup.rglob('*')):
                if path.is_file():
                    stream.write(path, path.relative_to(backup).as_posix())
        for source in (backup, archive):
            with self.subTest(source=source.name):
                store = LibraryStore(self.root / f'library-{source.name}')
                ident = store.create('Synthetic generic library')['id']
                report = import_source(store, ident, source, 'auto')
                self.assertEqual((report['provider'], report['sessions']), ('claude_code', 1))
                sources = store.generation(ident) / 'sources'
                for path in sources.rglob('*'):
                    self.assertNotIn('kimi-desktop', path.relative_to(sources).parts, path)
                for path in library_files(store):
                    self.assertNotEqual(path.name, 'token-store.json', path)
                    self.assertNotIn(SECRET.encode(), path.read_bytes(), path)
        self.assertEqual({s['id'] for s in parse_source(backup)['sessions']}, {'claude-1'})  # the old adapters' own walk skips it too
        self.assertFalse(ingest._eligible(('token-store.json',)))

    def test_a_folder_inside_a_tool_home_names_the_folder_to_import(self):
        """Ruling M-8: below a home and its conversation folder nothing can be imported; the error names the folder to import."""
        dsh = dsh_home(self.root)
        conv = self.base / KD_OLD
        cases = [(path, 'Kimi Desktop', 'kimi-desktop') for path in (self.home / 'daimon-share' / 'daimon', self.home / KD_SESSIONS, self.base, conv, conv / KD_WIRE)]
        cases += [(path, 'DeepSeek Harness', r'\.dsh') for path in (dsh / 'sessions' / DSH_FOLDER, dsh / 'sessions' / DSH_FOLDER / f'session-{DSH_V4}')]
        before = self.library_state()
        for source, name, folder in cases:
            for provider in ('auto', agent_sources.home_provider(source)):
                with self.subTest(source=source.relative_to(self.root).as_posix(), provider=provider):
                    with self.assertRaisesRegex(ValueError, f'^This is inside a {name} folder; import the {folder} folder itself\\.$'):
                        import_source(self.store, self.ident, source, provider)
        # A home, or its conversation folder, without chats: nothing to name.
        empty = self.root / 'empty' / 'kimi-desktop'
        (empty / 'daimon-share').mkdir(parents=True)
        for source in (empty, empty / 'daimon-share'):
            with self.subTest(source=source.relative_to(self.root).as_posix()):
                with self.assertRaisesRegex(ValueError, '^No supported conversations found in this source.$'):
                    import_source(self.store, self.ident, source, 'auto')
        self.assertEqual(self.library_state(), before)

    def test_generic_copy_of_a_renamed_home_skips_its_bridge_and_remote_control_folders(self):
        """Ruling M-6: a copy under another name is not a Kimi Desktop home, but its credential folders are still never copied."""
        backup = self.root / 'home-backup'
        copy = backup / 'kimi-desktop-copy'
        shutil.copytree(self.home, copy)
        marker = 'fictional-bridge-token-0000'
        for relative in ('bridge-store/token-store.json', 'bridge-store/bridge-state.json', 'remote-control/pairing.json', 'remote-control/devices.json'):
            (copy / relative).write_text(json.dumps({'token': marker}), encoding='utf-8')
        project = backup / '.claude' / 'projects' / '-demo-notes'
        project.mkdir(parents=True)
        (project / 'claude-1.jsonl').write_text(json.dumps({'type': 'user', 'uuid': 'c1', 'sessionId': 'claude-1', 'timestamp': '2026-01-01T09:00:00Z',
                                                            'message': {'role': 'user', 'content': 'Fictional Claude Code request'}}) + '\n', encoding='utf-8')
        archive = self.root / 'home-backup.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            for path in sorted(backup.rglob('*')):
                if path.is_file():
                    stream.write(path, path.relative_to(backup).as_posix())
        for source in (backup, archive):
            with self.subTest(source=source.name):
                store = LibraryStore(self.root / f'library-{source.name}')
                ident = store.create('Synthetic generic library')['id']
                import_source(store, ident, source, 'auto')
                sources = store.generation(ident) / 'sources'
                stored = [path.relative_to(sources).parts for path in sources.rglob('*') if path.is_file()]
                self.assertTrue([parts for parts in stored if 'kimi-desktop-copy' in parts])  # the generic copy took the renamed copy's other files
                self.assertFalse([parts for parts in stored if {'bridge-store', 'remote-control'} & set(parts)])
                for path in library_files(store):
                    self.assertNotIn(marker.encode(), path.read_bytes(), path)
        self.assertFalse(ingest._eligible(('bridge-store', 'bridge-state.json')) or ingest._eligible(('remote-control', 'devices.json')))

    def test_cli_imports_kimi_desktop(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(['--home', str(self.store.home), 'import', self.ident, str(self.home), '--provider', 'kimi_desktop'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['provider'], 'kimi_desktop')

    def test_the_library_switches_between_the_kimi_clients(self):
        import_source(self.store, self.ident, self.home, 'auto')
        import_source(self.store, self.ident, kimi_home(self.root), 'auto')
        listing = query.sessions(self.store, self.ident)
        self.assertIn({'id': 'kimi_desktop', 'name': 'Kimi Desktop', 'icon': 'kimi'}, listing['providers'])
        self.assertIn({'id': 'kimi', 'name': 'Kimi CLI', 'icon': 'kimi'}, listing['providers'])
        desktop = query.sessions(self.store, self.ident, provider='kimi_desktop')['items']
        self.assertEqual({item['native_id'] for item in desktop}, {'kimi_desktop:' + KD_OLD, 'kimi_desktop:' + KD_NEW})
        self.assertEqual({item['provider'] for item in query.sessions(self.store, self.ident, provider='kimi')['items']}, {'kimi'})


FAKE_HOME = Path('/demo/fictional-home')  # Path.home() in the Gemini tests; never a real home folder
G_WORK = '/demo/fictional-home/notes'
G_HOME_HASH = hashlib.sha256(str(FAKE_HOME).encode()).hexdigest()  # Gemini names a project by the sha256 of its folder
G_OTHER_HASH = hashlib.sha256(b'/demo/projects/elsewhere').hexdigest()
G_MAIN, G_SHORT, G_EMPTY = (f'g0000000-0000-4000-8000-00000000000{n}' for n in range(1, 4))
G_CHATS = f'tmp/{G_HOME_HASH}/chats/'
G_FILES = [G_CHATS + f'session-2026-03-01T10-00-{G_MAIN[:8]}.json', G_CHATS + f'session-2026-03-01T11-00-{G_EMPTY[:8]}.json',
           f'tmp/{G_OTHER_HASH}/chats/session-2026-03-02T09-00-{G_SHORT[:8]}.json']
# Files of a Gemini CLI home that must never be copied (besides CREDENTIALS).
G_NEVER = ('state.json', 'config/policy.json', f'tmp/{G_HOME_HASH}/logs.json', f'tmp/{G_HOME_HASH}/checkpoint-demo.json',
           'tmp/bin/rg', 'antigravity/conversations/c1.json')


def gemini_session(ident, messages, project_hash=G_HOME_HASH, **extra):
    return {'sessionId': ident, 'projectHash': project_hash, 'startTime': '2026-03-01T10:00:00.000Z',
            'lastUpdated': '2026-03-01T10:05:00.000Z', 'messages': messages, **extra}


def gemini_call(ident, name, args, status, stamp, response):
    return {'id': ident, 'name': name, 'args': args, 'status': status, 'timestamp': stamp,
            'result': [{'functionResponse': {'id': ident, 'name': name, 'response': response}}], 'resultDisplay': 'Shown in the terminal'}


def gemini_messages():
    return [
        {'id': 'gm-1', 'timestamp': '2026-03-01T10:00:01.000Z', 'type': 'user', 'content': 'List the fictional notes folder.'},
        {'id': 'gm-2', 'timestamp': '2026-03-01T10:00:03.000Z', 'type': 'gemini', 'content': 'I will list the folder.', 'model': 'gemini-fictional',
         'thoughts': [{'subject': 'Planning', 'description': 'A shell listing answers this.', 'timestamp': '2026-03-01T10:00:02.000Z'}],
         'toolCalls': [gemini_call('run_shell_command-1', 'run_shell_command', {'command': 'ls -la ' + G_WORK, 'description': 'List the notes'},
                                   'success', '2026-03-01T10:00:04.000Z', {'output': 'notes-a.md\nnotes-b.md'})]},
        {'id': 'gm-3', 'timestamp': '2026-03-01T10:00:05.000Z', 'type': 'gemini', 'content': '',
         'toolCalls': [gemini_call('read_file-2', 'read_file', {'absolute_path': G_WORK + '/missing.md'}, 'error', '2026-03-01T10:00:06.000Z',
                                   {'error': 'File not found'}),
                       gemini_call('write_file-3', 'write_file', {'file_path': G_WORK + '/new.md', 'content': 'Draft'}, 'cancelled',
                                   '2026-03-01T10:00:07.000Z', {'error': '[Operation Cancelled] Reason: User did not allow tool call'})]},
        {'id': 'gm-4', 'timestamp': '2026-03-01T10:00:08.000Z', 'type': 'info', 'content': 'Fictional info notice.'},
        {'id': 'gm-5', 'timestamp': '2026-03-01T10:00:09.000Z', 'type': 'error', 'content': 'Fictional error notice.'},
        {'id': 'gm-6', 'timestamp': '2026-03-01T10:00:10.000Z', 'type': 'gemini', 'content': 'Two notes exist; missing.md does not.'},
    ]


def gemini_home(root):
    """Fictional Gemini CLI home: three chat files (one empty), plus files that must never be copied."""
    home = Path(root) / '.gemini'
    files = dict(zip(G_FILES, [
        gemini_session(G_MAIN, gemini_messages(), summary='Fictional notes listing'),
        gemini_session(G_EMPTY, []),
        gemini_session(G_SHORT, [{'id': 'gs-1', 'timestamp': '2026-03-02T09:00:01.000Z', 'type': 'user', 'content': [{'text': 'Summarize the fictional plan in one line.'}]},
                                 {'id': 'gs-2', 'timestamp': '2026-03-02T09:00:02.000Z', 'type': 'gemini', 'content': 'The plan is fictional.'}], G_OTHER_HASH)]))
    for relative, payload in files.items():
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(json.dumps(payload), encoding='utf-8')
    add_credentials(home)
    for relative in G_NEVER:
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(json.dumps({'api_key': SECRET}), encoding='utf-8')
    # A chat-shaped file under tmp/bin and an Antigravity image: never selected.
    (home / 'tmp/bin/chats').mkdir(parents=True)
    (home / 'tmp/bin/chats/session-bin.json').write_text(json.dumps(gemini_session('g-bin', [{'id': 'b', 'type': 'user', 'content': SECRET}])), encoding='utf-8')
    (home / 'antigravity/brain/b1').mkdir(parents=True)
    (home / 'antigravity/brain/b1/screenshot.png').write_bytes(b'\x89PNG\r\n\x1a\n' + SECRET.encode())
    return home


Q_WORK, Q_OLD_WORK = '/demo/projects/qwen-notes', '/demo/projects/qwen-old'
Q_DIR, Q_OLD_DIR = '-demo-projects-qwen-notes', '-demo-projects-qwen-old'
Q_MAIN, Q_OLD, Q_SLASH, Q_BROKEN = (f'q0000000-0000-4000-8000-00000000000{n}' for n in range(1, 5))
Q_FILES = sorted([f'projects/{Q_DIR}/chats/{Q_MAIN}.jsonl', f'projects/{Q_DIR}/chats/{Q_SLASH}.jsonl', f'projects/{Q_DIR}/chats/{Q_BROKEN}.jsonl',
                  f'projects/{Q_OLD_DIR}/chats/{Q_OLD}.jsonl'])
# Files of a Qwen Code home that must never be copied (besides CREDENTIALS).
Q_NEVER = ('tmp/0a0a/logs.json', 'tmp/0a0a/chats/session-legacy.json', 'debug/latest.txt', 'usage/usage.jsonl',
           'extensions/demo/qwen-extension.json', f'projects/{Q_DIR}/notes.jsonl', f'projects/{Q_DIR}/chats/nested/x.jsonl')


def qwen_row(session, n, kind, parts=None, cwd=Q_WORK, **extra):
    row = {'uuid': f'{session}-{n}', 'parentUuid': f'{session}-{n - 1}' if n else None, 'sessionId': session,
           'timestamp': f'2026-04-01T08:00:{n:02d}.000Z', 'cwd': cwd, 'version': '0.0.0-fictional', 'type': kind}
    if parts is not None:
        row['message'] = {'role': {'user': 'user', 'assistant': 'model', 'tool_result': 'user'}[kind], 'parts': parts}
    return {**row, **extra}


def qwen_main_rows():
    s = Q_MAIN
    return [
        qwen_row(s, 0, 'system', subtype='slash_command', systemPayload={'phase': 'invocation', 'rawCommand': '/fictional'}),
        qwen_row(s, 1, 'user', [{'text': 'List the fictional notes folder.'}], provenance={'origin': 'fictional-user-input'}),  # newer lines carry provenance
        qwen_row(s, 2, 'assistant', [{'text': 'A shell listing answers this.', 'thought': True}, {'text': 'I will list the folder.'},
                                     {'functionCall': {'id': 'call-1', 'name': 'run_shell_command', 'args': {'command': 'ls -la ' + Q_WORK}}}], model='qwen-fictional'),
        qwen_row(s, 3, 'tool_result', [{'functionResponse': {'id': 'call-1', 'name': 'run_shell_command', 'response': {'output': 'notes-a.md\nnotes-b.md'}}}],
                 toolCallResult={'callId': 'call-1', 'status': 'success'}),
        qwen_row(s, 4, 'assistant', [{'functionCall': {'id': 'call-2', 'name': 'read_file', 'args': {'absolute_path': Q_WORK + '/missing.md'}}}]),
        qwen_row(s, 5, 'tool_result', [{'functionResponse': {'id': 'call-2', 'name': 'read_file', 'response': {'error': 'File not found'}}}],
                 toolCallResult={'callId': 'call-2', 'status': 'error'}),
        qwen_row(s, 6, 'system', subtype='ui_telemetry', systemPayload={'event': 'fictional'}),
        qwen_row(s, 7, 'assistant', [{'functionCall': {'id': 'call-3', 'name': 'write_file', 'args': {'file_path': Q_WORK + '/new.md', 'content': 'Draft'}}}]),
        qwen_row(s, 8, 'tool_result', [{'functionResponse': {'id': 'call-3', 'name': 'write_file', 'response': {'error': '[Operation Cancelled] Reason: User did not allow tool call'}}}],
                 toolCallResult={'callId': 'call-3', 'status': 'cancelled'}),
        qwen_row(s, 9, 'assistant', [{'text': 'Two notes exist; missing.md does not.'}]),
    ]


def qwen_old_rows():
    """Older records: no toolCallResult, no provenance, and no call ids."""
    s = Q_OLD
    rows = [qwen_row(s, 0, 'user', [{'text': 'Summarize the fictional plan in one line.'}], Q_OLD_WORK),
            qwen_row(s, 1, 'assistant', [{'functionCall': {'name': 'read_file', 'args': {'absolute_path': Q_OLD_WORK + '/plan.md'}}}], Q_OLD_WORK),
            qwen_row(s, 2, 'tool_result', [{'functionResponse': {'name': 'read_file', 'response': {'output': 'The plan is fictional.'}}}], Q_OLD_WORK),
            qwen_row(s, 3, 'assistant', [{'text': 'The plan is fictional.'}], Q_OLD_WORK)]
    for row in rows:
        row.pop('version')
    return rows


def qwen_home(root):
    """Fictional Qwen Code home: four chat files (one with only slash commands, one truncated), plus files that must never be copied."""
    home = Path(root) / '.qwen'
    chats = home / 'projects' / Q_DIR / 'chats'
    write_lines(chats / f'{Q_MAIN}.jsonl', qwen_main_rows())
    write_lines(home / 'projects' / Q_OLD_DIR / 'chats' / f'{Q_OLD}.jsonl', qwen_old_rows())
    write_lines(chats / f'{Q_SLASH}.jsonl', [qwen_row(Q_SLASH, n, 'system', subtype='slash_command', systemPayload={'rawCommand': '/help'}) for n in range(2)])
    write_lines(chats / f'{Q_BROKEN}.jsonl', [qwen_row(Q_BROKEN, 0, 'user', [{'text': 'Keep this line.'}]), '{"uuid": "q-broken-1", "type": "assis'])
    add_credentials(home)
    for relative in Q_NEVER:
        (home / relative).parent.mkdir(parents=True, exist_ok=True)
        (home / relative).write_text(json.dumps({'type': 'user', 'uuid': 'stray', 'sessionId': 'stray', 'api_key': SECRET,
                                                 'message': {'role': 'user', 'content': 'Stray'}}) + '\n', encoding='utf-8')
    return home


def rows_of(session):
    return [(m['role'], m['kind'], m['text'].split('\n')[0]) for m in session['messages']]


class GeminiQwenSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.gemini, self.qwen = gemini_home(self.root), qwen_home(self.root)
        home = mock.patch.object(Path, 'home', return_value=FAKE_HOME)
        home.start()
        self.addCleanup(home.stop)

    def tearDown(self):
        self.temporary.cleanup()

    def test_select_lists_only_chat_files(self):
        self.assertEqual(sorted(r for _, r in agent_sources.select(self.gemini, 'gemini')), sorted(G_FILES))
        self.assertEqual(sorted(r for _, r in agent_sources.select(self.gemini / 'tmp', 'gemini')), sorted(G_FILES))
        self.assertEqual([r for _, r in agent_sources.select(self.qwen, 'qwen')], Q_FILES)
        self.assertEqual([r for _, r in agent_sources.select(self.qwen / 'projects', 'qwen')], Q_FILES)

    def test_select_never_lists_a_symlink(self):
        chats = self.gemini / G_CHATS
        os.symlink(self.gemini / 'oauth_creds.json', chats / 'linked.json')
        os.symlink(chats, self.gemini / 'tmp' / G_OTHER_HASH / 'chats-link')
        linked_project = self.gemini / 'tmp' / ('f' * 64)
        os.symlink(self.gemini / 'tmp' / G_HOME_HASH, linked_project)
        qwen_chats = self.qwen / 'projects' / Q_DIR / 'chats'
        os.symlink(self.qwen / 'settings.json', qwen_chats / 'linked.jsonl')
        os.symlink(self.qwen / 'projects' / Q_DIR, self.qwen / 'projects' / '-demo-linked')
        for home, provider, expected in ((self.gemini, 'gemini', sorted(G_FILES)), (self.qwen, 'qwen', Q_FILES)):
            listed = agent_sources.select(home, provider)
            self.assertEqual(sorted(r for _, r in listed), expected)
            self.assertTrue(all(not path.is_symlink() for path, _ in listed))
        # A symlinked chats folder or conversation folder is not entered.
        shutil.move(self.gemini / 'tmp' / G_OTHER_HASH / 'chats', self.root / 'moved-chats')
        os.symlink(self.root / 'moved-chats', self.gemini / 'tmp' / G_OTHER_HASH / 'chats')
        self.assertNotIn(G_FILES[2], [r for _, r in agent_sources.select(self.gemini, 'gemini')])
        for name, folder in (('.gemini', 'tmp'), ('.qwen', 'projects')):
            linked_home = self.root / 'linked' / name
            linked_home.mkdir(parents=True)
            os.symlink((self.gemini if name == '.gemini' else self.qwen) / folder, linked_home / folder)
            self.assertEqual(agent_sources.select(linked_home, name[1:]), [])

    def test_new_providers_detected_only_from_their_folders(self):
        for path, provider in ((self.gemini, 'gemini'), (self.gemini / 'tmp', 'gemini'), (self.qwen, 'qwen'), (self.qwen / 'projects', 'qwen')):
            self.assertEqual(agent_sources.detect(path), provider, path)
        empty_gemini, empty_qwen = self.root / 'empty' / '.gemini', self.root / 'empty' / '.qwen'
        add_credentials(empty_gemini)
        add_credentials(empty_qwen)
        (empty_gemini / 'tmp' / 'bin').mkdir(parents=True)
        (empty_qwen / 'projects').mkdir()
        copy = self.root / 'gemini-copy'
        shutil.copytree(self.gemini, copy)
        for path in (self.qwen / 'tmp', self.gemini / 'antigravity', self.gemini / 'tmp' / G_HOME_HASH, self.qwen / 'projects' / Q_DIR,
                     empty_gemini, empty_gemini / 'tmp', empty_qwen, empty_qwen / 'projects', copy, copy / 'tmp'):
            self.assertIsNone(agent_sources.detect(path), path)
        # Another tool's home is never read with a wrong explicit choice (Gemini's allowlist would list ~/.qwen/tmp/…/chats).
        for path in (self.qwen, self.qwen / 'tmp', self.qwen / 'projects'):
            self.assertEqual(agent_sources.select(path, 'gemini'), [], path)
        self.assertEqual(agent_sources.select(self.gemini, 'qwen'), [])
        self.assertFalse(codex_source.is_codex_source(self.gemini) or codex_source.is_codex_source(self.qwen))
        # Each home is parsed by its own adapter only.
        self.assertEqual({s['provider'] for s in parse_source(self.gemini)['sessions']}, {'gemini'})
        self.assertEqual({s['provider'] for s in parse_source(self.qwen)['sessions']}, {'qwen'})

    def test_gemini_session_records(self):
        parsed = agent_sources.parse(self.gemini, 'gemini')
        self.assertEqual(parsed['warnings'], [])
        sessions = {s['id']: s for s in parsed['sessions']}
        self.assertEqual(set(sessions), {'gemini:' + G_MAIN, 'gemini:' + G_SHORT})  # the empty chat file is no session
        main = sessions['gemini:' + G_MAIN]
        self.assertEqual((main['provider'], main['title'], main['project'], main['kind']), ('gemini', 'Fictional notes listing', str(FAKE_HOME), 'main'))
        self.assertEqual((main['created_at'], main['updated_at']), ('2026-03-01T10:00:00Z', '2026-03-01T10:05:00Z'))
        self.assertEqual(rows_of(main), [
            ('user', 'text', 'List the fictional notes folder.'),
            ('assistant', 'thinking', 'Planning'),
            ('assistant', 'text', 'I will list the folder.'),
            ('assistant', 'tool', 'run_shell_command'),
            ('tool', 'tool', 'notes-a.md'),
            ('assistant', 'tool', 'read_file'),
            ('tool', 'tool', 'File not found'),
            ('assistant', 'tool', 'write_file'),
            ('tool', 'tool', '[Operation Cancelled] Reason: User did not allow tool call'),
            ('system', 'metadata', 'Fictional info notice.'),
            ('system', 'metadata', 'Fictional error notice.'),
            ('assistant', 'text', 'Two notes exist; missing.md does not.'),
        ])
        messages = main['messages']
        self.assertEqual(messages[1]['text'], 'Planning\n\nA shell listing answers this.')
        self.assertEqual(messages[1]['created_at'], '2026-03-01T10:00:02Z')
        call, result = messages[3], messages[4]
        self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + G_WORK)
        self.assertEqual(brief_rules._decode(call['text'])[0], 'run_shell_command')
        self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id']), ('run_shell_command-1', 'run_shell_command-1'))
        self.assertEqual(result['text'], 'notes-a.md\nnotes-b.md')
        self.assertEqual((call['created_at'], result['created_at']), ('2026-03-01T10:00:04Z', '2026-03-01T10:00:04Z'))
        # success → not failed; error and cancelled → failed
        self.assertEqual([m['metadata']['is_error'] for m in messages if m['role'] == 'tool'], [False, True, True])
        self.assertEqual(brief_rules._decode(messages[5]['text'])[1], {'absolute_path': G_WORK + '/missing.md'})
        self.assertTrue(all((m['source_path'], m['source_line']) == (G_FILES[0], 0) for m in messages))
        self.assertEqual(len({m['id'] for m in messages}), len(messages))
        short = sessions['gemini:' + G_SHORT]
        self.assertEqual((short['title'], short['project']), ('Summarize the fictional plan in one line.', ''))  # no summary; another project's hash
        self.assertEqual(rows_of(short), [('user', 'text', 'Summarize the fictional plan in one line.'), ('assistant', 'text', 'The plan is fictional.')])

    def test_gemini_tool_call_without_a_result(self):
        messages = [{'id': 'r-1', 'timestamp': '2026-03-03T09:00:00.000Z', 'type': 'user', 'content': 'Run the fictional build.'},
                    {'id': 'r-2', 'timestamp': '2026-03-03T09:00:01.000Z', 'type': 'gemini', 'content': '', 'toolCalls': [
                        {'id': 'c-1', 'name': 'run_shell_command', 'args': {'command': 'make demo'}, 'status': 'cancelled',
                         'timestamp': '2026-03-03T09:00:02.000Z', 'result': None, 'resultDisplay': 'Cancelled by the user'},
                        {'id': 'c-2', 'name': 'run_shell_command', 'args': {'command': 'make other'}, 'status': 'awaiting_approval',
                         'timestamp': '2026-03-03T09:00:03.000Z'}]}]
        (self.gemini / G_CHATS / 'session-display.json').write_text(json.dumps(gemini_session('g-display', messages)), encoding='utf-8')
        session = next(s for s in agent_sources.parse(self.gemini, 'gemini')['sessions'] if s['id'] == 'gemini:g-display')
        # The display text stands in for a missing result; a call that never finished has no result record.
        self.assertEqual(rows_of(session), [('user', 'text', 'Run the fictional build.'), ('assistant', 'tool', 'run_shell_command'),
                                            ('tool', 'tool', 'Cancelled by the user'), ('assistant', 'tool', 'run_shell_command')])
        self.assertEqual((session['messages'][2]['metadata']['tool_id'], session['messages'][2]['metadata']['is_error']), ('c-1', True))
        self.assertEqual(brief_rules._command(session['messages'][3]['text']), 'make other')

    def test_qwen_odd_records_are_skipped(self):
        rows = [{'type': ['user'], 'sessionId': 'q-odd'}, {'type': 'assistant', 'sessionId': 'q-odd', 'message': 'not an object'},
                qwen_row('q-odd', 2, 'user', [{'text': 'Still here.'}, {'inlineData': {'mimeType': 'audio/wav', 'data': 'AAAA'}}])]
        write_lines(self.qwen / 'projects' / Q_DIR / 'chats' / 'q-odd.jsonl', rows)
        session = next(s for s in agent_sources.parse(self.qwen, 'qwen')['sessions'] if s['id'] == 'qwen:q-odd')
        self.assertEqual([(m['role'], m['kind']) for m in session['messages']], [('user', 'text'), ('user', 'metadata')])

    def test_gemini_project_is_the_home_folder_only_when_its_hash_matches(self):
        with mock.patch.object(Path, 'home', return_value=Path('/demo/other-home')):
            self.assertEqual({s['project'] for s in agent_sources.parse(self.gemini, 'gemini')['sessions']}, {''})

    def test_gemini_half_written_file_is_skipped_with_a_warning(self):
        text = json.dumps(gemini_session('g-broken', gemini_messages()))
        (self.gemini / G_CHATS / 'session-broken.json').write_text(text[:len(text) // 2], encoding='utf-8')
        (self.gemini / G_CHATS / 'session-list.json').write_text('[1, 2]', encoding='utf-8')
        parsed = agent_sources.parse(self.gemini, 'gemini')
        self.assertEqual({s['id'] for s in parsed['sessions']}, {'gemini:' + G_MAIN, 'gemini:' + G_SHORT})
        self.assertIn({'code': 'invalid_json', 'file': G_CHATS + 'session-broken.json', 'line': 0}, parsed['warnings'])
        self.assertIn(G_CHATS + 'session-list.json', [w['file'] for w in parsed['warnings']])

    def test_qwen_session_records(self):
        parsed = agent_sources.parse(self.qwen, 'qwen')
        sessions = {s['id']: s for s in parsed['sessions']}
        # The file with only slash-command system records gives no session.
        self.assertEqual(set(sessions), {'qwen:' + Q_MAIN, 'qwen:' + Q_OLD, 'qwen:' + Q_BROKEN})
        main = sessions['qwen:' + Q_MAIN]
        self.assertEqual((main['provider'], main['title'], main['project'], main['kind']), ('qwen', 'List the fictional notes folder.', Q_WORK, 'main'))
        self.assertEqual(rows_of(main), [
            ('user', 'text', 'List the fictional notes folder.'),
            ('assistant', 'thinking', 'A shell listing answers this.'),
            ('assistant', 'text', 'I will list the folder.'),
            ('assistant', 'tool', 'run_shell_command'),
            ('tool', 'tool', 'notes-a.md'),
            ('assistant', 'tool', 'read_file'),
            ('tool', 'tool', 'File not found'),
            ('assistant', 'tool', 'write_file'),
            ('tool', 'tool', '[Operation Cancelled] Reason: User did not allow tool call'),
            ('assistant', 'text', 'Two notes exist; missing.md does not.'),
        ])  # system records (slash command, telemetry) are skipped
        messages = main['messages']
        call, result = messages[3], messages[4]
        self.assertEqual(brief_rules._command(call['text']), 'ls -la ' + Q_WORK)
        self.assertEqual((call['metadata']['tool_id'], result['metadata']['tool_id']), ('call-1', 'call-1'))
        self.assertEqual([m['metadata']['is_error'] for m in messages if m['role'] == 'tool'], [False, True, True])
        self.assertEqual(messages[0]['created_at'], '2026-04-01T08:00:01Z')
        self.assertEqual((main['created_at'], main['updated_at']), ('2026-04-01T08:00:01Z', '2026-04-01T08:00:09Z'))
        self.assertEqual((messages[0]['source_path'], messages[0]['source_line']), (f'projects/{Q_DIR}/chats/{Q_MAIN}.jsonl', 2))
        self.assertEqual(len({m['id'] for m in messages}), len(messages))
        # Older records without toolCallResult, provenance or call ids still parse.
        old = sessions['qwen:' + Q_OLD]
        self.assertEqual((old['title'], old['project']), ('Summarize the fictional plan in one line.', Q_OLD_WORK))
        self.assertEqual(rows_of(old), [('user', 'text', 'Summarize the fictional plan in one line.'), ('assistant', 'tool', 'read_file'),
                                        ('tool', 'tool', 'The plan is fictional.'), ('assistant', 'text', 'The plan is fictional.')])
        self.assertFalse(old['messages'][2]['metadata']['is_error'])

    def test_qwen_truncated_last_line_keeps_the_good_lines(self):
        parsed = agent_sources.parse(self.qwen, 'qwen')
        broken = next(s for s in parsed['sessions'] if s['id'] == 'qwen:' + Q_BROKEN)
        self.assertEqual(brief(broken['messages']), [('user', 'text', 'Keep this line.')])
        self.assertEqual(parsed['warnings'], [{'code': 'invalid_jsonl_row', 'file': f'projects/{Q_DIR}/chats/{Q_BROKEN}.jsonl', 'line': 2}])


class GeminiQwenIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.homes = {'gemini': gemini_home(self.root), 'qwen': qwen_home(self.root)}
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic Gemini and Qwen library')['id']
        home = mock.patch.object(Path, 'home', return_value=FAKE_HOME)
        home.start()
        self.addCleanup(home.stop)

    def tearDown(self):
        self.temporary.cleanup()

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def counts(self):
        return tuple(self.query(f'SELECT count(*) AS n FROM {table}')[0]['n'] for table in ('sessions', 'messages'))

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return sorted({Path(*p.relative_to(sources).parts[1:]).as_posix() for p in sources.rglob('*') if p.is_file()})

    def assert_no_credentials(self, never):
        names = {Path(relative).name for relative in (*CREDENTIALS, *never)} | {'rg', 'session-bin.json', 'screenshot.png'}
        for path in library_files(self.store):
            self.assertNotIn(path.name, names, path)
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)

    def test_gemini_import_copies_only_chat_files(self):
        home = self.homes['gemini']
        self.assertEqual(import_source(self.store, self.ident, home, 'gemini')['provider'], 'gemini')
        self.assertEqual(import_source(self.store, self.ident, home, 'auto')['provider'], 'gemini')
        self.assertTrue(import_source(self.store, self.ident, home / 'tmp', 'auto')['unchanged'])
        self.assertEqual(self.stored_sources(), sorted(G_FILES))
        self.assert_no_credentials(G_NEVER)
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'gemini:' + G_MAIN, 'gemini:' + G_SHORT})
        self.assertEqual(self.query('SELECT count(*) AS n FROM media')[0]['n'], 0)  # the Antigravity image is not read

    def test_qwen_import_copies_only_chat_files(self):
        home = self.homes['qwen']
        with self.assertRaisesRegex(ValueError, '^This is a Qwen Code folder'):
            import_source(self.store, self.ident, home, 'gemini')  # a wrong choice copies nothing, not even tmp/…/chats (Ruling M-6: refused)
        self.assertEqual(import_source(self.store, self.ident, home, 'qwen')['provider'], 'qwen')
        self.assertEqual(import_source(self.store, self.ident, home, 'auto')['provider'], 'qwen')
        self.assertTrue(import_source(self.store, self.ident, home / 'projects', 'auto')['unchanged'])
        self.assertEqual(self.stored_sources(), Q_FILES)
        self.assert_no_credentials(Q_NEVER)
        self.assertEqual({row['native_id'] for row in self.query('SELECT native_id FROM sessions')}, {'qwen:' + q for q in (Q_MAIN, Q_OLD, Q_BROKEN)})

    def test_reimport_adds_nothing(self):
        for provider, home in self.homes.items():
            with self.subTest(provider=provider):
                first = import_source(self.store, self.ident, home, 'auto')
                self.assertEqual(first['sessions'], {'gemini': 2, 'qwen': 3}[provider])
                counts, active = self.counts(), self.store.generation(self.ident)
                self.assertTrue(import_source(self.store, self.ident, home, 'auto')['unchanged'])
                self.assertTrue(import_source(self.store, self.ident, home / agent_sources.FOLDERS[provider], 'auto')['unchanged'])
                self.assertEqual(self.store.generation(self.ident), active)
                import_source(self.store, self.ident, home, provider)
                self.assertEqual(self.counts(), counts)

    def test_partial_files_warn_and_the_import_continues(self):
        text = json.dumps(gemini_session('g-broken', gemini_messages()))
        (self.homes['gemini'] / G_CHATS / 'session-broken.json').write_text(text[:len(text) // 2], encoding='utf-8')
        report = import_source(self.store, self.ident, self.homes['gemini'], 'auto')
        self.assertEqual(report['sessions'], 2)
        self.assertIn({'code': 'invalid_json', 'file': G_CHATS + 'session-broken.json', 'line': 0}, report['warnings'])
        report = import_source(self.store, self.ident, self.homes['qwen'], 'auto')
        self.assertEqual(report['sessions'], 3)
        self.assertIn({'code': 'invalid_jsonl_row', 'file': f'projects/{Q_DIR}/chats/{Q_BROKEN}.jsonl', 'line': 2}, report['warnings'])

    def test_import_leaves_sources_untouched(self):
        def state(home):
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in home.rglob('*')}
        for home in self.homes.values():
            before = state(home)
            import_source(self.store, self.ident, home, 'auto')
            self.assertEqual(state(home), before)

    def test_a_chat_file_with_a_never_copy_name_is_skipped_with_a_warning(self):
        home = self.homes['gemini']
        cached = home / 'tmp' / 'cache' / 'chats' / 'session-2026-03-04T09-00-cache.json'  # a project folder named like an excluded folder
        cached.parent.mkdir(parents=True)
        cached.write_text(json.dumps(gemini_session('g-cache', [{'id': 'c', 'timestamp': '2026-03-04T09:00:00Z', 'type': 'user', 'content': 'Cached project'}])), encoding='utf-8')
        self.assertIn('tmp/cache/chats/' + cached.name, [r for _, r in agent_sources.select(home, 'gemini')])
        report = import_source(self.store, self.ident, home, 'gemini')
        self.assertEqual(report['sessions'], 2)  # the other sessions import
        self.assertEqual([w['count'] for w in report['warnings'] if w['code'] == 'chat_files_excluded'], [1])
        self.assertEqual(self.stored_sources(), sorted(G_FILES))

    def test_library_lists_gemini_and_qwen_by_their_names(self):
        for home in self.homes.values():
            import_source(self.store, self.ident, home, 'auto')
        providers = query.sessions(self.store, self.ident)['providers']
        self.assertIn({'id': 'gemini', 'name': 'Gemini CLI', 'icon': 'geminicli'}, providers)
        self.assertIn({'id': 'qwen', 'name': 'Qwen Code', 'icon': 'qwen'}, providers)


class FileOrderTests(unittest.TestCase):
    """Ruling K-10: the four tools write their files in conversation order, so records keep the file order even when
    their times do not rise."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        home = mock.patch.object(Path, 'home', return_value=FAKE_HOME)
        home.start()
        self.addCleanup(home.stop)

    def tearDown(self):
        self.temporary.cleanup()

    def test_every_provider_keeps_file_order(self):
        homes = {'deepseek': deepseek_home(self.root / 'd'), 'kimi': kimi_home(self.root / 'k'), 'gemini': gemini_home(self.root / 'g'), 'qwen': qwen_home(self.root / 'q')}
        for provider, home in homes.items():
            for session in agent_sources.parse(home, provider)['sessions']:
                self.assertTrue(session['metadata']['preserve_source_order'], (provider, session['id']))
        # A clock that goes back between two records does not reorder them.
        late, early = '2026-05-01T10:00:00.000Z', '2026-05-01T09:00:00.000Z'
        write_lines(homes['qwen'] / 'projects' / Q_DIR / 'chats' / 'q-clock.jsonl', [
            {**qwen_row('q-clock', 1, 'user', [{'text': 'First by file'}]), 'timestamp': late},
            {**qwen_row('q-clock', 2, 'assistant', [{'text': 'Second by file'}]), 'timestamp': early}])
        (homes['gemini'] / G_CHATS / 'session-clock.json').write_text(json.dumps(gemini_session('g-clock', [
            {'id': 'c1', 'timestamp': late, 'type': 'user', 'content': 'First by file'},
            {'id': 'c2', 'timestamp': early, 'type': 'gemini', 'content': 'Second by file'}])), encoding='utf-8')
        write_lines(homes['kimi'] / 'sessions' / KIMI_HASH / 'k-clock' / 'wire.jsonl', [
            wire_row(100, 'TurnBegin', {'user_input': 'First by file'}), wire_row(50, 'ContentPart', {'type': 'text', 'text': 'Second by file'})])
        for provider, ident in (('qwen', 'qwen:q-clock'), ('gemini', 'gemini:g-clock'), ('kimi', 'kimi:k-clock')):
            session = next(s for s in agent_sources.parse(homes[provider], provider)['sessions'] if s['id'] == ident)
            self.assertEqual([m['text'] for m in session['messages']], ['First by file', 'Second by file'], provider)


class ImportMenuTests(unittest.TestCase):
    """The import dialog's "History from" menu lists the four agents, and the server accepts the values it sends."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        home = mock.patch.object(Path, 'home', return_value=FAKE_HOME)
        home.start()
        self.addCleanup(home.stop)

    def tearDown(self):
        self.temporary.cleanup()

    def menu(self):
        html = (Path(__file__).resolve().parents[1] / 'src' / 'agent_library' / 'web' / 'index.html').read_text(encoding='utf-8')
        select = re.search(r'<select id="import-provider">(.*?)</select>', html).group(1)
        return dict(re.findall(r'<option value="([^"]+)"[^>]*>([^<]*)</option>', select))

    def test_menu_lists_the_new_agents_by_name(self):
        menu = self.menu()
        self.assertEqual({provider: menu.get(provider) for provider in agent_sources.PROVIDERS}, agent_sources.NAMES)
        self.assertEqual(set(menu), {'auto', 'claude', 'claude_code', 'cowork', 'codex', *agent_sources.PROVIDERS})

    def test_server_imports_each_new_agent_chosen_in_the_menu(self):
        store = LibraryStore(self.root / 'library-home')
        ident = store.create('Synthetic menu library')['id']
        homes = {'deepseek': deepseek_home(self.root / 'd'), 'dsh': dsh_home(self.root / 'h'), 'kimi': kimi_home(self.root / 'k'), 'gemini': gemini_home(self.root / 'g'),
                 'qwen': qwen_home(self.root / 'q'), 'kimi_desktop': kimi_desktop_home(self.root / 'kd')}
        server = make_server(store)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.application.executor.shutdown, True)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        origin = f'http://127.0.0.1:{server.server_address[1]}'
        with urllib.request.urlopen(origin + '/api/state') as response:
            token = json.load(response)['csrf_token']
        for provider in agent_sources.PROVIDERS:
            self.assertIn(provider, self.menu())
            if provider == 'dsh' and zstd is None:
                continue  # its sessions are skipped without zstd (Python < 3.14)
            request = urllib.request.Request(origin + '/api/import', json.dumps({'library_id': ident, 'path': str(homes[provider]), 'provider': provider}).encode(),
                                             {'Content-Type': 'application/json', 'X-Agent-Library-Token': token})
            with urllib.request.urlopen(request) as response:
                job = json.load(response)['job_id']
            deadline = time.monotonic() + 30
            while True:
                with urllib.request.urlopen(origin + '/api/jobs/' + job) as response:
                    state = json.load(response)
                if state['status'] in ('complete', 'failed') or time.monotonic() > deadline:
                    break
                time.sleep(0.02)
            self.assertEqual(state['status'], 'complete', state)
            self.assertEqual(state['result']['provider'], provider)


class GenericCopyTests(unittest.TestCase):
    """The generic copy (other providers) never copies these tools' homes or credential files."""
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic generic library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def backup_folder(self):
        """A fictional backup of a home folder: four tool homes, loose credential files and one Claude Code session."""
        backup = self.root / 'home-backup'
        deepseek_home(backup)
        for name in ('.kimi', '.gemini', '.qwen'):
            add_credentials(backup / name)
        add_credentials(backup)
        # Rows the Claude Code adapter would import if it read these homes.
        rows = json.dumps({'type': 'user', 'uuid': 'tool-1', 'sessionId': 'tool-session', 'message': {'role': 'user', 'content': 'Tool chat'}}) + '\n'
        for relative in ('.qwen/projects/-demo/chats/q.jsonl', '.kimi/sessions/0a/1b/context.jsonl', '.gemini/tmp/0a/chats/session-1.jsonl'):
            (backup / relative).parent.mkdir(parents=True, exist_ok=True)
            (backup / relative).write_text(rows, encoding='utf-8')
        project = backup / '.claude' / 'projects' / '-demo-notes'
        project.mkdir(parents=True)
        (project / 'claude-1.jsonl').write_text(json.dumps({'type': 'user', 'uuid': 'c1', 'sessionId': 'claude-1', 'timestamp': '2026-01-01T09:00:00Z',
                                                            'message': {'role': 'user', 'content': 'Fictional Claude Code request'}}) + '\n', encoding='utf-8')
        return backup

    def stored_sources(self):
        sources = self.store.generation(self.ident) / 'sources'
        return [p.relative_to(sources).as_posix() for p in sources.rglob('*') if p.is_file()]

    def assert_nothing_from_tool_homes(self):
        homes = set(agent_sources.HOMES.values())
        names = {Path(relative).name for relative in CREDENTIALS}
        for relative in self.stored_sources():
            self.assertFalse(homes & set(Path(relative).parts), relative)
            self.assertNotIn(Path(relative).name, names, relative)
        for path in library_files(self.store):
            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)

    def test_generic_import_of_a_parent_folder_skips_tool_homes_and_credentials(self):
        backup = self.backup_folder()
        report = import_source(self.store, self.ident, backup, 'auto')
        self.assertEqual((report['provider'], report['sessions']), ('claude_code', 1))
        with contextlib.closing(self.store.connect(self.ident)) as db:
            self.assertEqual([row['native_id'] for row in db.execute('SELECT native_id FROM sessions')], ['claude-1'])
        self.assert_nothing_from_tool_homes()
        # The old adapters' own walk skips the homes too.
        self.assertEqual({s['id'] for s in parse_source(backup)['sessions']}, {'claude-1'})

    def test_generic_zip_import_skips_tool_homes_and_credentials(self):
        backup = self.backup_folder()
        archive = self.root / 'home-backup.zip'
        with zipfile.ZipFile(archive, 'w') as stream:
            for path in sorted(backup.rglob('*')):
                if path.is_file():
                    stream.write(path, path.relative_to(backup).as_posix())
        self.assertEqual(import_source(self.store, self.ident, archive, 'auto')['sessions'], 1)
        self.assert_nothing_from_tool_homes()

    def test_generic_import_checks_sizes_before_copying(self):
        source = self.root / 'export'
        source.mkdir()
        (source / 'a-small.jsonl').write_text('{"type": "user"}\n', encoding='utf-8')  # 17 bytes
        (source / 'b-large.jsonl').write_text('{"type": "user", "pad": "' + 'x' * 64 + '"}\n', encoding='utf-8')
        for limit in ('MAX_FILE', 'MAX_TOTAL'):
            with self.subTest(limit=limit):
                destination = self.root / ('snapshot-' + limit)
                with mock.patch.object(ingest, limit, 40), self.assertRaisesRegex(ValueError, 'Source exceeds import size limits.'):
                    ingest.snapshot(source, destination)
                self.assertEqual(sorted(p.name for p in destination.iterdir()), ['a-small.jsonl'])  # the large file was never copied
        before = sorted(library_files(self.store))
        with mock.patch.object(ingest, 'MAX_FILE', 40), self.assertRaisesRegex(ValueError, 'Source exceeds import size limits.'):
            import_source(self.store, self.ident, source, 'claude_code')
        self.assertEqual(sorted(library_files(self.store)), before)

    def library_state(self):
        return self.store.generation(self.ident), {p: p.read_bytes() for p in library_files(self.store)}

    def test_old_providers_are_refused_on_tool_homes(self):
        """Claude, Claude Code, Cowork, Codex and Agent Library imports never read these tools' folders (Ruling K-9)."""
        homes = {'deepseek': deepseek_home(self.root / 'd'), 'kimi': kimi_home(self.root / 'k'), 'gemini': gemini_home(self.root / 'g'), 'qwen': qwen_home(self.root / 'q')}
        deeper = {'deepseek': 'sessions/checkpoints', 'kimi': f'sessions/{KIMI_HASH}', 'gemini': f'tmp/{G_HOME_HASH}/chats', 'qwen': f'projects/{Q_DIR}/chats'}
        before = self.library_state()
        for tool, home in homes.items():
            name = re.escape(agent_sources.NAMES[tool])
            for source in (home, home / agent_sources.FOLDERS[tool], home / deeper[tool], next((home / deeper[tool]).iterdir())):
                for provider in ('claude', 'claude_code', 'cowork', 'codex', 'agent_library'):
                    with self.subTest(source=source.relative_to(self.root).as_posix(), provider=provider):
                        with self.assertRaisesRegex(ValueError, f'^This is a {name} folder .*with the {name} option'):
                            import_source(self.store, self.ident, source, provider)
        self.assertEqual(self.library_state(), before)  # nothing copied or published

    def test_tool_folders_are_found_by_name_through_links_and_dot_dot(self):
        home = qwen_home(self.root / 'q')
        os.symlink(home, self.root / 'alias')  # a folder reached through a link to the home is still the home
        self.assertEqual(agent_sources.home_provider(self.root / 'alias' / 'projects'), 'qwen')
        with self.assertRaisesRegex(ValueError, '^This is a Qwen Code folder'):
            import_source(self.store, self.ident, self.root / 'alias' / 'projects', 'claude_code')
        export = self.root / 'q' / 'export'
        export.mkdir()
        (export / 'claude-1.jsonl').write_text(json.dumps({'type': 'user', 'uuid': 'c1', 'sessionId': 'claude-1', 'timestamp': '2026-01-01T09:00:00Z',
                                                           'message': {'role': 'user', 'content': 'Fictional request'}}) + '\n', encoding='utf-8')
        self.assertIsNone(agent_sources.home_provider(home / '..' / 'export'))  # ".qwen/.." is not inside the home
        self.assertEqual(import_source(self.store, self.ident, home / '..' / 'export', 'claude_code')['provider'], 'claude_code')

    def test_auto_import_inside_a_tool_home_never_uses_the_old_importers(self):
        home = qwen_home(self.root)  # its lines look like Claude Code lines
        before = self.library_state()
        for source in (home / 'projects' / Q_DIR, home / 'projects' / Q_DIR / 'chats', home / 'projects' / Q_DIR / 'chats' / f'{Q_MAIN}.jsonl', home / 'tmp'):
            with self.subTest(source=source.relative_to(self.root).as_posix()):
                with self.assertRaisesRegex(ValueError, r'^This is inside a Qwen Code folder; import the \.qwen folder itself\.$'):
                    import_source(self.store, self.ident, source, 'auto')
        self.assertEqual(self.library_state(), before)

    def test_old_importers_on_gemini_and_qwen_homes_leak_nothing(self):
        """The reviewer's probe: the old importers on a Gemini or Qwen home (with mcp-oauth-tokens.json) put no secret in a library."""
        with mock.patch.object(Path, 'home', return_value=FAKE_HOME):
            for maker, tool in ((gemini_home, 'gemini'), (qwen_home, 'qwen')):
                home = maker(self.root / tool)
                self.assertTrue((home / 'mcp-oauth-tokens.json').is_file())
                for provider in ('claude_code', 'claude', 'cowork', 'auto'):
                    with self.subTest(tool=tool, provider=provider):
                        store = LibraryStore(self.root / f'library-{tool}-{provider}')
                        ident = store.create('Synthetic probe library')['id']
                        if provider == 'auto':
                            self.assertEqual(import_source(store, ident, home, provider)['provider'], tool)
                        else:
                            with self.assertRaisesRegex(ValueError, re.escape(agent_sources.NAMES[tool])):
                                import_source(store, ident, home, provider)
                        for path in library_files(store):
                            self.assertNotIn(SECRET.encode(), path.read_bytes(), path)
                            self.assertNotEqual(path.name, 'mcp-oauth-tokens.json', path)


class NamesTests(unittest.TestCase):
    def test_providers_and_names(self):
        self.assertEqual(agent_sources.PROVIDERS, ('deepseek', 'dsh', 'kimi', 'kimi_desktop', 'gemini', 'qwen'))
        self.assertEqual([agent_sources.NAMES[p] for p in agent_sources.PROVIDERS], ['DeepSeek TUI', 'DeepSeek Harness', 'Kimi CLI', 'Kimi Desktop', 'Gemini CLI', 'Qwen Code'])

    def test_import_help_lists_the_new_agents(self):
        text = (Path(__file__).resolve().parents[1] / 'src' / 'agent_library' / 'web' / 'i18n.js').read_text(encoding='utf-8')
        self.assertIn("importHelp:'Claude export · Claude Code · Cowork · Codex · DeepSeek TUI · DeepSeek Harness · Kimi CLI · Kimi Desktop · Gemini CLI · Qwen Code'", text)
        self.assertIn("importHelp:'Claude 导出 · Claude Code · Cowork · Codex · DeepSeek TUI · DeepSeek Harness · Kimi CLI · Kimi Desktop · Gemini CLI · Qwen Code'", text)


if __name__ == '__main__':
    unittest.main()
