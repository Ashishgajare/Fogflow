$ErrorActionPreference = 'Stop'
$taskName = 'FogFlow Native Worker'
$dataRoot = Join-Path $env:ProgramData 'FogFlow'
$stopFile = Join-Path $dataRoot 'stop-worker'
if (Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue) {
    New-Item -ItemType Directory -Force -Path $dataRoot | Out-Null
    Set-Content -LiteralPath $stopFile -Value 'stop' -Encoding ascii
    $deadline = (Get-Date).AddSeconds(150)
    do {
        Start-Sleep -Seconds 2
        $task = Get-ScheduledTask -TaskName $taskName
    } while ($task.State -eq 'Running' -and (Get-Date) -lt $deadline)
    if ($task.State -eq 'Running') {
        throw 'Worker has not exited. It may still be completing a task; no forced termination was attempted.'
    }
    Write-Host "Worker stopped cooperatively: $taskName"
}
else {
    Write-Host "Worker task is not installed: $taskName"
}
