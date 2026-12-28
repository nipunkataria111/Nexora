# Makes one signed-in person the first system administrator. Sign in to the app once first (it will say your account is waiting
# for approval), then run:   powershell -ExecutionPolicy Bypass -File scripts\make-admin.ps1
param([int]$Port = 0)
. (Join-Path $PSScriptRoot "common.ps1")

$rows = @(Invoke-AppSql -Port $Port -Sql @"
select i.issuer || '|' || i.subject || '|' || coalesce(i.tenant_id, '') || '|' || u.status || '|' || replace(u.display_name, '|', ' ')
from user_identities i join users u on u.id = i.user_id where i.issuer like 'https://%' order by u.created_at
"@)
if ($rows.Count -eq 0) { throw "Nobody has signed in yet. Open http://localhost:5173, sign in with Microsoft, then run this again." }

for ($n = 0; $n -lt $rows.Count; $n++) {
    $part = $rows[$n].Split('|')
    Write-Host ("[{0}] {1}  (status: {2}, object id: {3})" -f ($n + 1), $part[4], $part[3], $part[1])
}
$choice = [int](Read-Host "Number of the person to make system administrator")
if ($choice -lt 1 -or $choice -gt $rows.Count) { throw "No such number." }
$part = $rows[$choice - 1].Split('|')

Push-Location (Join-Path $PSScriptRoot "..\backend")
try {
    uv run --frozen nexus admin bootstrap --issuer $part[0] --subject $part[1] --tenant $part[2] --display-name $part[4]
    if ($LASTEXITCODE -ne 0) { throw "Could not make this person an administrator." }
} finally {
    Pop-Location
}
Write-Host "Done. Reload the app."
