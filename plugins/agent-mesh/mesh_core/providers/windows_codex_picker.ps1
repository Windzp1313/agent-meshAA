# Operate on the verified draft's own model picker. Its Power control is keyboard-only.
$cxExpand = [System.Windows.Automation.ExpandCollapsePattern]::Pattern
$cxRadio = [System.Windows.Automation.ControlType]::RadioButton
$cxMenu = [System.Windows.Automation.ControlType]::Menu
$cxItem = [System.Windows.Automation.ControlType]::MenuItem
$cxLevelNames = [ordered]@{
    minimal=@('Minimal','极低','最小','最少'); none=@('None','无','無')
    low=@('Light','Low','轻度','輕度'); medium=@('Medium','Standard','中','标准','標準')
    high=@('High','Extended','高','深度','延伸'); xhigh=@('Extra High','XHigh','极高','極高')
    max=@('Max'); ultra=@('Ultra'); persistent=@('Persistent','持续','持續')
}
function Get-CxElements($root,$type) {
    $condition=[System.Windows.Automation.PropertyCondition]::new([System.Windows.Automation.AutomationElement]::ControlTypeProperty,$type)
    $root.FindAll('Descendants',$condition) | Where-Object { !$_.Current.IsOffscreen }
}
function Test-CxAccessDialog($window) {
    if (!$window) { return $false }
    foreach ($dialog in (Get-CxElements $window ([System.Windows.Automation.ControlType]::Window))) {
        if ($dialog.Current.ClassName -cmatch '(?:^| )codex-dialog(?: |$)' -and
            $dialog.Current.Name -match 'Ultra' -and $dialog.Current.Name -match '完整访问权限|完整存取權限|完整存取權|full access') { return $true }
    }
    return $false
}
function Assert-CxNoAccessDialog($window) {
    if (Test-CxAccessDialog $window) { throw 'cx_access_confirmation' }
}
function Get-CxKey([string]$text) { return ($text -replace '[-\s]+','').ToLowerInvariant() }
function Get-CxModel([string]$label) {
    $key=Get-CxKey $label
    $matches=@($job.known_models.PSObject.Properties | Where-Object {
        (Get-CxKey $_.Name) -ceq $key -or (Get-CxKey $_.Value) -ceq $key
    })
    if ($matches.Count -eq 1) { return $matches[0].Name }
}
function Find-CxSelection($group) {
    $found=@(foreach ($b in (Get-CxElements $group $buttonType)) {
        if (!$b.Current.IsEnabled) { continue }
        $exp=$null
        if (!$b.TryGetCurrentPattern($cxExpand,[ref]$exp)) { continue }
        $label=$b.Current.Name
        foreach ($level in $cxLevelNames.Keys) {
            foreach ($name in $cxLevelNames[$level]) {
                $suffix=' '+$name
                if (!$label.EndsWith($suffix,[StringComparison]::OrdinalIgnoreCase)) { continue }
                $model=Get-CxModel ($label.Substring(0,$label.Length-$suffix.Length))
                if ($model) { [pscustomobject]@{Model=$model;Level=$level;Button=$b;Expand=$exp} }
            }
        }
    })
    if ($found.Count -gt 1) { throw 'Ambiguous Codex model and effort.' }
    if ($found.Count -eq 1) { return $found[0] }
}
function Get-CxSelection($group,$window) {
    # Electron can expose Send while the model selector is still disabled/loading.
    $until = if ($deadline) { $deadline } else { [DateTime]::UtcNow.AddSeconds(3) }
    do {
        Assert-CxNoAccessDialog $window
        $selection = Find-CxSelection $group
        if ($selection) { return $selection }
        Start-Sleep -Milliseconds 120
    } while ([DateTime]::UtcNow -lt $until)
    throw 'Codex model selector did not become ready.'
}
function Confirm-CxChat($match) {
    Assert-CxNoAccessDialog $match.Window
    if (!(Is-AppWindow $match.Window) -or !(Matches-Draft $match.Editor) -or
        ($job.anchor -and !(Test-ChatAnchor $match.Editor))) { throw 'Desktop chat changed.' }
}
function Get-CxMenu($match) {
    Confirm-CxChat $match
    $selection=Get-CxSelection $match.Group $match.Window
    if ($selection.Expand.Current.ExpandCollapseState -eq 'Collapsed') { $selection.Expand.Expand() }
    for ($i=0;$i -lt 12;$i++) {
        $menus=@(Get-CxElements $match.Window $cxMenu | Where-Object { $_.Current.Name -ceq $selection.Button.Current.Name })
        if ($menus.Count -eq 1) { return $menus[0] }
        Start-Sleep -Milliseconds 80
    }
    throw 'Could not identify the Codex picker menu.'
}
function Select-CxModel($match,$model) {
    $menu=Get-CxMenu $match
    $nav=@(Get-CxElements $menu $cxItem | Where-Object { $_.Current.Name -in @('Select model','选择模型','選取模型','選擇模型') })
    if ($nav.Count -ne 1) { throw 'The model menu is unavailable.' }
    Confirm-CxChat $match
    $nav[0].GetCurrentPattern($invokePattern).Invoke()
    for ($i=0;$i -lt 12;$i++) {
        $menu=Get-CxMenu $match
        $entries=@(Get-CxElements $menu $cxRadio | Where-Object { $_.Current.IsEnabled -and (Get-CxModel $_.Current.Name) -ceq $model })
        if ($entries.Count -eq 1) {
            Confirm-CxChat $match
            $entries[0].GetCurrentPattern($invokePattern).Invoke()
            return
        }
        Start-Sleep -Milliseconds 80
    }
    throw 'This model is unavailable in the desktop picker.'
}
function Initialize-CxWindowApi {
    if (!('MeshPickerKeyboard' -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class MeshPickerKeyboard {
    [StructLayout(LayoutKind.Sequential)] public struct GUI {
        public int cbSize, flags; public IntPtr active,focus,capture,menu,move,caret; public int left,top,right,bottom;
    }
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr unused);
    [DllImport("user32.dll")] public static extern bool GetGUIThreadInfo(uint id, ref GUI info);
    [DllImport("user32.dll")] public static extern bool IsChild(IntPtr root, IntPtr child);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h,uint msg,UIntPtr w,IntPtr l);
}
"@
    }
}
function Request-CxForeground($match) {
    Initialize-CxWindowApi
    Confirm-CxChat $match
    $root=[intptr]$match.Window.Current.NativeWindowHandle
    if ([MeshPickerKeyboard]::GetForegroundWindow() -eq $root) { return }
    # Deep-link activation may finish after the composer is exposed to accessibility.
    [void][MeshPickerKeyboard]::SetForegroundWindow($root)
    if ([MeshPickerKeyboard]::GetForegroundWindow() -ne $root) {
        # The accessibility provider can focus the identified composer even when
        # the deep link did not grant foreground to this helper process.
        Confirm-CxChat $match
        try { $match.Editor.SetFocus() } catch {}
    }
    for ($i=0; $i -lt 12; $i++) {
        if ([MeshPickerKeyboard]::GetForegroundWindow() -eq $root) { Confirm-CxChat $match; return }
        Start-Sleep -Milliseconds 100
    }
    throw 'Desktop is not foreground.'
}
function Send-CxArrow($match,$item,[int]$key) {
    Initialize-CxWindowApi
    Confirm-CxChat $match
    $root=[intptr]$match.Window.Current.NativeWindowHandle
    if ([MeshPickerKeyboard]::GetForegroundWindow() -ne $root) { throw 'Desktop is no longer foreground.' }
    $item.SetFocus()
    $info=[MeshPickerKeyboard+GUI]::new()
    $info.cbSize=[Runtime.InteropServices.Marshal]::SizeOf($info)
    $tid=[MeshPickerKeyboard]::GetWindowThreadProcessId($root,[intptr]::Zero)
    if (![MeshPickerKeyboard]::GetGUIThreadInfo($tid,[ref]$info) -or
        [MeshPickerKeyboard]::GetForegroundWindow() -ne $root -or
        ($info.focus -ne $root -and ![MeshPickerKeyboard]::IsChild($root,$info.focus)) -or
        ![System.Windows.Automation.Automation]::Compare($item,[System.Windows.Automation.AutomationElement]::FocusedElement)) {
        throw 'Cannot target the Power control.'
    }
    # Only arrow messages go to the target child HWND. There is no global key injection.
    if (![MeshPickerKeyboard]::PostMessage($info.focus,0x100,[uintptr]$key,[intptr]1) -or
        ![MeshPickerKeyboard]::PostMessage($info.focus,0x101,[uintptr]$key,[intptr](-1073741823))) {
        throw 'Arrow adjustment failed.'
    }
}
function Set-CxSelection($match,$model,$level) {
    Confirm-CxChat $match
    $initial=Get-CxSelection $match.Group $match.Window
    if (!$model) { $model=$initial.Model }
    if ($initial.Model -cne $model -or ($level -and $initial.Level -cne $level)) { Request-CxForeground $match }
    if ($initial.Model -cne $model) {
        Select-CxModel $match $model
        for ($i=0;$i -lt 14;$i++) {
            Start-Sleep -Milliseconds 80
            if ((Get-CxSelection $match.Group $match.Window).Model -ceq $model) { break }
        }
    }
    $rank=@('none','minimal','low','medium','high','xhigh','max','ultra','persistent')
    for ($step=0;$step -lt $rank.Count;$step++) {
        Confirm-CxChat $match
        $s=Get-CxSelection $match.Group $match.Window
        if ($s.Model -cne $model) { throw 'Model did not match.' }
        if (!$level -or $s.Level -ceq $level) { break }
        if ($level -cnotin $rank) { throw 'Unknown native effort label.' }
        $menu=Get-CxMenu $match
        $control=@(Get-CxElements $menu $cxItem | Where-Object { $_.Current.IsEnabled -and $_.Current.Name -in @('Power','强度','強度','效能') })
        if ($control.Count -ne 1) { throw 'The Power control is unavailable.' }
        $key=if ($rank.IndexOf($s.Level) -lt $rank.IndexOf($level)) {39} else {37}
        Send-CxArrow $match $control[0] $key
        for ($i=0;$i -lt 12;$i++) {
            Start-Sleep -Milliseconds 70
            $next=Get-CxSelection $match.Group $match.Window
            if ($next.Level -cne $s.Level -or $next.Model -cne $s.Model) { break }
        }
        if ($next.Level -ceq $s.Level) { throw 'Desktop did not confirm an effort change.' }
    }
    $s=Get-CxSelection $match.Group $match.Window
    if ($s.Model -cne $model -or ($level -and $s.Level -cne $level)) { throw 'Requested settings not confirmed.' }
    if ($s.Expand.Current.ExpandCollapseState -eq 'Expanded') { $s.Expand.Collapse() }
}
