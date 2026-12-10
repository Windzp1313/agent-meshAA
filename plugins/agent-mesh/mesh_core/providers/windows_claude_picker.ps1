function Read-Picker($verifiedTarget=$null) {
    if ($null -eq $verifiedTarget) { $verifiedTarget = Target }
    $name = $verifiedTarget.button.Current.Name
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
