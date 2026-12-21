import importlib.util
import json
import os
import selectors
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


# chezmoi は working tree をそのまま配るので、import で出来る __pycache__ が ~/.codex/scripts に入らないよう書かせない。
sys.dont_write_bytecode = True
IMPL_PATH = str(Path(__file__).parents[1] / "executable_statusline_tps.py")
SPEC = importlib.util.spec_from_file_location("statusline_tps", IMPL_PATH)
statusline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(statusline)
THREAD_ID = "00000000-0000-4000-8000-000000000001"
SUBAGENT_ID = "00000000-0000-4000-8000-000000000002"
HANDSHAKE = (
    {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
    {"method": "notifications/initialized"},
)


def snapshot(service_tier="fast"):
    return {
        "thread": {
            "id": THREAD_ID,
            "model": {"display_name": "gpt-6.3-astra", "reasoning_level": "low", "service_tier": service_tier},
            "agent": {"state": "working"},
            "workspace": {"cwd": "/some/dir"},
            "usage": {"context": {"used_percentage": 12.0}},
        },
        "account": {"rate_limits": [{
            "limit_id": "codex", "limit_name": None,
            "primary_limit": {"used_percent": 12.0, "window_minutes": 300, "resets_at": None},
            "secondary_limit": {"used_percent": 3.0, "window_minutes": 10080, "resets_at": None},
        }]},
        "app": {"cli_version": "0.180.0-alpha.8", "ui_extensions_version": 1, "display_mode": "standard"},
        "config": {"statusline_items": []},
    }


def nodes(node):
    if isinstance(node, dict):
        yield node
        for child in node.get("children", []):
            yield from nodes(child)


def leaves(node):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for child in node.get("children", []):
            yield from leaves(child)


def line(timestamp, kind, payload):
    return json.dumps({"timestamp": timestamp, "type": kind, "payload": payload}) + "\n"


def event(timestamp, event_type):
    return line(timestamp, "event_msg", {"type": event_type})


def message(timestamp, role, text):
    part = "input_text" if role == "user" else "output_text"
    return line(timestamp, "response_item", {"type": "message", "role": role, "content": [{"type": part, "text": text}]})


def usage_record(timestamp, output_tokens, thread_id=THREAD_ID):
    return line(timestamp, "token_usage_record", {
        "thread_id": thread_id, "turn_id": "turn-1", "response_id": "resp_dummy", "model": "gpt-6.3-astra",
        "usage": {"input_tokens": 1000, "cached_input_tokens": 0, "cache_write_input_tokens": 0,
                  "output_tokens": output_tokens, "reasoning_output_tokens": 0, "total_tokens": 1000 + output_tokens},
    })


FIRST_RESPONSE = [
    event("2026-12-20T20:34:59.229Z", "task_started"),
    message("2026-12-20T20:34:59.439Z", "user", "hi"),
    event("2026-12-20T20:35:01.893Z", "item_completed"),
    message("2026-12-20T20:35:01.895Z", "assistant", "looking"),
    line("2026-12-20T20:35:03.557Z", "response_item", {"type": "custom_tool_call", "call_id": "c1", "name": "exec", "input": "ls"}),
    usage_record("2026-12-20T20:35:03.558Z", 191),
]
RESPONSE_AFTER_TOOL = [
    line("2026-12-20T20:35:44.942Z", "response_item", {"type": "custom_tool_call_output", "call_id": "c1", "output": "dummy"}),
    line("2026-12-20T20:35:44.944Z", "event_msg", {"type": "token_count", "info": {"last_token_usage": {"output_tokens": 191}}}),
    event("2026-12-20T20:36:54.308Z", "item_completed"),
    message("2026-12-20T20:36:54.313Z", "assistant", "done"),
    usage_record("2026-12-20T20:36:54.314Z", 4852),
]


def tracked(lines):
    tracker = statusline.TpsTracker(THREAD_ID)
    for raw in lines:
        tracker.feed(raw)
    return tracker


class TpsTrackerTests(unittest.TestCase):
    def test_first_response_speed_is_measured_from_the_user_message(self):
        self.assertAlmostEqual(tracked(FIRST_RESPONSE).tps, 46.37, places=2)

    def test_response_after_a_tool_is_measured_from_the_tool_output_not_later_events(self):
        self.assertAlmostEqual(tracked(FIRST_RESPONSE + RESPONSE_AFTER_TOOL).tps, 69.94, places=2)

    def test_usage_record_of_another_thread_does_not_change_the_speed(self):
        subagent = [message("2026-12-20T20:37:00.000Z", "user", "sub"), usage_record("2026-12-20T20:37:01.000Z", 50, SUBAGENT_ID)]
        self.assertAlmostEqual(tracked(FIRST_RESPONSE + RESPONSE_AFTER_TOOL + subagent).tps, 69.94, places=2)

    def test_resampled_response_without_new_input_is_measured_from_the_previous_usage_record(self):
        resample = [usage_record("2026-12-20T20:35:05.558Z", 200)]
        self.assertAlmostEqual(tracked(FIRST_RESPONSE + resample).tps, 100.0, places=2)

    def test_usage_record_of_another_thread_does_not_bound_the_start_of_a_resampled_response(self):
        lines = [usage_record("2026-12-20T20:35:04.558Z", 50, SUBAGENT_ID), usage_record("2026-12-20T20:35:05.558Z", 200)]
        self.assertAlmostEqual(tracked(FIRST_RESPONSE + lines).tps, 100.0, places=2)

    def test_tracker_without_any_lines_has_no_speed(self):
        self.assertIsNone(statusline.TpsTracker(THREAD_ID).tps)

    def test_usage_record_without_earlier_model_input_has_no_speed(self):
        self.assertIsNone(tracked([message("2026-12-20T20:35:01.895Z", "assistant", "x"), usage_record("2026-12-20T20:35:03.558Z", 191)]).tps)

    def test_malformed_line_is_ignored(self):
        lines = FIRST_RESPONSE + ["{not json\n"] + RESPONSE_AFTER_TOOL
        self.assertAlmostEqual(tracked(lines).tps, 69.94, places=2)


class StdioProtocolTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.codex_home = home.name

    def exchange(self, *messages):
        wire = "".join(json.dumps({"jsonrpc": "2.0", **m}) + "\n" for m in messages)
        result = subprocess.run(
            [sys.executable, "-u", IMPL_PATH], input=wire, capture_output=True, encoding="utf-8",
            check=True, timeout=10, env={**os.environ, "CODEX_HOME": self.codex_home},
        )
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r["id"] for r in replies], [m["id"] for m in messages if "id" in m])
        for reply in replies:
            self.assertNotIn("error", reply)
        return [r["result"] for r in replies]

    def uri(self):
        _, listed = self.exchange(*HANDSHAKE, {"id": 2, "method": "tools/list"})
        (tool,) = listed["tools"]
        (entry,) = tool["_meta"]["openai/ui"]["entrypoints"]
        self.assertEqual(entry["type"], "statusline")
        return entry["resourceUri"]

    def read_footer(self, state):
        uri = self.uri()
        _, reply = self.exchange(*HANDSHAKE, {"id": 2, "method": "resources/read", "params": {
            "uri": uri, "_meta": {"com.openai/codex-statusline-state": state}}})
        (item,) = reply["contents"]
        self.assertEqual((item["uri"], item["mimeType"]), (uri, "application/json"))
        return json.loads(item["text"])

    def test_tools_list_advertises_a_single_statusline_entrypoint_with_a_ui_resource(self):
        self.assertTrue(self.uri().startswith("ui://"))

    def test_footer_without_rollout_shows_model_fast_badge_context_and_limits_but_no_speed(self):
        row = self.read_footer(snapshot("fast"))
        self.assertEqual(row["type"], "row")
        self.assertEqual(row["props"], {"gap": 1, "rowGap": 0, "wrap": "wrap"})
        texts = list(leaves(row))
        for expected in ("gpt-6.3-astra low", "ctx 12%", "5h 12%", "wk 3%"):
            self.assertIn(expected, texts)
        self.assertIn(["fast"], [n["children"] for n in nodes(row) if n.get("type") == "badge"])
        self.assertFalse([t for t in texts if t.endswith("tok/s")])

    def test_footer_for_normal_service_tier_has_no_fast_leaf(self):
        texts = list(leaves(self.read_footer(snapshot("normal"))))
        self.assertIn("gpt-6.3-astra low", texts)
        self.assertNotIn("fast", texts)

    def test_footer_shows_speed_of_the_snapshot_threads_rollout_and_none_for_a_thread_without_rollout(self):
        day = Path(self.codex_home, "sessions", "2026", "12", "21")
        day.mkdir(parents=True)
        (day / f"rollout-2026-12-21T05-34-34-{THREAD_ID}.jsonl").write_text("".join(FIRST_RESPONSE + RESPONSE_AFTER_TOOL))
        other = snapshot()
        other["thread"]["id"] = SUBAGENT_ID
        uri = self.uri()
        _, own, unknown = self.exchange(*HANDSHAKE, *(
            {"id": i, "method": "resources/read", "params": {"uri": uri, "_meta": {"com.openai/codex-statusline-state": state}}}
            for i, state in ((2, snapshot()), (3, other))
        ))
        own_row, unknown_row = (json.loads(reply["contents"][0]["text"]) for reply in (own, unknown))
        metadata = [n["children"] for n in nodes(own_row) if n.get("props", {}).get("color") == "status-metadata"]
        self.assertEqual(metadata, [["69.9 tok/s"]])
        self.assertFalse([t for t in leaves(unknown_row) if t.endswith("tok/s")])


class LongLivedServerTests(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        day = Path(home.name, "sessions", "2026", "12", "21")
        day.mkdir(parents=True)
        self.rollout = day / f"rollout-2026-12-21T05-34-34-{THREAD_ID}.jsonl"
        self.server = subprocess.Popen(
            [sys.executable, "-u", IMPL_PATH], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
            env={**os.environ, "CODEX_HOME": home.name},
        )
        self.addCleanup(self.server.wait, 10)
        self.addCleanup(self.server.stdout.close)
        self.addCleanup(self.server.stdin.close)
        self.addCleanup(self.server.kill)
        self.next_id = 1
        self.request("initialize", {"protocolVersion": "2025-06-18"})
        self.server.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        (tool,) = self.request("tools/list")["tools"]
        (entry,) = tool["_meta"]["openai/ui"]["entrypoints"]
        self.uri = entry["resourceUri"]

    def request(self, method, params=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method, **({"params": params} if params else {})}
        self.server.stdin.write(json.dumps(message) + "\n")
        self.server.stdin.flush()
        with selectors.DefaultSelector() as selector:
            selector.register(self.server.stdout, selectors.EVENT_READ)
            self.assertTrue(selector.select(timeout=10), f"no reply to {method}")
        reply = json.loads(self.server.stdout.readline())
        self.assertEqual(reply["id"], self.next_id)
        self.assertNotIn("error", reply)
        return reply["result"]

    def speed(self):
        reply = self.request("resources/read", {"uri": self.uri, "_meta": {"com.openai/codex-statusline-state": snapshot()}})
        row = json.loads(reply["contents"][0]["text"])
        return [t for t in leaves(row) if t.endswith("tok/s")]

    def test_server_follows_appends_ignores_a_partial_last_line_and_restarts_after_the_file_is_replaced(self):
        self.rollout.write_text("".join(FIRST_RESPONSE))
        self.assertEqual(self.speed(), ["46.4 tok/s"])

        *complete, last_record = RESPONSE_AFTER_TOOL
        with self.rollout.open("a") as rollout:
            rollout.write("".join(complete) + last_record.rstrip("\n"))
        self.assertEqual(self.speed(), ["46.4 tok/s"])

        with self.rollout.open("a") as rollout:
            rollout.write("\n")
        self.assertEqual(self.speed(), ["69.9 tok/s"])

        self.rollout.write_text("".join(FIRST_RESPONSE))
        self.assertEqual(self.speed(), ["46.4 tok/s"])

    def test_server_switches_to_the_newer_rollout_that_a_revert_creates_for_the_same_thread(self):
        self.rollout.write_text("".join(FIRST_RESPONSE + RESPONSE_AFTER_TOOL))
        os.utime(self.rollout, (1_800_000_000, 1_800_000_000))
        self.assertEqual(self.speed(), ["69.9 tok/s"])

        reverted = self.rollout.with_name(f"rollout-2026-12-21T05-40-00-{THREAD_ID}_00000000-0000-4000-8000-0000000000aa.jsonl")
        # revert の新ファイルは保持した履歴をコピーせず参照だけ持つ (thread-store/src/local/revert_thread.rs)。
        reverted.write_text(line("2026-12-21T05:40:00.000Z", "session_meta", {"id": THREAD_ID, "history_base": {"end_ordinal_exclusive": 7}}))
        os.utime(reverted, (1_800_000_600, 1_800_000_600))
        self.assertEqual(self.speed(), [])

        with reverted.open("a") as rollout:
            rollout.write("".join(FIRST_RESPONSE))
        os.utime(reverted, (1_800_000_700, 1_800_000_700))
        self.assertEqual(self.speed(), ["46.4 tok/s"])


if __name__ == "__main__":
    unittest.main()
