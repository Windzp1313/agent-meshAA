"""Check reply detection and load limits without opening a desktop or sending a prompt."""

import sys
import unittest
from contextlib import ExitStack, nullcontext
from pathlib import Path
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"


class CodexHistoryLatencyTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers import codex_desktop

        self.desktop = codex_desktop

    def test_manual_drafts_slow_histories_and_long_turns_back_off(self):
        delay = self.desktop._history_poll_delay
        self.assertEqual(delay(submitted=False, elapsed=1, read_time=0.005), 3)
        self.assertEqual(delay(submitted=True, elapsed=31, read_time=0.005), 1)
        self.assertEqual(delay(submitted=True, elapsed=121, read_time=0.005), 3)
        self.assertGreaterEqual(delay(submitted=True, elapsed=1, read_time=0.3), 2)

    def test_watcher_observes_finished_short_turn_within_half_a_second(self):
        d = self.desktop
        now = 0.0
        ready = 12.313
        marker = "[mesh-fixture]"
        rec = {"conversation_id": "fixture", "codex_thread_id": "original", "status": "running",
               "desktop_delivery": "submitted", "desktop_turn_marker": marker}
        def sleep(seconds):
            nonlocal now
            now += seconds

        def read(method, params):
            self.assertEqual((method, params["threadId"]), ("thread/turns/list", "original"))
            sleep(0.005)
            items = [{"type": "userMessage", "content": [{"type": "text", "text": marker + "\nprobe"}]}]
            status = "inProgress"
            if now >= ready:
                status = "completed"
                items.append({"type": "agentMessage", "phase": "final_answer", "text": "reply"})
            return {"data": [{"status": status, "items": items}]}

        with ExitStack() as stack:
            client = stack.enter_context(patch.object(d, "_History")).return_value.__enter__.return_value
            client.call.side_effect = read
            thread = stack.enter_context(patch.object(d.threading, "Thread"))
            stack.enter_context(patch.object(d, "StateLock", nullcontext))
            stack.enter_context(patch.object(d, "load_json_file", return_value={"fixture": rec}))
            stack.enter_context(patch.object(d.time, "monotonic", side_effect=lambda: now))
            stack.enter_context(patch.object(d.time, "sleep", side_effect=sleep))
            stack.enter_context(patch("mesh_core.providers.codex_restore.finish_restore"))
            sync = stack.enter_context(patch.object(d, "_sync_state", return_value=True))
            d._watch(rec)
            thread.call_args.kwargs["target"]()
            self.assertEqual(sync.call_args.args[-1], "completed")
            self.assertEqual(sync.call_args.kwargs["reply"], "reply")
            self.assertLess(now - ready, 0.5)
