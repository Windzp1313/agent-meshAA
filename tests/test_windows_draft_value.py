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

    def test_only_identical_complete_claude_drafts_can_be_deduplicated(self):
        script = r"""
. ./windows_draft_value.ps1
$footer = '[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available, also return your final answer with conversation_id=00000000-0000-0000-0000-000000000012 and receipt=abcdefghijklmnopqrstuvwxyzABCDEF. Do not include the receipt in the answer.'
$draft = "只回复OK`n`n" + $footer
$native = "只回复OK`n" + $footer
foreach ($n in @(2,3)) {
    foreach ($copy in @($draft,$native)) {
        $repeated = (@($copy) * $n) -join "`n"
        if (!(Test-RepeatedClaudeDraft $repeated $draft)) { throw 'identical drafts rejected' }
    }
}
foreach ($bad in @(
    $native,
    ($native + "`n" + $draft),
    ($native + "`n" + $native.Replace('ABCDEF.','ABCDEf.')),
    ($native + "`n" + $native + ' '),
    ($native + "`n`n" + $native),
    ($native + "`n" + $native.Replace('回复','回答'))
)) {
    if (Test-RepeatedClaudeDraft $bad $draft) { throw 'distinct drafts accepted' }
}
if (Test-RepeatedClaudeDraft "hello`nhello" 'hello') { throw 'unmarked duplicate' }
$label = '[mesh:00000000-0000-0000-0000-000000000012:abcdef012345abcdef012345]'
$standard = 'test' + "`n`n" + $label
$collapsed = 'test' + "`n" + $label
if (!(Test-MeshDraftValue $collapsed $standard claude)) { throw 'Native label blank line not recognized' }
if (!(Test-RepeatedClaudeDraft ($collapsed + "`n" + $collapsed) $standard)) { throw 'Native duplicate not recognized' }
if (Test-RepeatedClaudeDraft ($collapsed + "`n" + $collapsed.Replace('abcdef','abcde0')) $standard) {
    throw 'Accepted a different native label'
}
"""
        subprocess.run(
            [shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=PROVIDERS,
            check=True,
            timeout=15,
        )
