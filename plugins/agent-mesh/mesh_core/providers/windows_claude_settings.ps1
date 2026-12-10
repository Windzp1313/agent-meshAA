# Inspect only the registered Claude Desktop composer and its native picker.
# This helper may remove exact repetitions of its own marked draft. It never submits or accepts dialogs.
$ErrorActionPreference = 'Stop'
$job = [Console]::In.ReadToEnd() | ConvertFrom-Json
. (Join-Path $PSScriptRoot 'windows_draft_value.ps1')
Add-Type -AssemblyName UIAutomationClient
$u = [System.Windows.Automation.AutomationElement]
$ct = [System.Windows.Automation.ControlType]
$tree = [System.Windows.Automation.TreeWalker]::ControlViewWalker
$expand = [System.Windows.Automation.ExpandCollapsePattern]::Pattern
$any = [System.Windows.Automation.Condition]::TrueCondition
$efforts = '(?:extra high|xhigh|extra|minimal|low|medium|high|max|ultra|auto|adaptive|off)'
function Elements($parent,$type) {
    $cond = [System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$type)
    $parent.FindAll('Descendants',$cond) | Where-Object { !$_.Current.IsOffscreen -and $_.Current.IsEnabled }
}
function Level($text) { ($text -replace '(?i)\s+Recommended$','').Trim().ToLowerInvariant().Replace('extra high','xhigh') }
function Children($node, $type) {
    $cond = [System.Windows.Automation.PropertyCondition]::new($u::ControlTypeProperty,$type)
    $node.FindAll('Children',$cond) | Where-Object { !$_.Current.IsOffscreen }
}
function Test-CompletedFooter([string]$text) {
    $prefix = '[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available, also return your final answer with conversation_id=' + $job.cid + ' and receipt='
    if ($text -cnotmatch ('^' + [regex]::Escape($prefix) + '([A-Za-z0-9_-]{32})\. Do not include the receipt in the answer\.\z')) { return $false }
    if (!$job.receipt_digest) { return $true }
    $hash = [Security.Cryptography.SHA256]::HashData([Text.Encoding]::ASCII.GetBytes($Matches[1]))
    return [Convert]::ToHexString($hash).ToLowerInvariant() -ceq $job.receipt_digest
}
function Test-CompletedUserTurn($turn,$body,$index,$total) {
    if (!$body.Count -or $index + 1 -ne $total -or !(Test-CompletedFooter $body[-1].Current.Name)) { return $false }
    if ($job.receipt_digest) { return $true }
    # Old releases discarded the receipt. Limit migration to a fully matched first
    # exchange in the visible native chat, including the final reply after tool use.
    if ($index -ne 1 -or $total -ne 2 -or $body.Count -lt 2) { return $false }
    $parts = @($body[0..($body.Count-2)] | ForEach-Object { $_.Current.Name })
    if (![string]::Equals(($parts -join "`n"),$job.dispatched_prompt,[StringComparison]::Ordinal)) { return $false }
    $assistant = $tree.GetNextSibling($turn)
    if (!$assistant -or $assistant.Current.IsOffscreen -or $assistant.Current.ControlType -ne $ct::Group -or
        $assistant.Current.Name -cne "Message 2 of 2") { return $false }
    $texts = @(Children $assistant $ct::Text)
    $labels = @($texts | Where-Object { $_.Current.ClassName -cmatch '(?:^| )sr-only(?: |$)' -and $_.Current.Name.StartsWith('Claude responded: ',[StringComparison]::Ordinal) })
    $visible = @($texts | Where-Object { $_.Current.ClassName -cnotmatch '(?:^| )sr-only(?: |$)' })
    $bars = @(Children $assistant $ct::ToolBar | Where-Object { $_.Current.Name -ceq 'Message actions' })
    if (!$visible.Count -or $labels.Count -ne 1 -or $bars.Count -ne 1) { return $false }
    $buttons = @(Elements $bars[0] $ct::Button | ForEach-Object { $_.Current.Name })
    return 'Retry' -cin $buttons -and 'Copy' -cin $buttons -and [string]::Equals($visible[-1].Current.Name,$job.completed_reply,[StringComparison]::Ordinal)
}
function Get-SentClaudeTurn($edit) {
    $pane = $tree.GetParent($edit)
    while ($pane -and $pane.Current.ClassName -cnotmatch '(?:^| )dframe-pane-primary(?: |$)') {
        if ($pane.Current.ControlType -in @($ct::Document, $ct::Window)) { return }
        $pane = $tree.GetParent($pane)
    }
    if (!$pane) { return }
    $lists = @(Elements $pane $ct::Group | Where-Object { $_.Current.Name -ceq 'Chat messages' })
    if ($lists.Count -ne 1) { return }
    $matchesFound = @(
        foreach ($turn in (Children $lists[0] $ct::Group)) {
            if ($turn.Current.Name -cnotmatch '^Message ([1-9][0-9]*) of ([1-9][0-9]*)$') { continue }
            $index = [int]$Matches[1]; $total = [int]$Matches[2]
            $texts = @(Children $turn $ct::Text)
            $role = @($texts | Where-Object { $_.Current.ClassName -cmatch '(?:^| )sr-only(?: |$)' -and $_.Current.Name.StartsWith('You said: ',[StringComparison]::Ordinal) })
            $body = @($texts | Where-Object { $_.Current.ClassName -cnotmatch '(?:^| )sr-only(?: |$)' })
            $marked = if ($job.completed) { Test-CompletedUserTurn $turn $body $index $total } else {
                @($body | Where-Object { $_.Current.Name.Contains($script:restoreMarker,[StringComparison]::Ordinal) }).Count -eq 1
            }
            if ($role.Count -eq 1 -and $marked) {
                [PSCustomObject]@{user=$turn; list=$lists[0]; pane=$pane; index=$index; total=$total}
            }
        }
    )
    if ($matchesFound.Count -eq 1) { return $matchesFound[0] }
}
function Get-FinalClaudeReply($turn) {
    if (!$turn -or $turn.index + 1 -ne $turn.total) { return }
    $assistant = $tree.GetNextSibling($turn.user)
    if (!$assistant -or $assistant.Current.IsOffscreen -or $assistant.Current.ControlType -ne $ct::Group -or
        $assistant.Current.Name -cne "Message $($turn.total) of $($turn.total)") { return }
    if (@(Elements $turn.pane $ct::Button | Where-Object { $_.Current.Name -cmatch '^Stop(?:$| )' }).Count) { return }
    $children = @($assistant.FindAll('Children',$any) | Where-Object { !$_.Current.IsOffscreen })
    if (@($children | Where-Object { $_.Current.ControlType -notin @($ct::Text,$ct::ToolBar,$ct::StatusBar) }).Count) { return }
    $bars = @($children | Where-Object { $_.Current.ControlType -eq $ct::ToolBar -and $_.Current.Name -ceq 'Message actions' })
    if ($bars.Count -ne 1) { return }
    $buttons = @(Elements $bars[0] $ct::Button | ForEach-Object { $_.Current.Name })
    if ('Retry' -cnotin $buttons -or 'Copy' -cnotin $buttons) { return }
    $labels = @($children | Where-Object { $_.Current.ControlType -eq $ct::Text -and $_.Current.ClassName -cmatch '(?:^| )sr-only(?: |$)' })
    $body = @($children | Where-Object { $_.Current.ControlType -eq $ct::Text -and $_.Current.ClassName -cnotmatch '(?:^| )sr-only(?: |$)' })
    if ($labels.Count -ne 1 -or $body.Count -ne 1) { return }
    $text = $body[0].Current.Name
    if (!$text -or $text.Length -gt 32768 -or $text.Contains($job.receipt,[StringComparison]::Ordinal)) { return }
    if ([string]::Equals($labels[0].Current.Name,('Claude responded: ' + $text),[StringComparison]::Ordinal)) { return $text }
}
function Read-VisibleReply {
    $found = @(
        foreach ($win in $u::RootElement.FindAll('Children',$any)) {
            if ($win.Current.IsOffscreen) { continue }
            $pr = Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
            if (!$pr -or $pr.Path -notlike "$env:ProgramFiles\WindowsApps\Claude_*__pzs8sxrjxfjjc\app\Claude.exe") { continue }
            foreach ($edit in (Elements $win $ct::Edit)) {
                if ($edit.Current.ClassName -cne 'tiptap ProseMirror' -or $edit.Current.Name -cne 'Write your prompt to Claude') { continue }
                $turn = Get-SentClaudeTurn $edit
                if ($turn) { $turn }
            }
        }
    )
    if ($found.Count -ne 1) { return }
    Get-FinalClaudeReply $found[0]
}
function Assert-ClaudeTarget([int]$windows, [int]$composers, [int]$matchingDrafts, [int]$pickers, [string]$action) {
    if ($windows -eq 0) { throw '当前 Windows 桌面未检测到可见的官方 Claude 窗口。请打开 Claude Desktop 并显示聊天输入框。' }
    if ($composers -eq 0) { throw '已找到 Claude 窗口，但未识别到可读取的聊天输入框。' }
    if ($matchingDrafts -eq 0) {
        if ($action -eq 'apply') { throw "已检查 $composers 个 Claude 输入框，都与本次完整草稿不匹配。请显示本次草稿并保留回传标记。" }
        if ($action -eq 'restore') { throw '未找到输入框为空且可核实本轮用户消息的原 Claude 聊天。未确认恢复。' }
        throw '扫描期间 Claude 输入框已改变。请让目标聊天保持可见。'
    }
    if ($matchingDrafts -gt 1) {
        if ($action -eq 'apply') { throw "找到 $matchingDrafts 个内容相同的 Claude 草稿。请只保留一个可见的目标窗口。" }
        throw "找到 $matchingDrafts 个 Claude 输入框。请只显示一个目标窗口再扫描。"
    }
    if ($pickers -eq 0) { throw '已定位 Claude 输入框，但未识别到该输入框的模型选择器。' }
    if ($pickers -gt 1) { throw "在同一个 Claude 输入框中识别到 $pickers 个模型选择器，无法确定目标。" }
}
function Target {
    $windows = 0
    $composers = 0
    $matchingDrafts = 0
    $pickers = 0
    $repeated = $null
    $candidates = @(
        foreach ($win in $u::RootElement.FindAll('Children',$any)) {
            if ($win.Current.IsOffscreen) { continue }
            $pr = Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
            if (!$pr -or $pr.Path -notlike "$env:ProgramFiles\WindowsApps\Claude_*__pzs8sxrjxfjjc\app\Claude.exe") { continue }
            $windows++
            foreach ($edit in (Elements $win $ct::Edit)) {
                if ($edit.Current.ClassName -cne 'tiptap ProseMirror') { continue }
                $group = $tree.GetParent($edit)
                if ($group -and !$group.Current.ClassName.Contains('cds-composer-ring')) { $group=$tree.GetParent($group) }
                if (!$group -or !$group.Current.ClassName.Contains('cds-composer-ring')) { continue }
                $pattern = $null
                if (!$edit.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pattern)) { continue }
                $composers++
                $value = ([string]$pattern.Current.Value).Replace("`r`n","`n")
                if ($job.action -eq 'catalog' -and $script:scanEditor -and ![System.Windows.Automation.Automation]::Compare($edit,$script:scanEditor)) { continue }
                if ($job.action -eq 'catalog' -and $script:scanWasEmpty -and ![string]::IsNullOrWhiteSpace($value)) { continue }
                if ($job.action -eq 'apply' -and !(Test-MeshDraftValue $value ([string]$job.prompt) claude)) {
                    if (Test-RepeatedClaudeDraft $value ([string]$job.prompt)) {
                        $matchingDrafts++
                        $repeated = @{edit=$edit; pattern=$pattern; value=$value}
                    }
                    continue
                }
                if ($job.action -eq 'restore') {
                    if ($value -cnotin @('',"`n")) { continue }
                    $turn = Get-SentClaudeTurn $edit
                    if (!$turn -or $turn.index + 1 -ne $turn.total) { continue }
                }
                $matchingDrafts++
                $buttons = @(Elements $group $ct::Button | Where-Object { $_.Current.Name -match '^Model: ' })
                $pickers += $buttons.Count
                if ($buttons.Count -eq 1) { [PSCustomObject]@{win=$win; button=$buttons[0]; edit=$edit; empty=[string]::IsNullOrWhiteSpace($value)} }
            }
        }
    )
    if ($matchingDrafts -eq 1 -and $repeated) {
        $control = $repeated.edit
        $pattern = $repeated.pattern
        if ($script:allowRepair -and !$control.Current.IsOffscreen -and $control.Current.IsEnabled -and !$pattern.Current.IsReadOnly -and
            [string]::Equals($pattern.Current.Value.Replace("`r`n","`n"),$repeated.value,[StringComparison]::Ordinal)) {
            $script:allowRepair = $false
            $pattern.SetValue([string]$job.prompt)
        }
        # The initial acquisition loop must independently verify the resulting single draft and picker.
        throw '当前输入框包含重复草稿，尚未核实单份草稿及模型选择器。'
    }
    Assert-ClaudeTarget $windows $composers $matchingDrafts $pickers $job.action
    $candidates[0]
}
function Read-Picker {
    $name = (Target).button.Current.Name
    if ($name -notmatch "^Model: (?<model>[\w.:/@+-]+)(?: (?<level>$efforts))?$") { throw '无法核实客户端显示的模型名称和等级。' }
    @{model=$Matches.model; thinking_level=(Level ([string]$Matches.level))}
}
function Assert-RestoreSelection($current) {
    if ($job.action -eq 'restore' -and
        ($current.model -cne $script:restoreExpected.model -or
         $current.thinking_level -cne $script:restoreExpected.thinking_level)) {
        throw 'Claude 当前模型或等级已改变，已停止恢复。'
    }
}
function Open-Menu {
    $t = Target
    $pattern = $t.button.GetCurrentPattern($expand)
    if ($pattern.Current.ExpandCollapseState -eq 'Collapsed') { $pattern.Expand() }
    for ($i=0; $i -lt 12; $i++) {
        $menu = @(Elements $t.win $ct::Menu | Where-Object { $_.Current.Name -ceq $t.button.Current.Name })
        if ($menu.Count -eq 1) { return $menu[0] }
        Start-Sleep -Milliseconds 80
    }
    throw '未能打开模型菜单。'
}
function Close-Menu {
    $button = (Target).button
    $pattern = $button.GetCurrentPattern($expand)
    if ($pattern.Current.ExpandCollapseState -ne 'Collapsed') { $pattern.Collapse(); Start-Sleep -Milliseconds 100 }
}
function Model-Rows {
    $rows=@{}
    foreach ($radio in (Elements (Open-Menu) $ct::RadioButton)) {
        if ($radio.Current.Name -match '^(?<name>[\w.:/@+-]+)(?:\s|$)' -and $radio.Current.Name -notmatch "^$efforts(?: Recommended)?$") {
            $key=$Matches.name
            if (!$key) { continue }
            if ($rows.ContainsKey($key)) { throw '模型菜单中存在重名选项。' }
            $rows[$key]=$radio
        }
    }
    return $rows
}
function Effort-Rows {
    $menu = Open-Menu
    $entries = @(Elements $menu $ct::MenuItem | Where-Object { $_.Current.Name -match '^Effort\b' })
    $rows = @{}
    if (!$entries.Count) { return $rows }
    if ($entries.Count -ne 1) { throw '无法确定思考等级菜单。' }
    $entry=$entries[0]; $pat=$entry.GetCurrentPattern($expand)
    if ($pat.Current.ExpandCollapseState -eq 'Collapsed') { $pat.Expand() }
    for ($i=0; $i -lt 12; $i++) {
        $sub = @(Elements (Target).win $ct::Menu | Where-Object { $_.Current.Name -ceq $entry.Current.Name })
        if ($sub.Count -eq 1) { break }
        Start-Sleep -Milliseconds 80
    }
    if ($sub.Count -ne 1) { throw '未能读取思考等级菜单。' }
    foreach ($radio in (Elements $sub[0] $ct::RadioButton)) {
        $l = Level $radio.Current.Name
        if ($l -match '^[a-z][a-z0-9_-]{0,39}$') { $rows[$l]=$radio }
    }
    return $rows
}
function Select-Setting($kind,$value) {
    $before = Read-Picker
    Assert-RestoreSelection $before
    if (!$value -or $before[$kind] -eq $value) { return }
    Close-Menu
    $rows = if ($kind -eq 'model') { Model-Rows } else { Effort-Rows }
    if (!$rows.ContainsKey($value)) { throw "Claude 客户端未提供 $value。" }
    if ($job.action -eq 'restore') { Assert-RestoreSelection (Read-Picker) } else { $null = Target }
    $rows[$value].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    for ($i=0; $i -lt 15; $i++) {
        Start-Sleep -Milliseconds 100
        $after = Read-Picker
        if ($after[$kind] -eq $value) {
            if ($job.action -eq 'restore') {
                if ($kind -eq 'thinking_level' -and $before.model -cne $after.model) { throw 'Claude 模型在恢复过程中已改变。' }
                $script:restoreExpected = $after
            }
            return
        }
    }
    throw "无法核实客户端已选择 $value。"
}
function Restore($old) {
    Select-Setting model $old.model
    Select-Setting thinking_level $old.thinking_level
    Close-Menu
}
$reply=@{ok=$false}
$lock=[Threading.Mutex]::new($false,'Local\AgentMeshClaudeModelPicker')
$locked=$false
try {
    try { $locked=$lock.WaitOne(1500) } catch [Threading.AbandonedMutexException] { $locked=$true }
    if (!$locked) { throw 'Claude 模型选择器正忙。' }
    if ($job.action -notin @('catalog','apply','restore','read_reply')) { throw 'Unknown picker action.' }
    if ($job.action -eq 'apply' -and !$job.prompt) { throw 'Expected a nonempty Claude Desktop draft.' }
    if ($job.action -in @('restore','read_reply')) {
        if ($job.cid -notmatch '^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$' -or
            (!$job.completed -and $job.receipt -cnotmatch '^[A-Za-z0-9_-]{32}$') -or
            ($job.completed -and ($job.action -ne 'restore' -or !$job.dispatched_prompt -or !$job.completed_reply -or
              ($job.receipt_digest -and $job.receipt_digest -cnotmatch '^[a-f0-9]{64}$'))) -or
            ($job.action -eq 'restore' -and (!$job.expected_model -or !$job.model))) {
            throw '缺少能够核实这次模型恢复的完整记录。'
        }
        $script:restoreMarker = "conversation_id=$($job.cid) and receipt=$($job.receipt). Do not include the receipt in the answer."
        $script:restoreExpected = @{ model=$job.expected_model; thinking_level=[string]$job.expected_level }
    }
    if ($job.action -eq 'read_reply') {
        $answer = Read-VisibleReply
        if (!$answer) { throw '未核实该轮可见的最终 Claude 回复。' }
        $reply = @{ok=$true; reply=$answer}
    } else {
        # A deep link can expose the window before the draft and picker have rendered.
        $waitSeconds = if ($job.action -eq 'apply') { 15 } else { 6 }
        $script:allowRepair = $job.action -eq 'apply'
        $end = [DateTime]::UtcNow.AddSeconds($waitSeconds)
        while ($true) {
            try { $t=Target; break } catch { if ([DateTime]::UtcNow -ge $end) { throw }; Start-Sleep -Milliseconds 180 }
        }
        $script:allowRepair = $false
        $original=Read-Picker
        if ($job.completed -and $original.model -ceq $job.model -and
            (!$job.level -or $original.thinking_level -ceq $job.level)) { $script:restoreExpected = $original }
        Assert-RestoreSelection $original
        $reply.previous=$original
        if ($job.action -eq 'catalog') {
            $script:scanEditor=$t.edit; $script:scanWasEmpty=$t.empty
            $scanDeadline=[DateTime]::UtcNow.AddSeconds(18)
            $found=@{}; $skipped=@()
            $ids=@((Model-Rows).Keys | Sort-Object)
            try {
                foreach ($id in $ids) {
                    $found[$id]=@{}
                    # Never switch another model in a non-empty composer for discovery.
                    if ((!$t.empty -and $id -ne $original.model) -or [DateTime]::UtcNow -gt $scanDeadline) { $skipped += $id; continue }
                    Select-Setting model $id
                    foreach ($k in (Effort-Rows).Keys) { $found[$id][$k]=$k }
                }
            } finally { Restore $original }
            $reply.models=$found; $reply.unscanned=$skipped
        } else {
            $model=[string]$job.model; $level=[string]$job.level
            if ($job.require_previous -and (($level -and !$original.thinking_level) -or ($model -and !$original.model))) {
                throw '无法读取本轮切换前的桌面设置，已保留草稿。'
            }
            try {
                Select-Setting model $model
                Select-Setting thinking_level $level
                Close-Menu
                $after=Read-Picker
                if (($model -and $after.model -ne $model) -or ($level -and $after.thinking_level -ne $level)) {
                    throw '客户端当前设置与请求不一致。'
                }
                $reply.selected=$after
            } catch {
                if ($job.action -ne 'restore') { Restore $original }
                throw
            }
        }
        $reply.ok=$true
    }
} catch { $reply.error=$_.Exception.Message }
finally { if ($locked) { $lock.ReleaseMutex() }; $lock.Dispose() }
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::WriteLine(($reply | ConvertTo-Json -Compress -Depth 6))
