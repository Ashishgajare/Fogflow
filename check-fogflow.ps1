param(
    [string]$BackendHost = '127.0.0.1',
    [int]$BackendPort = 5000,
    [string]$FrontendHost = '127.0.0.1',
    [int]$FrontendPort = 5173
)

$ErrorActionPreference = 'Stop'
$RepositoryRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
Import-Module (Join-Path $RepositoryRoot 'scripts\FogFlow.Windows.psm1') -Force

$failCount = 0
$warningCount = 0
$passCount = 0

function Report {
    param([ValidateSet('PASS','WARNING','FAIL')][string]$Level, [string]$Check, [string]$Detail)
    Write-Host ("{0,-7} {1,-34} {2}" -f $Level, $Check, $Detail)
    switch ($Level) {
        'PASS' { $script:passCount++ }
        'WARNING' { $script:warningCount++ }
        'FAIL' { $script:failCount++ }
    }
}

Report 'PASS' 'Windows/PowerShell' "$($env:OS) / $($PSVersionTable.PSVersion)"

$python = Get-FogFlowPython $RepositoryRoot
if (-not $python) {
    Report 'FAIL' 'Python' 'Not found. Install Python 3.10+ and ensure py.exe or python.exe is on PATH.'
} else {
    try {
        $version = [version]$python.Version
        if ($version.Major -eq 3 -and $version.Minor -ge 10) {
            Report 'PASS' 'Python' "$($python.Version) via $($python.Source)"
        } else {
            Report 'FAIL' 'Python' "$($python.Version) is unsupported; Python 3.10+ is required."
        }
    } catch {
        Report 'FAIL' 'Python' "Unable to parse $($python.Version)."
    }
}

$node = Get-Command node.exe -ErrorAction SilentlyContinue
if ($node) {
    $nodeVersion = & $node.Source --version 2>$null
    Report 'PASS' 'Node.js' (($nodeVersion | Select-Object -First 1).Trim())
} else {
    Report 'FAIL' 'Node.js' 'Not found. Install Node.js/npm and reopen PowerShell.'
}

$npm = Get-Command npm.cmd -ErrorAction SilentlyContinue
if ($npm) {
    $npmVersion = & $npm.Source --version 2>$null
    Report 'PASS' 'npm' (($npmVersion | Select-Object -First 1).Trim())
} else {
    Report 'FAIL' 'npm' 'Not found. Install Node.js/npm and reopen PowerShell.'
}

$java = Get-Command java.exe -ErrorAction SilentlyContinue
$javac = Get-Command javac.exe -ErrorAction SilentlyContinue
if ($java) {
    $javaVersion = (& $env:ComSpec /c '"java" -version 2>&1' | Select-Object -First 1)
    Report 'PASS' 'Java' (($javaVersion | Out-String).Trim())
} else {
    Report 'WARNING' 'Java' 'Not found; iFogSim2 is unavailable but Python mode remains usable.'
}
if ($javac) {
    $javacVersion = (& $env:ComSpec /c '"javac" -version 2>&1' | Select-Object -First 1)
    Report 'PASS' 'javac' (($javacVersion | Out-String).Trim())
} else {
    Report 'WARNING' 'javac' 'Not found; iFogSim2 adapter build/test cannot run.'
}

$venvPython = Join-Path $RepositoryRoot 'backend\.venv\Scripts\python.exe'
if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
    Report 'PASS' 'Backend virtual environment' $venvPython
    & $venvPython -c "import flask, flask_cors, dotenv, psutil" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Report 'PASS' 'Backend dependencies' 'Required modules import successfully.'
    } else {
        Report 'FAIL' 'Backend dependencies' 'Run backend\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt'
    }
} elseif ($python) {
    & $python.Executable -c "import flask, flask_cors, dotenv, psutil" 2>$null
    if ($LASTEXITCODE -eq 0) {
        Report 'WARNING' 'Backend virtual environment' 'Missing; Python executable has required modules installed.'
    } else {
        Report 'FAIL' 'Backend dependencies' 'Missing virtual environment and required modules.'
    }
} else {
    Report 'FAIL' 'Backend virtual environment' 'Python and virtual environment unavailable.'
}

$nodeModules = Join-Path $RepositoryRoot 'frontend\node_modules'
if (Test-Path -LiteralPath $nodeModules -PathType Container) {
    Report 'PASS' 'Frontend dependencies' 'frontend\node_modules exists.'
} else {
    Report 'FAIL' 'Frontend dependencies' 'Run npm --prefix frontend ci.'
}

$backendEnv = Join-Path $RepositoryRoot 'backend\.env'
$envExample = Join-Path $RepositoryRoot 'backend\.env.example'
if (Test-Path -LiteralPath $backendEnv -PathType Leaf) {
    Report 'PASS' 'Environment file' 'backend\.env exists.'
} else {
    Report 'WARNING' 'Environment file' 'backend\.env missing; copy backend\.env.example before real integrations.'
}
if (-not (Test-Path -LiteralPath $envExample -PathType Leaf)) {
    Report 'WARNING' 'Environment example' 'backend\.env.example is missing.'
} else {
    Report 'PASS' 'Environment example' 'backend\.env.example exists.'
}

$databasePath = Join-Path $RepositoryRoot 'backend\instance\fogflow.sqlite3'
if (Test-Path -LiteralPath $backendEnv -PathType Leaf) {
    foreach ($line in Get-Content -LiteralPath $backendEnv) {
        if ($line -match '^\s*FOGFLOW_DATABASE=(.*)\s*$') {
            $value = $Matches[1].Trim()
            if ($value) {
                $databasePath = if ([System.IO.Path]::IsPathRooted($value)) { $value } else { Join-Path $RepositoryRoot $value }
            }
        }
    }
}
$databaseDirectory = Split-Path -Parent $databasePath
if (Test-Path -LiteralPath $databaseDirectory -PathType Container) {
    try {
        $probe = Join-Path $databaseDirectory '.fogflow-write-test'
        Set-Content -LiteralPath $probe -Value 'write-test' -Encoding ASCII
        Remove-Item -Force -LiteralPath $probe
        Report 'PASS' 'SQLite directory' $databaseDirectory
    } catch {
        Report 'FAIL' 'SQLite directory' "Not writable: $databaseDirectory"
    }
} else {
    Report 'WARNING' 'SQLite directory' "Missing but may be created: $databaseDirectory"
}

$adapterBuild = Join-Path $RepositoryRoot 'ifogsim2\fogflow-adapter\build'
$mainClass = Join-Path $adapterBuild 'com\fogflow\ifogsim\adapter\Main.class'
if (Test-Path -LiteralPath $mainClass -PathType Leaf) {
    Report 'PASS' 'iFogSim2 adapter' 'Existing build/Main.class found.'
} elseif (Test-Path -LiteralPath $adapterBuild -PathType Container) {
    Report 'WARNING' 'iFogSim2 adapter' 'Build directory exists but Main.class is missing.'
} else {
    Report 'WARNING' 'iFogSim2 adapter' 'Missing build. Run .\ifogsim2\fogflow-adapter\build.ps1 explicitly.'
}

$backendUrl = "http://$BackendHost`:$BackendPort"
$backendProbe = Test-FogFlowUrl "$backendUrl/api/health" 2
if ($backendProbe.Ready) {
    Report 'PASS' 'Backend service' "$backendUrl/api/health responded."
} elseif (Test-FogFlowTcpPort $BackendHost $BackendPort) {
    Report 'FAIL' 'Backend port' "TCP $BackendPort is occupied but health did not respond."
} else {
    Report 'WARNING' 'Backend port' "Port $BackendPort is not listening; start with .\start-fogflow.ps1."
}

$frontendUrl = "http://$FrontendHost`:$FrontendPort/"
$frontendProbe = Test-FogFlowUrl $frontendUrl 2
if ($frontendProbe.Ready) {
    Report 'PASS' 'Frontend service' "$frontendUrl is reachable."
} elseif (Test-FogFlowTcpPort $FrontendHost $FrontendPort) {
    Report 'FAIL' 'Frontend port' "TCP $FrontendPort is occupied but frontend readiness failed."
} else {
    Report 'WARNING' 'Frontend port' "Port $FrontendPort is not listening; start with .\start-fogflow.ps1."
}

Write-Host ''
Write-Host "Summary: PASS=$passCount WARNING=$warningCount FAIL=$failCount"
if ($failCount -gt 0) { exit 1 }
if ($warningCount -gt 0) { exit 2 }
exit 0
