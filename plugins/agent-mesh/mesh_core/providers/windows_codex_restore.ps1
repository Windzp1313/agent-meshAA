# Change only the picker of the completed, marked turn. Never open, type into or send a chat.
$ErrorActionPreference = 'Stop'
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
if ($job.anchor -cnotmatch '^\[mesh-[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\]$' -or
    !$job.prompt.StartsWith(($job.anchor + "`n"),[StringComparison]::Ordinal)) { exit 1 }

Add-Type -AssemblyName UIAutomationClient
$u = [System.Windows.Automation.AutomationElement]
$ct = [System.Windows.Automation.ControlType]
$any = [System.Windows.Automation.Condition]::TrueCondition
$raw = [System.Windows.Automation.TreeWalker]::RawViewWalker
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$invokePattern = [System.Windows.Automation.InvokePattern]::Pattern
$buttonType = $ct::Button
$editCondition = [System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$ct::Edit)
$textCondition = [System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$ct::Text)

function Is-AppWindow($window) {
    $proc = Get-Process -Id $window.Current.ProcessId -ErrorAction SilentlyContinue
    return $proc -and !$window.Current.IsOffscreen -and (
        $proc.Path -like "$env:ProgramFiles\WindowsApps\OpenAI.Codex_*__2p2nqsd0c76g0\app\Codex.exe" -or
        $proc.Path -like "$env:ProgramFiles\WindowsApps\OpenAI.Codex_*__2p2nqsd0c76g0\app\ChatGPT.exe"
    )
}
function Matches-Draft($edit) {
    $value=$null
    return !$edit.Current.IsOffscreen -and $edit.Current.IsEnabled -and $edit.Current.ClassName -cmatch '(?:^| )ProseMirror(?: |$)' -and
        $edit.TryGetCurrentPattern($valuePattern,[ref]$value) -and !$value.Current.IsReadOnly -and
        $value.Current.Value -cin @('',"`n","`r`n")
}
function Find-ChatPane($edit) {
    for ($parent=$raw.GetParent($edit); $parent; $parent=$raw.GetParent($parent)) {
        if ($parent.Current.ClassName -cmatch '(?:^| )thread-scroll-container(?: |$)') { return $parent }
        if ($parent.Current.ControlType -in @($ct::Window,$ct::Document)) { break }
    }
}
function Read-BubbleText($node,[int]$depth) {
    if ($depth -gt 32) { throw 'Unexpected chat message structure.' }
    if ($node.Current.ControlType -eq $ct::Text) { return [string]$node.Current.Name }
    for ($child=$raw.GetFirstChild($node); $child; $child=$raw.GetNextSibling($child)) {
        Read-BubbleText $child ($depth + 1)
    }
}
function Test-ChatAnchor($edit) {
    $pane=Find-ChatPane $edit
    if (!$pane) { return $false }
    $texts=$pane.FindAll('Descendants',$textCondition)
    # Use the last actual user bubble. A quote, pasted marker or earlier message is insufficient.
    for ($i=$texts.Count-1; $i -ge 0; $i--) {
        for ($parent=$raw.GetParent($texts[$i]); $parent; $parent=$raw.GetParent($parent)) {
            if ([System.Windows.Automation.Automation]::Compare($parent,$pane)) { break }
            if ($parent.Current.ClassName -cmatch '(?:^| )bg-user-message(?: |$)') {
                # Chromium may omit its first text leaf from FindAll on a raw, unexposed group.
                $parts=@(Read-BubbleText $parent 0)
                $expected=$job.prompt.Replace("`r`n","`n")
                foreach ($separator in @('',"`n")) {
                    if ([string]::Equals(($parts -join $separator).Replace("`r`n","`n"),$expected,[StringComparison]::Ordinal)) { return $true }
                }
                return $false
            }
        }
    }
    return $false
}
. (Join-Path $PSScriptRoot 'windows_codex_picker.ps1')
function Test-Selection($value,$wanted) {
    return $value.Model -ceq $wanted.model -and $value.Level -ceq $wanted.thinking_level
}
$mutex=[Threading.Mutex]::new($false,'Local\AgentMeshCodexRestore')
$locked=$false
try {
    try { $locked=$mutex.WaitOne(500) } catch [Threading.AbandonedMutexException] { $locked=$true }
    if (!$locked) { throw 'busy' }
    $matches=@(foreach ($win in $u::RootElement.FindAll('Children',$any)) {
        if (!(Is-AppWindow $win)) { continue }
        Assert-CxNoAccessDialog $win
        foreach ($edit in $win.FindAll('Descendants',$editCondition)) {
            if ((Matches-Draft $edit) -and (Test-ChatAnchor $edit)) {
                [pscustomobject]@{Window=$win; Editor=$edit; Group=(Find-ChatPane $edit)}
            }
        }
    })
    if ($matches.Count -ne 1) { throw 'no unique current target' }
    $target=$matches[0]
    $current=Get-CxSelection $target.Group $target.Window
    if (!(Test-Selection $current $job.defaults)) {
        if (!(Test-Selection $current $job.expected)) {
            [Console]::WriteLine('{"ok":false,"reason":"changed"}'); exit 0
        }
        Set-CxSelection $target $job.defaults.model $job.defaults.thinking_level
    }
    Confirm-CxChat $target
    $current=Get-CxSelection $target.Group $target.Window
    if (!(Test-Selection $current $job.defaults)) { throw 'unverified' }
    [Console]::WriteLine((@{ok=$true; selected=@{model=$current.Model; thinking_level=$current.Level}} | ConvertTo-Json -Compress))
} catch {
    if ($_.Exception.Message -ceq 'cx_access_confirmation' -or ($target -and (Test-CxAccessDialog $target.Window))) {
        [Console]::WriteLine('{"ok":false,"reason":"access_confirmation"}')
    } else {
        [Console]::WriteLine('{"ok":false}')
    }
} finally {
    if ($locked) { $mutex.ReleaseMutex() }
    $mutex.Dispose()
}
