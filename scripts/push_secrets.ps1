# Uploads every value from .env to GitHub Actions secrets using the gh CLI.
# Usage:  .\scripts\push_secrets.ps1 -Repo yourname/instatomate
param([Parameter(Mandatory = $true)][string]$Repo, [string]$EnvFile = ".env")
$ErrorActionPreference = "Stop"
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) { throw "Install GitHub CLI first: winget install GitHub.cli" }
$vals = @{}
Get-Content $EnvFile | Where-Object { $_ -match '^\s*[^#].*=' } | ForEach-Object {
    $k, $v = $_ -split '=', 2; $vals[$k.Trim().TrimStart([char]0xFEFF)] = $v.Trim().Trim('"')
}
if ($vals['GOOGLE_SERVICE_ACCOUNT_FILE']) {
    $vals['GOOGLE_SERVICE_ACCOUNT_JSON'] = Get-Content $vals['GOOGLE_SERVICE_ACCOUNT_FILE'] -Raw
    $vals.Remove('GOOGLE_SERVICE_ACCOUNT_FILE')
}
foreach ($k in $vals.Keys) {
    if ([string]::IsNullOrWhiteSpace($vals[$k])) { Write-Warning "skip $k (empty)"; continue }
    $vals[$k] | gh secret set $k --repo $Repo
    if ($LASTEXITCODE -ne 0) { throw "failed to set $k" }
    Write-Host "set $k"
}
Write-Host "Done. Check: gh secret list --repo $Repo"
