# Claude's accessibility tree collapses the empty paragraph before our reply footer.
# All user content, including its whitespace, and the complete receipt must still match.
function Test-MeshDraftValue([string]$actual, [string]$expected, [string]$app) {
    $actual = $actual.Replace("`r`n", "`n")
    $expected = $expected.Replace("`r`n", "`n")
    if ([string]::Equals($actual, $expected, [StringComparison]::Ordinal)) { return $true }
    if ($app -cne 'claude') { return $false }
    $delimiter = "`n`n[Agent Mesh] Answer normally in this chat. If the local return_desktop_reply tool is available,"
    $at = $expected.LastIndexOf($delimiter, [StringComparison]::Ordinal)
    return $at -ge 0 -and [string]::Equals($actual, $expected.Remove($at,1), [StringComparison]::Ordinal)
}
