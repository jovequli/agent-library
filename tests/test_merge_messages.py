"""merge_messages must keep its exact results and stay fast for very long sessions. Data is synthetic."""
import copy
import json
import random
import time
import unittest

from agent_library.ingest import merge_messages


# Verbatim copy of ingest.merge_messages as of b18874e (only the name differs). It is the
# behavioral contract: the faster version must return identical results for every input.
def reference_merge_messages(old: list[dict], incoming: list[dict], stale: bool) -> tuple[list[dict], int]:
    """Union native blocks, retaining source order and expanded response snapshots."""
    existing = {m["native_id"]: m for m in old}
    order = [m["native_id"] for m in old]
    retained = 0
    cursor = None
    for index, message in enumerate(incoming):
        key = message["native_id"]
        previous = existing.get(key)
        if previous:
            older_snapshot = previous["text"].startswith(message["text"]) and len(previous["text"]) > len(message["text"])
            if older_snapshot or (stale and not message["text"].startswith(previous["text"])):
                retained += 1
            else:
                message["id"] = previous["id"]
                if previous["text"] != message["text"] and not message["text"].startswith(previous["text"]):
                    metadata = json.loads(message["metadata_json"])
                    versions = json.loads(previous["metadata_json"]).get("previous_versions", [])
                    metadata["previous_versions"] = [*versions[-15:], {"text": previous["text"], "source_path": previous["source_path"], "source_line": previous["source_line"]}]
                    message["metadata_json"] = json.dumps(metadata, ensure_ascii=False)
                existing[key] = message
        else:
            if cursor is not None:
                position = order.index(cursor) + 1
            else:
                following = next((m["native_id"] for m in incoming[index + 1:] if m["native_id"] in existing), None)
                if following:
                    position = order.index(following)
                elif message["created_at"]:
                    position = next((i for i, k in enumerate(order) if existing[k]["created_at"] and existing[k]["created_at"] > message["created_at"]), len(order))
                else:
                    position = len(order)
            order.insert(position, key)
            existing[key] = message
        cursor = key
    result = [existing[k] for k in order]
    for ordinal, message in enumerate(result):
        message["ordinal"] = ordinal
    return result, retained


KEYS = [f'k{i}' for i in range(8)] + ['']  # '' takes the falsy `following` branch
TEXTS = ['', 'a', 'ab', 'abc', 'abd', 'b', 'ba']  # prefixes model growing and older snapshots
DATES = ['', '', '2026-01-01T00:00:00Z', '2026-01-02T00:00:00Z', '2026-01-03T00:00:00Z']


def record(rng, key, tag):
    versions = [{'text': f'v{i}', 'source_path': 'sources/r0/x.jsonl', 'source_line': i} for i in range(rng.choice([0, 0, 2, 20]))]
    return {'id': f'{tag}-{key}-{rng.randrange(3)}', 'session_id': 's', 'ordinal': -1, 'native_id': key, 'role': 'assistant', 'kind': 'text',
            'text': rng.choice(TEXTS), 'created_at': rng.choice(DATES), 'source_path': f'sources/{tag}/x.jsonl', 'source_line': rng.randrange(1, 9),
            'parent_id': None, 'media_json': '[]', 'metadata_json': json.dumps({'previous_versions': versions} if versions else {'tool_id': tag})}


def random_case(rng):
    old_keys = rng.sample(KEYS, rng.randrange(len(KEYS) + 1))
    fresh = [k for k in KEYS if k not in old_keys]
    shape = rng.choice(['random', 'append', 'prefix', 'interleave'])
    if shape == 'random':
        new_keys = rng.sample(KEYS, rng.randrange(len(KEYS) + 1))
    elif shape == 'append':
        new_keys = old_keys + rng.sample(fresh, rng.randrange(len(fresh) + 1))
    elif shape == 'prefix':
        new_keys = old_keys[:rng.randrange(len(old_keys) + 1)]
    else:
        new_keys = list(old_keys)
        for key in rng.sample(fresh, rng.randrange(len(fresh) + 1)):
            new_keys.insert(rng.randrange(len(new_keys) + 1), key)
    # Rare inputs the importer does not produce, so the contract also covers them.
    for keys in (old_keys, new_keys):
        if keys and rng.random() < 0.05:
            keys.insert(rng.randrange(len(keys) + 1), rng.choice(keys))
        if rng.random() < 0.03:
            keys.insert(rng.randrange(len(keys) + 1), None)
    return [record(rng, k, 'old') for k in old_keys], [record(rng, k, 'new') for k in new_keys], rng.random() < 0.5


def synthetic(count):
    return [{'id': f'id-{i}', 'session_id': 's', 'ordinal': i, 'native_id': f'ord:{i}', 'role': 'tool', 'kind': 'tool',
             'text': f'fictional output {i}', 'created_at': f'2026-01-05T10:00:00.{i:06d}Z', 'source_path': 'sources/r1/x.jsonl',
             'source_line': i + 2, 'parent_id': None, 'media_json': '[]', 'metadata_json': '{}'} for i in range(count)]


class MergeMessagesTests(unittest.TestCase):
    def test_matches_reference_on_random_inputs(self):
        rng = random.Random(20261213)
        for case in range(20_000):
            old, incoming, stale = random_case(rng)
            expected_old, expected_incoming = copy.deepcopy(old), copy.deepcopy(incoming)
            expected = reference_merge_messages(expected_old, expected_incoming, stale)
            actual = merge_messages(old, incoming, stale)
            detail = f'case {case}: old={[m["native_id"] for m in expected_old]} incoming={[m["native_id"] for m in expected_incoming]} stale={stale}'
            self.assertEqual(actual, expected, detail)
            self.assertEqual((old, incoming), (expected_old, expected_incoming), detail)

    def test_long_session_first_import_and_append_update_are_fast(self):
        for old_count in (0, 99_000):
            old, incoming = synthetic(old_count), synthetic(100_000)
            started = time.perf_counter()
            merged, retained = merge_messages(old, incoming, False)
            elapsed = time.perf_counter() - started
            self.assertEqual([m['native_id'] for m in merged], [f'ord:{i}' for i in range(100_000)])
            self.assertEqual(retained, 0)
            self.assertLess(elapsed, 5, f'{old_count} old messages took {elapsed:.1f} s')


if __name__ == '__main__':
    unittest.main()
