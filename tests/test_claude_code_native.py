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
