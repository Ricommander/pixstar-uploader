[CmdletBinding()]
param(
    [string]$Server = "fritzleserver",
    [string]$Since = "24 hours ago",
    [ValidateRange(1, 100000)]
    [int]$Lines = 2000,
    [string]$OutputDirectory
)

$ErrorActionPreference = "Stop"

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
    $OutputDirectory = Join-Path (Get-Location).Path "pixstar-uploader-logs-$timestamp"
}
$OutputDirectory = [IO.Path]::GetFullPath($OutputDirectory)
$remoteArchive = "/tmp/pixstar-uploader-logs-$([guid]::NewGuid().ToString('N')).tar.gz"
$localArchive = Join-Path $env:TEMP ([guid]::NewGuid().ToString("N") + ".tar.gz")
$remoteArchivePrepared = $false

$sinceBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($Since))
$remoteScript = @'
set -euo pipefail
since=$(printf '%s' '__SINCE_BASE64__' | base64 -d)
lines=__LINES__
archive=__REMOTE_ARCHIVE__
work_dir=$(mktemp -d /tmp/pixstar-uploader-logs.XXXXXX)
trap 'rm -rf "$work_dir"' EXIT

sudo journalctl -u pixstar-uploader.service --since "$since" -n "$lines" \
    --no-pager --output=short-iso-precise > "$work_dir/pixstar-uploader-journal.log"
sudo systemctl status pixstar-uploader.service --no-pager \
    > "$work_dir/pixstar-uploader-status.txt" 2>&1 || true

tar -czf "$archive" -C "$work_dir" -- \
    pixstar-uploader-journal.log pixstar-uploader-status.txt
chmod 0644 "$archive"
printf 'Created Pix-Star service log archive.\n'
'@
$remoteScript = $remoteScript.Replace("__SINCE_BASE64__", $sinceBase64)
$remoteScript = $remoteScript.Replace("__LINES__", [string]$Lines)
$remoteScript = $remoteScript.Replace("__REMOTE_ARCHIVE__", $remoteArchive)
$remoteScript = $remoteScript -replace "`r`n?", "`n"
$encodedScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remoteScript))
$remoteCommand = "sudo -v && printf '%s' '$encodedScript' | base64 -d | bash"

Write-Host "Preparing Pix-Star service logs on $Server ..."
try {
    & ssh.exe -tt $Server $remoteCommand
    if ($LASTEXITCODE -ne 0) {
        throw "Could not prepare remote logs (SSH exit code $LASTEXITCODE)."
    }
    $remoteArchivePrepared = $true

    & scp.exe "${Server}:$remoteArchive" $localArchive
    if ($LASTEXITCODE -ne 0) {
        throw "SCP download failed (exit code $LASTEXITCODE)."
    }

    New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
    & tar.exe -xzf $localArchive -C $OutputDirectory
    if ($LASTEXITCODE -ne 0) {
        throw "Could not extract downloaded logs (exit code $LASTEXITCODE)."
    }

    Get-ChildItem -Path $OutputDirectory -File |
        Where-Object {
            $_.Name -in @("pixstar-uploader-journal.log", "pixstar-uploader-status.txt")
        } |
        Select-Object -ExpandProperty FullName
}
finally {
    Remove-Item -Path $localArchive -Force -ErrorAction SilentlyContinue
    if ($remoteArchivePrepared) {
        & ssh.exe $Server "rm -f -- '$remoteArchive'" 2>$null | Out-Null
    }
}
