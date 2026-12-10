"""Verify that a short desktop dispatch can return its own reply in a single MCP call."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"
CID = "d41acf77-75da-4124-8ebd-2488ae1d8ec5"


class DesktopInlineReplyTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        import server
        self.server = server

    def test_collects_only_a_confirmed_desktop_turn(self):
        for tool, action, params, handoff in (
            ("mesh_create_conversation", "create_conversation", {"prompt": "test"},
             {"provider": "claude_desktop", "desktop_mode": "code", "sent": True}),
            ("mesh_send_message", "send_message", {"message": "test", "conversation_id": CID},
             {"provider": "codex_desktop", "desktop_delivery": "submitted"}),
        ):
            dispatched = dict(handoff, conversation_id=CID, previous_step_index=3, ok=True)
            with (self.subTest(tool=tool), patch.object(self.server.engine, action, return_value=dispatched) as send,
                  patch.object(self.server.engine, "wait_reply") as wait):
                wait.return_value = {"done": True, "latest_reply": "answer", "last_step_index": 5,
                                     "status": "completed", "desktop_restore_status": "restored"}
                result = self.server.handle_tool_call(tool, dict(params, wait_seconds=20))
                wait.assert_called_once_with(CID, timeout_seconds=20, after_step=3)
                self.assertEqual(result["latest_reply"], "answer")
                self.assertEqual(result["desktop_restore_status"], "restored")
                wait.return_value = {"done": True, "last_step_index": 7, "latest_reply": "later"}
                self.assertNotIn("latest_reply", self.server.handle_tool_call(tool, dict(params, wait_seconds=20)))
                wait.side_effect = OSError("history unavailable")
                self.assertFalse(self.server.handle_tool_call(tool, dict(params, wait_seconds=20))["done"])
                self.assertEqual(send.call_count, 3)

    def test_draft_and_async_dispatch_do_not_wait_and_validation_precedes_send(self):
        with (patch.object(self.server.engine, "create_conversation") as send,
              patch.object(self.server.engine, "wait_reply") as wait):
            send.return_value = {"provider": "codex_desktop", "desktop_delivery": "manual"}
            self.server.handle_tool_call("mesh_create_conversation", {"prompt": "x", "wait_seconds": 20})
            send.return_value = {"provider": "codex_desktop", "desktop_delivery": "submitted"}
            self.server.handle_tool_call("mesh_create_conversation", {"prompt": "x"})
            for seconds in (-1, 26, True):
                with self.assertRaises(ValueError):
                    self.server.handle_tool_call("mesh_create_conversation", {"prompt": "x", "wait_seconds": seconds})
            wait.assert_not_called()
            self.assertEqual(send.call_count, 2)
