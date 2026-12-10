"""Reproduce a Codex composer whose Send control renders before the model list."""
import os
import shutil
import subprocess
import unittest
from pathlib import Path

import test_codex_desktop

PROVIDERS = Path(__file__).resolve().parents[1] / "plugins/agent-mesh/mesh_core/providers"


@unittest.skipUnless(shutil.which("pwsh") and os.name == "nt", "requires Windows UI Automation")
class CodexPickerTests(unittest.TestCase):
    def test_access_confirmation_stops_an_in_progress_model_change(self):
        script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
. ./windows_codex_picker.ps1
$script:reads=0
function Get-CxElements($root,$type) {
    if ($type -ne [System.Windows.Automation.ControlType]::Window) { throw 'unexpected control' }
    $script:reads++
    if ($script:reads -ge 2) {
        [pscustomobject]@{Current=@{ClassName='codex-dialog z-50'; Name='是否启用 Ultra 搭配完整访问权限？'}}
    }
}
function Find-CxSelection($group) { }
$deadline = [DateTime]::UtcNow.AddSeconds(2)
try { Get-CxSelection 'group' 'window'; throw 'accepted a blocked picker' }
catch { if ($_.Exception.Message -cne 'cx_access_confirmation' -or $reads -ne 2) { throw } }
exit 0
"""
        subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=PROVIDERS, check=True, timeout=8)

    def test_wait_for_model_on_exact_composer(self):
        script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName UIAutomationClient
. ./windows_codex_picker.ps1
$script:reads = 0
$editor = [object]::new()
function Find-CxSelection($group) {
    if (![object]::ReferenceEquals($group,$editor)) { throw 'wrong composer' }
    $script:reads++
    if ($script:reads -ge 3) { return @{Model='gpt-6.2-sol';Level='medium'} }
}
$deadline = [DateTime]::UtcNow.AddSeconds(2)
$result = Get-CxSelection $editor
if ($reads -ne 3 -or $result.Level -ne 'medium') { throw 'did not wait for hydrated picker' }
$deadline = [DateTime]::UtcNow.AddMilliseconds(15)
function Find-CxSelection($group) { }
try { Get-CxSelection $editor; throw 'accepted an empty picker' }
catch { if ($_.Exception.Message -notlike '*did not become ready*') { throw } }
exit 0
"""
        subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=PROVIDERS, check=True, timeout=8)


class CodexRetryTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import patch
        case = test_codex_desktop.CodexDesktopTests("test_manual_and_readback")
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.d = case.d
        collab = case.adapter.clean_collaborator_input({"model": "gpt-6.2-sol", "thinking_level": "medium"},
                                                       0, str(case.root))
        with patch.object(self.d, "configure_codex_draft", return_value={"reason": "picker_not_ready"}):
            result = case.adapter.start_conversation({"key": "demo", "display_name": "demo"}, collab,
                                                     "只回复A3", None, None, None, None)
        self.cid = result["conversation_id"]
        self.rec = case.rec
        self.native_history = self.d._already_in_history
        self.history = self.enterContext(patch.object(self.d, "_already_in_history", return_value=False))
        self.picker = self.enterContext(patch.object(self.d, "configure_codex_draft", return_value={}))

    def test_original_draft_only_and_uncertain_never_retried(self):
        rec = self.rec(self.cid)
        self.assertTrue(self.d.can_retry_desktop_draft(rec))
        self.d._sync_state(self.cid, rec["desktop_turn_marker"], "waiting_relay",
                           note="generic watch timeout", watch_expired=True)
        self.assertEqual(self.rec(self.cid)["desktop_note"], rec["desktop_note"])
        result = self.d.retry_desktop_draft(self.cid, expected_step=0)
        self.assertFalse(result["ok"])
        self.picker.assert_called_once_with(rec["desktop_prompt"], "", True, "gpt-6.2-sol", "medium",
                                            visible_only=True)
        with self.assertRaises(ValueError):
            self.d.retry_desktop_draft(self.cid)
        self.assertEqual(self.picker.call_count, 1)

    def test_legacy_timeout_migration_is_limited_to_unbound_manual_first_draft(self):
        legacy = dict(self.rec(self.cid))
        legacy.pop("desktop_delivery_phase")
        legacy["desktop_note"] = "Desktop reply has not been confirmed. Check the original chat before resending."
        self.assertTrue(self.d.can_retry_desktop_draft(legacy))
        for change in ({"step_count": 3}, {"desktop_delivery": "submitted"},
                       {"desktop_delivery_phase": "unconfirmed"}, {"codex_thread_id": self.cid}):
            self.assertFalse(self.d.can_retry_desktop_draft(dict(legacy, **change)))

    def test_unbound_native_history_checks_archives_and_pagination(self):
        from unittest.mock import patch
        import mesh_core.providers.codex_desktop as desktop
        # Use the actual check, which setUp mocks for the retry tests.
        check = self.native_history
        marker = self.rec(self.cid)["desktop_turn_marker"]
        with patch.object(desktop, "_History") as client:
            api = client.return_value.__enter__.return_value
            queries = []
            def page(method, params):
                if method == "thread/turns/list":
                    self.assertEqual(params["threadId"], self.cid)
                    return {"data": [{"status": "completed", "items": [
                        {"type": "userMessage", "content": [{"type": "text", "text": marker + "\n只回复A3"}]},
                        {"type": "agentMessage", "phase": "final_answer", "text": "A3"}
                    ]}]}
                queries.append((params["archived"], params.get("cursor")))
                if params["archived"]:
                    return {"data": [{"id": self.cid, "preview": marker + " prompt"}]}
                return {"data": [], "nextCursor": None if "cursor" in params else "page2"}
            api.call.side_effect = page
            self.assertEqual(check(self.rec(self.cid), marker), (self.cid, "completed", "A3"))
            self.assertEqual(queries, [(False, None), (False, "page2"), (True, None)])

    def test_reconciles_existing_native_turn_without_sending(self):
        self.history.return_value = (self.cid, "completed", "A3")
        self.assertEqual(self.d.retry_desktop_draft(self.cid)["status"], "completed")
        self.assertEqual(self.rec(self.cid)["codex_thread_id"], self.cid)
        self.assertEqual(self.rec(self.cid)["latest_reply_preview"], "A3")
        self.picker.assert_not_called()
