# Adds the domains and tenants the project forms offer. No screen manages them. Names are yours: none are built in.
# A name that already exists (ignoring case) is left as it is.
#   powershell -ExecutionPolicy Bypass -File scripts\add-reference-data.ps1 -Domains "<name>","<name>" -Tenants "<name>"
# The API does the same, with an audit entry: POST /api/v1/domains and /api/v1/tenants (permission reference_data:manage).
param(
    [string[]]$Domains = @(),
    [string[]]$Tenants = @(),
    [int]$Port = 0
)
. (Join-Path $PSScriptRoot "common.ps1")
if (-not $Domains -and -not $Tenants) { throw "Pass -Domains and/or -Tenants." }

function Add-ReferenceName([string]$Table, [string]$Name) {
    # -File passes a comma-separated list as one string, so each value is split here.
    foreach ($entry in ($Name -split ",")) {
        $cleaned = $entry.Trim()
        if ($cleaned.Length -lt 1 -or $cleaned.Length -gt 120) { throw "A name must have 1-120 characters: '$entry'" }
        $literal = $cleaned.Replace("'", "''")
        $added = @(Invoke-AppSql -Port $Port -Sql ("insert into {0} (name) select '{1}' where not exists (select 1 from {0} where lower(name) = lower('{1}')) returning name" -f $Table, $literal))
        if ($added.Count -gt 0) { Write-Host "Added to ${Table}: $cleaned" } else { Write-Host "Already in ${Table}: $cleaned" }
    }
}

foreach ($name in $Domains) { Add-ReferenceName "domains" $name }
foreach ($name in $Tenants) { Add-ReferenceName "tenants" $name }
