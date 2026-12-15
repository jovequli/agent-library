"""All fixtures are fictional, generated inside temporary directories."""
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from agent_library import cli, codex_source, importers
from agent_library.core import LibraryStore
from agent_library.importers import create_demo_source, parse_source
from agent_library.ingest import import_source

try:
    from compression import zstd
except ImportError:
    zstd = None

ZSTD = zstd is not None
MAIN = '01a00000-0000-7000-8000-00000000000a'
PARENT = '01a00000-0000-7000-8000-00000000000b'
CHILD = '01a00000-0000-7000-8000-00000000000c'
TINY_PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jP1sAAAAASUVORK5CYII='


def meta(ident, ordinal=0, ts='2026-01-05T10:00:00Z', cwd='/demo/projects/codex-notes', **payload_extra):
    payload = {'id': ident, 'timestamp': ts, 'cwd': cwd, 'source': 'vscode', 'originator': 'Codex Desktop'}
    payload.update(payload_extra)
    return {'timestamp': ts, 'type': 'session_meta', 'ordinal': ordinal, 'payload': payload}


def item(ordinal, payload, ts=None):
    return {'timestamp': ts or f'2026-01-05T10:{ordinal:02d}:00Z', 'type': 'response_item', 'ordinal': ordinal, 'payload': payload}


def _message(role, ordinal, text, ident):
    kind = 'input_text' if role in ('user', 'developer') else 'output_text'
    payload = {'type': 'message', 'role': role, 'content': [{'type': kind, 'text': text}]}
    if ident:
        payload['id'] = f'm{ordinal}'
    return item(ordinal, payload)


def user(ordinal, text, ident=True):
    return _message('user', ordinal, text, ident)


def assistant(ordinal, text, ident=True):
    return _message('assistant', ordinal, text, ident)


def developer(ordinal, text):
    return _message('developer', ordinal, text, True)


def event(ordinal, kind, **fields):
    return {'timestamp': f'2026-01-05T10:{ordinal:02d}:00Z', 'type': 'event_msg', 'ordinal': ordinal, 'payload': {'type': kind, **fields}}


def write_rollout(root, folder, ident, rows, compressed=False, name_id=None):
    path = Path(root) / folder / f'rollout-2026-01-05T10-00-00-{name_id or ident}.jsonl{".zst" if compressed else ""}'
    path.parent.mkdir(parents=True, exist_ok=True)
    data = ''.join(json.dumps(row) + '\n' for row in rows).encode('utf-8')
    path.write_bytes(zstd.compress(data) if compressed else data)
    return path


def write_index(root, rows):
    path = Path(root) / 'session_index.jsonl'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
    return path


def only_session(result):
    (session,) = result['sessions']
    return session


class CodexReaderTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self):
        self.temporary.cleanup()

    @unittest.skipUnless(ZSTD, 'needs Python 3.14 compression.zstd')
    def test_zst_rows_are_streamed(self):
        path = write_rollout(self.root, 'sessions', MAIN, [meta(MAIN), user(1, 'Fictional hello')], compressed=True)
        with mock.patch.object(importers._zstd, 'decompress', side_effect=AssertionError('must stream')):
            rows = list(importers._Reader(self.root).jsonl(path))
        self.assertEqual([r['type'] for _, r in rows], ['session_meta', 'response_item'])
        self.assertEqual([line for line, _ in rows], [1, 2])

    def test_zst_unsupported_warns_and_plain_still_reads(self):
        zpath = self.root / 'sessions' / f'rollout-x-{MAIN}.jsonl.zst'
        zpath.parent.mkdir(parents=True)
        zpath.write_bytes(b'not read')
        plain = write_rollout(self.root, 'sessions', PARENT, [meta(PARENT)])
        with mock.patch.object(importers, '_zstd', None):
            reader = importers._Reader(self.root)
            self.assertEqual(list(reader.jsonl(zpath)), [])
            self.assertEqual(len(list(reader.jsonl(plain))), 1)
        self.assertEqual(reader.warnings[0]['code'], 'zstd_unsupported')

    def test_claude_code_adapter_ignores_rollout_files(self):
        path = self.root / 'projects' / f'rollout-2026-01-05T10-00-00-{MAIN}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'type': 'user', 'uuid': 'u', 'message': {'role': 'user', 'content': 'x'}}) + '\n')
        with self.assertRaises(ValueError):
            parse_source(self.root, 'claude_code')

    @unittest.skipUnless(ZSTD, 'needs Python 3.14 compression.zstd')
    def test_zst_read_errors_become_warnings(self):
        good = write_rollout(self.root, 'sessions', MAIN, [meta(MAIN)] + [user(i, 'Fictional line ' * 50) for i in range(1, 20)], compressed=True)
        truncated = good.with_name(f'rollout-trunc-{PARENT}.jsonl.zst')
        truncated.write_bytes(good.read_bytes()[:-10])
        garbage = good.with_name(f'rollout-garbage-{CHILD}.jsonl.zst')
        garbage.write_bytes(b'this is not a zstd stream' * 4)
        for path in (truncated, garbage):
            reader = importers._Reader(self.root)
            list(reader.jsonl(path))
            self.assertEqual([w['code'] for w in reader.warnings], ['source_read_error'], path.name)


class CodexParserTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()

    def tearDown(self):
        self.temporary.cleanup()

    def parse_rows(self, rows, ident=MAIN):
        write_rollout(self.root, 'sessions/2026/01/05', ident, rows)
        return parse_source(self.root, 'codex')

    def test_codex_session_meta_title_project_and_messages(self):
        write_index(self.root, [
            {'id': MAIN, 'thread_name': 'Old name', 'updated_at': '2026-01-05T09:00:00Z'},
            {'id': MAIN, 'thread_name': 'Fictional title', 'updated_at': '2026-01-05T11:00:00Z'}])
        result = self.parse_rows([
            meta(MAIN), developer(1, 'Sandbox rules'),
            user(2, '<environment_context>\n<cwd>/demo</cwd>\n</environment_context>'),
            user(3, 'Please summarise the fictional notes'),
            item(4, {'type': 'reasoning', 'id': 'r4', 'summary': [], 'encrypted_content': 'x'}),
            item(5, {'type': 'reasoning', 'id': 'r5', 'summary': [{'type': 'summary_text', 'text': 'Plan the summary'}]}),
            assistant(6, 'Here is the summary'),
            item(7, {'type': 'function_call', 'id': 'f7', 'call_id': 'call-1', 'name': 'shell', 'arguments': '{"cmd":"ls"}'}),
            item(8, {'type': 'function_call_output', 'id': 'o8', 'call_id': 'call-1', 'output': 'notes.md'}),
            event(9, 'token_count'), event(10, 'item_completed'), event(11, 'turn_aborted')])
        s = only_session(result)
        self.assertEqual((s['provider'], s['id'], s['project'], s['title'], s['kind']), ('codex', MAIN, '/demo/projects/codex-notes', 'Fictional title', 'main'))
        self.assertEqual([(m['role'], m['kind']) for m in s['messages']], [
            ('system', 'context'), ('system', 'context'), ('user', 'text'), ('assistant', 'thinking'),
            ('assistant', 'text'), ('assistant', 'tool'), ('tool', 'tool'), ('system', 'metadata')])
        self.assertTrue(s['messages'][5]['text'].startswith('shell\n'))
        self.assertEqual({s['messages'][5]['metadata']['tool_id'], s['messages'][6]['metadata']['tool_id']}, {'call-1'})
        self.assertEqual(s['messages'][-1]['text'], '[Turn interrupted]')

    def test_codex_injected_context_rule(self):
        self.assertTrue(importers._codex_injected('<environment_context>\n  <cwd>/x</cwd>\n</environment_context>'))
        self.assertTrue(importers._codex_injected('# AGENTS.md instructions for /demo\n\nBe careful.'))
        self.assertFalse(importers._codex_injected('Please compare <b>two</b> options'))
        self.assertFalse(importers._codex_injected('<note>keep this</note> and also this'))

    def test_codex_image_data_url(self):
        result = self.parse_rows([meta(MAIN), item(1, {'type': 'message', 'role': 'user', 'id': 'm1', 'content': [
            {'type': 'input_image', 'image_url': 'data:image/png;base64,' + TINY_PNG}]})])
        image = only_session(result)['messages'][0]
        self.assertEqual((image['role'], image['kind']), ('user', 'image'))
        self.assertTrue(image['media_keys'])
        self.assertIsInstance(result['media'][image['media_keys'][0]], bytes)

    def test_codex_subagent_skips_inherited_history(self):
        result = self.parse_rows([
            meta(CHILD, source={'subagent': {'thread_spawn': {'parent_thread_id': PARENT}}}, parent_thread_id=PARENT, subagent_history_start_ordinal=3),
            meta(PARENT, ordinal=1), user(2, 'Parent request'), user(3, 'Child task'), assistant(4, 'Child answer')], CHILD)
        s = only_session(result)
        self.assertEqual((s['kind'], s['parent_id']), ('subagent', PARENT))
        self.assertEqual([m['text'] for m in s['messages'] if m['kind'] == 'text'], ['Child task', 'Child answer'])
        self.assertIn(PARENT, s['messages'][0]['text'])
        self.assertEqual(s['messages'][0]['kind'], 'context')
        self.assertFalse(any('Parent request' in m['text'] for m in s['messages']))

    def test_child_with_damaged_first_line_is_not_merged_into_parent(self):
        parent = write_rollout(self.root, 'sessions/2026/01/05', PARENT, [meta(PARENT), user(1, 'Parent request')])
        child_meta = json.dumps(meta(CHILD, source={'subagent': {'thread_spawn': {'parent_thread_id': PARENT}}}, parent_thread_id=PARENT, subagent_history_start_ordinal=3))
        path = parent.with_name(f'rollout-2026-01-05T10-00-00-{CHILD}.jsonl')
        rows = [meta(PARENT, ordinal=1), user(2, 'Inherited request'), user(3, 'Child task'), assistant(4, 'Child answer')]
        path.write_text(child_meta[:len(child_meta) // 2] + '\n' + ''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        result = parse_source(self.root, 'codex')
        s = only_session(result)
        self.assertEqual((s['id'], [m['text'] for m in s['messages']]), (PARENT, ['Parent request']))
        self.assertIn({'code': 'codex_session_meta_missing', 'file': path.relative_to(self.root).as_posix()}, result['warnings'])

    def test_file_not_starting_with_session_meta_is_skipped(self):
        path = write_rollout(self.root, 'sessions', NEW, [user(1, 'Orphan row'), meta(NEW, ordinal=1), assistant(2, 'Orphan answer')])
        write_rollout(self.root, 'sessions', MAIN, [meta(MAIN), user(1, 'Fictional main')])
        result = parse_source(self.root, 'codex')
        self.assertEqual(only_session(result)['id'], MAIN)
        self.assertEqual(result['warnings'], [{'code': 'codex_session_meta_missing', 'file': path.relative_to(self.root).as_posix()}])

    def test_codex_guardian_thread_is_hidden_subagent(self):
        s = only_session(self.parse_rows([
            meta(CHILD, source={'subagent': {'other': 'guardian'}}, parent_thread_id=PARENT),
            user(1, 'Review this fictional command'), assistant(2, 'Approved')], CHILD))
        self.assertEqual((s['kind'], s['parent_id']), ('subagent', PARENT))

    def test_codex_fork_stays_main_and_skips_inherited(self):
        s = only_session(self.parse_rows([
            meta(MAIN, forked_from_id=PARENT, forked_from_ordinal_exclusive=3),
            meta(PARENT, ordinal=1), user(2, 'Inherited question'), user(3, 'Fork question'), assistant(4, 'Fork answer')]))
        self.assertEqual((s['kind'], s['metadata']['forked_from']), ('main', PARENT))
        self.assertEqual([m['text'] for m in s['messages'] if m['kind'] == 'text'], ['Fork question', 'Fork answer'])
        self.assertEqual(s['messages'][0]['kind'], 'context')
        self.assertIn(PARENT, s['messages'][0]['text'])

    @unittest.skipUnless(ZSTD, 'needs Python 3.14 compression.zstd')
    def test_codex_ids_survive_move_and_compression(self):
        rows = [meta(MAIN), user(1, 'Kept'), assistant(2, 'No id', ident=False)]
        first = [m['id'] for m in only_session(parse_source(write_rollout(self.root / 'a', 'sessions/2026/01/05', MAIN, rows), 'codex'))['messages']]
        second = [m['id'] for m in only_session(parse_source(write_rollout(self.root / 'b', 'archived_sessions', MAIN, rows, compressed=True), 'codex'))['messages']]
        self.assertEqual(first, second)
        self.assertTrue(any(i.startswith('ord:2') for i in first))
        self.assertFalse(any('sessions' in i or '.jsonl' in i for i in first))

    def test_codex_branch_file_merges_without_id_collisions(self):
        folder = 'sessions/2026/01/05'
        write_rollout(self.root, folder, MAIN, [meta(MAIN), user(1, 'Part one'), assistant(2, 'Reply one'), user(3, 'Abandoned try', ident=False)])
        write_rollout(self.root, folder, MAIN, [
            meta(MAIN, ts='2026-01-05T10:09:00Z', history_base={'thread_id': MAIN, 'end_ordinal_exclusive': 2, 'end_byte_offset': 1}),
            {**user(3, 'Branch question', ident=False), 'timestamp': '2026-01-05T10:10:00Z'},
            {**assistant(4, 'Branch reply'), 'timestamp': '2026-01-05T10:11:00Z'}], name_id=CHILD)
        result = parse_source(self.root, 'codex')
        self.assertEqual(len(result['sessions']), 1)
        self.assertEqual(only_session(result)['id'], MAIN)
        self.assertEqual([m['text'] for m in only_session(result)['messages'] if m['kind'] == 'text'],
                         ['Part one', 'Reply one', 'Abandoned try', 'Branch question', 'Branch reply'])
        self.assertTrue(any(m['id'].startswith(f'ord:{CHILD}:3') for m in only_session(result)['messages']))

    def test_codex_compacted_marker_without_replacement_history(self):
        compacted = {'type': 'compacted', 'ordinal': 2, 'timestamp': '2026-01-05T10:02:00Z', 'payload': {'message': '', 'replacement_history': [
            {'type': 'message', 'role': 'user', 'content': [{'type': 'input_text', 'text': 'Old repeated text'}]}]}}
        s = only_session(self.parse_rows([meta(MAIN), user(1, 'Fresh question'), compacted, assistant(3, 'Continued answer')]))
        texts = [m['text'] for m in s['messages']]
        self.assertIn('[Context compacted here]', texts)
        self.assertNotIn('Old repeated text', ' '.join(texts))

    def test_codex_agent_message_is_optional_tool_detail(self):
        s = only_session(self.parse_rows([meta(MAIN), user(1, 'Start the fictional review'), item(2, {
            'type': 'agent_message', 'id': 'a2', 'author': 'main', 'recipient': 'worker', 'content': [{'type': 'input_text', 'text': 'Check file'}]})]))
        m = s['messages'][-1]
        self.assertEqual((m['role'], m['kind']), ('assistant', 'tool'))
        self.assertTrue(m['text'].startswith('main → worker\n'))

    def test_codex_custom_tool_call_and_output_pair(self):
        s = only_session(self.parse_rows([meta(MAIN), user(1, 'Patch the fictional file'),
            item(2, {'type': 'custom_tool_call', 'id': 'c2', 'call_id': 'call-2', 'name': 'apply_patch', 'input': '*** Begin Patch'}),
            item(3, {'type': 'custom_tool_call_output', 'call_id': 'call-2', 'output': 'Done'})]))
        call, output = s['messages'][-2:]
        self.assertEqual((call['role'], call['kind'], call['text']), ('assistant', 'tool', 'apply_patch\n*** Begin Patch'))
        self.assertEqual((output['role'], output['kind'], output['text']), ('tool', 'tool', 'Done'))
        self.assertEqual((call['metadata']['tool_id'], output['metadata']['tool_id']), ('call-2', 'call-2'))

    def test_codex_web_search_and_tool_search_are_tool_details(self):
        s = only_session(self.parse_rows([meta(MAIN), user(1, 'Find the fictional docs'),
            item(2, {'type': 'web_search_call', 'id': 'ws2', 'status': 'completed', 'action': {'type': 'search', 'query': 'fictional docs'}}),
            item(3, {'type': 'tool_search_call', 'id': 'ts3', 'call_id': 'call-3', 'status': 'completed', 'arguments': {'query': 'calendar'},
                     'internal_chat_message_metadata_passthrough': {'turn': 1}}),
            item(4, {'type': 'tool_search_output', 'call_id': 'call-3', 'status': 'completed', 'tools': []})]))
        search, call, output = s['messages'][-3:]
        self.assertEqual([(m['role'], m['kind']) for m in (search, call, output)], [('assistant', 'tool'), ('assistant', 'tool'), ('tool', 'tool')])
        self.assertTrue(search['text'].startswith('web_search\n'))
        self.assertIn('fictional docs', search['text'])
        self.assertEqual(search['metadata']['tool_name'], 'web_search')
        self.assertTrue(call['text'].startswith('tool_search\n'))
        self.assertTrue(output['text'].startswith('tool_search\n'))
        self.assertNotIn('internal_chat_message_metadata_passthrough', call['text'])
        self.assertEqual((call['metadata']['tool_id'], output['metadata']['tool_id']), ('call-3', 'call-3'))

    def test_codex_malformed_lines_warn_and_continue(self):
        path = self.root / 'sessions' / f'rollout-2026-01-05T10-00-00-{MAIN}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text('\n'.join([json.dumps(meta(MAIN)), json.dumps(user(1, 'Before')), '{"type": "response_item", "pay',
                                   json.dumps(assistant(3, 'After')), '{"timestamp": "2026-01-05T10:04:00Z", "type": "resp']), encoding='utf-8')
        result = parse_source(self.root, 'codex')
        self.assertEqual([w['code'] for w in result['warnings']], ['invalid_jsonl_row', 'invalid_jsonl_row'])
        self.assertEqual([m['text'] for m in only_session(result)['messages'] if m['kind'] == 'text'], ['Before', 'After'])

    def test_codex_not_detected_in_claude_sources(self):
        create_demo_source(self.root / 'demo')
        self.assertNotIn('codex', {s['provider'] for s in parse_source(self.root / 'demo')['sessions']})
        write_rollout(self.root / 'home', 'sessions', MAIN, [meta(MAIN), user(1, 'Only Codex')])
        self.assertEqual({s['provider'] for s in parse_source(self.root / 'home')['sessions']}, {'codex'})


def codex_home(root):
    """Fictional Codex home: 3 rollout files, an index and files that must never be selected."""
    home = Path(root) / 'home'
    write_rollout(home, 'sessions/2026/01/05', MAIN, [meta(MAIN), user(1, 'Fictional main')])
    write_rollout(home, 'sessions/2026/01/05', PARENT, [meta(PARENT), user(1, 'Fictional parent')])
    write_rollout(home, 'archived_sessions', CHILD, [meta(CHILD), user(1, 'Fictional child')], compressed=ZSTD)
    write_index(home, [{'id': MAIN, 'thread_name': 'Fictional title', 'updated_at': '2026-01-05T11:00:00Z'}])
    for decoy in ('auth.json', 'config.toml', 'state_5.sqlite', 'history.jsonl', 'generated_images/x.png', '.tmp/y.json', 'sessions/notes.json'):
        (home / decoy).parent.mkdir(parents=True, exist_ok=True)
        (home / decoy).write_bytes(b'fictional decoy')
    return home


def rollout_relatives(home):
    return sorted(p.relative_to(home).as_posix() for p in home.rglob('rollout-*') if p.is_file())


def vanish_after_listing(*relatives, to=None):
    """Codex moves (to a folder) or deletes these files after they are listed and before they are read."""
    real = codex_source._select

    def select(source):
        files, skipped = real(source)
        for path, relative in files:
            if relative in relatives:
                path.rename(to / path.name) if to else path.unlink()
        return files, skipped
    return mock.patch.object(codex_source, '_select', select)


class CodexSourceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = codex_home(self.root)

    def tearDown(self):
        self.temporary.cleanup()

    def test_codex_files_home_mode_selects_only_sessions_and_index(self):
        for decoy in (self.home, self.home / '.tmp', self.home / 'archived_sessions' / 'sub'):
            write_rollout(decoy, '.', MAIN, [meta(MAIN)], name_id='decoy')
        archived = f'archived_sessions/rollout-2026-01-05T10-00-00-{CHILD}.jsonl{".zst" if ZSTD else ""}'
        expected = [f'sessions/2026/01/05/rollout-2026-01-05T10-00-00-{MAIN}.jsonl',
                    f'sessions/2026/01/05/rollout-2026-01-05T10-00-00-{PARENT}.jsonl', archived, 'session_index.jsonl']
        found = sorted(r for _, r in codex_source.codex_files(self.home))
        self.assertEqual(found, sorted(expected))

    def test_archived_sessions_only_counts_direct_children_for_detection(self):
        write_rollout(self.root / 'h2', 'archived_sessions/sub', MAIN, [meta(MAIN)])
        self.assertFalse(codex_source._is_home(self.root / 'h2'))

    def test_is_codex_source_variants(self):
        rollout = next(self.home.rglob('rollout-*'))
        for path in (self.home, self.home / 'sessions', rollout):
            self.assertTrue(codex_source.is_codex_source(path), path)
        create_demo_source(self.root / 'demo')
        self.assertFalse(codex_source.is_codex_source(self.root / 'demo'))

    def test_claude_code_like_folder_is_not_codex(self):
        for name in ('sessions/123.json', 'projects/demo/abc.jsonl'):
            (self.root / 'claude' / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / 'claude' / name).write_text('{}\n')
        self.assertFalse(codex_source.is_codex_source(self.root / 'claude'))

    def test_plain_folder_with_a_rollout_file_is_codex_only_when_chosen(self):
        write_rollout(self.root / 'plain', 'deep/er', MAIN, [meta(MAIN)])
        self.assertFalse(codex_source.is_codex_source(self.root / 'plain'))
        self.assertEqual(len(codex_source.codex_files(self.root / 'plain')), 1)

    def test_folders_inside_a_home_session_folder_are_codex(self):
        for path in (self.home / 'sessions' / '2026' / '01', self.home / 'archived_sessions'):
            self.assertTrue(codex_source.is_codex_source(path), path)
        write_rollout(self.root / 'h2', 'other', MAIN, [meta(MAIN)])
        self.assertFalse(codex_source.is_codex_source(self.root / 'h2' / 'other'))

    def test_detection_skips_excluded_and_symlinked_folders(self):
        write_rollout(self.root / 'h3', 'sessions/plugins/demo', MAIN, [meta(MAIN)])
        write_rollout(self.root / 'h3', 'sessions/node_modules', MAIN, [meta(MAIN)])
        (self.root / 'h3' / 'sessions' / 'linked').symlink_to(self.home / 'sessions', target_is_directory=True)
        self.assertFalse(codex_source._is_home(self.root / 'h3'))

    def test_snapshot_first_run_copies_all_and_returns_entries(self):
        dest = self.root / 'dest'
        details, current = codex_source.snapshot_codex(self.home, dest, {})
        self.assertEqual(len(details['copied']), 3)
        self.assertTrue((dest / 'session_index.jsonl').is_file())
        self.assertEqual((details['files'], details['skipped']), (4, 0))
        self.assertEqual(sorted(current), rollout_relatives(self.home))
        rel = next(r for r in current if r.endswith(f'{MAIN}.jsonl'))
        self.assertEqual(current[rel]['session_id'], MAIN)
        self.assertEqual(current[rel]['sha256'], hashlib.sha256((self.home / rel).read_bytes()).hexdigest())
        self.assertFalse((dest / 'auth.json').exists())

    def test_session_id_comes_from_first_line_not_file_name(self):
        write_rollout(self.root / 'plain', 'x', MAIN, [meta(MAIN)], name_id=CHILD)
        _, current = codex_source.snapshot_codex(self.root / 'plain', self.root / 'dest', {})
        (entry,) = current.values()
        self.assertEqual(entry['session_id'], MAIN)

    def test_bad_first_line_gives_no_session_id(self):
        path = self.root / 'plain' / f'rollout-x-{CHILD}.jsonl'
        path.parent.mkdir()
        path.write_text('not json\n')
        _, current = codex_source.snapshot_codex(self.root / 'plain', self.root / 'dest', {})
        self.assertIsNone(next(iter(current.values()))['session_id'])

    def test_snapshot_skips_unchanged_and_touched_identical_files(self):
        _, first = codex_source.snapshot_codex(self.home, self.root / 'dest1', {})
        previous = {rel: {**entry, 'stored': 'sources/r1/' + rel} for rel, entry in first.items()}
        touched = next(r for r in previous if r.endswith(f'{PARENT}.jsonl'))
        stat = (self.home / touched).stat()
        os.utime(self.home / touched, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10**9))
        dest2 = self.root / 'dest2'
        details, current = codex_source.snapshot_codex(self.home, dest2, previous)
        self.assertEqual(details['copied'], [])
        self.assertFalse((dest2 / 'session_index.jsonl').exists())
        self.assertFalse((dest2 / touched).exists())
        self.assertEqual(current[touched]['stored'], previous[touched]['stored'])
        self.assertEqual(current[touched]['mtime_ns'], stat.st_mtime_ns + 10**9)
        self.assertEqual(details['files'], 0)

    def test_snapshot_copies_changed_file_only(self):
        _, first = codex_source.snapshot_codex(self.home, self.root / 'dest1', {})
        previous = {rel: {**entry, 'stored': 'sources/r1/' + rel} for rel, entry in first.items()}
        changed = next(r for r in previous if r.endswith(f'{MAIN}.jsonl'))
        with open(self.home / changed, 'ab') as stream:
            stream.write(b'\n')
        details, current = codex_source.snapshot_codex(self.home, self.root / 'dest2', previous)
        self.assertEqual(details['copied'], [changed])
        self.assertNotIn('stored', current[changed])
        self.assertTrue((self.root / 'dest2' / 'session_index.jsonl').is_file())

    def test_snapshot_without_zstd_leaves_out_compressed_files(self):
        (self.home / 'archived_sessions' / f'rollout-2026-01-05T10-00-00-{NEW}.jsonl.zst').write_bytes(b'fictional, never read')
        compressed = {r for r in rollout_relatives(self.home) if r.endswith('.zst')}
        with mock.patch.object(importers, '_zstd', None):
            details, current = codex_source.snapshot_codex(self.home, self.root / 'dest', {})
        self.assertEqual(details['zstd_skipped'], len(compressed))
        self.assertEqual(sorted(current), sorted(set(rollout_relatives(self.home)) - compressed))
        self.assertFalse(any(p.name.endswith('.zst') for p in (self.root / 'dest').rglob('*')))
        plain, _ = codex_source.snapshot_codex(self.home / 'sessions', self.root / 'dest2', {})
        self.assertEqual(plain['zstd_skipped'], 0)

    def test_snapshot_never_changes_the_source(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns) for p in self.home.rglob('*') if p.is_file()}
        before = state()
        codex_source.snapshot_codex(self.home, self.root / 'dest', {})
        self.assertEqual(state(), before)

    def test_snapshot_leaves_out_files_that_vanish_after_listing(self):
        details, _ = codex_source.snapshot_codex(self.home, self.root / 'dest0', {})
        self.assertEqual(details['source_changed'], 0)
        archived = next(r for r in rollout_relatives(self.home) if r.startswith('archived_sessions/'))
        with vanish_after_listing(archived, 'session_index.jsonl'):
            details, current = codex_source.snapshot_codex(self.home, self.root / 'dest', {})
        self.assertEqual(details['source_changed'], 1)
        self.assertEqual(sorted(current), rollout_relatives(self.home))
        self.assertEqual(len(details['copied']), 2)
        self.assertFalse((self.root / 'dest' / 'archived_sessions').exists())
        self.assertFalse((self.root / 'dest' / 'session_index.jsonl').exists())

    def test_symlinked_rollout_is_skipped_and_counted(self):
        target = next(self.home.rglob('rollout-*'))
        (self.home / 'sessions' / f'rollout-link-{CHILD}.jsonl').symlink_to(target)
        details, current = codex_source.snapshot_codex(self.home, self.root / 'dest', {})
        self.assertEqual((details['skipped'], len(current)), (1, 3))

    def test_plan_manifest_supersedes_changed_and_moved_but_keeps_deleted_chats(self):
        def entry(session, stored=None):
            return {'size': 1, 'mtime_ns': 1, 'sha256': 'h', 'session_id': session, **({'stored': stored} if stored else {})}
        previous = {'a': entry(MAIN, 's1/a'), 'b': entry(PARENT, 's1/b'), 'c': entry(CHILD, 's1/c')}
        current = {'a': entry(MAIN), 'b2': entry(PARENT)}
        manifest, superseded = codex_source.plan_manifest(previous, current, ['a', 'b2'], 'sources/r2')
        self.assertEqual(superseded, {'s1/a', 's1/b'})
        self.assertEqual(manifest['c']['stored'], 's1/c')
        self.assertNotIn('b', manifest)
        self.assertEqual(manifest['a']['stored'], 'sources/r2/a')

    def test_remove_unreferenced_keeps_referenced(self):
        gen = self.root / 'gen'
        for name in ('a', 'b'):
            (gen / 'sources' / 'r1' / 'x' / f'{name}.jsonl').parent.mkdir(parents=True, exist_ok=True)
            (gen / 'sources' / 'r1' / 'x' / f'{name}.jsonl').write_text('{}')
        count = codex_source.remove_unreferenced(gen, {'sources/r1/x/a.jsonl', 'sources/r1/x/b.jsonl'}, {'sources/r1/x/b.jsonl'})
        self.assertEqual(count, 1)
        self.assertTrue((gen / 'sources/r1/x/b.jsonl').is_file())
        self.assertFalse((gen / 'sources/r1/x/a.jsonl').exists())
        codex_source.remove_unreferenced(gen, {'sources/r1/x/b.jsonl'}, set())
        self.assertFalse((gen / 'sources/r1').exists())
        self.assertTrue((gen / 'sources').is_dir())


NEW = '01a00000-0000-7000-8000-00000000000d'


class CodexIngestTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='agent-library-synthetic-')
        self.root = Path(self.temporary.name).resolve()
        self.home = codex_home(self.root)
        self.store = LibraryStore(self.root / 'library-home')
        self.ident = self.store.create('Synthetic Codex library')['id']

    def tearDown(self):
        self.temporary.cleanup()

    def run_import(self, provider='codex'):
        return import_source(self.store, self.ident, self.home, provider)

    def query(self, sql, *args):
        with contextlib.closing(self.store.connect(self.ident)) as db:
            return [dict(row) for row in db.execute(sql, args)]

    def messages(self, native):
        return self.query('SELECT m.* FROM messages m JOIN sessions s ON s.id=m.session_id WHERE s.native_id=? ORDER BY m.ordinal', native)

    def all_messages(self):
        return self.query('SELECT * FROM messages')

    def counts(self):
        return tuple(self.query(f'SELECT count(*) AS n FROM {table}')[0]['n'] for table in ('sessions', 'messages'))

    def main_file(self):
        return next((self.home / 'sessions').rglob(f'rollout-*{MAIN}.jsonl'))

    def newest_receipt_folder(self):
        generation = self.store.generation(self.ident)
        receipts = json.loads((generation / 'imports.json').read_text(encoding='utf-8'))
        return generation / 'sources' / receipts[-1]['id']

    def test_codex_home_import_copies_only_session_files(self):
        report = self.run_import()
        generation = self.store.generation(self.ident)
        stored = {p.name for p in (generation / 'sources').rglob('*') if p.is_file()}
        self.assertTrue(all(n == 'session_index.jsonl' or n.startswith('rollout-') for n in stored))
        self.assertEqual(len(stored), 4)
        self.assertEqual(report['provider'], 'codex')
        manifest = json.loads((generation / codex_source.MANIFEST).read_text(encoding='utf-8'))
        self.assertEqual(sorted(manifest['default']), rollout_relatives(self.home))
        self.assertTrue(all((generation / entry['stored']).is_file() for entry in manifest['default'].values()))
        receipt = json.loads((generation / 'imports.json').read_text(encoding='utf-8'))[-1]
        self.assertNotIn('copied', receipt)
        self.assertEqual(receipt['superseded_removed'], 0)

    def test_codex_import_leaves_source_untouched(self):
        def state():
            return {p: (hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None, p.stat().st_mtime_ns) for p in self.home.rglob('*')}
        before = state()
        self.run_import()
        self.assertEqual(state(), before)

    def test_second_identical_codex_import_is_noop(self):
        self.run_import()
        active = self.store.generation(self.ident)
        second = self.run_import()
        self.assertTrue(second['unchanged'])
        self.assertEqual(self.store.generation(self.ident), active)

    def test_auto_import_after_codex_import_is_noop(self):
        self.run_import()
        active = self.store.generation(self.ident)
        second = self.run_import('auto')
        self.assertTrue(second['unchanged'])
        self.assertEqual(self.store.generation(self.ident), active)

    def test_appended_turn_copies_only_changed_file(self):
        self.run_import()
        before = len(self.messages(MAIN))
        main = self.main_file()
        with main.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(user(9, 'New question')) + '\n' + json.dumps(assistant(10, 'New answer')) + '\n')
        self.run_import()
        newest = self.newest_receipt_folder()
        self.assertEqual(sorted(p.name for p in newest.rglob('*') if p.is_file()), sorted([main.name, 'session_index.jsonl']))
        self.assertEqual(len(self.messages(MAIN)), before + 2)

    @unittest.skipUnless(ZSTD, 'needs Python 3.14 compression.zstd')
    def test_moved_and_compressed_file_creates_no_duplicates(self):
        self.run_import()
        counts = self.counts()
        old_generation = self.store.generation(self.ident)
        old_stored = next(m['source_path'] for m in self.messages(MAIN) if m['source_path'])
        main = self.main_file()
        (self.home / 'archived_sessions' / (main.name + '.zst')).write_bytes(zstd.compress(main.read_bytes()))
        main.unlink()
        report = self.run_import()
        generation = self.store.generation(self.ident)
        self.assertEqual(self.counts(), counts)
        self.assertEqual(report['superseded_removed'], 1)
        self.assertFalse((generation / old_stored).exists())
        self.assertTrue((old_generation / old_stored).exists())
        self.assertTrue(all((generation / m['source_path']).is_file() for m in self.all_messages() if m['source_path']))

    def test_superseded_copy_still_referenced_is_kept(self):
        self.run_import()
        old_stored = next(m['source_path'] for m in self.messages(MAIN) if m['source_path'])
        write_rollout(self.home, 'sessions/2026/01/05', MAIN, [meta(MAIN), user(2, 'Replacement question')])
        report = self.run_import()
        generation = self.store.generation(self.ident)
        self.assertEqual(report['superseded_removed'], 0)
        self.assertTrue((generation / old_stored).is_file())
        self.assertEqual([m['text'] for m in self.messages(MAIN)], ['Fictional main', 'Replacement question'])
        self.assertTrue(all((generation / m['source_path']).is_file() for m in self.all_messages() if m['source_path']))

    def source_changed(self, count):
        return {'code': 'source_changed', 'count': count, 'message': 'Some Codex files moved or disappeared during import; they will be picked up next time.'}

    def test_file_moved_during_import_is_imported_next_time(self):
        relative = self.main_file().relative_to(self.home).as_posix()
        with vanish_after_listing(relative, to=self.home / 'archived_sessions'):
            first = self.run_import()
        self.assertIn(self.source_changed(1), first['warnings'])
        self.assertEqual(self.messages(MAIN), [])
        self.assertEqual([m['text'] for m in self.messages(PARENT)], ['Fictional parent'])
        manifest = json.loads((self.store.generation(self.ident) / codex_source.MANIFEST).read_text(encoding='utf-8'))['default']
        self.assertNotIn(relative, manifest)
        second = self.run_import()
        self.assertNotIn('source_changed', [w['code'] for w in second['warnings']])
        self.assertEqual([m['text'] for m in self.messages(MAIN)], ['Fictional main'])

    def test_file_deleted_during_noop_update_warns_and_stays_unchanged(self):
        self.run_import()
        active = self.store.generation(self.ident)
        parent = next(r for r in rollout_relatives(self.home) if PARENT in r)
        with vanish_after_listing(parent):
            result = self.run_import()
        self.assertTrue(result['unchanged'])
        self.assertEqual(result['warnings'], [self.source_changed(1)])
        self.assertEqual(self.store.generation(self.ident), active)

    def test_auto_import_of_claude_folder_with_stray_rollout_stays_generic(self):
        claude = create_demo_source(self.root / 'claude-like')
        write_rollout(claude, 'plugins/marketplaces/demo-plugin/tests/fixtures', NEW, [meta(NEW), user(1, 'Fixture only')])
        report = import_source(self.store, self.ident, claude, 'auto')
        self.assertNotEqual(report['provider'], 'codex')
        self.assertEqual(report['sessions'], 6)
        self.assertTrue({'claude', 'claude_code', 'cowork'} <= {row['provider'] for row in self.query('SELECT provider FROM sessions')})
        self.assertFalse((self.store.generation(self.ident) / codex_source.MANIFEST).exists())

    def test_auto_import_inside_home_sessions_uses_codex_mode(self):
        report = import_source(self.store, self.ident, self.home / 'sessions' / '2026' / '01', 'auto')
        self.assertEqual((report['provider'], report['sessions']), ('codex', 2))
        self.assertTrue((self.store.generation(self.ident) / codex_source.MANIFEST).is_file())

    def test_explicit_codex_import_of_plain_rollout_folder(self):
        plain = self.root / 'plain'
        write_rollout(plain, 'a', MAIN, [meta(MAIN), user(1, 'Plain main')])
        write_rollout(plain, 'b/c', NEW, [meta(NEW), user(1, 'Plain new')])
        report = import_source(self.store, self.ident, plain, 'codex')
        self.assertEqual((report['provider'], report['sessions']), ('codex', 2))
        manifest = json.loads((self.store.generation(self.ident) / codex_source.MANIFEST).read_text(encoding='utf-8'))['default']
        self.assertEqual(len(manifest), 2)

    def test_codex_import_without_rollout_files_raises(self):
        folder = self.root / 'not-codex'
        folder.mkdir()
        (folder / 'notes.json').write_text('{}', encoding='utf-8')
        active = self.store.generation(self.ident)
        with self.assertRaisesRegex(ValueError, 'No supported conversations found in this source.'):
            import_source(self.store, self.ident, folder, 'codex')
        self.assertEqual(self.store.generation(self.ident), active)

    def zstd_warning(self, count):
        return {'code': 'zstd_unsupported', 'count': count, 'message': 'Compressed Codex sessions need Python 3.14 or newer.'}

    @unittest.skipUnless(ZSTD, 'needs Python 3.14 compression.zstd')
    def test_zst_sessions_are_imported_once_zstd_is_available(self):
        with mock.patch.object(importers, '_zstd', None):
            first = self.run_import()
        self.assertEqual([w for w in first['warnings'] if w['code'] == 'zstd_unsupported'], [self.zstd_warning(1)])
        self.assertEqual(first['total_sessions'], 2)
        generation = self.store.generation(self.ident)
        manifest = json.loads((generation / codex_source.MANIFEST).read_text(encoding='utf-8'))['default']
        self.assertFalse(any(relative.endswith('.zst') for relative in manifest))
        self.assertNotIn('zstd_skipped', json.loads((generation / 'imports.json').read_text(encoding='utf-8'))[-1])
        second = self.run_import()
        self.assertFalse(second['unchanged'])
        self.assertEqual(second['total_sessions'], 3)
        self.assertEqual([m['text'] for m in self.messages(CHILD)], ['Fictional child'])

    def test_zst_only_change_without_zstd_is_unchanged_with_warning(self):
        fake = self.home / 'archived_sessions' / f'rollout-2026-01-05T10-00-00-{NEW}.jsonl.zst'
        fake.write_bytes(b'fictional, never read')
        count = sum(r.endswith('.zst') for r in rollout_relatives(self.home))
        with mock.patch.object(importers, '_zstd', None):
            self.run_import()
            active = self.store.generation(self.ident)
            fake.write_bytes(b'fictional, changed and never read')
            result = self.run_import()
        self.assertTrue(result['unchanged'])
        self.assertEqual(result['warnings'], [self.zstd_warning(count)])
        self.assertEqual(self.store.generation(self.ident), active)

    def test_only_zst_rollouts_without_zstd_raises(self):
        folder = self.root / 'compressed-only'
        (folder / 'archived_sessions').mkdir(parents=True)
        (folder / 'archived_sessions' / f'rollout-2026-01-05T10-00-00-{NEW}.jsonl.zst').write_bytes(b'fictional, never read')
        active = self.store.generation(self.ident)
        with mock.patch.object(importers, '_zstd', None):
            with self.assertRaisesRegex(ValueError, r'^Compressed Codex sessions need Python 3\.14 or newer\.$'):
                import_source(self.store, self.ident, folder, 'codex')
        self.assertEqual(self.store.generation(self.ident), active)

    def test_new_session_file_is_added(self):
        self.run_import()
        write_rollout(self.home, 'sessions/2026/01/06', NEW, [meta(NEW), user(1, 'Fictional new chat')])
        report = self.run_import()
        self.assertFalse(report['unchanged'])
        self.assertEqual((report['total_sessions'], report['superseded_removed']), (4, 0))
        self.assertEqual([m['text'] for m in self.messages(NEW)], ['Fictional new chat'])
        generation = self.store.generation(self.ident)
        self.assertTrue(all((generation / m['source_path']).is_file() for m in self.all_messages() if m['source_path']))

    def test_new_file_without_complete_first_line_is_retried_later(self):
        self.run_import()
        active = self.store.generation(self.ident)
        first = json.dumps(meta(NEW)) + '\n'
        path = self.home / 'sessions' / '2026' / '01' / '06' / f'rollout-2026-01-06T10-00-00-{NEW}.jsonl'
        path.parent.mkdir(parents=True)
        path.write_text(first[:len(first) // 2], encoding='utf-8')
        result = self.run_import()
        self.assertEqual(result, {'sessions': 0, 'messages': 0, 'warnings': [{'code': 'no_complete_sessions', 'count': 1}], 'unchanged': True})
        self.assertEqual(self.store.generation(self.ident), active)
        path.write_text(first + json.dumps(user(1, 'Fictional new chat')) + '\n', encoding='utf-8')
        self.assertFalse(self.run_import()['unchanged'])
        self.assertEqual([m['text'] for m in self.messages(NEW)], ['Fictional new chat'])

    def test_later_branch_file_keeps_thread_start_time(self):
        self.run_import()
        (before,) = self.query('SELECT created_at FROM sessions WHERE native_id=?', MAIN)
        write_rollout(self.home, 'sessions/2026/01/05', MAIN, [
            meta(MAIN, ts='2026-01-05T10:09:00Z', history_base={'thread_id': MAIN, 'end_ordinal_exclusive': 2, 'end_byte_offset': 1}),
            {**user(3, 'Branch question', ident=False), 'timestamp': '2026-01-05T10:10:00Z'}], name_id=NEW)
        self.assertFalse(self.run_import()['unchanged'])
        (after,) = self.query('SELECT created_at, updated_at FROM sessions WHERE native_id=?', MAIN)
        self.assertEqual(before['created_at'], '2026-01-05T10:00:00Z')
        self.assertEqual((after['created_at'], after['updated_at']), (before['created_at'], '2026-01-05T10:10:00Z'))
        self.assertEqual([m['text'] for m in self.messages(MAIN)], ['Fictional main', 'Branch question'])

    def test_cut_off_last_line_is_completed_by_next_update(self):
        main = self.main_file()
        line = json.dumps(assistant(5, 'Finished answer')) + '\n'
        with main.open('a', encoding='utf-8') as stream:
            stream.write(line[:len(line) // 2])
        first = self.run_import()
        self.assertIn('invalid_jsonl_row', [w['code'] for w in first['warnings']])
        self.assertNotIn('Finished answer', [m['text'] for m in self.messages(MAIN)])
        with main.open('a', encoding='utf-8') as stream:
            stream.write(line[len(line) // 2:])
        self.run_import()
        self.assertEqual([m['text'] for m in self.messages(MAIN)].count('Finished answer'), 1)

    def test_progress_rises_during_the_index_step(self):
        calls = []
        import_source(self.store, self.ident, self.home, 'codex', progress=lambda phase, percent: calls.append((phase, percent)))
        percents = [percent for _, percent in calls]
        self.assertTrue(all(a < b for a, b in zip(percents, percents[1:])), calls)
        self.assertTrue(any(55 < percent < 90 for percent in percents), calls)
        self.assertTrue(all(phase == 'index' for phase, percent in calls if 55 <= percent < 90), calls)

    def test_cli_accepts_codex_provider(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            code = cli.main(['--home', str(self.store.home), 'import', self.ident, str(self.home), '--provider', 'codex'])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())['provider'], 'codex')
