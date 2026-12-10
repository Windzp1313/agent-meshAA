"""Offline checks for the native Code composer. No desktop interaction."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/agent-mesh"
CID = "3985c984-1a06-44f8-8b1d-a7f8f7a5dc02"
MARKER = "[mesh:" + CID + ":" + "a" * 24 + "]"


class CodeNativeTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(PLUGIN))
        self.addCleanup(sys.path.remove, str(PLUGIN))
        from mesh_core.providers import claude_code_native
        self.native = claude_code_native

    def test_followup_anchor_is_a_complete_marker(self):
        self.assertEqual(self.native._anchor("question\n\n" + MARKER), MARKER)
        self.assertTrue(self.native._MARKER.fullmatch(MARKER))
        self.assertFalse(self.native._MARKER.fullmatch("quoted " + MARKER))

    def test_settings_and_submit_are_separate_operations(self):
        selected = {"model": "test-model", "thinking_level": "medium"}
        workspace = "Z:\\test\\project"
        with patch.object(self.native, "_code") as code:
            code.return_value = {"ok": True, "selected": selected}
            result = self.native.apply_code_settings("draft", "test-model", "medium", workspace=workspace)
            self.assertEqual(result["selected"], selected)
            self.assertEqual(code.call_args.args, ("apply",))
            self.assertFalse(self.native.submit_code_draft("draft", selected, workspace=workspace))
            self.assertEqual(code.call_args.args, ("send",))
            self.assertEqual(code.call_args.kwargs["expected_level"], "medium")
            self.assertEqual(code.call_args.kwargs["workspace"], workspace)

    @unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
    def test_unchanged_native_selection_reuses_verified_pane(self):
        script = r"""
$ErrorActionPreference = 'Stop'
. ./windows_claude_picker.ps1
$tok=$null; $err=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path 'windows_claude_code.ps1'),[ref]$tok,[ref]$err)
$func=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Test-CodeSettingsReady'},$true)
. ([scriptblock]::Create($func.Extent.Text))
function Level($s) { $s.ToLowerInvariant() }
function Target { throw 'must reuse the already verified pane' }
$efforts='medium|high'; $expand='unused'
$button=[pscustomobject]@{Current=@{Name='Model: model-a Medium'}; Menu='Collapsed'}
$button | Add-Member -MemberType ScriptMethod -Name GetCurrentPattern -Value { @{Current=@{ExpandCollapseState=$this.Menu}} }
$target=@{button=$button}
$before=Read-Picker $target
if (!(Test-CodeSettingsReady $target $before @{model='model-a';thinking_level='medium'})) { throw 'matched selection rejected' }
if (!(Test-CodeSettingsReady $target $before @{model='';thinking_level=''})) { throw 'inherited selection rejected' }
if (Test-CodeSettingsReady $target $before @{model='model-b';thinking_level='medium'}) { throw 'wrong model accepted' }
if (Test-CodeSettingsReady $target $before @{model='model-a';thinking_level='high'}) { throw 'wrong level accepted' }
$button.Menu='Expanded'
if (Test-CodeSettingsReady $target $before $before) { throw 'open chooser accepted' }
$button.Current.Name='Model: model-b High'
if ((Read-Picker $target).model -cne 'model-b') { throw 'stale selection used' }
"""
        subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=PLUGIN / "mesh_core/providers", check=True, timeout=10)

    @unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
    def test_recognized_dialogs_do_not_poll_or_attempt_picker_rollback(self):
        script = r"""
$ErrorActionPreference = 'Stop'
$tokens=$null; $errors=$null
$ast=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path 'windows_claude_code.ps1'),[ref]$tokens,[ref]$errors)
foreach ($name in @('Assert-NoCodeModal','Wait-CodeTarget')) {
    $fn=$ast.Find({param($node) $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $node.Name -eq $name},$true)
    . ([scriptblock]::Create($fn.Extent.Text))
}
function Start-Sleep { $script:waits++ }
foreach ($title in @('Trust this workspace?', 'Review what Claude learned')) {
    $script:waits=0; $script:tries=0
    function Target { $script:tries++; Assert-NoCodeModal @([pscustomobject]@{Current=@{Name=$title}}) }
    try { $null=Wait-CodeTarget 8; throw 'manual dialog accepted' }
    catch [OperationCanceledException] {
        if (!$_.Exception.Message -or $tries -ne 1 -or $waits -ne 0) { throw 'polled during manual dialog' }
    }
}
$script:tries=0; $script:waits=0
function Target {
    if (++$script:tries -eq 1) { throw 'UI not ready' }
    return 'matched'
}
if ((Wait-CodeTarget 8) -ne 'matched' -or $tries -ne 2 -or $waits -ne 1) { throw 'transient UI no longer retried' }
# Exercise the apply block with a human confirmation appearing after model selection began.
$block=$ast.Find({param($node) $node -is [System.Management.Automation.Language.TryStatementAst] -and
    $node.Body.Extent.Text -match '^\{\s*if \(Test-CodeSettingsReady'},$true)
$job=@{action='apply'; model='new'}; $before=@{model='old'}
function Test-CodeSettingsReady { return $false }
function Select-Setting { Assert-NoCodeModal @([pscustomobject]@{Current=@{Name='Trust this workspace?'}}) }
function Restore { throw 'attempted picker rollback while blocked' }
try { . ([scriptblock]::Create($block.Extent.Text)); throw 'dialog during apply ignored' }
catch [OperationCanceledException] { }
exit 0
"""
        subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=PLUGIN / "mesh_core/providers", check=True, timeout=10)

    @unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
    def test_code_script_parse_and_paths(self):
        script = r"""
$ErrorActionPreference = 'Stop'
foreach ($name in @('windows_claude_code.ps1','windows_claude_picker.ps1')) {
    $tok=$null; $err=$null
    $ast=[System.Management.Automation.Language.Parser]::ParseFile((Resolve-Path $name),[ref]$tok,[ref]$err)
    if ($err.Count) { throw ($err -join ', ') }
    if ($name -eq 'windows_claude_code.ps1') {
        $func=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'Same-Path'},$true)
        . ([scriptblock]::Create($func.Extent.Text))
    }
}
$base = [IO.Path]::GetFullPath('project')
if (!(Same-Path $base ($base + [IO.Path]::DirectorySeparatorChar))) { throw 'same folder rejected' }
if ((Same-Path ($base + '2') $base) -or (Same-Path 'project' $base)) { throw 'different folder accepted' }
"""
        subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                       cwd=PLUGIN / "mesh_core/providers", check=True, timeout=10)
