<#
.SYNOPSIS
  Operator-run trigger for the isolated RaaS TEST staging flow on the LOCAL Mule runtime. Stages and validates ONE run; never publishes.

.DESCRIPTION
  Prompts for the temporary TEST session cookie as masked input, sends it only in the x-t1-session header of one loopback POST to
  /internal/sync/raas/stage, removes it from the process afterwards, and saves the response (run id, validation receipt, timings;
  no cookie, no source rows) to an ignored folder with exclusive creation. Refuses anything but a loopback listener.
  The cookie is a TEMPORARY development mechanism: only this header mapping and the one requester header in raas.xml know about it.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\tools\Invoke-RaasStage.ps1
#>
[CmdletBinding()]
param(
    [string]$Listener = 'http://127.0.0.1:8081',
    [string]$OutDir = 'tmp\raas-measurements',
    [int]$TimeoutSeconds = 3600
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo
if ($Listener -notmatch '^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$') { throw 'The trigger must be a loopback listener.' }
function ConvertFrom-Secure([System.Security.SecureString]$s) { [System.Net.NetworkCredential]::new('', $s).Password }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$health = Invoke-RestMethod -Uri "$Listener/internal/health" -Method Get -TimeoutSec 30
if ($health.status -ne 'UP') { throw 'Mule health is not UP; not triggering.' }
$cookie = ConvertFrom-Secure (Read-Host 'TEST session cookie (Cookie header value)' -AsSecureString)
if (-not $cookie) { throw 'No cookie supplied.' }
$started = Get-Date
try {
    $response = Invoke-WebRequest -Uri "$Listener/internal/sync/raas/stage" -Method Post -Headers @{ 'x-t1-session' = $cookie } `
        -ContentType 'application/json' -Body '{}' -TimeoutSec $TimeoutSeconds -UseBasicParsing
    $status = [int]$response.StatusCode; $content = $response.Content
}
catch {
    # Non-2xx raises in Windows PowerShell 5.1: read the (safe, JSON) error body.
    if ($_.Exception.Response) {
        $status = [int]$_.Exception.Response.StatusCode
        $content = (New-Object System.IO.StreamReader($_.Exception.Response.GetResponseStream())).ReadToEnd()
    } else { throw }
}
finally { Remove-Variable cookie -ErrorAction SilentlyContinue }
$elapsed = (Get-Date) - $started
$file = Join-Path $OutDir ('stage-response-{0}.json' -f (Get-Date -Format 'yyyyMMdd-HHmmss'))
$stream = [System.IO.File]::Open($file, [System.IO.FileMode]::CreateNew)
$w = New-Object System.IO.StreamWriter($stream); $w.Write($content); $w.Dispose()
Write-Host ('HTTP {0} after {1:N1} s (client wall clock). Response saved: {2}' -f $status, $elapsed.TotalSeconds, $file)
Write-Host $content
if ($status -eq 200) { Write-Host 'STAGED and validated; NOT promoted. Next: raas.compare_with_snapshot (see docs/raas-test-execution-procedure.md).' -ForegroundColor Green }
else { Write-Host 'Run did not stage. The failure is audited on the run row (raas.run.error_code). Nothing was published.' -ForegroundColor Yellow }
