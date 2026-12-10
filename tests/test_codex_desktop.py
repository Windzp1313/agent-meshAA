"""Offline desktop delivery tests. A real desktop window and a model are never invoked."""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"
THREAD = "01a25daa-3c80-7903-91e7-e36c076b0dba"


class CodexDesktopTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers import codex_desktop

        self.d = codex_desktop
        stack = self.enterContext(contextlib.ExitStack())
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            patch.object(self.d, "CONVS_FILE", self.root / "conversations.json")
        )
        stack.enter_context(patch.object(self.d, "StateLock", contextlib.nullcontext))
        stack.enter_context(
            patch.object(
                self.d,
                "load_api_session",
                side_effect=lambda cid: self.d.load_json_file(
                    self.root / (cid + ".json")
                ),
            )
        )
        stack.enter_context(
            patch.object(
                self.d,
                "save_api_session",
                side_effect=lambda cid, data: self.d.save_json_file(
                    self.root / (cid + ".json"), data
                ),
            )
        )
        self.open = stack.enter_context(patch.object(self.d, "_open"))
        self.submit = stack.enter_context(
            patch.object(self.d, "submit_visible_draft", return_value=True)
        )
        self.fill = stack.enter_context(
            patch.object(self.d, "fill_codex_followup", return_value="draft")
        )
        self.watch = stack.enter_context(patch.object(self.d, "_watch"))
        self.adapter = self.d.CodexDesktopAdapter()

    def start(self, auto=True):
        collab = self.adapter.clean_collaborator_input(
            {"desktop_auto_send": auto}, 1, str(self.root)
        )
        return self.adapter.start_conversation(
            {"key": "demo", "display_name": "demo"},
            collab,
            "带换行\n&?# foo",
            None,
            None,
            None,
            None,
        )

    def rec(self, cid):
        return self.d.load_json_file(self.d.CONVS_FILE)[cid]

    def test_prefilled_exact_text_and_workspace(self):
        answer = self.start()
        self.assertEqual(answer["desktop_delivery"], "submitted")
        url = urlsplit(self.open.call_args.args[0])
        self.assertEqual((url.scheme, url.hostname), ("codex", "new"))
        query = parse_qs(url.query)
        self.assertEqual(Path(query["path"][0]), self.root)
        self.assertEqual(query["prompt"], [self.submit.call_args.args[1]])
        self.assertTrue(query["prompt"][0].endswith("带换行\n&?# foo"))
        self.assertEqual(answer["status"], "running")
        self.assertNotIn("desktop_draft", answer)

    def test_manual_and_readback(self):
        answer = self.start(auto=False)
        self.submit.assert_not_called()
        self.assertEqual(answer["status"], "waiting_relay")
        cid = answer["conversation_id"]
        original = self.rec(cid)
        self.assertEqual(
            self.d.open_desktop_chat(original)["desktop_draft"], answer["desktop_draft"]
        )
        with self.assertRaises(ValueError):
            self.d.bind_desktop_chat(cid, "https://example.net/" + THREAD)
        self.d.bind_desktop_chat(cid, "codex://threads/" + THREAD)
        current = self.rec(cid)
        self.assertEqual(current["desktop_thread_id"], THREAD)
        with self.assertRaisesRegex(ValueError, "pending"):
            self.adapter.send_followup(cid, current, "too early", None, None)
        marker = current["desktop_turn_marker"]
        self.assertTrue(
            self.d._sync_state(
                cid, marker, "completed", tid=THREAD, reply="only one reply"
            )
        )
        self.assertFalse(
            self.d._sync_state(cid, marker, "completed", tid=THREAD, reply="duplicate")
        )
        with patch.object(self.d.os, "name", "nt"):
            result = self.adapter.send_followup(
                cid, self.rec(cid), "second question", None, None
            )
        self.assertEqual(self.open.call_args.args[0], "codex://threads/" + THREAD)
        self.assertEqual(
            self.fill.call_args.args, (result["desktop_draft"], marker, False)
        )
        self.assertFalse(
            self.d._sync_state(cid, marker, "completed", tid=THREAD, reply="stale")
        )
        self.assertEqual(self.rec(cid)["step_count"], 3)

    def test_settings_apply_before_submission_or_review(self):
        settings = {"model": "gpt-request", "thinking_level": "high", "desktop_auto_send": False}
        collab = self.adapter.clean_collaborator_input(settings, 0, str(self.root))
        prior = {"model": "gpt-original", "thinking_level": "medium"}
        with patch.object(self.d, "configure_codex_draft", return_value={
            "delivery": "draft", "applied": True, "previous": prior
        }) as picker:
            result = self.adapter.start_conversation(
                {"key": "demo", "display_name": "demo"}, collab, "probe", None, None, None, None
            )
        self.assertTrue(result["desktop_settings_applied"])
        self.assertEqual(result["desktop_previous_settings"], prior)
        self.assertEqual(picker.call_args.args[1:], ("", False, "gpt-request", "high"))
        self.assertEqual(self.rec(result["conversation_id"])["thinking_level"], "high")
        self.submit.assert_not_called()

    def test_unverified_model_on_followup_never_sends_or_changes_conversation_defaults(self):
        first = self.start(auto=True)
        cid = first["conversation_id"]
        marker = self.rec(cid)["desktop_turn_marker"]
        self.assertTrue(self.d._sync_state(cid, marker, "completed", tid=THREAD, reply="ok"))
        self.submit.reset_mock()
        rec = dict(self.rec(cid), model="gpt-next", thinking_level="max")
        with patch.object(self.d, "configure_codex_draft", return_value={}) as picker:
            result = self.adapter.send_followup(cid, rec, "two", None, None)
        self.assertEqual(result["desktop_delivery"], "manual")
        self.assertFalse(result["desktop_settings_applied"])
        self.assertEqual(picker.call_args.args[1:], (marker, True, "gpt-next", "max"))
        self.assertFalse(self.rec(cid).get("model"))
        self.submit.assert_not_called()
        self.fill.assert_not_called()

    def test_focus_failure_explains_unsent_draft(self):
        collab = self.adapter.clean_collaborator_input(
            {"model": "gpt-request", "desktop_auto_send": True}, 0, str(self.root)
        )
        with patch.object(self.d, "configure_codex_draft", return_value={"reason": "focus"}):
            result = self.adapter.start_conversation(
                {"key": "demo", "display_name": "demo"}, collab, "probe", None, None, None, None
            )
        self.assertEqual(result["status"], "waiting_relay")
        self.assertIn("前台", result["desktop_note"])
        self.assertFalse(result["desktop_settings_applied"])
        self.submit.assert_not_called()

    def test_match_exact_user_turn_and_final_answer(self):
        marker = "[mesh-z]"
        user = {
            "type": "userMessage",
            "content": [{"type": "text", "text": marker + "\nfoo"}],
        }
        assistant = {"type": "agentMessage", "phase": "final_answer", "text": "answer"}
        turns = [
            {
                "items": [{"type": "agentMessage", "text": marker + "\nfoo"}],
                "status": "completed",
            }
        ]
        self.assertEqual(self.d._matching_result(turns, marker), ("", ""))
        turns[0].update(
            items=[
                user,
                {"type": "agentMessage", "phase": "commentary", "text": "working"},
                assistant,
            ]
        )
        self.assertEqual(
            self.d._matching_result(turns, marker), ("completed", "answer")
        )
        turns[0].update(status="inProgress")
        self.assertEqual(self.d._matching_result(turns, marker), ("running", ""))

    def test_interrupted_projection_needs_a_completion_time(self):
        marker = "[mesh-example]"
        user = {"type": "userMessage", "content": [{"type": "text", "text": marker + "\nrequest"}]}
        turn = {"items": [user], "status": "interrupted", "completedAt": None}
        self.assertEqual(self.d._matching_result([turn], marker), ("running", ""))
        turn["completedAt"] = 1700000000
        self.assertEqual(self.d._matching_result([turn], marker), ("error", "Codex turn interrupted."))
        turn.update(status="completed", items=[user, {"type": "agentMessage", "phase": "final_answer", "text": "GG"}])
        self.assertEqual(self.d._matching_result([turn], marker), ("completed", "GG"))

    def test_native_hard_break_still_requires_a_unique_exact_user_marker(self):
        marker = "[mesh-example]"
        chunk = {"type": "text", "text": marker + "\\\r\n只回复GG\n"}
        user = {"type": "userMessage", "content": [chunk]}
        answer = {"type": "agentMessage", "phase": "final_answer", "text": "GG"}
        turn = {"items": [user, answer], "status": "completed"}
        self.assertEqual(self.d._matching_result([turn], marker, "只回复GG"), ("completed", "GG"))
        self.assertEqual(self.d._matching_result([turn], marker, "different user text"), ("", ""))
        self.assertEqual(self.d._matching_result([turn, turn], marker), ("", ""))
        for first_line in ["quoted " + marker, marker + "extra", marker + " ", marker + "\\\\"]:
            chunk["text"] = first_line + "\n只回复GG"
            self.assertEqual(self.d._matching_result([turn], marker), ("", ""))

    def test_repair_legacy_placeholder_without_replaying_or_changing_followup(self):
        first = self.start()
        cid = first["conversation_id"]
        marker = self.rec(cid)["desktop_turn_marker"]
        self.d._sync_state(cid, marker, "error", tid=THREAD, reply="Codex turn interrupted.")
        self.adapter.send_followup(cid, self.rec(cid), "other request", None, None)
        session = self.d.load_api_session(cid)
        user = session["turns"][0]
        user.pop("desktop_turn_marker")  # Original plugin versions did not store it per turn.
        self.d.save_api_session(cid, session)
        current = self.rec(cid)
        history = {
            "items": [{"type": "userMessage", "content": [
                {"type": "text", "text": marker + "\n" + user["content"] + "\n"}
            ]}, {"type": "agentMessage", "text": "GG", "phase": "final_answer"}],
            "status": "completed",
        }
        self.submit.reset_mock()
        with patch.object(self.d, "_History") as factory:
            api = factory.return_value.__enter__.return_value
            api.call.return_value = {"data": [history]}
            self.assertTrue(self.d.recover_interrupted_reply(cid, 0, marker))
            self.assertFalse(self.d.recover_interrupted_reply(cid, 0, marker))
            api.call.assert_called_once_with("thread/turns/list", {"threadId": THREAD, "limit": 100, "itemsView": "full"})
        corrected = self.d.load_api_session(cid)["turns"]
        self.assertEqual(corrected[1]["content"], "GG")
        self.assertEqual(corrected[2], session["turns"][2])
        self.assertEqual(self.rec(cid)["desktop_turn_marker"], current["desktop_turn_marker"])
        self.assertEqual(self.rec(cid)["status"], current["status"])
        self.submit.assert_not_called()

    def test_no_auto_when_ui_refuses_or_launch_fails(self):
        self.submit.return_value = False
        self.assertEqual(self.start()["desktop_delivery"], "draft")
        self.open.side_effect = OSError()
        answer = self.start()
        self.assertEqual(answer["desktop_delivery"], "manual")
        self.assertEqual(answer["status"], "waiting_relay")

    def test_reader_rejects_write_methods(self):
        with self.assertRaises(ValueError):
            self.d._History().call("thread/resume", {"threadId": THREAD})

    def test_long_draft_is_preserved_and_never_auto_submitted(self):
        collab = self.adapter.clean_collaborator_input({}, 1, str(self.root))
        text = "long text " * 1500
        result = self.adapter.start_conversation(
            {"key": "demo", "display_name": "demo"},
            collab,
            text,
            None,
            None,
            None,
            None,
        )
        self.assertEqual(result["desktop_delivery"], "manual")
        self.assertTrue(result["desktop_draft"].endswith(text))
        self.assertNotIn("long+text", self.open.call_args.args[0])
        self.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
