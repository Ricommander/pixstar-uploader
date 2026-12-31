[CmdletBinding()]
param(
    [string]$Server,
    [string]$RemoteLogDirectory,
    [string]$OutputDirectory,
    [string]$Since = "24 hours ago",
    [ValidateRange(1, 100000)]
    [int]$Lines = 2000,
    [string]$TargetConfigPath = (Join-Path $PSScriptRoot "target.json"),
    [switch]$UseSudo
)

$ErrorActionPreference = "Stop"

if (-not $PSBoundParameters.ContainsKey("Server") -or
    -not $PSBoundParameters.ContainsKey("RemoteLogDirectory")) {
    Import-Module (Join-Path $PSScriptRoot "pixstar-target.psm1") -Force
    $target = Get-PixstarTarget -Path $TargetConfigPath
    if (-not $PSBoundParameters.ContainsKey("Server")) {
        $Server = $target.Server
    }
    if (-not $PSBoundParameters.ContainsKey("RemoteLogDirectory")) {
        $RemoteLogDirectory = $target.RemoteLogDirectory
    }
}
foreach ($commandName in @("ssh.exe", "scp.exe", "tar.exe")) {
    if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) {
        throw "Required command not found: $commandName"
    }
}
if ([string]::IsNullOrWhiteSpace($Since)) {
    throw "Since must contain a journalctl time expression."
}
if (-not $OutputDirectory) {
    $timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $OutputDirectory = Join-Path (Get-Location).Path `
        "pixstar-uploader-logs-$timestamp"
}
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)

function ConvertTo-ShellArgument([string]$Value) {
    return "'" + $Value.Replace("'", "'\''") + "'"
}

$remoteArchive = "/tmp/pixstar-uploader-logs-$([guid]::NewGuid().ToString('N')).tar.gz"
$localArchive = Join-Path $env:TEMP ("$([guid]::NewGuid().ToString('N')).tar.gz")
$remoteArchivePrepared = $false
$sshOptions = @(
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=3"
)
Import-Module (Join-Path $PSScriptRoot "pixstar-log-remote.psm1") -Force
$remoteScript = New-PixstarLogArchiveScript -UseSudo:$UseSudo

try {
    $remoteScript = $remoteScript -replace "`r`n?", "`n"
    $encodedScript = [Convert]::ToBase64String(
        [Text.Encoding]::UTF8.GetBytes($remoteScript)
    )
    $remoteCommand = @(
        "umask 077; printf '%s' $(ConvertTo-ShellArgument $encodedScript) | "
        "base64 -d | bash -s --"
        (ConvertTo-ShellArgument $RemoteLogDirectory)
        (ConvertTo-ShellArgument $Since)
        [string]$Lines
        (ConvertTo-ShellArgument $remoteArchive)
    ) -join " "
    Write-Host "Preparing Pix-Star service logs on $Server ..."
    $remoteArchivePrepared = $true
    & ssh.exe @sshOptions -T $Server $remoteCommand
    if ($LASTEXITCODE -ne 0) {
        throw "Could not prepare remote logs (SSH exit code $LASTEXITCODE)."
    }
    & scp.exe @sshOptions "${Server}:$remoteArchive" $localArchive
    if ($LASTEXITCODE -ne 0) {
        throw "SCP download failed (exit code $LASTEXITCODE)."
    }
    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
    & tar.exe -xzf $localArchive -C $OutputDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Could not extract downloaded logs (exit code $LASTEXITCODE)."
    }
    $applicationArchive = Join-Path $OutputDirectory "application-logs.tar.gz"
    if (Test-Path -LiteralPath $applicationArchive -PathType Leaf) {
        $applicationDirectory = Join-Path $OutputDirectory "application"
        New-Item -ItemType Directory -Path $applicationDirectory -Force | Out-Null
        & tar.exe -xzf $applicationArchive -C $applicationDirectory
        if ($LASTEXITCODE -ne 0) {
            throw "Could not extract downloaded application logs."
        }
        Remove-Item -LiteralPath $applicationArchive -Force
    }
    Get-ChildItem -Path $OutputDirectory -File -Recurse |
        Select-Object -ExpandProperty FullName
}
finally {
    Remove-Item -Path $localArchive -Force -ErrorAction SilentlyContinue
    if ($remoteArchivePrepared) {
        & ssh.exe @sshOptions -T $Server "rm -f -- '$remoteArchive'" 2>$null |
            Out-Null
    }
}
