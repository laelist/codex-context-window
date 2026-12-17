"""Synthetic rollout tests. These never access a user's Codex home."""
import io
import json
import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import window_status as ws


BASE = 1700000000
MODEL = "test-current"
META = dict(context_window=272000, max_context_window=872000,
            effective_context_window_percent=95)


def event(at, kind, **payload):
    stamp = datetime.fromtimestamp(BASE + at, timezone.utc).isoformat()
    if kind in ("task_started", "token_count"):
        payload.update(type=kind)
        kind = "event_msg"
    return json.dumps(dict(timestamp=stamp, type=kind, payload=payload), ensure_ascii=False).encode() + b"\n"


def start(at=0, model=MODEL):
    return (event(at, "task_started", turn_id=str(at)) +
            event(at + 1, "turn_context", turn_id=str(at), model=model))


def count(at, used=192000, total=580910, window=475000):
    return event(at, "token_count", info={
        "model_context_window": window,
        "total_token_usage": {"total_tokens": total},
        "last_token_usage": {"input_tokens": used, "output_tokens": 0, "total_tokens": used},
    })


class WindowStatusTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / "sessions" / "synthetic.jsonl"
        self.path.parent.mkdir()
        self.config = self.home / "config.toml"
        self.config.write_bytes(b"model_context_window = 500000\n")
        os.utime(self.config, (BASE - 1, BASE - 1))

    def display(self):
        rows = [("test", "Synthetic", "stale-model", str(self.path))]
        with patch.object(ws, "codex_home", return_value=self.home), \
             patch.object(ws, "catalog", return_value={MODEL: META}), \
             patch.object(ws, "usage_note", return_value=("", "")):
            return ws.status(500000, "other", None, "test", rows, display=True)

    def test_large_turn_and_oversized_tail(self):
        giant = event(2, "response_item", text="x" * (5 * 1024 * 1024))
        many = event(2, "response_item", text="x" * 500) * 9000
        for middle, tail in ((many, b""), (giant, b""), (b"", giant)):
            with self.subTest(middle=len(middle), tail=len(tail)):
                self.path.write_bytes(start() + middle + count(3) + tail)
                result = self.display()
                self.assertEqual(result["slug"], MODEL)
                self.assertEqual(result["verification"], ws.tr("已生效"))
                self.assertEqual(result["percent"], "40.4%")
                self.assertIn("192K", result["amount"])

    def test_duplicate_counter_and_zero_do_not_change_last_request(self):
        self.path.write_bytes(start() + count(2, 81000, 220000) + count(3) +
                              count(4) + count(5, 0))
        self.assertEqual(ws.record(self.home, self.path),
                         dict(start=BASE, model=MODEL, time=BASE + 3, window=475000, used=192000))

    def test_new_turn_without_a_request_never_uses_previous_turn(self):
        for tail in (b"", count(10, 0), event(10, "token_count", info={
                "model_context_window": 475000, "total_token_usage": {"total_tokens": 580910}})):
            with self.subTest(tail=len(tail)):
                self.path.write_bytes(start(model="old") + count(3) + start(8) + tail)
                result = self.display()
                self.assertEqual(result["slug"], MODEL)
                self.assertEqual(result["verification"], ws.tr("等待新请求"))
                self.assertEqual(result["percent"], "")

    def test_previous_request_replayed_in_a_new_turn_does_not_verify_it(self):
        for previous in (count(3), count(3) + count(4, 0)):
            with self.subTest(size=len(previous)):
                self.path.write_bytes(start(model="old") + previous + start(8) + count(10))
                self.assertEqual(ws.record(self.home, self.path), {"start": BASE + 8, "model": MODEL})
                self.assertEqual(self.display()["verification"], ws.tr("等待新请求"))

    def test_cross_turn_replays_are_independent_of_chunk_alignment(self):
        old = start(model="old") + count(3)
        new = start(8) + count(10)
        repeated = event(4, "turn_context", turn_id="0", model="old")
        os.utime(self.config, (BASE + 5, BASE + 5))
        for gap, tail in ((b"", 64780), (b"", 64901), (repeated, 0),
                          (event(4, "response_item", text="x" * 66560), 0)):
            with self.subTest(gap=len(gap), tail=tail):
                self.path.write_bytes(old + gap + new + event(11, "response_item", text="x" * tail))
                result = self.display()
                self.assertEqual(result["verification"], ws.tr("等待新请求"))
                self.assertEqual((result["slug"], result["percent"]), (MODEL, ""))

    def test_skips_empty_and_zero_only_turns_when_checking_a_replay(self):
        for empty in (start(5), start(5) + count(7, 0)):
            with self.subTest(size=len(empty)):
                self.path.write_bytes(start(model="old") + count(3) + empty + start(8) + count(10))
                self.assertEqual(ws.record(self.home, self.path), {"model": MODEL, "start": BASE + 8})

    def test_explicit_request_turn_must_match_the_active_turn(self):
        for header in (start(8), event(8, "task_started", turn_id="8")):
            for turn in ("0", "8"):
                with self.subTest(header=len(header), turn=turn):
                    request = json.loads(count(10))
                    request["payload"]["turn_id"] = turn
                    self.path.write_bytes(header + json.dumps(request).encode())
                    self.assertEqual("window" in ws.record(self.home, self.path), turn == "8")

    def test_distinct_request_survives_nearby_older_counter(self):
        for readings in (count(10, total=800000), count(10, used=180000),
                         count(9, total=380000) + count(10)):
            with self.subTest(readings=readings):
                self.path.write_bytes(start(model="old") + count(3) + start(8) + readings)
                result = ws.record(self.home, self.path)
                self.assertEqual((result["model"], result["time"]), (MODEL, BASE + 10))

    def test_same_turn_id_with_a_new_model_is_not_a_duplicate_context(self):
        self.path.write_bytes(start(model="old") + count(3) +
                              event(4, "turn_context", turn_id="0", model=MODEL))
        self.assertEqual(ws.record(self.home, self.path), {"model": MODEL})

    def test_repeated_context_in_same_turn_retains_its_request(self):
        repeated = event(4, "turn_context", turn_id="0", model=MODEL)
        self.path.write_bytes(start() + count(3) + repeated + count(5, 0))
        self.assertEqual(ws.record(self.home, self.path),
                         dict(model=MODEL, start=BASE, time=BASE + 3, used=192000, window=475000))

    def test_oversized_context_without_a_task_marker_is_a_boundary(self):
        context = event(5, "turn_context", turn_id="next", model=MODEL, instructions="x" * 5000000)
        self.path.write_bytes(start(model="old") + count(3) + context)
        self.assertEqual(ws.record(self.home, self.path), {})

    def test_configuration_changed_during_the_turn(self):
        self.path.write_bytes(start() + count(3) + count(6, 0))
        os.utime(self.config, (BASE + 2, BASE + 2))
        self.assertEqual(self.display()["verification"], ws.tr("上次记录 · 待新请求"))

    def test_oversized_task_start_cannot_expose_an_old_request(self):
        for line in (event(5, "task_started", description="x" * 5000000),
                     event(5, "task_started").rstrip()[:-2]):
            with self.subTest(size=len(line)):
                self.path.write_bytes(start(model="old") + count(3) + line)
                self.assertNotIn("window", ws.record(self.home, self.path))

    def test_split_lines_non_ascii_and_unfinished_tail(self):
        for suffix in (b"", b"\r\n", b'\n{"type":"event_msg","payload":'):
            with self.subTest(suffix=len(suffix)), patch.object(ws, "_BLOCK_SIZE", 17):
                self.path.write_bytes(start(model="测试").replace(b"\n", b"\r\n") +
                                      count(3).rstrip() + suffix)
                record = ws.record(self.home, self.path)
                self.assertEqual((record["model"], record["used"]), ("测试", 192000))

    def test_context_switch_without_a_task_marker_does_not_relabel_old_usage(self):
        self.path.write_bytes(start(model="old") + count(3) +
                              event(4, "turn_context", turn_id="next", model=MODEL))
        self.assertEqual(ws.record(self.home, self.path), {"model": MODEL})

    def test_component_counts_without_a_request_total(self):
        self.path.write_bytes(start() + event(3, "token_count", info={
            "model_context_window": 475000,
            "last_token_usage": {"input_tokens": 120, "cached_input_tokens": 110,
                                 "output_tokens": 25, "reasoning_output_tokens": 13},
            "total_token_usage": {"total_tokens": 890120},
        }))
        self.assertEqual(ws.record(self.home, self.path)["used"], 145)

    def test_malformed_counters_cannot_replace_a_valid_request(self):
        self.path.write_bytes(start() + count(3) + count(4, -1) +
                              count(5, True) + count(6, 1, window="unknown"))
        self.assertEqual(ws.record(self.home, self.path)["time"], BASE + 3)

    def test_replay_check_limits_reads_to_the_previous_request_or_empty_turn_cap(self):
        gap = event(5, "response_item", text="x" * 250000)
        prior = start(model="old") + count(3) + gap
        latest = start(20) + count(24)
        # Stop at a valid previous count, the empty-turn cap or an
        # already changed counter within the current turn.
        for prefix, needed in (
            (prior + start(8) + gap, count(11, total=380000) + gap + latest),
            (prior, start(8) + count(10, total=380000) + start(12) + gap + latest),
            (prior, b"".join(start(i) for i in range(4, 20, 2)) + latest),
            (prior, start(20) + count(22, total=380000) + count(24)),
        ):
            with self.subTest(prefix=len(prefix), needed=len(needed)):
                stream = io.BytesIO(prefix + needed)
                with patch.object(stream, "read", wraps=stream.read) as read:
                    result = ws._current_turn(stream)
                self.assertEqual(result["time"], BASE + 24)
                sizes = [call.args[0] for call in read.call_args_list]
                self.assertTrue(all(0 < size <= 64 * 1024 for size in sizes))
                self.assertLess(sum(sizes), len(needed) + ws._BLOCK_SIZE)

    @unittest.skipUnless(os.name == "nt", "Windows extended rollout paths")
    def test_windows_extended_paths_are_the_same_session(self):
        self.path.write_bytes(start() + count(3))
        prefix = "\\\\?\\"
        expected = ws.record(self.home, self.path)
        self.assertEqual(expected["window"], 475000)
        self.assertEqual(ws.record(self.home, prefix + str(self.path)), expected)
        self.assertEqual(ws.record(Path(prefix + str(self.home)), self.path), expected)
        outside = self.home / "outside.jsonl"
        outside.write_bytes(self.path.read_bytes())
        self.assertEqual(ws.record(self.home, prefix + str(outside)), {})
        self.assertEqual(ws.record(self.home, prefix + str(self.path.parent / ".." / outside.name)), {})

    @unittest.skipUnless(os.name == "nt", "Windows extended home paths")
    def test_windows_extended_home_lists_recent_threads(self):
        import sqlite3
        db = sqlite3.connect(self.home / "state_5.sqlite")
        try:
            db.execute("CREATE TABLE threads(id,title,model,rollout_path,updated_at,archived,source)")
            db.execute("INSERT INTO threads VALUES(?,?,?,?,?,?,?)",
                       ("sample", "Test", MODEL, str(self.path), BASE, 0, "desktop"))
            db.commit()
        finally:
            db.close()
        rows = ws.recent(self.home)
        self.assertEqual(len(rows), 1)
        self.assertEqual(ws.recent(Path("\\\\?\\" + str(self.home))), rows)

    @unittest.skipUnless(os.name == "nt", "Windows UNC database paths")
    def test_windows_unc_database_uri_uses_an_empty_authority(self):
        # Inspect URI spelling without attempting to resolve a network share.
        share = Path(r"\\server\share\test #1\state.sqlite")
        with patch.object(Path, "resolve", lambda path: path):
            for name in (share, Path(r"\\?\UNC\server\share\test #1\state.sqlite")):
                self.assertEqual(ws.read_only_uri(name), "file:////server/share/test%20%231/state.sqlite?mode=ro")

    def test_scope_is_limited_to_session_jsonl(self):
        for path in (self.home / "private.jsonl", self.path.with_suffix(".txt")):
            path.write_bytes(start() + count(3))
            self.assertEqual(ws.record(self.home, path), {})


if __name__ == "__main__":
    unittest.main()
