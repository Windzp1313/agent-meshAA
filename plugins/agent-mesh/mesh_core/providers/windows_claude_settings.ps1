# Inspect only the registered Claude Desktop composer and its native picker.
# This helper never types, submits prompts or accepts dialogs.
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
function Target {
    $candidates = @(
        foreach ($win in $u::RootElement.FindAll('Children',$any)) {
            if ($win.Current.IsOffscreen) { continue }
            $pr = Get-Process -Id $win.Current.ProcessId -ErrorAction SilentlyContinue
            if (!$pr -or $pr.Path -notlike "$env:ProgramFiles\WindowsApps\Claude_*__pzs8sxrjxfjjc\app\Claude.exe") { continue }
            foreach ($edit in (Elements $win $ct::Edit)) {
                if ($edit.Current.ClassName -cne 'tiptap ProseMirror') { continue }
                $group = $tree.GetParent($edit)
                if (!$group.Current.ClassName.Contains('cds-composer-ring')) { $group=$tree.GetParent($group) }
                if (!$group -or !$group.Current.ClassName.Contains('cds-composer-ring')) { continue }
                $value = $edit.GetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern).Current.Value.Replace("`r`n","`n")
                if ($job.action -eq 'catalog' -and $script:scanEditor -and ![System.Windows.Automation.Automation]::Compare($edit,$script:scanEditor)) { continue }
                if ($job.action -eq 'catalog' -and $script:scanWasEmpty -and ![string]::IsNullOrWhiteSpace($value)) { continue }
                if ($job.action -eq 'apply' -and !(Test-MeshDraftValue $value ([string]$job.prompt) claude)) { continue }
                $buttons = @(Elements $group $ct::Button | Where-Object { $_.Current.Name -match '^Model: ' })
                if ($buttons.Count -eq 1) { [PSCustomObject]@{win=$win; button=$buttons[0]; edit=$edit; empty=[string]::IsNullOrWhiteSpace($value)} }
            }
        }
    )
    if ($candidates.Count -ne 1) { throw '未找到唯一匹配的 Claude 草稿或模型选择器。' }
    $candidates[0]
}
function Read-Picker {
    $name = (Target).button.Current.Name
    if ($name -notmatch "^Model: (?<model>[\w.:/@+-]+)(?: (?<level>$efforts))?$") { throw '无法核实客户端显示的模型名称和等级。' }
    @{model=$Matches.model; thinking_level=(Level ([string]$Matches.level))}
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
    if (!$value -or (Read-Picker)[$kind] -eq $value) { return }
    Close-Menu
    $rows = if ($kind -eq 'model') { Model-Rows } else { Effort-Rows }
    if (!$rows.ContainsKey($value)) { throw "Claude 客户端未提供 $value。" }
    $null = Target
    $rows[$value].GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern).Invoke()
    for ($i=0; $i -lt 15; $i++) {
        Start-Sleep -Milliseconds 100
        if ((Read-Picker)[$kind] -eq $value) { return }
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
    if ($job.action -notin @('catalog','apply')) { throw 'Unknown picker action.' }
    if ($job.action -eq 'apply' -and !$job.prompt) { throw 'Expected a nonempty Claude Desktop draft.' }
    $end = [DateTime]::UtcNow.AddSeconds(6)
    while ($true) {
        try { $t=Target; break } catch { if ([DateTime]::UtcNow -ge $end) { throw }; Start-Sleep -Milliseconds 180 }
    }
    $original=Read-Picker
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
        } catch { Restore $original; throw }
    }
    $reply.ok=$true
} catch { $reply.error=$_.Exception.Message }
finally { if ($locked) { $lock.ReleaseMutex() }; $lock.Dispose() }
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::WriteLine(($reply | ConvertTo-Json -Compress -Depth 6))
