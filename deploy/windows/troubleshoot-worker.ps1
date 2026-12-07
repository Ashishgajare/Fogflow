$ErrorActionPreference = 'Continue'
$taskName = 'FogFlow Native Worker'
$dataRoot = Join-Path $env:ProgramData 'FogFlow'
$configPath = Join-Path $dataRoot 'worker.env'
$logPath = Join-Path $dataRoot 'logs\worker.log'

Write-Host '== Scheduled task =='
$task = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
if ($task) {
    $task | Select-Object TaskName, State
    Get-ScheduledTaskInfo -TaskName $taskName |
        Select-Object LastRunTime, LastTaskResult, NumberOfMissedRuns
}
else {
    Write-Warning "Task Scheduler task not found: $taskName"
}

Write-Host '== Worker log =='
if (Test-Path -LiteralPath $logPath) {
    Get-Content -LiteralPath $logPath -Tail 100
}
else {
    Write-Warning "Worker log not found: $logPath"
}

Write-Host '== API health =='
if (Test-Path -LiteralPath $configPath) {
    $apiLine = Get-Content -LiteralPath $configPath |
        Where-Object { $_ -match '^FOGFLOW_API_URL=' } |
        Select-Object -First 1
    if ($apiLine) {
        $apiUrl = $apiLine.Substring('FOGFLOW_API_URL='.Length).TrimEnd('/')
        try {
            Invoke-RestMethod -Uri "$apiUrl/api/health" -TimeoutSec 10
        }
        catch {
            Write-Warning $_
        }
    }
}

Write-Host '== Configuration ACL =='
if (Test-Path -LiteralPath $dataRoot) {
    Get-Acl -LiteralPath $dataRoot | Format-List Owner, Access
}
