"""Regression tests for desktop waits, using local fixtures and no model calls."""
import contextlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"
CID = "7ee6ddfd-1e52-4afa-957b-c41d5fd3a44b"
SID = "817a2818-e093-4612-84af-a8e5439d1eb3"
OLD = "2020-01-01T00:00:00+00:00"


class DesktopWaitFeedbackTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core import orchestrator, storage
        from mesh_core.providers import claude_code_history

        self.engine = orchestrator
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, "STATE_DIR", self.root))
        self.enterContext(patch.object(storage, "API_SESSIONS_DIR", self.root / "sessions"))
        self.enterContext(patch.object(orchestrator, "CONVS_FILE", self.root / "records.json"))
        self.enterContext(patch.object(orchestrator, "StateLock", contextlib.nullcontext))
        self.enterContext(patch.object(orchestrator, "finish_restore", return_value={}))
        self.enterContext(patch.object(orchestrator, "_finish_desktop_restore", return_value={}))
        self.read = self.enterContext(patch.object(claude_code_history, "read_code_turn"))

    def pending(self, provider="claude_desktop", **fields):
        record = {
            "conversation_id": CID, "provider": provider, "workspace_path": str(self.root),
            "status": "waiting_relay", "step_count": 1, "updated_at": OLD, **fields,
        }
        session = {
            "conversation_id": CID, "status": "waiting_relay",
            "turns": [{"role": "user", "content": "question", "created_at": OLD, "step_index": 0}],
        }
        if provider == "claude_desktop":
            record.update(desktop_mode="code", desktop_reply_mode="native", desktop_submitted=True)
            session.update(desktop_receipt={"token": "test-token", "step": 0, "mode": "native"},
                           desktop_prompt="marked question")
        self.engine.save_json_file(self.engine.CONVS_FILE, {CID: record})
        self.engine.save_api_session(CID, session)

    def test_get_history_recovers_one_completed_reply_without_wait_or_resend(self):
        self.pending()
        self.read.return_value = {"status": "completed", "session_id": SID, "reply": "A1"}
        first = self.engine.get_history(CID)
        second = self.engine.get_history(CID)
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["latest_reply"], "A1")
        self.assertEqual(second["turns"], first["turns"])
        self.assertEqual(len(first["turns"]), 2)
        self.assertEqual(first["conversation"]["desktop_thread_id"], SID)
        self.assertTrue(first["conversation"]["desktop_submitted"])
        self.assertEqual(first["conversation"]["desktop_delivery_phase"], "submitted")
        self.read.assert_called_once_with(str(self.root), "marked question", session_id="", started_at=OLD)

    def test_unmatched_old_code_send_ends_long_poll_immediately(self):
        self.pending()
        self.read.return_value = {"status": "unverified"}
        with patch.object(self.engine.TURN_EVENT, "wait", side_effect=AssertionError("unexpected wait")):
            result = self.engine.wait_reply(CID, timeout_seconds=120)
        self.assertFalse(result["done"])
        self.assertFalse(result["should_poll"])
        self.assertTrue(result["instruction"])
        self.assertEqual(result["native_turn_status"], "unverified")
        self.assertIsNone(result["latest_reply"])

    def test_already_matched_slow_turn_can_finish_after_confirmation_deadline(self):
        self.pending()
        self.read.side_effect = [
            {"status": "running", "session_id": SID},
            {"status": "completed", "session_id": SID, "reply": "A1"},
        ]
        clock = [100.0]

        def advance(timeout):
            clock[0] += timeout

        with (patch.object(self.engine.time, "monotonic", side_effect=lambda: clock[0]),
              patch.object(self.engine.TURN_EVENT, "wait", side_effect=advance)):
            result = self.engine.wait_reply(CID, timeout_seconds=120)
        self.assertTrue(result["done"])
        self.assertEqual(result["latest_reply"], "A1")
        self.assertEqual(self.read.call_args.kwargs["session_id"], SID)
        self.assertLess(clock[0] - 100, 0.5)  # The first scheduled recheck is not rounded to 900ms.

    def test_unsent_codex_draft_returns_action_instead_of_polling(self):
        self.pending(provider="codex_desktop", desktop_delivery="manual", desktop_auto_send=True,
                     desktop_note="未能核实指定的模型，未自动发送。")
        with patch.object(self.engine.TURN_EVENT, "wait", side_effect=AssertionError("unexpected wait")):
            result = self.engine.wait_reply(CID, timeout_seconds=120)
        self.assertFalse(result["done"])
        self.assertFalse(result["should_poll"])
        self.assertTrue(result["instruction"])
        self.assertIsNone(result["latest_reply"])
        self.read.assert_not_called()


if __name__ == "__main__":
    unittest.main()
