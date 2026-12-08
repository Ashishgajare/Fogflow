$ErrorActionPreference = 'Stop'
$RepositoryRoot = (Resolve-Path -LiteralPath $PSScriptRoot).Path
Import-Module (Join-Path $RepositoryRoot 'scripts\FogFlow.Windows.psm1') -Force

$logs = Join-Path $RepositoryRoot 'logs'
New-Item -ItemType Directory -Force -Path $logs | Out-Null
$startupLog = Join-Path $logs 'startup.log'
function Write-StopLog {
    param([string]$Message)
    $line = "[{0}] {1}" -f (Get-Date -Format 'o'), $Message
    Add-Content -LiteralPath $startupLog -Value $line -Encoding UTF8
    Write-Host $line
}

$state = Read-FogFlowState $RepositoryRoot
if (-not $state) {
    Write-StopLog 'No tracked FogFlow process state found. No processes were terminated.'
    exit 0
}

$stopped = 0
foreach ($tracked in @($state.Frontend, $state.Backend)) {
    if (Test-FogFlowTrackedProcess $tracked) {
        Stop-FogFlowTrackedProcess $tracked
        $stopped++
    }
}
Remove-FogFlowState $RepositoryRoot
if ($stopped -eq 0) {
    Write-StopLog 'Tracked processes were already stopped. Process state removed.'
} else {
    Write-StopLog "Stopped $stopped tracked FogFlow service process(es)."
}
