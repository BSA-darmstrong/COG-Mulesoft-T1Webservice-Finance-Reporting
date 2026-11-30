<#
.SYNOPSIS
  Samples the Mule runtime JVM (heap, working set, CPU, GC) once per interval into an ignored CSV, so a RaaS staging run can be
  measured on the REAL runtime instead of extrapolated. Read-only: it only observes the process.

.DESCRIPTION
  Finds the Mule standalone JVM (java.exe whose command line contains 'mule.home'), or uses -ProcessId. Uses jstat -gc (JDK 17,
  from JAVA_HOME or PATH) for heap, and Get-Process for working set and CPU. Stops after -DurationSeconds, when the process ends,
  or when the stop file exists. Writes tmp\raas-measurements\mule-process-<timestamp>.csv (exclusive creation, never overwritten)
  and prints peak values. The samples contain no financial data and no credentials.

  Run it in a second window, start it BEFORE the stage request, and stop it after the response.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\tools\Measure-MuleProcess.ps1 -IntervalSeconds 1 -DurationSeconds 1800
#>
[CmdletBinding()]
param(
    [int]$ProcessId,
    [double]$IntervalSeconds = 1,
    [int]$DurationSeconds = 1800,
    [string]$OutDir = 'tmp\raas-measurements',
    [string]$StopFile = 'tmp\raas-measurements\STOP'
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

if (-not $ProcessId) {
    $candidates = @(Get-CimInstance Win32_Process -Filter "Name='java.exe'" | Where-Object { $_.CommandLine -and $_.CommandLine -match 'mule\.home' })
    if ($candidates.Count -ne 1) { throw ('Expected exactly one Mule JVM, found {0}. Pass -ProcessId.' -f $candidates.Count) }
    $ProcessId = [int]$candidates[0].ProcessId
}
$jstat = if ($env:JAVA_HOME -and (Test-Path (Join-Path $env:JAVA_HOME 'bin\jstat.exe'))) { Join-Path $env:JAVA_HOME 'bin\jstat.exe' } else { (Get-Command jstat -ErrorAction Stop).Source }
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
Remove-Item -LiteralPath $StopFile -ErrorAction SilentlyContinue
$csv = Join-Path $OutDir ('mule-process-{0}.csv' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
$stream = [System.IO.File]::Open($csv, [System.IO.FileMode]::CreateNew)   # exclusive: never overwrites evidence
$writer = New-Object System.IO.StreamWriter($stream)
$writer.WriteLine('utc,heap_used_mb,old_gen_used_mb,heap_capacity_mb,working_set_mb,private_mb,cpu_seconds,gc_count,gc_seconds')
Write-Host ('Sampling PID {0} every {1}s into {2}. Create {3} (or wait {4}s) to stop.' -f $ProcessId, $IntervalSeconds, $csv, $StopFile, $DurationSeconds)
$peak = @{ heap = 0.0; old = 0.0; ws = 0.0; priv = 0.0 }; $first = $null; $last = $null; $n = 0
$deadline = (Get-Date).AddSeconds($DurationSeconds)
try {
    while ((Get-Date) -lt $deadline -and -not (Test-Path -LiteralPath $StopFile)) {
        $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
        if (-not $proc) { Write-Host 'Process ended.'; break }
        $lines = @(& $jstat -gc $ProcessId)
        if ($lines.Count -ge 2) {
            $h = ($lines[0].Trim() -split '\s+'); $v = ($lines[-1].Trim() -split '\s+')
            $g = @{}; for ($i = 0; $i -lt $h.Count; $i++) { $g[$h[$i]] = [double]$v[$i] }
            $heap = ($g['S0U'] + $g['S1U'] + $g['EU'] + $g['OU']) / 1024; $old = $g['OU'] / 1024
            $cap = ($g['S0C'] + $g['S1C'] + $g['EC'] + $g['OC']) / 1024
            $ws = $proc.WorkingSet64 / 1MB; $priv = $proc.PrivateMemorySize64 / 1MB
            $row = [pscustomobject]@{ gc = $g['YGC'] + $g['FGC']; gcs = $g['GCT'] }
            if (-not $first) { $first = $row }; $last = $row; $n++
            foreach ($p in @(@('heap', $heap), @('old', $old), @('ws', $ws), @('priv', $priv))) { if ($p[1] -gt $peak[$p[0]]) { $peak[$p[0]] = $p[1] } }
            $writer.WriteLine(('{0},{1:N1},{2:N1},{3:N1},{4:N1},{5:N1},{6:N1},{7},{8}' -f (Get-Date).ToUniversalTime().ToString('o'), $heap, $old, $cap, $ws, $priv, $proc.TotalProcessorTime.TotalSeconds, $row.gc, $row.gcs))
            $writer.Flush()
        }
        Start-Sleep -Milliseconds ([int]($IntervalSeconds * 1000))
    }
}
finally { $writer.Dispose() }
Write-Host ''
Write-Host ('Samples: {0}. Peak heap used {1:N0} MB (old generation {2:N0} MB); peak working set {3:N0} MB; peak private {4:N0} MB.' -f $n, $peak.heap, $peak.old, $peak.ws, $peak.priv)
if ($first -and $last) { Write-Host ('GC collections during sampling: {0}; GC time {1:N1} s.' -f ($last.gc - $first.gc), ($last.gcs - $first.gcs)) }
Write-Host ('CSV: {0}' -f $csv)
Write-Host 'Heap "used" includes garbage not yet collected; compare against the configured maximum (wrapper.java.maxmemory) and look for OutOfMemoryError in the Mule log.'
