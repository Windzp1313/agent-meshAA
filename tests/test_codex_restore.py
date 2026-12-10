"""Offline picker restoration checks. No desktop or account access."""
import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/agent-mesh"
CID = "df387737-f7c0-4d16-927d-18a05571148a"
MARKER = "[mesh-dd387737-f7c0-4d16-927d-18a05571148a]"
DISPATCH = {"model": "sol", "thinking_level": "medium"}
PRIOR = {"model": "astra", "thinking_level": "xhigh"}


class CodexRestoreTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers import codex_restore

        self.module = m = codex_restore
        stack = self.enterContext(contextlib.ExitStack())
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        for name in ("PROJECTS_FILE", "CONVS_FILE"):
            stack.enter_context(patch.object(m, name, root / name))
        stack.enter_context(patch.object(m, "StateLock", contextlib.nullcontext))
        stack.enter_context(patch.object(m, "load_api_session", side_effect=lambda _: m.load_json_file(root / "session")))
        stack.enter_context(patch.object(m, "save_api_session", side_effect=lambda _, s: m.save_json_file(root / "session", s)))
        self.restore_picker = m._restore_picker
        self.picker = stack.enter_context(patch.object(m, "_restore_picker", return_value={"ok": True}))
        m.save_json_file(m.CONVS_FILE, {CID: {
            "provider": "codex_desktop", "project_key": "project", "collaborator_id": "desktop",
            "desktop_turn_marker": MARKER, "desktop_prompt": MARKER + "\nhello", "step_count": 2,
            "status": "completed", "desktop_restore": DISPATCH,
        }})
        m.save_api_session(CID, {
            "turns": [{"role": "user", "content": "hello"}, {"role": "assistant", "content": "ok"}],
            "status": "completed",
        })

    def test_inherited_picker_snapshot_and_repeated_wait(self):
        m = self.module
        m.remember_restore(CID, MARKER, DISPATCH, PRIOR)
        self.assertEqual(m.finish_restore(CID)["desktop_restore_status"], "restored")
        self.assertEqual(m.finish_restore(CID)["desktop_restore_status"], "restored")
        self.assertEqual(self.picker.call_count, 1)
        record = m.load_json_file(m.CONVS_FILE)[CID]
        self.assertEqual(record["model"], "astra")
        self.assertEqual(record["thinking_level"], "xhigh")
        self.assertNotIn("desktop_restore", record)

    def test_preserves_changed_selection_and_guards_original_marker(self):
        m = self.module
        m.remember_restore(CID, MARKER, DISPATCH, PRIOR)
        self.picker.return_value = {"ok": False, "note": "changed"}
        self.assertEqual(m.finish_restore(CID)["desktop_restore_note"], "changed")
        self.assertEqual(m.finish_restore(CID)["desktop_restore_status"], "unverified")
        self.assertEqual(self.picker.call_count, 1)
        records = m.load_json_file(m.CONVS_FILE)
        records[CID]["desktop_turn_marker"] = MARKER.replace("dd3", "ff3")
        m.save_json_file(m.CONVS_FILE, records)
        self.assertEqual(m.finish_restore(CID, retry=True)["desktop_restore_status"], "unverified")
        self.assertEqual(self.picker.call_count, 1)

    def test_project_default_overrides_snapshot_but_blank_effort_inherits(self):
        m = self.module
        m.save_json_file(m.PROJECTS_FILE, {"project": {"collaborators": [
            {"type": "codex_desktop", "id": "desktop", "model": "luna", "thinking_level": ""},
        ]}})
        m.remember_restore(CID, MARKER, DISPATCH, PRIOR)
        m.finish_restore(CID)
        self.assertEqual(self.picker.call_args.args[1]["defaults"], {"model": "luna", "thinking_level": "xhigh"})

    def test_no_baseline_is_explicit_on_settings_only_request(self):
        m = self.module
        self.assertEqual(m.finish_restore(CID), {})
        self.assertEqual(m.finish_restore(CID, retry=True)["desktop_restore_status"], "unverified")
        self.picker.assert_not_called()

    def test_restore_reports_permission_dialog_without_claiming_success(self):
        from types import SimpleNamespace
        from mesh_core.providers import codex_restore as m
        with (patch.object(m, "os", SimpleNamespace(name="nt")), patch.object(m, "_pwsh", return_value="pwsh"),
              patch.object(m, "codex_desktop_labels", return_value={}),
              patch.object(m.subprocess, "run", return_value=SimpleNamespace(
                  returncode=0, stdout='{"ok":false,"reason":"access_confirmation"}'))):
            result = self.restore_picker(MARKER + "\nhello", {"marker": MARKER, "selected": DISPATCH, "defaults": PRIOR})
        self.assertFalse(result["ok"])
        self.assertIn("Ultra", result["note"])
        self.assertIn("勿重发", result["note"])
