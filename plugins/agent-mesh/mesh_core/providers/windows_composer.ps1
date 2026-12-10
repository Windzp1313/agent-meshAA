# Operate on a unique, already-prefilled UI Automation composer. No global input.
$ErrorActionPreference = 'Stop'
trap {
    if ($_.Exception.Message -ceq 'cx_access_confirmation') {
        [Console]::WriteLine('{"applied":false,"reason":"access_confirmation"}')
        exit 0
    }
    break
}
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
if ($job.app -notin @('codex','claude') -or [string]::IsNullOrEmpty($job.prompt)) { exit 1 }
. (Join-Path $PSScriptRoot 'windows_draft_value.ps1')
Add-Type -AssemblyName UIAutomationClient
$any = [System.Windows.Automation.Condition]::TrueCondition
$tree = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$invokePattern = [System.Windows.Automation.InvokePattern]::Pattern
$editType = [System.Windows.Automation.ControlType]::Edit
$buttonType = [System.Windows.Automation.ControlType]::Button
$editCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,$editType)
$buttonCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,$buttonType)
$want = ([string]$job.prompt).Replace("`r`n","`n")
$deadline = [DateTime]::UtcNow.AddSeconds([Math]::Clamp([int]$job.seconds,1,20))
function Is-AppWindow($win) {
    $proc = Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
    if (!$proc -or !$proc.Path -or $win.Current.IsOffscreen) { return $false }
    $file = $proc.Path
    if ($job.app -eq 'codex') {
        return $file -like "$env:ProgramFiles\WindowsApps\OpenAI.Codex_*__2p2nqsd0c76g0\app\ChatGPT.exe" -or
               $file -like "$env:ProgramFiles\WindowsApps\OpenAI.Codex_*__2p2nqsd0c76g0\app\Codex.exe"
    }
    return $file -like "$env:ProgramFiles\WindowsApps\Claude_*__pzs8sxrjxfjjc\app\Claude.exe"
}
function Matches-Draft($edit) {
    $v = $null
    if ($edit.Current.IsOffscreen -or !$edit.Current.IsEnabled -or
        !$edit.TryGetCurrentPattern($valuePattern,[ref]$v) -or $v.Current.IsReadOnly) { return $false }
    return Test-MeshDraftValue $v.Current.Value $want $job.app
}
function Test-ClaudeModel($group) {
    if (!$job.expected_model -and !$job.expected_effort) { return $true }
    $expected = if ($job.expected_model) { [regex]::Escape([string]$job.expected_model) } else { '[\w.:/@+-]+' }
    $level = if ($job.expected_effort -eq 'xhigh') { ' (?:extra high|xhigh)' }
             elseif ($job.expected_effort) { ' ' + [regex]::Escape([string]$job.expected_effort) }
             else { '(?: (?:minimal|low|medium|high|extra high|xhigh|extra|max|ultra|auto|adaptive|off))?' }
    $models = @($group.FindAll('Descendants',$buttonCondition) | Where-Object {
        !$_.Current.IsOffscreen -and $_.Current.IsEnabled -and $_.Current.Name -match ("^Model: " + $expected + $level + '$')
    })
    return $models.Count -eq 1
}
function Test-ClaudeComposer($edit) {
    if ($edit.Current.ClassName -cne 'tiptap ProseMirror' -or $edit.Current.Name -cne 'Write your prompt to Claude') { return $false }
    $group = $tree.GetParent($edit)
    if ($group -and !$group.Current.ClassName.Contains('cds-composer-ring')) { $group=$tree.GetParent($group) }
    return $null -ne $group -and $group.Current.ClassName.Contains('cds-composer-ring')
}
function Test-UnifiedClaude($win,$edit,$group) {
    if (!$job.expected_model -or !(Test-ClaudeComposer $edit) -or !$group.Current.ClassName.Contains('cds-composer-ring')) { return $false }
    $radio = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::RadioButton)
    $tabs = @($win.FindAll('Descendants',$radio) | Where-Object { !$_.Current.IsOffscreen -and $_.Current.Name -cin @('Claude','Code','Cowork','Chat') })
    $claude = @($tabs | Where-Object { $_.Current.Name -ceq 'Claude' })
    $code = @($tabs | Where-Object { $_.Current.Name -ceq 'Code' })
    if ($tabs.Count -ne 2 -or $claude.Count -ne 1 -or $code.Count -ne 1) { return $false }
    $sel = [System.Windows.Automation.SelectionItemPattern]::Pattern
    return $claude[0].GetCurrentPattern($sel).Current.IsSelected -and !$code[0].GetCurrentPattern($sel).Current.IsSelected
}
function Test-ClaudeAnchor($edit) {
    if (!(Test-ClaudeComposer $edit)) { return $false }
    $scope = $tree.GetParent($edit)
    for ($depth = 0; $depth -lt 8 -and $null -ne $scope; $depth++) {
        if ($scope.Current.ClassName -cmatch '(?:^| )dframe-pane-primary(?: |$)') { break }
        $scope = $tree.GetParent($scope)
    }
    if (!$scope -or $scope.Current.ClassName -cnotmatch '(?:^| )dframe-pane-primary(?: |$)') { return $false }
    $textCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Text)
    foreach ($node in $scope.FindAll('Descendants',$textCondition)) {
        if ($node.Current.IsOffscreen -or !$node.Current.Name.Contains([string]$job.anchor)) { continue }
        $parent = $tree.GetParent($node)
        while ($parent) {
            if ($parent.Current.ClassName.Contains('cds-composer-ring')) { break }
            if ([System.Windows.Automation.Automation]::Compare($parent,$scope)) { return $true }
            $parent = $tree.GetParent($parent)
        }
    }
    return $false
}
function Test-ChatAnchor($edit) {
    if ($job.app -ceq 'claude') { return Test-ClaudeAnchor $edit }
    if ($edit.Current.ClassName -cnotmatch '(?:^| )ProseMirror(?: |$)' -or $edit.Current.IsOffscreen) { return $false }
    $scope = $edit
    for ($depth = 0; $depth -lt 7 -and $scope; $depth++) {
        if ($scope.Current.ClassName -match '(?:^| )thread-scroll-container(?: |$)') { break }
        $scope = $tree.GetParent($scope)
    }
    if (!$scope -or $scope.Current.ClassName -notmatch '(?:^| )thread-scroll-container(?: |$)') { return $false }
    $textCondition = [System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,[System.Windows.Automation.ControlType]::Text)
    foreach ($node in $scope.FindAll('Descendants',$textCondition)) {
        if (!$node.Current.Name.Contains([string]$job.anchor)) { continue }
        # Only a message in the transcript can establish the prior turn.
        $parent = $node
        while ($parent) {
            if ($parent.Current.ControlType -eq $editType) { break }
            if ([System.Windows.Automation.Automation]::Compare($parent,$scope)) { return $true }
            $parent = $tree.GetParent($parent)
        }
    }
    return $false
}
$cxPrevious = $null
$cxApplied = $false
$failureReason = 'draft_not_visible'
if ($job.codex_settings -and $job.app -ceq 'codex') { . (Join-Path $PSScriptRoot 'windows_codex_picker.ps1') }
$filled = $false
while ([DateTime]::UtcNow -lt $deadline) {
    $found = @()
    $matchingDrafts = 0
    $windows = [System.Windows.Automation.AutomationElement]::RootElement.FindAll('Children',$any)
    if ($job.anchor) {
        $eligible = @(
            foreach ($win in $windows) {
                if (!(Is-AppWindow $win)) { continue }
                foreach ($edit in $win.FindAll('Descendants',$editCondition)) {
                    if (!$edit.Current.IsOffscreen -and $edit.Current.IsEnabled -and (Test-ChatAnchor $edit)) { $edit }
                }
            }
        )
        if ($eligible.Count -gt 1) { exit 1 }
        if ($eligible.Count -eq 1 -and !$filled -and !$job.visible_only) {
            $e = $eligible[0]
            $val = $null
            if ($e.TryGetCurrentPattern($valuePattern,[ref]$val) -and !$val.Current.IsReadOnly -and
                ($val.Current.Value -ceq '' -or ($val.Current.Value -cin @("`n","`r`n"))) -and (Test-ChatAnchor $e)) {
                $filled = $true
                $val.SetValue([string]$job.prompt)
                if (!$job.codex_settings -and !$job.submit -and (Matches-Draft $e)) { [Console]::WriteLine('draft'); exit 0 }
            }
        }
    }
    foreach ($win in $windows) {
        if (!(Is-AppWindow $win)) { continue }
        if ($job.codex_settings) { Assert-CxNoAccessDialog $win }
        foreach ($edit in $win.FindAll('Descendants',$editCondition)) {
            if ($job.anchor -and !(Test-ChatAnchor $edit)) { continue }
            if (!(Matches-Draft $edit)) { continue }
            $matchingDrafts++
            if ($matchingDrafts -gt 1) { exit 1 }
            $failureReason = 'send_unavailable'
            $group = $edit
            for ($depth = 0; $depth -lt 6; $depth++) {
                $group = $tree.GetParent($group)
                if (!$group -or $group.Current.ControlType -in @([System.Windows.Automation.ControlType]::Document,[System.Windows.Automation.ControlType]::Window)) { break }
                $editors = @($group.FindAll('Descendants',$editCondition) | Where-Object { !$_.Current.IsOffscreen })
                if ($editors.Count -ne 1) { break }
                $unified = $job.app -ceq 'claude' -and (Test-UnifiedClaude $win $edit $group)
                $buttons = @($group.FindAll('Descendants',$buttonCondition) | Where-Object {
                    !$_.Current.IsOffscreen -and ($_.Current.Name -cin @('Send','Send message','Send Message','Send prompt','发送','发送消息','發送','傳送','傳送訊息') -or ($unified -and $_.Current.Name -ceq 'Start task'))
                })
                if ($buttons.Count -gt 1) { break }
                if ($buttons.Count -eq 1) {
                    if ($job.app -ceq 'claude' -and !(Test-ClaudeModel $group)) { break }
                    if ($buttons[0].Current.IsEnabled) {
                        $found += [PSCustomObject]@{ Editor=$edit; Button=$buttons[0]; Window=$win; Group=$group }
                    }
                    break
                }
            }
        }
    }
    if ($found.Count -gt 1) { exit 1 }
    if ($found.Count -eq 1) {
        $match = $found[0]
        $invoke = $null
        if ((Is-AppWindow $match.Window) -and (Matches-Draft $match.Editor) -and $match.Button.Current.IsEnabled -and
            $match.Button.TryGetCurrentPattern($invokePattern,[ref]$invoke)) {
            if ($job.app -ceq 'claude' -and (!(Test-ClaudeModel $match.Group) -or
                ($job.anchor -and !(Test-ClaudeAnchor $match.Editor)) -or
                ($match.Button.Current.Name -ceq 'Start task' -and !(Test-UnifiedClaude $match.Window $match.Editor $match.Group)))) { exit 1 }
            if ($job.anchor -and !(Test-ChatAnchor $match.Editor)) { exit 1 }
            if ($job.codex_settings) {
                if ($job.app -cne 'codex') { exit 1 }
                if (!$cxApplied) {
                    try { $before=Get-CxSelection $match.Group $match.Window } catch {
                        Assert-CxNoAccessDialog $match.Window
                        [Console]::WriteLine('{"applied":false,"reason":"picker_not_ready"}')
                        exit 0
                    }
                    $cxPrevious=@{model=$before.Model; thinking_level=$before.Level}
                    try {
                        Set-CxSelection $match $job.model $job.effort
                    } catch {
                        $failure = $_.Exception.Message
                        if ($failure -ceq 'cx_access_confirmation') { throw }
                        Assert-CxNoAccessDialog $match.Window
                        # Restore the original choices when the draft still belongs to us.
                        try { Set-CxSelection $match $before.Model $before.Level } catch {}
                        $reason = if ($failure -match 'foreground|target the Power') { 'focus' } else { 'picker' }
                        [Console]::WriteLine((@{applied=$false;reason=$reason} | ConvertTo-Json -Compress))
                        exit 0
                    }
                    $cxApplied=$true
                    # Allow the native menu one final render before revalidating the draft.
                    if ($deadline -lt [DateTime]::UtcNow.AddSeconds(2)) { $deadline=[DateTime]::UtcNow.AddSeconds(2) }
                    $failureReason = 'draft_changed'
                    continue
                }
                Confirm-CxChat $match
                $selection=Get-CxSelection $match.Group $match.Window
                if (($job.model -and $selection.Model -cne $job.model) -or
                    ($job.effort -and $selection.Level -cne $job.effort)) { exit 1 }
                $delivery='draft'
                if ($job.submit -and !$job.probe_only) {
                    $invoke.Invoke()
                    $delivery='submitted'
                }
                [Console]::WriteLine((@{delivery=$delivery;previous=$cxPrevious;selected=@{model=$selection.Model;thinking_level=$selection.Level};applied=$true} | ConvertTo-Json -Compress))
                exit 0
            }
            if ($job.probe_only -or ($job.anchor -and !$job.submit)) {
                [Console]::WriteLine('draft')
                exit 0
            }
            $invoke.Invoke()
            [Console]::WriteLine('submitted')
            exit 0
        }
    }
    if (!$job.codex_settings -and $job.anchor -and $filled -and $eligible.Count -eq 1 -and (Matches-Draft $eligible[0])) {
        if (!$job.submit -or [DateTime]::UtcNow.AddMilliseconds(500) -gt $deadline) { [Console]::WriteLine('draft'); exit 0 }
    }
    Start-Sleep -Milliseconds 250
}
if ($job.codex_settings) {
    [Console]::WriteLine((@{applied=$false;reason=$failureReason} | ConvertTo-Json -Compress))
    exit 0
}
exit 1
