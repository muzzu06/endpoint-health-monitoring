<#
.SYNOPSIS
    Collects a point-in-time health snapshot from a Windows endpoint and
    exports it as JSON in the same shape the Python report generator uses.

.DESCRIPTION
    Checks fixed-disk usage, CPU/memory, the state of named Windows
    services, and recent Critical/Error events from the System and
    Application event logs. Written for Windows PowerShell 5.1+ /
    PowerShell 7 on Windows. Some event logs need an elevated session;
    if a log cannot be read the script records that instead of failing.

    NOTE: authored and reviewed as part of this portfolio project; it
    has not been run against a production fleet. Test it on a lab
    machine before using it anywhere that matters.

.PARAMETER Services
    Windows service names that should be running.
    Default: Spooler, wuauserv, WinDefend.

.PARAMETER CriticalServices
    Subset of -Services treated as critical in scoring.

.PARAMETER EventLogHours
    How many hours of event log history to scan. Default: 24.

.PARAMETER OutputPath
    Where to write the JSON snapshot. Default: .\endpoint-health-windows.json

.EXAMPLE
    .\Get-EndpointHealth.ps1 -Services Spooler,wuauserv -OutputPath C:\Temp\health.json

.EXAMPLE
    .\Get-EndpointHealth.ps1 -EventLogHours 72
#>
[CmdletBinding()]
param(
    [string[]]$Services = @('Spooler', 'wuauserv', 'WinDefend'),
    [string[]]$CriticalServices = @('WinDefend'),
    [int]$EventLogHours = 24,
    [string]$OutputPath = '.\endpoint-health-windows.json'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# --- Disk: fixed local drives only (DriveType 3) ---------------------------
$disks = foreach ($drive in Get-CimInstance Win32_LogicalDisk -Filter 'DriveType=3') {
    $percentUsed = if ($drive.Size -gt 0) {
        [math]::Round((($drive.Size - $drive.FreeSpace) / $drive.Size) * 100, 1)
    } else { $null }
    [ordered]@{
        path         = $drive.DeviceID
        status       = 'ok'
        total_bytes  = [int64]$drive.Size
        used_bytes   = [int64]($drive.Size - $drive.FreeSpace)
        free_bytes   = [int64]$drive.FreeSpace
        percent_used = $percentUsed
    }
}

# --- CPU / memory ----------------------------------------------------------
$os = Get-CimInstance Win32_OperatingSystem
$totalMemory = [int64]$os.TotalVisibleMemorySize * 1KB
$freeMemory  = [int64]$os.FreePhysicalMemory * 1KB
$memory = [ordered]@{
    status          = 'ok'
    total_bytes     = $totalMemory
    used_bytes      = $totalMemory - $freeMemory
    available_bytes = $freeMemory
    percent_used    = [math]::Round((($totalMemory - $freeMemory) / $totalMemory) * 100, 1)
    source          = 'Win32_OperatingSystem'
}

# LoadPercentage is a point-in-time figure; treat it as a rough signal.
$cpuLoad = (Get-CimInstance Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average
$cpu = [ordered]@{
    status       = 'ok'
    percent_used = [math]::Round([double]$cpuLoad, 1)
    cpu_count    = [Environment]::ProcessorCount
    load_average = $null
    source       = 'Win32_Processor.LoadPercentage'
}

# --- Services --------------------------------------------------------------
$serviceResults = foreach ($name in $Services) {
    $service = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($null -eq $service) {
        $status = 'unknown'; $detail = 'Service not found on this machine.'
    } elseif ($service.Status -eq 'Running') {
        $status = 'ok'; $detail = 'Running.'
    } else {
        $status = 'down'; $detail = "Service status: $($service.Status)."
    }
    [ordered]@{
        name     = $name
        kind     = 'service'
        critical = ($CriticalServices -contains $name)
        status   = $status
        detail   = $detail
    }
}

# --- Event log errors (Critical = 1, Error = 2) ----------------------------
$since = (Get-Date).AddHours(-$EventLogHours)
$events = @()
$logNotes = @()
foreach ($logName in @('System', 'Application')) {
    try {
        $events += Get-WinEvent -FilterHashtable @{
            LogName   = $logName
            Level     = 1, 2
            StartTime = $since
        } -ErrorAction Stop
    } catch {
        # "No events found" and "access denied" both land here; record
        # which one it was instead of silently reporting zero errors.
        if ($_.Exception.Message -match 'No events were found') {
            $logNotes += "$logName`: no Critical/Error events in the last $EventLogHours hour(s)."
        } else {
            $logNotes += "$logName`: could not be read ($($_.Exception.Message)). Try an elevated session."
        }
    }
}
$recentErrors = $events | Sort-Object TimeCreated | Select-Object -Last 5 | ForEach-Object {
    $firstLine = ($_.Message -split "`r?`n")[0]
    "$($_.TimeCreated.ToString('yyyy-MM-dd HH:mm:ss')) $($_.LevelDisplayName) [$($_.ProviderName)] $firstLine"
}
$log = [ordered]@{
    path          = 'Windows Event Log (System, Application)'
    status        = 'ok'
    error_count   = @($events).Count
    warning_count = $null
    recent_errors = @($recentErrors)
    detail        = (@($events).Count.ToString() + " Critical/Error event(s) in the last $EventLogHours hour(s). " + ($logNotes -join ' ')).Trim()
}

# --- Assemble + export -----------------------------------------------------
$snapshot = [ordered]@{
    mode         = 'live'
    hostname     = $env:COMPUTERNAME
    platform     = $os.Caption
    generated_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ')
    disk         = @($disks)
    cpu          = $cpu
    memory       = $memory
    processes    = @()
    services     = @($serviceResults)
    network      = @()
    log          = $log
}

$snapshot | ConvertTo-Json -Depth 6 | Set-Content -Path $OutputPath -Encoding UTF8
Write-Host "Wrote $OutputPath for $($env:COMPUTERNAME): $(@($events).Count) recent Critical/Error event(s)."
$snapshot
