# Microsoft Defender's verdict on Devid's Windows programs, before anything is published (Phase 17
# W5d): Defender deleted 0.25.0-rc.2's devid.exe on the VPS as Trojan:Win32/Bearfoos.A!ml, a guess of
# its machine-learning model, and took the daemon and its boot task with it.
#
#   scripts/windows-defender-scan.ps1 [-WarnOnly] <file>...
#
# It scans copies with the newest signatures, removes nothing and changes no exclusion. A clean result
# is no promise: a user's Defender also asks Microsoft's cloud, and signatures change every day.
param(
    [switch]$WarnOnly,
    [Parameter(Mandatory, ValueFromRemainingArguments)][string[]]$Files
)
$ErrorActionPreference = 'Stop'

$mp = Get-ChildItem "$env:ProgramData\Microsoft\Windows Defender\Platform\*\MpCmdRun.exe" -ErrorAction SilentlyContinue |
    Where-Object { $_.Directory.Name -match '^\d' } |
    Sort-Object { [version]($_.Directory.Name -replace '-.*') } | Select-Object -Last 1 -ExpandProperty FullName
if (-not $mp) { $mp = "$env:ProgramFiles\Windows Defender\MpCmdRun.exe" }
if (-not (Test-Path $mp)) { throw 'Microsoft Defender is not on this machine' }

& $mp -SignatureUpdate | Out-Null
if ($LASTEXITCODE) { Write-Host "note: the signature update ended with $LASTEXITCODE; scanning with the signatures at hand" }
$status = Get-MpComputerStatus
$cloud = (Get-MpPreference).MAPSReporting
Write-Host "Defender engine $($status.AMEngineVersion), signatures $($status.AntivirusSignatureVersion), cloud protection $cloud"

# 0 is clean and 2 is a threat. -DisableRemediation also scans what an exclusion covers, and GitHub's
# runners exclude their drives.
function Scan($file) {
    $out = & $mp -Scan -ScanType 3 -File $file -DisableRemediation 2>&1 | ForEach-Object { "$_".Trim() } | Where-Object { $_ }
    @{ Code = $LASTEXITCODE; Out = $out }
}

$dir = Join-Path ([IO.Path]::GetTempPath()) "devid-scan-$PID"
New-Item -ItemType Directory -Force $dir | Out-Null
try {
    # The scan must be able to say no: EICAR is the harmless file that every scanner reports. In two
    # parts here, so that no scanner reports this script.
    $eicar = Join-Path $dir 'eicar.com'
    [IO.File]::WriteAllText($eicar, 'X5O!P%@AP[4\PZX54(P^)7CC)7}$EICAR-STANDARD-' + 'ANTIVIRUS-TEST-FILE!$H+H*')
    $probe = Scan $eicar
    if ($probe.Code -ne 2) { throw "Defender does not report the EICAR test file (exit $($probe.Code)): $($probe.Out -join ' / ')" }
    Write-Host 'ok  Defender reports the EICAR test file'

    $flagged = @()
    foreach ($file in $Files) {
        $path = (Resolve-Path $file).Path
        $r = Scan $path
        switch ($r.Code) {
            0 { Write-Host "ok  $file is clean" }
            2 {
                $name = ($r.Out | Select-String '^Threat\s*:\s*(.+)$' | ForEach-Object { $_.Matches[0].Groups[1].Value } | Select-Object -Unique) -join ', '
                $sum = (Get-FileHash $path).Hash.ToLower()
                $flagged += "$file (sha256 $sum): $name"
                Write-Host ($r.Out -join "`n")
            }
            default { throw "the scan of $file ended with $($r.Code): $($r.Out -join ' / ')" }
        }
    }
} finally {
    Remove-Item -Recurse -Force $dir -ErrorAction SilentlyContinue
}
if ($flagged) {
    $say = "Microsoft Defender reports " + ($flagged -join '; ') + '. Report it at https://www.microsoft.com/en-us/wdsi/filesubmission before a release.'
    if ($WarnOnly) { Write-Host "::warning::$say" } else { throw $say }
}
exit 0
