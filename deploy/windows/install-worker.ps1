param(
    [string]$RepositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
)

$ErrorActionPreference = 'Stop'
if (-not ([Security.Principal.WindowsPrincipal] [Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator
)) {
    throw 'Run this installer from an elevated PowerShell session.'
}

$installRoot = Join-Path $env:ProgramFiles 'FogFlow\Worker'
$dataRoot = Join-Path $env:ProgramData 'FogFlow'
$logRoot = Join-Path $dataRoot 'logs'
$envPath = Join-Path $dataRoot 'worker.env'
$startScript = Join-Path $dataRoot 'start-worker.ps1'
$taskName = 'FogFlow Native Worker'

if (-not (Get-Command py.exe -ErrorAction SilentlyContinue)) {
    throw 'Python Launcher (py.exe) for Python 3.10 or newer is required.'
}
$pythonVersion = & py.exe -3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")'
if ([version]$pythonVersion -lt [version]'3.10') {
    throw 'Python 3.10 or newer is required.'
}

New-Item -ItemType Directory -Force -Path $installRoot, $logRoot | Out-Null
Copy-Item -Force (Join-Path $RepositoryRoot 'backend\worker_agent.py') $installRoot
Copy-Item -Force (Join-Path $RepositoryRoot 'backend\task_handlers.py') $installRoot
if (-not (Test-Path (Join-Path $installRoot '.venv\Scripts\python.exe'))) {
    & py.exe -3 -m venv (Join-Path $installRoot '.venv')
}
$pythonPath = Join-Path $installRoot '.venv\Scripts\python.exe'
& $pythonPath -m pip install --upgrade pip
& $pythonPath -m pip install 'psutil>=6.0,<8.0'

if (-not (Test-Path -LiteralPath $envPath)) {
    $apiUrl = Read-Host 'FogFlow HTTPS API base URL'
    if (-not $apiUrl.StartsWith('https://', [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Remote workers require an https:// API URL.'
    }
    $nodeId = Read-Host 'Registered Real-World node ID'
    $workerId = Read-Host 'Unique worker ID'
    $secureRegistration = Read-Host 'One-time worker registration secret' -AsSecureString
    $registrationPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureRegistration)
    $registrationToken = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($registrationPointer)
    try {
        @(
            "FOGFLOW_API_URL=$apiUrl"
            "FOGFLOW_NODE_ID=$nodeId"
            "FOGFLOW_WORKER_ID=$workerId"
            "FOGFLOW_WORKER_REGISTRATION_TOKEN=$registrationToken"
            'FOGFLOW_WORKER_HEARTBEAT_INTERVAL=15'
            'FOGFLOW_WORKER_POLL_INTERVAL=3'
            'FOGFLOW_WORKER_REQUEST_TIMEOUT=15'
        ) | Set-Content -LiteralPath $envPath -Encoding ascii
    }
    finally {
        $registrationToken = $null
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($registrationPointer)
    }
}

$acl = Get-Acl -LiteralPath $dataRoot
$systemSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-18')
$adminsSid = New-Object System.Security.Principal.SecurityIdentifier('S-1-5-32-544')
$inheritance = [System.Security.AccessControl.InheritanceFlags]'ContainerInherit, ObjectInherit'
$propagation = [System.Security.AccessControl.PropagationFlags]::None
$allow = [System.Security.AccessControl.AccessControlType]::Allow
$acl.SetAccessRuleProtection($true, $false)
$acl.Access | ForEach-Object { $acl.RemoveAccessRuleAll($_) }
$fullControl = [System.Security.AccessControl.FileSystemRights]::FullControl
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
    $systemSid, $fullControl, $inheritance, $propagation, $allow
))
$acl.AddAccessRule([System.Security.AccessControl.FileSystemAccessRule]::new(
    $adminsSid, $fullControl, $inheritance, $propagation, $allow
))
Set-Acl -LiteralPath $dataRoot -AclObject $acl
Copy-Item -Force (Join-Path $PSScriptRoot 'start-worker.ps1') $startScript

$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument (
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' +
    $startScript + '"'
)
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -RestartCount 3 `
    -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings -Description 'FogFlow authenticated native fog worker' -Force | Out-Null
Start-ScheduledTask -TaskName $taskName
Write-Host "Worker task installed and started: $taskName"
Write-Host "Logs: $logRoot\worker.log"
Write-Host 'After successful first enrollment, remove FOGFLOW_WORKER_REGISTRATION_TOKEN from worker.env.'
