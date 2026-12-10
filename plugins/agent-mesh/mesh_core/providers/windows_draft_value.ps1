# Claude's accessibility tree collapses the empty paragraph before our reply footer.
# All user content, including its whitespace, and the complete receipt must still match.
$script:nativeDraftSuffix = '\n\n\[mesh:[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}:[0-9a-f]{24}\]\z'
function Test-MeshDraftValue([string]$actual, [string]$expected, [string]$app) {
    $actual = $actual.Replace("`r`n", "`n")
    $expected = $expected.Replace("`r`n", "`n")
    if ([string]::Equals($actual, $expected, [StringComparison]::Ordinal)) { return $true }
    if ($app -cne 'claude') { return $false }
    $delimiter = "`n`n[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available,"
    $at = $expected.LastIndexOf($delimiter, [StringComparison]::Ordinal)
    $native = [regex]::Match($expected, $script:nativeDraftSuffix)
    if ($native.Success) { $at = $native.Index }
    return $at -ge 0 -and [string]::Equals($actual, $expected.Remove($at,1), [StringComparison]::Ordinal)
}


# A second deep link can append another complete copy with a single LF between copies.
function Test-RepeatedClaudeDraft([string]$actual, [string]$expected) {
    $actual = $actual.Replace("`r`n", "`n")
    $expected = $expected.Replace("`r`n", "`n")
    $legacy = $expected.Contains("`n`n[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available,") -and
        $expected -cmatch 'conversation_id=[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12} and receipt=[A-Za-z0-9_-]{32}\. Do not include the receipt in the answer\.\z'
    if (!$legacy -and $expected -cnotmatch $script:nativeDraftSuffix) {
        return $false
    }
    foreach ($length in @($expected.Length, ($expected.Length - 1))) {
        if ($actual.Length -lt (2 * $length + 1) -or (($actual.Length + 1) % ($length + 1)) -ne 0) { continue }
        $copy = $actual.Substring(0,$length)
        if (!(Test-MeshDraftValue $copy $expected claude)) { continue }
        $identical = $true
        for ($i=$length; $i -lt $actual.Length; $i+=($length + 1)) {
            if ($actual[$i] -cne "`n" -or [string]::CompareOrdinal($actual,($i + 1),$copy,0,$length) -ne 0) {
                $identical = $false
                break
            }
        }
        if ($identical) { return $true }
    }
    return $false
}
