"""Exercise the installed-tool protocol without opening a desktop or using a model."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "plugins" / "agent-mesh"
HARNESS = r"""
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from mesh_core import orchestrator as engine
from mesh_core.storage import STATE_DIR, load_api_session

workspace = STATE_DIR.parent / "工作 project"
workspace.mkdir()
engine.save_project({"key": "demo", "workspace_path": str(workspace), "collaborators": [
    {"type": "claude_desktop", "id": "desk", "desktop_auto_send": True,
     "model": "default", "thinking_level": "high"},
]})
selected = {"model":"picked","thinking_level":"medium"}
baseline = {"model":"default","thinking_level":"high"}
sid = "0dedc4de-730b-42ed-9361-1ea5ee46c7cc"
with (patch("mesh_core.providers.claude_desktop._launch") as launch,
      patch("mesh_core.providers.claude_code_native.apply_code_settings", return_value={
          "ok":True,"previous":baseline,"selected":selected}),
      patch("mesh_core.providers.claude_code_native.submit_code_draft", return_value=True) as send,
      patch("mesh_core.providers.claude_code_native.restore_code_settings", return_value={
          "ok":True,"selected":baseline,"previous":selected}) as restore,
      patch("mesh_core.providers.claude_code_history.read_code_turn", return_value={
          "status":"completed","session_id":sid,"reply":"answer"}) as reader,
      patch("mesh_core.providers.claude_settings.read_visible_reply", side_effect=AssertionError("Chat reader"))):
    first = engine.create_conversation("marked task", project="demo", target="desk", model="picked",
                                       thinking_level="medium")
    cid = first["conversation_id"]
    assert first["sent"] and first["desktop_mode"] == "code" and first["desktop_reply_mode"] == "native"
    url = urlsplit(launch.call_args.args[0])
    assert (url.scheme, url.netloc, url.path) == ("claude", "code", "/new")
    args = parse_qs(url.query)
    assert args["folder"] == [str(workspace)]
    draft = args["q"][0]
    assert draft.startswith("marked task\n\n[mesh:" + cid + ":") and "return_desktop_reply" not in draft
    result = engine.wait_reply(cid, 2)
    assert result["done"] and result["latest_reply"] == "answer" and result["desktop_restore_status"] == "restored"
    assert reader.call_args.args == (str(workspace), draft)
    assert restore.call_args.args == (draft,selected,baseline)
    assert load_api_session(cid)["code_session_id"] == sid
    with patch("mesh_core.providers.claude_code_native.fill_code_followup", return_value=True) as fill:
        next_turn = engine.send_message(cid, "second task")
        assert next_turn["sent"]
        assert fill.call_args.args[1] == draft and send.call_args.kwargs["anchor"] == draft
        assert send.call_count == 2 and launch.call_count == 1
    with patch("mesh_core.providers.claude_desktop.apply_settings", return_value={"ok": False}):
        chat = engine.create_conversation("ordinary", project="demo", target="desk", desktop_mode="chat")
        url = urlsplit(launch.call_args.args[0])
        assert chat["desktop_mode"] == "chat" and url.netloc == "claude.ai" and url.path == "/new"
"""


class ClaudeCodeDispatchTests(unittest.TestCase):
    def test_dispatch_reply_restore_and_followup_stay_in_original_mode(self):
        with tempfile.TemporaryDirectory() as root:
            run = subprocess.run([sys.executable, "-c", HARNESS], cwd=PLUGIN, capture_output=True,
                                 text=True, timeout=20, env={**os.environ, "AGENT_MESH_STATE_DIR": str(Path(root)/"state")})
        self.assertEqual(run.returncode, 0, run.stderr)
