[CmdletBinding()]
param(
    [string]$TaskName = "pixstar-uploader daily audit",
    [datetime]$DailyAt = (Get-Date -Hour 2 -Minute 0 -Second 0),
    [string]$RepositoryPath,
    [string]$CopilotCommand,
    [switch]$EnableDeploy,
    [switch]$UseSudoForLogs
)

$ErrorActionPreference = "Stop"
$repoRoot = if ($RepositoryPath) {
    (Resolve-Path -LiteralPath $RepositoryPath).Path
} else {
    (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$git = Get-Command git.exe -ErrorAction Stop
$status = & $git.Source -C $repoRoot status --porcelain 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "Could not verify repository status: $status"
}
if ($status) {
    throw "Commit the reviewed repository changes before registering the audit task."
}
if (-not (Test-Path -LiteralPath (Join-Path $repoRoot "config.yaml") `
        -PathType Leaf)) {
    throw "Local config.yaml is required for the audit workflow."
}

$automationRoot = Join-Path $env:LOCALAPPDATA "pixstar-uploader\daily-audit"
$runnerPath = Join-Path $PSScriptRoot "run-daily-audit.ps1"
$pwshPath = Join-Path $PSHOME "pwsh.exe"
if (-not (Test-Path -LiteralPath $pwshPath -PathType Leaf)) {
    throw "Current PowerShell executable not found: $pwshPath"
}
if (-not $CopilotCommand) {
    $installed = Join-Path $env:LOCALAPPDATA `
        "Programs\CopilotCLI\copilot.exe"
    $CopilotCommand = if (Test-Path -LiteralPath $installed -PathType Leaf) {
        $installed
    } else {
        "copilot"
    }
}
if ($EnableDeploy) {
    & (Join-Path $PSScriptRoot "update-server.ps1") `
        -RepositoryPath $repoRoot -CheckOnly
    if ($LASTEXITCODE -ne 0) {
        throw "Remote deploy wrapper preflight failed; task not registered."
    }
}

$arguments = @(
    "-NoLogo",
    "-NoProfile",
    "-NonInteractive",
    "-File",
    ('"{0}"' -f $runnerPath),
    "-AllowLogUpload",
    "-AutomationRoot",
    ('"{0}"' -f $automationRoot),
    "-CopilotCommand",
    ('"{0}"' -f $CopilotCommand)
)
if ($EnableDeploy) {
    $arguments += "-EnableDeploy"
}
if ($UseSudoForLogs) {
    $arguments += "-UseSudoForLogs"
}

$action = New-ScheduledTaskAction -Execute $pwshPath `
    -Argument ($arguments -join " ") -WorkingDirectory $repoRoot
$trigger = New-ScheduledTaskTrigger -Daily -At $DailyAt
$settings = New-ScheduledTaskSettingsSet `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 4)
$identity = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $identity `
    -LogonType Interactive -RunLevel Limited
Register-ScheduledTask -TaskName $TaskName -Action $action `
    -Trigger $trigger -Settings $settings -Principal $principal `
    -Description "Daily pixstar-uploader log audit and tested repair" `
    -Force | Out-Null

Write-Output "Registered '$TaskName' daily at $($DailyAt.ToString('HH:mm')) for $identity. Registering this task is explicit consent for redacted log transfer to Copilot."
