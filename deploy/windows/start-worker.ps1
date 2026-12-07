$ErrorActionPreference = 'Stop'

$installRoot = Join-Path $env:ProgramFiles 'FogFlow\Worker'
$dataRoot = Join-Path $env:ProgramData 'FogFlow'
$configPath = Join-Path $dataRoot 'worker.env'
$logPath = Join-Path $dataRoot 'logs\worker.log'
$pythonPath = Join-Path $installRoot '.venv\Scripts\python.exe'
$workerPath = Join-Path $installRoot 'worker_agent.py'

New-Item -ItemType Directory -Force -Path (Split-Path -Parent $logPath) | Out-Null
if ((Test-Path -LiteralPath $logPath) -and (Get-Item -LiteralPath $logPath).Length -gt 10MB) {
    Move-Item -Force -LiteralPath $logPath -Destination "$logPath.1"
}

try {
    if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
        throw "Worker configuration not found: $configPath"
    }
    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw "Worker Python environment not found: $pythonPath"
    }

    foreach ($line in Get-Content -LiteralPath $configPath) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith('#')) {
            continue
        }
        $separator = $trimmed.IndexOf('=')
        if ($separator -lt 1) {
            throw "Invalid worker.env line: $trimmed"
        }
        $name = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        if ($name -notmatch '^FOGFLOW_[A-Z0-9_]+$') {
            throw "Unsupported worker environment variable name: $name"
        }
        [Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }

    $env:FOGFLOW_WORKER_TOKEN_FILE = Join-Path $dataRoot 'worker-token'
    $env:FOGFLOW_WORKER_LEDGER_FILE = Join-Path $dataRoot 'worker-ledger.sqlite3'
    $env:FOGFLOW_WORKER_STOP_FILE = Join-Path $dataRoot 'stop-worker'
    Remove-Item -Force -LiteralPath $env:FOGFLOW_WORKER_STOP_FILE -ErrorAction SilentlyContinue
    Set-Location -LiteralPath $installRoot
    & $pythonPath -u $workerPath *>> $logPath
    exit $LASTEXITCODE
}
catch {
    Add-Content -LiteralPath $logPath -Value "[$(Get-Date -Format o)] Worker startup failed: $($_.Exception.Message)"
    throw
}
