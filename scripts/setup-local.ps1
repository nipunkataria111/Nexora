# One-time local setup (no Docker). Creates backend\.env, the database in your own PostgreSQL, the tables and the keys, and offers
# sample data. Run it yourself in a terminal; it asks for your PostgreSQL "postgres" password, which is not stored anywhere.
# When backend\.env points at a hosted database, nothing is created there: only the migrations and the keys run.
#   powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1               (asks about the sample data)
#   powershell -ExecutionPolicy Bypass -File scripts\setup-local.ps1 -SampleData yes|no
# Safe to run again: nothing existing is overwritten, except that the database user gets the password in backend\.env.
param([ValidateSet("ask", "yes", "no")][string]$SampleData = "ask")
$ErrorActionPreference = "Stop"
$backend = Join-Path $PSScriptRoot "..\backend"
$envFile = Join-Path $backend ".env"
. (Join-Path $PSScriptRoot "common.ps1")

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) { throw "uv was not found. Install it from https://docs.astral.sh/uv/ first." }
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) { throw "npm was not found. Install Node.js 22 first." }

function New-RandomBase64([int]$Bytes) {
    $buffer = New-Object byte[] $Bytes
    $generator = [Security.Cryptography.RandomNumberGenerator]::Create()
    try { $generator.GetBytes($buffer) } finally { $generator.Dispose() }
    return [Convert]::ToBase64String($buffer)
}

if (-not (Test-Path $envFile)) {
    # The demo configuration: a local database and the demo user instead of Microsoft sign-in.
    $values = @{
        "DATABASE_PASSWORD"          = (New-RandomBase64 24) -replace '[/+=]', ''
        "AUTH_MODE"                  = "local-dev"
        "CREDENTIAL_ENCRYPTION_KEYS" = "local-1:" + (New-RandomBase64 32)
        "EGRESS_ALLOW_LOCAL_HTTP"    = "true"
    }
    $lines = Get-Content -Encoding UTF8 (Join-Path $backend ".env.example") | ForEach-Object {
        if ($_ -match '^([A-Z_]+)=' -and $values.ContainsKey($Matches[1])) { "$($Matches[1])=$($values[$Matches[1]])" } else { $_ }
    }
    [IO.File]::WriteAllLines([IO.Path]::GetFullPath($envFile), [string[]]$lines)  # UTF-8 without a byte order mark
    Write-Host "Created backend\.env with a generated database password and encryption key (git-ignored)."
}

if (Test-LocalDatabase) {
    $psql = Find-Psql
    $databaseName = Get-RequiredEnvSetting "DATABASE_NAME"
    $databaseUser = Get-RequiredEnvSetting "DATABASE_USER"
    $databasePassword = Get-RequiredEnvSetting "DATABASE_PASSWORD"
    $databasePort = Get-RequiredEnvSetting "DATABASE_PORT"
    foreach ($name in $databaseName, $databaseUser) {
        if ($name -notmatch '^[a-z_][a-z0-9_]{0,62}$') { throw "'$name' in backend\.env must be lower-case letters, digits and _ only." }
    }
    if ($databaseUser -eq "postgres") { throw "DATABASE_USER must not be the postgres superuser." }

    if (-not $env:PGPASSWORD) {
        $secure = Read-Host "Password of the PostgreSQL 'postgres' user" -AsSecureString
        $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringAuto(
            [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure))
    }
    $connection = @("-h", "127.0.0.1", "-p", $databasePort, "-U", "postgres", "-v", "ON_ERROR_STOP=1", "-q")

    function Invoke-Sql([string]$sql) {
        $result = $sql | & $psql @connection -d postgres -tA -f -
        if ($LASTEXITCODE -ne 0) { throw "PostgreSQL command failed (see the message above)." }
        return $result
    }

    try {
        $quoted = $databasePassword.Replace("'", "''")
        if (Invoke-Sql "select 1 from pg_roles where rolname = '$databaseUser'") {
            Invoke-Sql "alter role $databaseUser login password '$quoted'" | Out-Null
            Write-Host "Database user $databaseUser exists: its password now matches backend\.env"
        } else {
            Invoke-Sql "create role $databaseUser login password '$quoted'" | Out-Null
            Write-Host "Created database user $databaseUser"
        }
        if (Invoke-Sql "select 1 from pg_database where datname = '$databaseName'") {
            Write-Host "Database $databaseName already exists"
        } else {
            Invoke-Sql "create database $databaseName owner $databaseUser" | Out-Null
            Write-Host "Created database $databaseName"
        }
    } finally {
        Remove-Item Env:\PGPASSWORD -ErrorAction SilentlyContinue
    }
} else {
    Write-Host "backend\.env points at a hosted database: skipping the local user and database creation."
}

function Invoke-Backend([string]$What, [string[]]$Arguments) {
    & uv @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$What failed (see the messages above)." }
}

Push-Location $backend
try {
    Invoke-Backend "Installing the backend" @("sync", "--frozen")
    Write-Host "Preparing the database. The first start after an install can take several minutes without any output."
    Invoke-Backend "Database migration" @("run", "--frozen", "alembic", "upgrade", "head")
    Invoke-Backend "Creating the checkpoint key" @("run", "--frozen", "nexus", "keys", "init-checkpoint")
    Invoke-Backend "Creating the API key pepper" @("run", "--frozen", "nexus", "keys", "init-api-pepper")
    if ((Get-EnvSetting "AUTH_MODE") -eq "local-dev") {
        if ($SampleData -eq "ask") {
            $answer = Read-Host "Make the demo user administrator and add sample data? [Y/n]"
            $SampleData = if ($answer -match '^\s*n') { "no" } else { "yes" }
        }
        if ($SampleData -eq "yes") { Write-Host "Adding the sample data (also slow the first time)."; Invoke-Backend "Adding the sample data" @("run", "--frozen", "nexus", "demo", "seed") }
    }
} finally {
    Pop-Location
}
Write-Host "`nSetup complete. Start the application with: powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1"
