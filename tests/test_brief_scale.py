"""Long sessions stay fast: the rule brief, the agent harness prompt and its checks (generated fictional records).

The 15,000-record session always runs. The 150,000-record one takes about half a minute to import, so it runs
only with ``AGENT_LIBRARY_SCALE_TESTS=1``.
"""
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:  # also run as `-m unittest tests.test_brief_scale`
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_codex import item, meta, write_index, write_rollout  # noqa: E402
from agent_library import brief, harness, protect  # noqa: E402
from agent_library.core import LibraryStore  # noqa: E402
from agent_library.ingest import import_source  # noqa: E402

SESSION = '01b00000-0000-7000-8000-0000000000c1'
WORDS = ('签名', '安装', 'iphone', 'deploy', 'build', 'server', '脚本', 'config', 'test', 'model', '数据', 'river', 'basin')


def _time(i):
    day, second = divmod(i * 7, 86400)
    return f'2026-01-{1 + day % 28:02d}T{second // 3600:02d}:{second // 60 % 60:02d}:{second % 60:02d}Z'


def long_session_rows(records):
    """A Codex rollout of about ``records`` records: a user request every 60 records, then tool calls and outputs,
    with a short assistant reply every few calls."""
    rows, n, i = [meta(SESSION, ts=_time(0), cwd='/demo/long')], 1, 0
    while i < records:
        if i % 60 == 0:
            topic = ' '.join(WORDS[(i // 60 + k) % len(WORDS)] for k in range(4))
            rows.append(item(n, {'type': 'message', 'role': 'user', 'id': f'm{n}', 'content': [
                {'type': 'input_text', 'text': f'请帮我处理 {topic} 第 {i} 步，路径 /demo/long/w{i % 97}/run.py'}]}, _time(i)))
            n, i = n + 1, i + 1
        rows.append(item(n, {'type': 'function_call', 'id': f'f{n}', 'call_id': f'c{n}', 'name': 'exec_command',
                             'arguments': json.dumps({'cmd': f'python3 /demo/long/w{i % 97}/run.py --step {i} ' + 'x' * 150})}, _time(i)))
        n, i = n + 1, i + 1
        output = json.dumps({'output': f'line {i} ok\n' * 40, 'metadata': {'exit_code': 0}})
        rows.append(item(n, {'type': 'function_call_output', 'call_id': f'c{n - 1}', 'output': output}, _time(i)))
        n, i = n + 1, i + 1
        if i % 6 == 0:
            rows.append(item(n, {'type': 'message', 'role': 'assistant', 'id': f'm{n}', 'content': [
                {'type': 'output_text', 'text': f'完成了第 {i} 步，结果在 /demo/long/out{i % 50}.txt。'}]}, _time(i)))
            n, i = n + 1, i + 1
    return rows


class LongSessionTests(unittest.TestCase):
    RECORDS = 15_000
    # 3 s → 8 s: GitHub's shared macOS and Windows runners took 3.6–3.9 s where a desktop Mac takes about 1.6 s.
    # 8 s still catches a real slowdown (a quadratic step takes minutes at this size).
    SECONDS = 8.0

    @classmethod
    def setUpClass(cls):
        cls.base = Path(tempfile.mkdtemp(prefix='al-long-')).resolve()
        cls.store = LibraryStore(cls.base / 'home')
        cls.library = cls.store.create('Fictional long session')['id']
        codex = cls.base / 'codex'
        write_rollout(codex, 'sessions/2026/01/01', SESSION, long_session_rows(cls.RECORDS))
        write_index(codex, [{'id': SESSION, 'thread_name': 'Long synthetic', 'updated_at': _time(cls.RECORDS)}])
        import_source(cls.store, cls.library, codex, 'codex')
        with contextlib.closing(cls.store.connect(cls.library)) as db:
            cls.session = db.execute('SELECT id FROM sessions').fetchone()[0]

    @classmethod
    def tearDownClass(cls):
        protect.unlock_tree(cls.base)
        shutil.rmtree(cls.base, ignore_errors=True)

    def timed(self, call):
        start = time.perf_counter()
        value = call()
        return value, time.perf_counter() - start

    def test_check_refined_is_fast(self):
        for mode, lang in (('b', 'en'), ('a', 'zh-CN')):
            text = brief.render_brief(brief.build_brief(self.store, self.library, self.session, lang=lang), mode=mode)
            checked, seconds = self.timed(lambda: harness.check_refined(self.store, self.library, self.session, text, mode=mode, lang=lang))
            self.assertFalse(checked['over_budget'])
            self.assertLess(seconds, self.SECONDS, (mode, lang))

    def test_agent_prompt_is_fast_and_its_skeleton_is_capped(self):
        for mode, lang in (('b', 'en'), ('a', 'zh-CN')):
            result, seconds = self.timed(lambda: harness.agent_prompt(self.store, self.library, self.session, mode=mode, lang=lang))
            self.assertLess(seconds, self.SECONDS, (mode, lang))
            _, skeleton = harness._skeleton(self.store, self.library, self.session, '', mode, lang)
            self.assertLessEqual(len(skeleton), harness.skeleton_budget(mode, lang))
            self.assertEqual(harness.skeleton_budget(mode, lang), 4 * brief.BUDGETS[(mode, lang)])
            self.assertIn(skeleton, result['prompt'])


@unittest.skipUnless(os.environ.get('AGENT_LIBRARY_SCALE_TESTS'), 'set AGENT_LIBRARY_SCALE_TESTS=1 for the 150,000-record session')
class VeryLongSessionTests(LongSessionTests):
    RECORDS = 150_000
    # Ruling F-16: 15 s → 16.5 s. The handoff-v2 fix round's brief features (unlabelled-token masking, stale-value marks,
    # check-first, owner asks) make build_brief about 10 % slower here, and agent_prompt builds the brief twice (its
    # skeleton, then the copy's handoff text); measured back to back at load ≈ 5: 13.5 s before the round, 14.8–15.2 s after.
    SECONDS = 16.5


if __name__ == '__main__':
    unittest.main()
