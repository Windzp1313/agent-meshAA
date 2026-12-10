"""Offline tests using the local Desktop Code JSONL record shape."""
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/agent-mesh"


class DesktopCodeHistoryTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers.claude_code_history import read_code_turn
        self.read = read_code_turn
        temp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": temp}))
        self.workspace = str(Path(temp) / "project")
        self.directory = Path(temp) / "projects" / re.sub(r"[^a-zA-Z0-9]", "-", self.workspace)
        self.directory.mkdir(parents=True)
        self.sid = str(uuid4())
        self.marker = f"[mesh:{uuid4()}:abcd0123abcd0123abcd0123]"
        self.draft = "只回复 A1\n\n" + self.marker
        self.rows = []

    def row(self, kind, *, parent=None, **fields):
        node = {"type": kind, "uuid": str(uuid4()), "parentUuid": parent or (self.rows[-1]["uuid"] if self.rows else None),
                "entrypoint": "claude-desktop-3p", "cwd": self.workspace, "sessionId": self.sid, "isSidechain": False,
                "timestamp": "2026-12-11T01:20:00.000Z", **fields}
        self.rows.append(node)
        return node["uuid"]

    def user(self, prompt=None):
        return self.row("user", origin={"kind": "human"}, clientPlatform="desktop_app",
                        message={"role": "user", "content": prompt or self.draft})

    def assistant(self, text, reason="end_turn", **kwargs):
        return self.row("assistant", message={"role": "assistant", "id": str(uuid4()),
                        "content": [{"type": "text", "text": text}], "stop_reason": reason}, **kwargs)

    def lookup(self, **kwargs):
        p = self.directory / (self.sid + ".jsonl")
        p.write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in self.rows), encoding="utf-8")
        return self.read(self.workspace, self.draft, **kwargs)

    def test_final_text_after_tools_and_thinking(self):
        self.user()
        self.row("attachment")
        self.assistant("working", reason="tool_use")
        self.assertEqual(self.lookup()["status"], "running")
        self.row("user", message={"role": "user", "content": [{"type": "tool_result", "content": "not the reply"}]})
        self.row("assistant", message={"role": "assistant", "id": "a", "stop_reason": "end_turn",
                                       "content": [{"type": "thinking", "thinking": "private"}]})
        self.row("assistant", message={"role": "assistant", "id": "a", "stop_reason": "end_turn",
                                       "content": [{"type": "text", "text": "final\n```\n1+1\n```"}]})
        self.row("system", subtype="stop_hook_summary")
        self.assertEqual(self.lookup(session_id=self.sid), {"status": "completed",
                         "session_id": self.sid, "reply": "final\n```\n1+1\n```"})
        self.user("later"); self.assistant("another answer")
        self.assertEqual(self.lookup()["reply"], "final\n```\n1+1\n```")

    def test_duplicates_and_divergent_final_responses_rejected(self):
        anchor = self.user()
        self.assistant("a")
        self.assistant("b", parent=anchor)
        self.assertEqual(self.lookup()["status"], "unverified")
        self.rows.pop()
        self.user()
        self.assertEqual(self.lookup()["status"], "unverified")

    def test_copied_marker_wrong_session_folder_origin_or_body(self):
        self.user(); self.assistant("good")
        self.assertEqual(self.lookup(session_id="../bad")["status"], "unverified")
        self.assertEqual(self.lookup(started_at="2026-12-12T00:00:00Z")["status"], "unverified")
        for key, value in (("entrypoint", "cli"), ("cwd", self.workspace+"else"), ("sessionId", str(uuid4())),
                           ("origin", {"kind": "agent"}), ("isSidechain", True), ("isMeta", True),
                           ("message", {"role": "user", "content": "quoted: "+self.draft})):
            with self.subTest(key=key), patch.dict(self.rows[0], {key:value}):
                self.assertEqual(self.lookup()["status"], "unverified")

    def test_nonfinal_text_and_unrelated_content(self):
        anchor = self.user()
        self.assistant("private", reason="max_tokens")
        self.assistant("stale", parent=str(uuid4()))
        self.assistant("wrong", parent=anchor, isSidechain=True)
        self.assistant("api error", parent=anchor, isApiErrorMessage=True)
        self.assertEqual(self.lookup()["status"], "running")
        self.row("user", parent=anchor, message={"role":"user", "content":"later"})
        self.assistant("another answer")
        self.assertEqual(self.lookup()["status"], "running")

    def test_duplicate_across_sessions_requires_original_binding(self):
        self.user(); self.assistant("one")
        self.lookup()
        second = str(uuid4())
        replica = self.directory / (second + ".jsonl")
        replica.write_text("".join(json.dumps(dict(r,sessionId=second))+"\n" for r in self.rows), encoding="utf-8")
        self.assertEqual(self.lookup()["status"], "unverified")
        self.assertEqual(self.lookup(session_id=self.sid)["reply"], "one")

    def test_desktop_numbered_paste_wrapper_preserves_full_draft(self):
        paste = '\n\n<pasted_content id="1909">\n' + self.draft + '\n</pasted_content id="1909">\n'
        self.user(paste); self.assistant("C1")
        self.assertEqual(self.lookup()["reply"], "C1")
        for altered in (paste + "extra", "extra" + paste,
                        paste.replace('1909">', '42">', 1), paste.replace(self.draft, self.draft + " ")):
            with self.subTest(altered=altered), patch.dict(self.rows[0]["message"], {"content": altered}):
                self.assertEqual(self.lookup()["status"], "unverified")

    def test_last_uncommitted_line_is_not_a_reply(self):
        self.user(); self.assistant("too soon")
        self.lookup()
        p = self.directory / (self.sid + ".jsonl")
        p.write_bytes(p.read_bytes().rstrip(b"\r\n"))
        self.assertEqual(self.read(self.workspace, self.draft)["status"], "running")
