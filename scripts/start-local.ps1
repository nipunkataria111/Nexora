# Starts the backend API, the worker (it executes workflow runs) and the frontend, each in its own window. Close a window to stop it.
#   powershell -ExecutionPolicy Bypass -File scripts\start-local.ps1
$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
. (Join-Path $PSScriptRoot "common.ps1")
# The demo user (AUTH_MODE=local-dev) and Microsoft sign-in need different frontend settings.
$frontendScript = if ((Get-RequiredEnvSetting "AUTH_MODE") -eq "local-dev") { "dev:demo" } else { "dev:local" }

# True when this project's own server already listens there. Any other program on the port stops the script.
# (Microsoft sign-in only returns to http://localhost:5173, so the frontend needs that port.)
function Test-AlreadyRunning([int]$port, [string]$marker) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $listener) { return $false }
    $command = (Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)").CommandLine
    if ($command -and $command -match $marker) {
        Write-Host "Port ${port}: already running, left as it is."
        return $true
    }
    throw "Port $port is used by another program: $command`nStop it, then run this script again."
}
# The folder is part of the check: another copy of this backend on port 8000 is another program.
$apiRunning = Test-AlreadyRunning 8000 ([regex]::Escape($backend) + ".*nexus\.(api\.main|composition)")
$frontendRunning = Test-AlreadyRunning 5173 ([regex]::Escape($frontend))
# The worker listens on no port, so it is found by the Python process of this project's environment.
$workerRunning = [bool](Get-CimInstance Win32_Process -Filter "Name='python.exe'" |
    Where-Object { $_.CommandLine -match ([regex]::Escape($backend)) -and $_.CommandLine -match '-m nexus\.worker' })
if ($workerRunning) { Write-Host "Worker: already running, left as it is." }
if (-not (Test-Path (Join-Path $frontend "node_modules"))) {
    Push-Location $frontend
    try { npm ci } finally { Pop-Location }
}

function Start-Window([string]$title, [string]$folder, [string]$command) {
    $script = "`$Host.UI.RawUI.WindowTitle = '$title'; Set-Location -LiteralPath '$folder'; $command"
    Start-Process powershell -ArgumentList "-NoExit", "-Command", $script
}

if (-not $apiRunning) {
    Start-Window "NEXORA API" $backend "uv run --frozen uvicorn --factory nexus.composition:create_app --host 127.0.0.1 --port 8000"
}
if (-not $workerRunning) { Start-Window "NEXORA worker" $backend "uv run --frozen python -m nexus.worker" }
if (-not $frontendRunning) { Start-Window "NEXORA frontend" $frontend "npm run $frontendScript" }

Write-Host "Starting. Open http://localhost:5173 once the frontend window says it is ready."
Write-Host "API documentation: http://localhost:8000/api/v1/docs"
