"""Exercise a real stdio callback against isolated Mesh state, with desktop launch stubbed."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"

HARNESS = """
import json, re, subprocess, sys
from unittest.mock import patch
from mesh_core import orchestrator as engine
from mesh_core.providers.desktop_receipt import with_reply_request
from mesh_core.storage import load_api_session

def callback(cid, token, reply, name="return_desktop_reply"):
    request = {"jsonrpc":"2.0", "id":1, "method":"tools/call", "params":{
        "name":name, "arguments":{"conversation_id":cid, "receipt":token, "reply":reply}}}
    run = subprocess.run([sys.executable, "-B", "desktop_reply_server.py"], input=json.dumps(request) + "\\n",
                         encoding="utf-8", capture_output=True, check=True, timeout=10)
    return json.loads(run.stdout)

def receipt(cid, prompt):
    draft = with_reply_request(cid, prompt)
    assert draft == with_reply_request(cid, prompt)
    return re.search(r"receipt=([a-zA-Z0-9_-]+)",draft)[1]

engine.save_project({"key":"fixture", "collaborators":[{"type":"claude_desktop","id":"fable","model":"claude-fable-5-2",
                                                  "desktop_mode":"chat","desktop_reply_mode":"mcp"},
                                                 {"type":"claude_desktop","id":"native","desktop_mode":"chat"}]})
with (patch("mesh_core.providers.claude_desktop._launch"),
      patch("mesh_core.providers.claude_desktop.apply_settings", return_value={"ok":False,"error":"fixture"}),
      patch("mesh_core.providers.claude_desktop.fill_claude_followup", return_value="manual")):
    first = engine.create_conversation("first", project="fixture", target="fable")
    cid = first["conversation_id"]
    assert first["status"] == "waiting_relay" and not first["sent"]
    assert not engine.check_inbox()["pending"]
    entries = engine.check_inbox(include_desktop=True)["pending"]
    assert len(entries) == 1 and entries[0]["last_step_index"] == 0
    one = receipt(cid, "first")
    assert one not in json.dumps(first) and one not in json.dumps(engine.get_history(cid))
    assert callback(cid, "incorrect", "x")["result"]["isError"]
    assert callback(cid, one, "x", "mesh_list_projects").get("error")
    assert not callback(cid, one, "fixture reply")["result"]["isError"]
    assert callback(cid, one, "duplicate")["result"]["isError"]
    assert engine.wait_reply(cid,1)["latest_reply"] == "fixture reply"
    follow = engine.send_message(cid,"second")
    assert follow["conversation_id"] == cid and not follow["sent"]
    assert engine.wait_reply(cid,1,after_step=1)["latest_reply"] is None
    two = receipt(cid, "second")
    assert one != two
    assert callback(cid, one, "stale")["result"]["isError"]
    try:
        engine.reply_inbox(cid,"stale UI", panel=True, expected_step=0)
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted stale panel reply")
    try:
        engine.reply_inbox(cid,"wrong responder")
    except ValueError:
        pass
    else:
        raise AssertionError("Accepted unscoped model reply")
    engine.reply_inbox(cid,"manual reply",panel=True,expected_step=2)
    assert callback(cid, two, "late")["result"]["isError"]
    assert [t["content"] for t in load_api_session(cid)["turns"]] == ["first","fixture reply","second","manual reply"]

    # Simulate a native Send already confirmed, with the callback unavailable.
    third = engine.create_conversation("third", project="fixture", target="native")
    cid = third["conversation_id"]
    from mesh_core.storage import CONVS_FILE, StateLock, load_json_file, save_json_file
    token = load_api_session(cid)["desktop_receipt"]["token"]
    private = with_reply_request(cid, "third")
    assert "[mesh:" + cid + ":" in private and token not in private and "return_desktop_reply" not in private
    with StateLock():
        records = load_json_file(CONVS_FILE)
        records[cid]["desktop_submitted"] = True
        save_json_file(CONVS_FILE, records)
    assert callback(cid, token, "callback disabled")["result"]["isError"]
    with patch("mesh_core.providers.claude_settings.read_visible_reply",
               return_value={"ok": True, "reply": "verified desktop text"}) as reader:
        assert engine.wait_reply(cid,2)["latest_reply"] == "verified desktop text"
        reader.assert_called_once_with(cid, token)
    assert callback(cid, token, "late")["result"]["isError"]
    assert len(load_api_session(cid)["turns"]) == 2
"""


class DesktopRelayTests(unittest.TestCase):
    def test_native_marker_is_stable_without_exposing_callback_token(self):
        from unittest.mock import patch
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from contextlib import nullcontext
        from mesh_core.providers import desktop_receipt as receipt
        cid = "12345678-abcd-abcd-abcd-123456789abc"
        session = {"turns": [{"role": "user", "content": "A1"}], "status": "waiting_relay"}
        rec = {"provider": "claude_desktop"}
        with (patch.object(receipt, "StateLock", nullcontext),
              patch.object(receipt, "load_api_session", return_value=session),
              patch.object(receipt, "load_json_file", return_value={cid: rec}),
              patch.object(receipt, "save_api_session")):
            draft = receipt.with_reply_request(cid, "A1")
            token = session["desktop_receipt"]["token"]
            self.assertEqual(draft, "A1\n\n" + receipt.native_marker(cid, token))
            self.assertNotIn(token, draft)
            self.assertNotIn("return_desktop_reply", draft)
            self.assertFalse(receipt.valid_receipt(session, token))
            self.assertTrue(receipt.valid_receipt(session, token, native_read=True))
            self.assertFalse(receipt.valid_receipt(session, draft.rsplit(":", 1)[1][:-1]))
            rec["desktop_reply_mode"] = "mcp"
            self.assertEqual(receipt.with_reply_request(cid, "A1"), draft)
            # A draft issued by an older installation retains its original token and instructions.
            del session["desktop_receipt"]["mode"]
            legacy = receipt.with_reply_request(cid, "A1")
            self.assertIn("return_desktop_reply", legacy)
            self.assertIn("receipt=" + token + ".", legacy)

    def test_return_only_to_current_pending_desktop_turn(self):
        with tempfile.TemporaryDirectory() as tmp:
            run = subprocess.run([sys.executable, "-B", "-c", HARNESS], cwd=PLUGIN,
                                 env={**os.environ, "AGENT_MESH_STATE_DIR": tmp}, text=True,
                                 capture_output=True, timeout=45)
        self.assertEqual(run.returncode, 0, run.stderr)
