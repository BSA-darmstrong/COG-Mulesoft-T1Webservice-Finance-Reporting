<#
.SYNOPSIS
  Operator-run live RaaS vs PostgreSQL snapshot reconciliation (TEST). Read-only on both sides.

.DESCRIPTION
  Prompts for the TEST session cookie and the existing PostgreSQL READER password as masked input, places them in
  environment variables for this process only, runs tools\raas_reconcile.py, then removes them. Nothing is written to
  disk, to Git or to the command line. The report goes to an ignored folder (default tmp\raas-reconciliation) and
  contains financial samples: do not commit or share it casually.

  The cookie is a TEMPORARY development mechanism. Authentication lives only in SessionCookieAuth in the Python tool;
  replacing it (when a dedicated integration identity exists) does not change this procedure's reconciliation steps.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File .\tools\Run-RaasReconciliation.ps1
#>
[CmdletBinding()]
param(
    [string]$RaasUrl,
    [string]$PgHost = 'chasm',
    [int]$PgPort = 5433,
    [string]$PgDatabase = 'finance_reporting',
    [string]$PgUser = 'powerbi_finance',
    [string]$Environment = 'TEST',
    [string]$OutDir = 'tmp\raas-reconciliation',
    [string]$CommitmentMap,
    [ValidateSet('debit_minus_credit','balance')][string]$ExpectedAmount = 'debit_minus_credit',  # AMOUNT mapping under test (established by the first live run)
    [switch]$InvestigateCommitments,   # analyse the commitment-total exceptions (detail stays in the local JSON)
    [switch]$SaveRaas                  # keep a gzip copy of the response in $OutDir (financial data; ignored folder only)
)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

function ConvertFrom-Secure([System.Security.SecureString]$s) {
    [System.Net.NetworkCredential]::new('', $s).Password
}

if (-not $RaasUrl) {
    $RaasUrl = Read-Host 'RaaS URL (https://<TEST host>/Api/RaaS/v1/COGFinanceLedgerExtractionTest?pageSize=250000&page=1)'
}
if ($RaasUrl -notmatch '^https://') { throw 'RaaS URL must be https://' }

# 1. Offline checks first: the tool must pass its own tests before touching anything live.
python -B -m unittest tests.test_raas_reconcile
if ($LASTEXITCODE -ne 0) { throw 'Offline tests failed; not running live.' }

# Evidence preservation: hash every existing file in the output folder now and prove afterwards that none changed.
# The tool creates new timestamped files only (exclusive creation) and never overwrites.
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$before = @{}
Get-ChildItem -Path $OutDir -File -ErrorAction SilentlyContinue | ForEach-Object {
    $before[$_.FullName] = (Get-FileHash -Algorithm SHA256 -LiteralPath $_.FullName).Hash
}
Write-Host ('Existing evidence files in {0}: {1} (will be verified unchanged)' -f $OutDir, $before.Count)
Write-Host 'Expanded contract: 31 fields. The tool needs roughly 1.5 GB RAM at this payload size; close other heavy applications.'

try {
    # 2. Secrets: masked prompts, process-scoped environment only.
    $env:T1_SESSION_COOKIE = ConvertFrom-Secure (Read-Host 'TEST session cookie (Cookie header value)' -AsSecureString)
    if (-not $env:T1_SESSION_COOKIE) { throw 'No cookie supplied.' }
    $env:PGPASSWORD = ConvertFrom-Secure (Read-Host ('PostgreSQL password for {0} (reader)' -f $PgUser) -AsSecureString)
    $env:PGHOST = $PgHost; $env:PGPORT = "$PgPort"; $env:PGDATABASE = $PgDatabase; $env:PGUSER = $PgUser

    # 3. Live reconciliation (writes recon-<timestamp>.md/.json under $OutDir).
    $argsList = @('tools\raas_reconcile.py', '--env', $Environment, '--out', $OutDir, '--raas-url', $RaasUrl,
                  '--expected-amount', $ExpectedAmount)
    if ($CommitmentMap) { $argsList += @('--commitment-map', $CommitmentMap) }
    if ($InvestigateCommitments) { $argsList += '--investigate-commitments' }
    if ($SaveRaas) { $argsList += '--save-raas' }
    python -B @argsList
    $code = $LASTEXITCODE
    Write-Host ""
    switch ($code) {
        0 { Write-Host 'Result 0: valid response; no difference in identity/AMOUNT scope and no outstanding exception in the compared fields. Not Finance acceptance.' }
        1 { Write-Host 'Result 1: response contract problem or a difference inside the identity/AMOUNT scope. Read the report; the classification is a heuristic.' }
        3 { Write-Host 'Result 3: identity/AMOUNT scope is clean, but exceptions outside it remain (commitment totals, descriptive fields). See Outstanding exceptions in the report. This is not a clean result.' }
        default { Write-Host ('Result {0}: reconciliation could not run (see message above).' -f $code) }
    }
    Write-Host "Report folder: $(Resolve-Path $OutDir -ErrorAction SilentlyContinue)"
    $changed = @($before.Keys | Where-Object {
        -not (Test-Path -LiteralPath $_) -or (Get-FileHash -Algorithm SHA256 -LiteralPath $_).Hash -ne $before[$_] })
    if ($changed.Count -gt 0) { Write-Warning ('Previously captured evidence CHANGED or is missing: {0}' -f ($changed -join ', ')) }
    else { Write-Host ('Previously captured evidence preserved: {0} files verified by SHA-256.' -f $before.Count) }
}
finally {
    # 4. Always clear secrets from this process.
    Remove-Item Env:\T1_SESSION_COOKIE, Env:\PGPASSWORD -ErrorAction SilentlyContinue
    Remove-Item Env:\PGHOST, Env:\PGPORT, Env:\PGDATABASE, Env:\PGUSER -ErrorAction SilentlyContinue
}
