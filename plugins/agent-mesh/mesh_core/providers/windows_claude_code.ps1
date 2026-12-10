# Address a single native Code pane. Folder trust and permission dialogs are always left to the user.
$ErrorActionPreference = 'Stop'
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
Add-Type -AssemblyName UIAutomationClient
$u = [System.Windows.Automation.AutomationElement]
$ct = [System.Windows.Automation.ControlType]
$tree = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$any = [System.Windows.Automation.Condition]::TrueCondition
$expand = [System.Windows.Automation.ExpandCollapsePattern]::Pattern
$selection = [System.Windows.Automation.SelectionItemPattern]::Pattern
$valuePattern = [System.Windows.Automation.ValuePattern]::Pattern
$invoke = [System.Windows.Automation.InvokePattern]::Pattern
$efforts = '(?:extra high|xhigh|extra|minimal|low|medium|high|max|ultra|auto|adaptive|off)'
. (Join-Path $PSScriptRoot 'windows_draft_value.ps1')
. (Join-Path $PSScriptRoot 'windows_claude_picker.ps1')

function Elements($parent,$type) {
    $condition = [System.Windows.Automation.AndCondition]::new(
        [System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$type),
        [System.Windows.Automation.PropertyCondition]::new($u::IsOffscreenProperty,$false),
        [System.Windows.Automation.PropertyCondition]::new($u::IsEnabledProperty,$true))
    $parent.FindAll('Descendants',$condition)
}
function Level($text) { ($text -replace '(?i)\s+Recommended$','').Trim().ToLowerInvariant().Replace('extra high','xhigh') }
function Same-Path([string]$actual,[string]$expected) {
    if (!$actual -or !$expected -or ![IO.Path]::IsPathFullyQualified($actual) -or ![IO.Path]::IsPathFullyQualified($expected)) { return $false }
    return [string]::Equals([IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($actual)),
                            [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($expected)),[StringComparison]::OrdinalIgnoreCase)
}
function Has-UserMarker($pane,[string]$anchor) {
    if ($anchor -cnotmatch '^\[mesh:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}:[0-9a-f]{24}\]$') { return $false }
    $lists=@(Elements $pane $ct::Group | Where-Object { $_.Current.Name -ceq 'Chat messages' })
    if ($lists.Count -ne 1) { return $false }
    $condition=[System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$ct::Group)
    $messages=@($lists[0].FindAll('Children',$condition) | Where-Object { $_.Current.Name -cmatch '^Message [1-9][0-9]*$' })
    # Only the latest human message in this native Code transcript may identify the conversation.
    $textCondition=[System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$ct::Text)
    for ($i=$messages.Count-1; $i -ge 0; $i--) {
        $texts=@($messages[$i].FindAll('Children',$textCondition))
        $human=@($texts | Where-Object { $_.Current.ClassName -cmatch '(?:^| )sr-only(?: |$)' -and
            $_.Current.Name.StartsWith('You said: ', [StringComparison]::Ordinal) })
        if (!$human.Count) { continue }
        $marked=@($texts | Where-Object { !$_.Current.IsOffscreen -and $_.Current.ClassName -cnotmatch '(?:^| )sr-only(?: |$)' -and
            [string]::Equals($_.Current.Name,$anchor,[StringComparison]::Ordinal) })
        return $human.Count -eq 1 -and $marked.Count -eq 1
    }
    return $false
}
function Find-CodePane($edit) {
    for ($p=$tree.GetParent($edit); $p; $p=$tree.GetParent($p)) {
        if ($p.Current.ClassName -cmatch '(?:^| )dframe-pane-primary(?: |$)') { return $p }
        if ($p.Current.ControlType -in @($ct::Document,$ct::Window)) { break }
    }
}
function Assert-NoCodeModal($modals) {
    if (!$modals.Count) { return }
    if ($modals.Current.Name -ccontains 'Trust this workspace?') {
        throw [OperationCanceledException]::new('Claude Code 正在等待工作目录确认。请亲自核对完整路径并决定是否信任，然后重试原草稿。')
    }
    if ($modals.Current.Name -ccontains 'Review what Claude learned') {
        throw [OperationCanceledException]::new('Claude 正在显示 Review what Claude learned。请先处理该界面，再核对原聊天。')
    }
    throw 'Claude Desktop 有窗口遮挡 Code 控件。请处理该窗口后重试。'
}
function Target {
    $found = @(
        foreach ($win in $u::RootElement.FindAll('Children',$any)) {
            if ($win.Current.IsOffscreen) { continue }
            $process = Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
            if (!$process -or $process.Path -notlike "$env:ProgramFiles\WindowsApps\Claude_*__pzs8sxrjxfjjc\app\Claude.exe") { continue }
            $modals = @(Elements $win $ct::Window)
            Assert-NoCodeModal $modals
            $tabs = @(Elements $win $ct::RadioButton | Where-Object { $_.Current.Name -cin @('Claude','Code') })
            $code = @($tabs | Where-Object { $_.Current.Name -ceq 'Code' -and $_.GetCurrentPattern($selection).Current.IsSelected })
            if ($code.Count -ne 1 -or @($tabs | Where-Object { $_.Current.Name -ceq 'Claude' -and $_.GetCurrentPattern($selection).Current.IsSelected }).Count) { continue }
            foreach ($edit in (Elements $win $ct::Edit)) {
                if ($edit.Current.Name -cnotin @('Prompt','Reply') -or $edit.Current.ClassName -cnotmatch '(?:^| )ProseMirror(?: |$)') { continue }
                $pane = Find-CodePane $edit
                if (!$pane) { continue }
                $val=$null
                if (!$edit.TryGetCurrentPattern($valuePattern,[ref]$val) -or $val.Current.IsReadOnly) { continue }
                $buttons = @(Elements $pane $ct::Button)
                $pickers = @($buttons | Where-Object { $_.Current.Name -cmatch '^Model: ' })
                if ($pickers.Count -ne 1) { continue }
                $folders = @($buttons | Where-Object { $_.Current.Name -cmatch '^Folder: ' })
                $isAnchored = $job.anchor -and (Has-UserMarker $pane $job.anchor)
                if ($job.anchor -and !$isAnchored) { continue }
                if ($job.action -ne 'catalog') {
                    $exactFolder = $folders.Count -eq 1 -and (Same-Path ($folders[0].Current.Name.Substring(8)) $job.workspace)
                    if (!$job.workspace -or (!$exactFolder -and !($isAnchored -and $folders.Count -eq 0))) { continue }
                }
                $current = [string]$val.Current.Value
                $empty = $current -cin @('',"`n","`r`n")
                if ($job.action -in @('restore','fill') -and !$empty) { continue }
                if ($job.action -in @('apply','send') -and !(Test-MeshDraftValue $current $job.prompt claude)) { continue }
                [pscustomobject]@{win=$win; pane=$pane; edit=$edit; value=$val; button=$pickers[0]}
            }
        }
    )
    if ($found.Count -ne 1) { throw '未核实唯一的 Claude Code 输入框、工作目录或会话标记。请显示原 Code 页面并核对目录。' }
    $found[0]
}
function Wait-CodeTarget($seconds) {
    $end=[DateTime]::UtcNow.AddSeconds($seconds)
    while ($true) {
        try { return Target }
        catch [OperationCanceledException] { throw }
        catch { if ([DateTime]::UtcNow -ge $end) { throw }; Start-Sleep -Milliseconds 200 }
    }
}
function Same-Settings($value,$requested) {
    return $value.model -ceq $requested.model -and $value.thinking_level -ceq $requested.thinking_level
}
function Test-CodeSettingsReady($target,$before,$requested) {
    if (($requested.model -and $before.model -cne $requested.model) -or
        ($requested.thinking_level -and $before.thinking_level -cne $requested.thinking_level)) { return $false }
    return $target.button.GetCurrentPattern($expand).Current.ExpandCollapseState -eq 'Collapsed'
}

$reply = @{ok=$false}
$lock = [Threading.Mutex]::new($false,'Local\AgentMeshClaudeModelPicker')
$locked=$false
try {
    try { $locked=$lock.WaitOne(1500) } catch [Threading.AbandonedMutexException] { $locked=$true }
    if (!$locked) { throw 'Claude 模型选择器正忙。' }
    if ($job.action -notin @('apply','send','fill','restore','catalog')) { throw 'Unknown Code operation.' }
    if ($job.action -in @('apply','send','fill') -and !$job.prompt) { throw 'Missing marked draft.' }
    if ($job.action -in @('fill','restore') -and !$job.anchor) { throw 'Missing prior turn marker.' }
    $target=Wait-CodeTarget $(if ($job.action -eq 'apply') { 8 } else { 2 })
    if ($job.action -eq 'catalog') {
        $cur=Read-Picker $target
        $models=@{}; $unscanned=@()
        try {
            foreach ($id in (Model-Rows).Keys) {
                $models[$id]=@{}
                if ($id -cne $cur.model) { $unscanned+=$id }
            }
            if (!$models.ContainsKey($cur.model)) { throw '无法核实当前 Code 模型。' }
            foreach ($id in (Effort-Rows).Keys) { $models[$cur.model][$id]=$id }
        } finally { Close-Menu }
        $reply=@{ok=$true; selected=$cur; models=$models; unscanned=$unscanned}
    } elseif ($job.action -eq 'fill') {
        $target.value.SetValue([string]$job.prompt)
        $job.action='apply'
        $null=Target
        $reply.ok=$true
    } elseif ($job.action -eq 'send') {
        if ($job.prompt -cnotmatch '\[mesh:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}:[0-9a-f]{24}\]\z') { throw '缺少本轮 Code 消息标记，未发送。' }
        $current=Read-Picker $target
        if (!$job.expected_model -or $current.model -cne $job.expected_model -or $current.thinking_level -cne $job.expected_level) { throw 'Code 模型或等级已经改变，未发送。' }
        $target=Target
        $buttons=@(Elements $target.pane $ct::Button | Where-Object { $_.Current.Name -cin @('Send','Send message','发送','发送消息') })
        if ($buttons.Count -ne 1) { throw '无法唯一确定 Code 输入框的发送按钮。' }
        if (!(Same-Settings (Read-Picker $target) $current) -or
            !(Test-MeshDraftValue $target.value.Current.Value $job.prompt claude)) { throw 'Code 草稿或选项在发送前发生变化，未发送。' }
        $buttons[0].GetCurrentPattern($invoke).Invoke()
        $reply=@{ok=$true; sent=$true}
    } else {
        $before=Read-Picker $target
        $expected=@{model=$job.expected_model;thinking_level=[string]$job.expected_level}
        $requested=@{model=$job.model;thinking_level=[string]$job.level}
        if ($job.action -eq 'restore') {
            if (!$job.model -or !$job.expected_model) { throw '无法核实 Code 恢复目标。' }
            $script:restoreExpected=if (Same-Settings $before $requested) { $before } else { $expected }
            Assert-RestoreSelection $before
        } elseif ($job.require_previous -and (($job.model -and !$before.model) -or ($job.level -and !$before.thinking_level))) {
            throw '无法核实 Code 的原模型或等级。'
        }
        try {
            if (Test-CodeSettingsReady $target $before $requested) {
                $after=$before
            } else {
                if ($job.model -and $before.model -cne $job.model) { Select-Setting model $job.model }
                if ($job.level) { Select-Setting thinking_level $job.level }
                Close-Menu
                $after=Read-Picker
            }
            if (($job.model -and $after.model -cne $job.model) -or ($job.level -and $after.thinking_level -cne $job.level)) { throw '未核实 Code 当前模型或等级。' }
            $reply=@{ok=$true; previous=$before; selected=$after}
        } catch [OperationCanceledException] { throw }
        catch { if ($job.action -eq 'apply') { Restore $before }; throw }
    }
} catch { $reply.error=$_.Exception.Message }
finally { if ($locked) { $lock.ReleaseMutex() }; $lock.Dispose() }
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::WriteLine(($reply | ConvertTo-Json -Compress -Depth 6))
