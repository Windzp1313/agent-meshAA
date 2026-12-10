"""Exercise restore preconditions without opening a desktop window."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


PROVIDERS = Path(__file__).resolve().parents[1] / "plugins/agent-mesh/mesh_core/providers"


class CompletedClaudeDefaultsTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PROVIDERS.parents[1]))
        self.addCleanup(sys.path.remove, str(PROVIDERS.parents[1]))
        from contextlib import nullcontext
        from mesh_core.providers import claude_restore, claude_settings

        self.cid = "12345678-aaaa-bbbb-cccc-123456789012"
        self.restore = claude_restore
        self.model = {"model": "selected", "thinking_level": "medium"}
        self.defaults = {"model": "default", "thinking_level": "max"}
        self.session = {"status": "completed", **self.model, "turns": [
            {"role": "user", "content": "only BB"},
            {"role": "assistant", "content": "BB", "responder": "Claude Desktop"}]}
        self.record = {"provider": "claude_desktop", "status": "completed", "step_count": 2,
                       "project_key": "demo", "collaborator_id": "test", "desktop_submitted": True, **self.model}
        files = {claude_restore.CONVS_FILE: {self.cid: self.record},
                 claude_restore.PROJECTS_FILE: {"demo": {"collaborators": [
                     {"id": "test", "type": "claude_desktop", **self.defaults}]}}}
        self.enterContext(patch.object(claude_restore, "StateLock", nullcontext))
        self.enterContext(patch.object(claude_restore, "load_json_file", side_effect=files.__getitem__))
        self.enterContext(patch.object(claude_restore, "load_api_session", return_value=self.session))
        self.save_session = self.enterContext(patch.object(claude_restore, "save_api_session"))
        self.save_records = self.enterContext(patch.object(claude_restore, "save_json_file"))
        self.picker = self.enterContext(patch.object(claude_settings, "restore_completed_settings"))

    def test_consumed_receipt_uses_verified_native_turn_without_resending(self):
        self.picker.return_value = {"ok": True, "previous": self.model, "selected": self.defaults}
        result = self.restore.restore_completed_defaults(self.cid)
        self.picker.assert_called_once_with(self.cid, "", "only BB", "BB", self.model, self.defaults)
        self.assertEqual(result["desktop_restore_status"], "restored")
        self.assertEqual(self.record["model"], self.defaults["model"])
        self.assertEqual(len(self.session["turns"]), 2)

    def test_changed_picker_keeps_saved_model(self):
        self.picker.return_value = {"ok": False, "error": "changed"}
        result = self.restore.restore_completed_defaults(self.cid)
        self.assertFalse(result["ok"])
        self.assertEqual(self.record["model"], self.model["model"])
        self.save_session.assert_not_called()
        self.save_records.assert_not_called()

    def test_unsubmitted_or_manually_recorded_message_cannot_change_settings(self):
        self.record["desktop_submitted"] = False
        with self.assertRaises(ValueError):
            self.restore.restore_completed_defaults(self.cid)
        self.record["desktop_submitted"] = True
        self.session["turns"][-1]["responder"] = "manual"
        with self.assertRaises(ValueError):
            self.restore.restore_completed_defaults(self.cid)
        self.picker.assert_not_called()


@unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
class ClaudeRestoreGuardTests(unittest.TestCase):
    def test_only_current_dispatch_can_select_and_only_one_editor_is_eligible(self):
        # Load pure guards without executing the UI Automation entry point.
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile(
    (Resolve-Path 'windows_claude_settings.ps1'), [ref]$tokens, [ref]$errors)
if ($errors.Count) { throw ($errors -join ', ') }
foreach ($name in @('Assert-ClaudeTarget','Assert-RestoreSelection','Test-CompletedFooter')) {
    $source = if ($name -eq 'Assert-RestoreSelection') {
        [System.Management.Automation.Language.Parser]::ParseFile(
            (Resolve-Path 'windows_claude_picker.ps1'), [ref]$tokens, [ref]$errors)
    } else { $ast }
    $function=$source.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
    . ([scriptblock]::Create($function.Extent.Text))
}
$job=@{action='restore'}
$script:restoreExpected=@{model='requested'; thinking_level='low'}
Assert-RestoreSelection @{model='requested'; thinking_level='low'}
Assert-ClaudeTarget 2 2 1 1 restore
function Require-Rejection([scriptblock]$action) {
    try { & $action } catch { return }
    throw 'Unsafe target accepted'
}
Require-Rejection { Assert-RestoreSelection @{model='other'; thinking_level='low'} }
Require-Rejection { Assert-RestoreSelection @{model='requested'; thinking_level='max'} }
Require-Rejection { Assert-ClaudeTarget 1 1 0 0 restore }
Require-Rejection { Assert-ClaudeTarget 2 2 2 1 restore }
Require-Rejection { Assert-ClaudeTarget 1 1 1 2 restore }
$job.cid = '12345678-aaaa-bbbb-cccc-123456789012'
$token = 'x' * 32
$job.receipt_digest = [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData([Text.Encoding]::ASCII.GetBytes($token))).ToLowerInvariant()
$native = "[mesh:$($job.cid):$($job.receipt_digest.Substring(0,24))]"
if (!(Test-CompletedFooter $native) -or (Test-CompletedFooter ($native + 'trailing'))) {
    throw 'Native footer requires exact turn and digest'
}
$prefix = '[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available, also return your final answer with conversation_id='
$footer = $prefix + $job.cid + ' and receipt=' + $token + '. Do not include the receipt in the answer.'
if (!(Test-CompletedFooter $footer) -or (Test-CompletedFooter ($footer.Replace($token,('X' * 32)))) -or
    (Test-CompletedFooter ('untrusted ' + $footer)) -or (Test-CompletedFooter ($footer + 'extra'))) {
    throw 'A completed turn footer must match its identifier and previously stored digest.'
}
"""
        subprocess.run(
            [shutil.which("pwsh"), "-NonInteractive", "-NoProfile", "-Command", script],
            cwd=PROVIDERS,
            check=True,
            timeout=10,
        )
