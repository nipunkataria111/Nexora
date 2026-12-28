# Shared by the local scripts: finds psql and runs SQL against the database configured in backend\.env, as its user.
$ErrorActionPreference = "Stop"

function Find-Psql {
    $found = (Get-Command psql -ErrorAction SilentlyContinue).Source
    if (-not $found) {
        $found = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\psql.exe" -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending | Select-Object -First 1 -ExpandProperty FullName
    }
    if (-not $found) { throw "psql.exe not found. Install PostgreSQL first." }
    return $found
}

function Get-EnvSetting([string]$Name) {
    $envFile = Join-Path $PSScriptRoot "..\backend\.env"
    if (-not (Test-Path $envFile)) { throw "backend\.env is missing. Copy backend\.env.example to backend\.env and fill it in." }
    $line = Get-Content $envFile | Where-Object { $_ -match "^$Name=" } | Select-Object -First 1
    return ("$line" -replace "^$Name=", '').Trim()
}

function Get-RequiredEnvSetting([string]$Name) {
    $value = Get-EnvSetting $Name
    if (-not $value) { throw "$Name is empty in backend\.env." }
    return $value
}

function Test-LocalDatabase {
    return @("localhost", "127.0.0.1", "::1") -contains (Get-RequiredEnvSetting "DATABASE_HOST")
}

# -Port 0 = DATABASE_PORT from backend\.env.
function Invoke-AppSql([string]$Sql, [int]$Port = 0) {
    $hostName = Get-RequiredEnvSetting "DATABASE_HOST"
    $sslMode = Get-EnvSetting "DATABASE_SSL_MODE"
    if (Test-LocalDatabase) {
        if ($hostName -eq "localhost") { $hostName = "127.0.0.1" }
    } elseif (-not $sslMode -or $hostName -ne (Get-EnvSetting "DATABASE_REMOTE_HOST")) {
        throw "A remote database needs DATABASE_SSL_MODE and DATABASE_REMOTE_HOST (equal to DATABASE_HOST) in backend\.env."
    }
    if (-not $Port) { $Port = [int](Get-RequiredEnvSetting "DATABASE_PORT") }
    $user = Get-RequiredEnvSetting "DATABASE_USER"
    $database = Get-RequiredEnvSetting "DATABASE_NAME"
    $env:PGPASSWORD = Get-RequiredEnvSetting "DATABASE_PASSWORD"
    $env:PGCLIENTENCODING = "UTF8"
    $previousSslMode = $env:PGSSLMODE
    if ($sslMode) { $env:PGSSLMODE = $sslMode }
    try {
        $result = $Sql | & (Find-Psql) -h $hostName -p $Port -U $user -d $database -v ON_ERROR_STOP=1 -q -tA -f -
        if ($LASTEXITCODE -ne 0) { throw "The database command failed (see the message above)." }
        return $result
    } finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
        $env:PGSSLMODE = $previousSslMode
    }
}
