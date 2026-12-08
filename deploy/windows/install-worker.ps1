param(
    [string]$RepositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path,
    [string]$ApiUrl,
    [string]$NodeId,
    [string]$WorkerId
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
$pythonVersion = & py.exe -3 -c "import sys; print(str(sys.version_info.major) + '.' + str(sys.version_info.minor))"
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
    if (-not $ApiUrl) {
        $ApiUrl = Read-Host 'FogFlow API base URL (HTTPS, or HTTP on loopback only)'
    }
    $parsedApiUrl = $null
    if (-not [Uri]::TryCreate($ApiUrl, [UriKind]::Absolute, [ref]$parsedApiUrl)) {
        throw 'FogFlow API URL must be an absolute HTTP(S) URL.'
    }
    if ($parsedApiUrl.Scheme -notin @('http', 'https')) {
        throw 'FogFlow API URL must use HTTP or HTTPS.'
    }
    $isLoopback = $false
    if ($parsedApiUrl.Scheme -eq 'http') {
        $isLoopback = $parsedApiUrl.Host -ieq 'localhost'
        $ipAddress = $null
        if ([Net.IPAddress]::TryParse($parsedApiUrl.Host, [ref]$ipAddress)) {
            $isLoopback = [Net.IPAddress]::IsLoopback($ipAddress)
        }
        if (-not $isLoopback) {
            throw 'Worker credentials require HTTPS except for loopback testing.'
        }
    }
    if (-not $NodeId) {
        $NodeId = Read-Host 'Registered Real-World node ID'
    }
    if (-not $WorkerId) {
        $WorkerId = Read-Host 'Unique worker ID'
    }

    $registrationToken = $null
    $localBackendEnv = Join-Path $RepositoryRoot 'backend\.env'
    if ($isLoopback -and (Test-Path -LiteralPath $localBackendEnv -PathType Leaf)) {
        foreach ($line in Get-Content -LiteralPath $localBackendEnv) {
            if ($line -match '^\s*FOGFLOW_WORKER_REGISTRATION_TOKEN=(.*)\s*$') {
                $registrationToken = $Matches[1].Trim()
                break
            }
        }
    }
    $registrationPointer = [IntPtr]::Zero
    if (-not $registrationToken) {
        $secureRegistration = Read-Host 'One-time worker registration secret' -AsSecureString
        $registrationPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secureRegistration)
        $registrationToken = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($registrationPointer)
    }
    try {
        @(
            "FOGFLOW_API_URL=$ApiUrl"
            "FOGFLOW_NODE_ID=$NodeId"
            "FOGFLOW_WORKER_ID=$WorkerId"
            "FOGFLOW_WORKER_REGISTRATION_TOKEN=$registrationToken"
            'FOGFLOW_WORKER_HEARTBEAT_INTERVAL=15'
            'FOGFLOW_WORKER_POLL_INTERVAL=3'
            'FOGFLOW_WORKER_REQUEST_TIMEOUT=15'
        ) | Set-Content -LiteralPath $envPath -Encoding ascii
    }
    finally {
        $registrationToken = $null
        if ($registrationPointer -ne [IntPtr]::Zero) {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($registrationPointer)
        }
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
