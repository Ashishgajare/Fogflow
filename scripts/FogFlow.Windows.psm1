$ErrorActionPreference = 'Stop'

function Resolve-FogFlowRoot {
    param([string]$StartPath)
    $resolved = (Resolve-Path -LiteralPath $StartPath).Path
    return (Resolve-Path -LiteralPath (Join-Path $resolved '..')).Path
}

function Get-FogFlowPython {
    param([string]$RepositoryRoot)

    $venvPython = Join-Path $RepositoryRoot 'backend\.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        $output = & $venvPython -c "import sys; print(str(sys.version_info.major)+'.'+str(sys.version_info.minor)+'.'+str(sys.version_info.micro))" 2>$null
        if ($LASTEXITCODE -eq 0 -and $output) {
            return [PSCustomObject]@{
                Executable = $venvPython
                Version = ($output | Select-Object -First 1).Trim()
                Source = 'backend virtual environment'
            }
        }
    }

    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($launcher) {
        $output = & $launcher.Source -3 -c "import sys; print(str(sys.version_info.major)+'.'+str(sys.version_info.minor)+'.'+str(sys.version_info.micro))" 2>$null
        if ($LASTEXITCODE -eq 0 -and $output) {
            $executable = & $launcher.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $executable) {
                return [PSCustomObject]@{
                    Executable = ($executable | Select-Object -First 1).Trim()
                    Version = ($output | Select-Object -First 1).Trim()
                    Source = 'Python launcher'
                }
            }
        }
    }

    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($python) {
        $output = & $python.Source -c "import sys; print(str(sys.version_info.major)+'.'+str(sys.version_info.minor)+'.'+str(sys.version_info.micro))" 2>$null
        if ($LASTEXITCODE -eq 0 -and $output) {
            return [PSCustomObject]@{
                Executable = $python.Source
                Version = ($output | Select-Object -First 1).Trim()
                Source = 'Python executable'
            }
        }
    }
    return $null
}

function Get-FogFlowVersionLine {
    param([string]$Executable, [string[]]$Arguments)
    if (-not $Executable -or -not (Test-Path -LiteralPath $Executable -PathType Leaf)) {
        return $null
    }
    try {
        $line = & $Executable @Arguments 2>&1 | Select-Object -First 1
        return ($line | Out-String).Trim()
    } catch {
        return $null
    }
}

function Test-FogFlowTcpPort {
    param([string]$HostName, [int]$Port)
    if (-not (Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue)) {
        return $null
    }
    try {
        $listeners = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
            Where-Object { $_.LocalPort -eq $Port }
        if ($listeners) {
            return $listeners
        }
    } catch {}
    return $null
}

function Test-FogFlowUrl {
    param([string]$Url, [int]$TimeoutSeconds = 2)
    try {
        $response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec $TimeoutSeconds
        return [PSCustomObject]@{
            Ready = ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400)
            StatusCode = [int]$response.StatusCode
        }
    } catch {
        return [PSCustomObject]@{ Ready = $false; StatusCode = $null }
    }
}

function Get-FogFlowStatePath {
    param([string]$RepositoryRoot)
    $logs = Join-Path $RepositoryRoot 'logs'
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    return Join-Path $logs 'fogflow-processes.json'
}

function Read-FogFlowState {
    param([string]$RepositoryRoot)
    $path = Get-FogFlowStatePath $RepositoryRoot
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        return $null
    }
    try {
        return Get-Content -LiteralPath $path -Raw | ConvertFrom-Json
    } catch {
        return $null
    }
}

function Write-FogFlowState {
    param([string]$RepositoryRoot, [object]$State)
    $path = Get-FogFlowStatePath $RepositoryRoot
    $State | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $path -Encoding UTF8
}

function Remove-FogFlowState {
    param([string]$RepositoryRoot)
    $path = Get-FogFlowStatePath $RepositoryRoot
    if (Test-Path -LiteralPath $path -PathType Leaf) {
        Remove-Item -Force -LiteralPath $path
    }
}

function Get-FogFlowProcessStartId {
    param([int]$ProcessId)
    try {
        $process = Get-Process -Id $ProcessId -ErrorAction Stop
        if ($process.StartTime) {
            return $process.StartTime.ToUniversalTime().ToString('o')
        }
    } catch {}
    return $null
}

function Test-FogFlowTrackedProcess {
    param([object]$Tracked)
    if (-not $Tracked -or -not $Tracked.Pid) {
        return $false
    }
    try {
        $current = Get-FogFlowProcessStartId ([int]$Tracked.Pid)
        if (-not $current) {
            return $false
        }
        return [string]$Tracked.StartId -eq [string]$current
    } catch {
        return $false
    }
}

function Get-FogFlowProcessDescendants {
    param([int]$ProcessId)
    $result = New-Object System.Collections.Generic.List[int]
    $pending = New-Object System.Collections.Generic.Queue[int]
    $pending.Enqueue($ProcessId)
    while ($pending.Count -gt 0) {
        $parent = $pending.Dequeue()
        if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) {
            $children = Get-CimInstance Win32_Process -Filter "ParentProcessId=$parent" -ErrorAction SilentlyContinue
            foreach ($child in $children) {
                $childId = [int]$child.ProcessId
                if (-not $result.Contains($childId)) {
                    $result.Add($childId)
                    $pending.Enqueue($childId)
                }
            }
        }
    }
    return $result
}

function Stop-FogFlowTrackedProcess {
    param([object]$Tracked)
    if (-not (Test-FogFlowTrackedProcess $Tracked)) {
        return
    }
    $mainPid = [int]$Tracked.Pid
    $pids = @(Get-FogFlowProcessDescendants $mainPid)
    $pids += $mainPid
    foreach ($pid in ($pids | Sort-Object -Descending -Unique)) {
        try {
            $process = Get-Process -Id $pid -ErrorAction SilentlyContinue
            if ($process) {
                Stop-Process -Id $pid -ErrorAction SilentlyContinue
            }
        } catch {}
    }
}

function Add-FogFlowLog {
    param([string]$RepositoryRoot, [string]$Name, [string]$Message)
    $logs = Join-Path $RepositoryRoot 'logs'
    New-Item -ItemType Directory -Force -Path $logs | Out-Null
    $line = "[{0}] {1}" -f (Get-Date -Format 'o'), $Message
    Add-Content -LiteralPath (Join-Path $logs $Name) -Value $line -Encoding UTF8
}

Export-ModuleMember -Function *
