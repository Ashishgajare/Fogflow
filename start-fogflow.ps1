param(
    [switch]$OpenBrowser,
    [string]$BackendHost = '127.0.0.1',
    [int]$BackendPort = 5000,
    [string]$FrontendHost = '127.0.0.1',
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = 'Stop'
$RepositoryRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
$ModulePath = Join-Path $RepositoryRoot 'scripts\FogFlow.Windows.psm1'
Import-Module $ModulePath -Force

$logs = Join-Path $RepositoryRoot 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$startupLog = Join-Path $logs 'startup.log'
$backendLog = Join-Path $logs 'backend.log'
$frontendLog = Join-Path $logs 'frontend.log'

function Write-Startup {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'o'), $Message
    Add-Content -LiteralPath $startupLog -Value $line -Encoding UTF8
    Write-Host $line
}

function Get-EnvDatabasePath {
    $envPath = Join-Path $RepositoryRoot 'backend\.env'
    if (Test-Path -LiteralPath $envPath -PathType Leaf) {
        foreach ($line in Get-Content -LiteralPath $envPath) {
            if ($line -match '^\s*FOGFLOW_DATABASE=(.*)\s*$') {
                $value = $Matches[1].Trim()
                if ($value) {
                    if ([System.IO.Path]::IsPathRooted($value)) {
                        return $value
                    }
                        return (Join-Path $RepositoryRoot $value)
                }
            }
        }
    }
    return (Join-Path $RepositoryRoot 'backend\instance\fogflow.sqlite3')
}

if ($env:OS -notmatch 'Windows') {
    Write-Startup 'FAIL: This launcher is supported only on Windows.'
    exit 1
}

$existing = Read-FogFlowState $RepositoryRoot
if ($existing) {
    $backendTracked = $existing.Backend
    $frontendTracked = $existing.Frontend
    if (
        (Test-FogFlowTrackedProcess $backendTracked) -or
        (Test-FogFlowTrackedProcess $frontendTracked)
    ) {
        Write-Startup 'FAIL: FogFlow is already running under the tracked process state.'
        Write-Startup 'Use .\stop-fogflow.ps1 before starting again.'
        exit 2
    }
    Remove-FogFlowState $RepositoryRoot
}

$failures = New-Object System.Collections.Generic.List[string]
$warnings = New-Object System.Collections.Generic.List[string]

$requiredFiles = @(
    'backend\app.py',
    'backend\requirements.txt',
    'backend\manage_database.py',
    'backend\simulation\database.py',
    'frontend\package.json',
    'frontend\package-lock.json',
    'ifogsim2\fogflow-adapter\build.ps1',
    'ifogsim2\fogflow-adapter\test.ps1'
)
foreach ($relative in $requiredFiles) {
    if (-not (Test-Path -LiteralPath (Join-Path $RepositoryRoot $relative) -PathType Leaf)) {
        $failures.Add("Missing required file: $relative")
    }
}

$python = Get-FogFlowPython $RepositoryRoot
if (-not $python) {
    $failures.Add('Python 3.10 or newer was not found.')
} else {
    try {
        $pythonVersion = [version]$python.Version
        if ($pythonVersion.Major -ne 3 -or $pythonVersion.Minor -lt 10) {
            $failures.Add("Python $($python.Version) is unsupported; Python 3.10+ is required.")
        }
    } catch {
        $failures.Add("Unable to parse Python version: $($python.Version)")
    }
}

$nodeCommand = Get-Command node.exe -ErrorAction SilentlyContinue
$npmCommand = Get-Command npm.cmd -ErrorAction SilentlyContinue
if (-not $nodeCommand) { $failures.Add('Node.js was not found.') }
if (-not $npmCommand) { $failures.Add('npm was not found.') }

$javaCommand = Get-Command java.exe -ErrorAction SilentlyContinue
$javacCommand = Get-Command javac.exe -ErrorAction SilentlyContinue
if (-not $javaCommand -or -not $javacCommand) {
    $warnings.Add('Java 21+ or javac was not found; iFogSim2 will be unavailable.')
}

$envExample = Join-Path $RepositoryRoot 'backend\.env.example'
$backendEnv = Join-Path $RepositoryRoot 'backend\.env'
if (-not (Test-Path -LiteralPath $envExample -PathType Leaf)) {
    $warnings.Add('backend\.env.example is missing.')
}
if (-not (Test-Path -LiteralPath $backendEnv -PathType Leaf)) {
    $warnings.Add('backend\.env is missing; the app will use existing environment variables and defaults.')
}

$venvPython = Join-Path $RepositoryRoot 'backend\.venv\Scripts\python.exe'
$dependencyPython = if (Test-Path -LiteralPath $venvPython -PathType Leaf) { $venvPython } elseif ($python) { $python.Executable } else { $null }
if ($dependencyPython) {
    & $dependencyPython -c "import flask, flask_cors, dotenv, psutil" 2>$null
    if ($LASTEXITCODE -ne 0) {
        $failures.Add('Backend dependencies are missing. Run: py -m venv backend\.venv; backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt')
    }
}

$frontendModules = Join-Path $RepositoryRoot 'frontend\node_modules'
if (-not (Test-Path -LiteralPath $frontendModules -PathType Container)) {
    $failures.Add('Frontend dependencies are missing. Run: npm --prefix frontend ci')
}

$databasePath = Get-EnvDatabasePath
$databaseDirectory = Split-Path -Parent $databasePath
if (-not (Test-Path -LiteralPath $databaseDirectory -PathType Container)) {
    try {
        New-Item -ItemType Directory -Force -Path $databaseDirectory | Out-Null
    } catch {
        $failures.Add("Cannot create SQLite directory: $databaseDirectory")
    }
}
try {
    $probe = Join-Path $databaseDirectory '.fogflow-write-test'
    Set-Content -LiteralPath $probe -Value 'write-test' -Encoding ASCII
    Remove-Item -Force -LiteralPath $probe
} catch {
    $failures.Add("SQLite directory is not writable: $databaseDirectory")
}

if (Test-FogFlowTcpPort $BackendHost $BackendPort) {
    $failures.Add("Backend port $BackendPort is already in use.")
}
if (Test-FogFlowTcpPort $FrontendHost $FrontendPort) {
    $failures.Add("Frontend port $FrontendPort is already in use.")
}

$adapterBuild = Join-Path $RepositoryRoot 'ifogsim2\fogflow-adapter\build'
if (-not (Test-Path -LiteralPath $adapterBuild -PathType Container)) {
    $warnings.Add('iFogSim2 adapter build is missing. Build explicitly with: powershell -ExecutionPolicy Bypass -File .\ifogsim2\fogflow-adapter\build.ps1')
} else {
    $mainClass = Join-Path $adapterBuild 'com\fogflow\ifogsim\adapter\Main.class'
    if (-not (Test-Path -LiteralPath $mainClass -PathType Leaf)) {
        $warnings.Add('iFogSim2 adapter Main.class is missing or stale. Run: powershell -ExecutionPolicy Bypass -File .\ifogsim2\fogflow-adapter\test.ps1')
    }
}

foreach ($warning in $warnings) { Write-Startup "WARNING: $warning" }
if ($failures.Count -gt 0) {
    foreach ($failure in $failures) { Write-Startup "FAIL: $failure" }
    Write-Startup 'Startup aborted. No services were started.'
    exit 1
}

Write-Startup 'Database migration initialization is starting.'
try {
    & $dependencyPython (Join-Path $RepositoryRoot 'backend\manage_database.py') --database $databasePath migrate 2>&1 | Tee-Object -FilePath $startupLog -Append
    if ($LASTEXITCODE -ne 0) {
        throw "manage_database.py migrate exited with $LASTEXITCODE."
    }
} catch {
    Write-Startup "FAIL: Database initialization failed: $($_.Exception.Message)"
    exit 1
}

$backendProcess = $null
$frontendProcess = $null
try {
    $env:FOGFLOW_BIND_HOST = $BackendHost
    $env:FOGFLOW_PORT = [string]$BackendPort
    $backendArgs = @('-u', (Join-Path $RepositoryRoot 'backend\app.py'))
    $backendErrorLog = Join-Path $logs 'backend.error.log'
    $backendProcess = Start-Process -FilePath $dependencyPython `
        -ArgumentList $backendArgs `
        -WorkingDirectory $RepositoryRoot `
        -RedirectStandardOutput $backendLog `
        -RedirectStandardError $backendErrorLog `
        -PassThru

    $healthUrl = "http://{0}:{1}/api/health" -f $BackendHost, $BackendPort
    $ready = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ($backendProcess.HasExited) {
            throw "Backend process exited early with code $($backendProcess.ExitCode). See logs\backend.log."
        }
        $health = Test-FogFlowUrl $healthUrl 2
        if ($health.Ready) {
            $ready = $true
            break
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $ready) {
        throw "Backend health check timed out: $healthUrl"
    }

    $env:VITE_API_BASE_URL = "http://{0}:{1}" -f $BackendHost, $BackendPort
    $npmPath = $npmCommand.Source
    $frontendErrorLog = Join-Path $logs 'frontend.error.log'
    $frontendArgs = @('--prefix', 'frontend', 'run', 'dev', '--', '--host', $FrontendHost, '--port', [string]$FrontendPort)
    $frontendProcess = Start-Process -FilePath $npmPath `
        -ArgumentList $frontendArgs `
        -WorkingDirectory $RepositoryRoot `
        -RedirectStandardOutput $frontendLog `
        -RedirectStandardError $frontendErrorLog `
        -PassThru

    $frontendUrl = "http://{0}:{1}/" -f $FrontendHost, $FrontendPort
    $frontendReady = $false
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        if ($frontendProcess.HasExited) {
            throw "Frontend process exited early with code $($frontendProcess.ExitCode). See logs\frontend.log."
        }
        $probe = Test-FogFlowUrl $frontendUrl 2
        if ($probe.Ready) {
            $frontendReady = $true
            break
        }
        Start-Sleep -Milliseconds 500
    }
    if (-not $frontendReady) {
        throw "Frontend readiness check timed out: $frontendUrl"
    }

    $state = [PSCustomObject]@{
        StartedAt = (Get-Date).ToUniversalTime().ToString('o')
        Backend = [PSCustomObject]@{
            Pid = $backendProcess.Id
            StartId = Get-FogFlowProcessStartId $backendProcess.Id
            Url = $healthUrl
            Log = $backendLog
        }
        Frontend = [PSCustomObject]@{
            Pid = $frontendProcess.Id
            StartId = Get-FogFlowProcessStartId $frontendProcess.Id
            Url = $frontendUrl
            Log = $frontendLog
        }
    }
    Write-FogFlowState $RepositoryRoot $state
    Write-Startup 'FogFlow services are ready.'
    Write-Startup "Dashboard: $frontendUrl"
    Write-Startup "Backend health: $healthUrl"
    Write-Startup "Backend status: http://$BackendHost`:$BackendPort/api/status"
    Write-Startup "Backend log: $backendLog"
    Write-Startup "Frontend log: $frontendLog"

    if ($OpenBrowser) {
        Start-Process $frontendUrl
        Write-Startup 'Browser launch requested; verify that the dashboard loaded.'
    }
    exit 0
} catch {
    Write-Startup "FAIL: $($_.Exception.Message)"
    if ($frontendProcess) { Stop-FogFlowTrackedProcess ([PSCustomObject]@{ Pid=$frontendProcess.Id; StartId=Get-FogFlowProcessStartId $frontendProcess.Id }) }
    if ($backendProcess) { Stop-FogFlowTrackedProcess ([PSCustomObject]@{ Pid=$backendProcess.Id; StartId=Get-FogFlowProcessStartId $backendProcess.Id }) }
    Remove-FogFlowState $RepositoryRoot
    exit 1
}
