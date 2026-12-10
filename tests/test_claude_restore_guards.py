"""Exercise restore preconditions without opening a desktop window."""
import shutil
import subprocess
import unittest
from pathlib import Path


PROVIDERS = Path(__file__).resolve().parents[1] / "plugins/agent-mesh/mesh_core/providers"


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
foreach ($name in @('Assert-ClaudeTarget','Assert-RestoreSelection')) {
    $function=$ast.Find({param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq $name},$true)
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
"""
        subprocess.run(
            [shutil.which("pwsh"), "-NonInteractive", "-NoProfile", "-Command", script],
            cwd=PROVIDERS,
            check=True,
            timeout=10,
        )
