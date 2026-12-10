"""Check the native composer comparison without opening a desktop or sending a turn."""

import shutil
import subprocess
import unittest
from pathlib import Path


PROVIDERS = Path(__file__).resolve().parents[1] / "plugins/agent-mesh/mesh_core/providers"


@unittest.skipUnless(shutil.which("pwsh"), "requires PowerShell 7")
class DesktopDraftTests(unittest.TestCase):
    def test_only_claude_footer_separator_can_collapse(self):
        script = r"""
. ./windows_draft_value.ps1
$body = "只回复OK`n`nkeep these spaces  "
$footer = '[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available, test receipt=ABC123.'
$expected = $body + "`n`n" + $footer
$collapsed = $body + "`n" + $footer
if (!(Test-MeshDraftValue $expected $expected codex)) { throw 'unchanged Codex draft' }
if (!(Test-MeshDraftValue ($expected.Replace("`n","`r`n")) $expected claude)) { throw 'CRLF' }
if (!(Test-MeshDraftValue $collapsed $expected claude)) { throw 'Claude footer separator' }
if (Test-MeshDraftValue $collapsed $expected codex) { throw 'unexpected Codex match' }
foreach ($changed in @(
    $collapsed.Replace("OK`n`n","OK`n"),
    $collapsed.Replace('  ', ' '),
    $collapsed.Replace('ABC123','abc123'),
    ($body + $footer)
)) {
    if (Test-MeshDraftValue $changed $expected claude) { throw 'changed draft matched' }
}
"""
        subprocess.run(
            [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=PROVIDERS,
            check=True,
            timeout=15,
        )
