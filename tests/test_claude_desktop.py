"""Offline tests for Claude Desktop chat handoff; no account or GUI access."""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"
CHAT_ID = "c9ee9558-0eb2-4a32-a01e-7d821166592b"


class ClaudeDesktopTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers import claude_desktop
        from mesh_core.storage import load_json_file, save_json_file

        self.d = claude_desktop
        stack = self.enterContext(contextlib.ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            patch.object(self.d, "CONVS_FILE", root / "conversations.json")
        )
        stack.enter_context(patch.object(self.d, "StateLock", contextlib.nullcontext))
        stack.enter_context(
            patch.object(
                self.d,
                "load_api_session",
                side_effect=lambda cid: (
                    load_json_file(root / f"{cid}.json") or {"turns": []}
                ),
            )
        )
        stack.enter_context(
            patch.object(
                self.d,
                "save_api_session",
                side_effect=lambda cid, data: save_json_file(
                    root / f"{cid}.json", data
                ),
            )
        )
        self.prepare_restore = stack.enter_context(patch.object(self.d, "prepare_restore"))
        self.request_restore = stack.enter_context(patch.object(self.d, "request_project_restore"))
        self.launch = stack.enter_context(patch.object(self.d, "_launch"))
        self.submit = stack.enter_context(
            patch.object(self.d, "submit_visible_draft", return_value=False)
        )
        self.receipt = stack.enter_context(
            patch.object(
                self.d,
                "with_reply_request",
                side_effect=lambda cid, text: text + " [test return receipt]",
            )
        )
        self.fill = stack.enter_context(
            patch.object(self.d, "fill_claude_followup", return_value="manual")
        )
        self.select = stack.enter_context(patch.object(
            self.d, "apply_settings", side_effect=lambda prompt, model, effort, restore: {
                "ok": True,
                "previous": {"model":"sonnet", "thinking_level":"medium"},
                "selected": {"model":model or "sonnet", "thinking_level":effort or "medium"},
            }
        ))
        self.adapter = self.d.ClaudeDesktopAdapter()

    def start(self, prompt="提问 & abc?#\n下一行", **settings):
        collab = self.adapter.clean_collaborator_input(settings, 1, "")
        return self.adapter.start_conversation(
            {"key": "test"}, collab, prompt, None, None, "", None
        )

    def stored(self, cid):
        return self.d.load_json_file(self.d.CONVS_FILE)[cid]

    def test_new_draft_then_bound_followup(self):
        prompt = "提问 & abc?#\n下一行"
        result = self.start(prompt)
        self.assertTrue(result["queued"])
        self.assertFalse(result["sent"])
        self.assertTrue(result["prefilled"])
        self.assertEqual(result["status"], "waiting_relay")
        url = urlsplit(self.launch.call_args.args[0])
        self.assertEqual(
            (url.scheme, url.hostname, url.path), ("claude", "claude.ai", "/new")
        )
        self.assertEqual(
            parse_qs(url.query), {"q": [prompt + " [test return receipt]"]}
        )
        self.assertNotIn("desktop_draft", result)
        self.submit.assert_not_called()
        cid = result["conversation_id"]
        with self.assertRaisesRegex(ValueError, "回传"):
            self.adapter.send_followup(cid, self.stored(cid), "two", None, "")
        expected = self.d.CHAT_PREFIX + CHAT_ID
        self.assertEqual(
            self.d.bind_desktop_chat(cid, "https://claude.ai/chat/" + CHAT_ID)[
                "desktop_url"
            ],
            expected,
        )
        self.d.open_desktop_chat(self.stored(cid))
        self.launch.assert_called_with(expected)
        with self.assertRaisesRegex(ValueError, "回传"):
            self.adapter.send_followup(cid, self.stored(cid), "two", None, "")
        rec = self.stored(cid)
        rec["status"] = "completed"
        self.d.save_json_file(self.d.CONVS_FILE, {cid: rec})
        followup = self.adapter.send_followup(cid, rec, "two", None, "")
        self.launch.assert_called_with(expected)
        self.assertFalse(followup["prefilled"])
        self.assertFalse(followup["sent"])
        self.fill.assert_called_once_with(
            "two [test return receipt]",
            f"conversation_id={cid} and receipt=",
            False,
            "",
        )
        self.assertEqual(self.d.load_api_session(cid)["turns"][-1]["content"], "two")

    def test_private_url_only_and_no_listener_failure_retains_draft(self):
        self.launch.side_effect = OSError("handler missing")
        result = self.start()
        cid = result["conversation_id"]
        self.assertTrue(result["queued"])
        self.assertFalse(result["desktop_opened"])
        self.assertFalse(result["sent"])
        for link in [
            f"https://claude.ai/share/{CHAT_ID}",
            f"https://claude.ai.attacker.test/chat/{CHAT_ID}",
            f"file://claude.ai/chat/{CHAT_ID}",
            f"https://guest@claude.ai/chat/{CHAT_ID}",
            f"https://claude.ai/chat/{CHAT_ID}?q=test",
        ]:
            with self.subTest(link=link), self.assertRaises(ValueError):
                self.d.bind_desktop_chat(cid, link)

    def test_long_prompt_never_truncated_or_forwarded_if_it_does_not_fit(self):
        prompt = "中" * 14000
        result = self.start(prompt)
        self.launch.assert_called_once_with(self.d.NEW_CHAT)
        self.assertFalse(result["prefilled"])
        self.assertEqual(
            self.d.load_api_session(result["conversation_id"])["turns"][0]["content"],
            prompt,
        )

    def test_explicit_auto_send_only_once_and_only_on_match(self):
        expected = "claude-fable-5-2"
        result = self.start("test", desktop_auto_send=True, model=expected)
        self.submit.assert_called_once_with(
            "claude", "test [test return receipt]", expected_model=expected, expected_effort="medium"
        )
        self.assertIn(expected, result["instruction"])
        self.assertFalse(result["sent"])
        self.submit.return_value = True
        result = self.start("next", desktop_auto_send=True, model=expected)
        self.assertTrue(result["sent"])
        record = self.stored(result["conversation_id"])
        self.assertTrue(record["desktop_submitted"])
        self.launch.reset_mock()
        reopened = self.d.open_desktop_chat(record)
        self.assertFalse(reopened["sent"])
        self.launch.assert_not_called()
        self.assertEqual(self.submit.call_count, 2)
        self.d.bind_desktop_chat(
            record["conversation_id"], "https://claude.ai/chat/" + CHAT_ID
        )
        record = self.stored(record["conversation_id"])
        record["status"] = "completed"
        self.d.save_json_file(self.d.CONVS_FILE, {record["conversation_id"]: record})
        self.fill.return_value = "draft"
        followed = self.adapter.send_followup(
            record["conversation_id"], record, "again", None, None
        )
        self.assertTrue(followed["sent"])
        self.fill.assert_called_once_with(
            "again [test return receipt]",
            f"conversation_id={record['conversation_id']} and receipt=",
            False,
            "",
        )

    def test_unbound_followup_retains_draft_without_opening_another_chat(self):
        result = self.start()
        cid = result["conversation_id"]
        rec = self.stored(cid)
        rec["status"] = "completed"
        self.d.save_json_file(self.d.CONVS_FILE, {cid: rec})
        self.launch.reset_mock()
        result = self.adapter.send_followup(cid, rec, "two", None, "")
        self.assertFalse(result["desktop_opened"])
        self.assertTrue(result["queued"])
        self.assertNotIn("desktop_draft", result)
        handoff = self.d.open_desktop_chat(self.stored(cid))
        self.assertEqual(handoff["desktop_draft"], "two [test return receipt]")
        self.launch.assert_not_called()

    def test_review_mode_applies_both_settings_without_sending(self):
        result = self.start("one", model="fable", thinking_level="max")
        self.assertTrue(result["desktop_settings_applied"])
        self.assertEqual(result["desktop_selected_settings"], {"model":"fable","thinking_level":"max"})
        self.assertEqual(result["desktop_previous_settings"], {"model":"sonnet","thinking_level":"medium"})
        self.assertFalse(result["sent"])
        self.submit.assert_not_called()
        rec = self.stored(result["conversation_id"])
        rec["status"] = "completed"
        self.d.save_json_file(self.d.CONVS_FILE, {rec["conversation_id"]: rec})
        self.fill.return_value = "draft"
        turn = self.adapter.send_followup(rec["conversation_id"], dict(
            rec, model="opus", thinking_level="high", _require_desktop_previous=True), "two", None, None)
        self.select.assert_called_with("two [test return receipt]", "opus", "high", True)
        self.assertTrue(turn["desktop_settings_applied"])
        self.assertEqual(self.stored(rec["conversation_id"])["model"], "fable")
        self.assertEqual(self.stored(rec["conversation_id"])["thinking_level"], "max")

    def test_retry_existing_draft_reuses_turn_and_never_opens_another_chat(self):
        success = self.select.side_effect
        self.select.side_effect = lambda *args: {"ok": False, "error": "picker unavailable"}
        result = self.start("one", model="opus", thinking_level="low", desktop_auto_send=True)
        cid = result["conversation_id"]
        self.assertEqual(self.stored(cid)["desktop_delivery_phase"], "ready")
        self.launch.reset_mock()
        self.select.side_effect = success
        self.submit.return_value = True
        handoff = self.d.retry_desktop_draft(cid, restore_after_reply=True)
        self.assertTrue(handoff["sent"])
        self.assertEqual(self.stored(cid)["desktop_delivery_phase"], "submitted")
        self.assertEqual(len(self.d.load_api_session(cid)["turns"]), 1)
        self.launch.assert_not_called()
        self.fill.assert_not_called()
        self.request_restore.assert_called_once_with(cid)
        self.submit.assert_called_once_with("claude", "one [test return receipt]",
                                           expected_model="opus", expected_effort="low")
        with self.assertRaises(ValueError):
            self.d.retry_desktop_draft(cid)
        self.assertEqual(self.submit.call_count, 1)

    def test_retry_rejects_in_progress_uncertain_or_review_only(self):
        def contend(*args, **kwargs):
            cid = next(iter(self.d.load_json_file(self.d.CONVS_FILE)))
            self.assertEqual(self.stored(cid)["desktop_delivery_phase"], "invoking")
            with self.assertRaises(ValueError):
                self.d.retry_desktop_draft(cid)
            return False

        self.submit.side_effect = contend
        result = self.start("one", desktop_auto_send=True)
        cid = result["conversation_id"]
        self.assertEqual(self.stored(cid)["desktop_delivery_phase"], "uncertain")
        with self.assertRaises(ValueError):
            self.d.retry_desktop_draft(cid)
        review = self.start("review", desktop_auto_send=False)
        with self.assertRaisesRegex(ValueError, "未开启"):
            self.d.retry_desktop_draft(review["conversation_id"])
        self.submit.assert_called_once()

    def test_legacy_retry_requires_evidence_the_send_step_was_never_reached(self):
        cid = self.start("old", model="opus", desktop_auto_send=True)["conversation_id"]
        rec = self.stored(cid)
        rec.pop("desktop_delivery_phase")
        self.d.save_json_file(self.d.CONVS_FILE, {cid: rec})
        with self.assertRaises(ValueError):
            self.d.retry_desktop_draft(cid)
        rec["desktop_note"] = "草稿尚未发送。未找到唯一匹配的 Claude 草稿或模型选择器。"
        self.d.save_json_file(self.d.CONVS_FILE, {cid: rec})
        self.submit.reset_mock()
        self.submit.return_value = True
        self.assertTrue(self.d.retry_desktop_draft(cid)["sent"])
        self.submit.assert_called_once()

    def test_unavailable_effort_keeps_draft(self):
        self.select.side_effect = lambda *args: {"ok": False, "error": "No such option"}
        result = self.start("one", model="fable", thinking_level="mystery", desktop_auto_send=True)
        self.assertTrue(result["prefilled"])
        self.assertFalse(result["sent"])
        self.assertFalse(result["desktop_settings_applied"])
        self.submit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
