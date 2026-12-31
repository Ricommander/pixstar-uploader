[CmdletBinding()]
param(
    [string]$Server,
    [string]$RepositoryPath,
    [string]$PythonExecutable,
    [string]$TargetConfigPath = (Join-Path $PSScriptRoot "target.json"),
    [switch]$CheckOnly
)

$ErrorActionPreference = "Stop"

if (-not $PSBoundParameters.ContainsKey("Server")) {
    Import-Module (Join-Path $PSScriptRoot "pixstar-target.psm1") -Force
    $Server = (Get-PixstarTarget -Path $TargetConfigPath).Server
}
if ([string]::IsNullOrWhiteSpace($Server)) {
    throw "A valid SSH server is required."
}
foreach ($commandName in @("ssh.exe", "scp.exe", "tar.exe")) {
    if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) {
        throw "Required command not found: $commandName"
    }
}

$repoRoot = if ($RepositoryPath) {
    (Resolve-Path -LiteralPath $RepositoryPath).Path
} else {
    (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$sshOptions = @(
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=3"
)
$checkCommand = "sudo -n /usr/local/sbin/pixstar-uploader-deploy --check"
& ssh.exe @sshOptions -T $Server $checkCommand
if ($LASTEXITCODE -ne 0) {
    throw "The passwordless pixstar-uploader deploy wrapper is not installed or is unhealthy."
}
if ($CheckOnly) {
    Write-Output "Remote pixstar-uploader deploy wrapper is ready on $Server."
    return
}

$pythonPath = if ($PythonExecutable) {
    (Resolve-Path -LiteralPath $PythonExecutable).Path
} else {
    Join-Path $repoRoot ".venv\Scripts\python.exe"
}
foreach ($requiredPath in @(
        (Join-Path $repoRoot "config.yaml"),
        (Join-Path $repoRoot "pyproject.toml"),
        (Join-Path $repoRoot "README.md"),
        (Join-Path $repoRoot "src\pixstar_uploader"),
        (Join-Path $repoRoot "deploy\render_service.py"),
        (Join-Path $repoRoot "deploy\deploy_archive.py"),
        (Join-Path $repoRoot "deploy\pixstar-uploader.service"),
        $pythonPath
    )) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "Required deployment file was not found: $requiredPath"
    }
}

$releaseId = [guid]::NewGuid().ToString("N")
$stageDir = Join-Path $env:TEMP "pixstar-uploader-deploy-$releaseId"
$archivePath = "$stageDir.tar.gz"
$remoteArchive = "/tmp/pixstar-uploader-deploy-$releaseId.tar.gz"
$uploaded = $false
try {
    New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
    Copy-Item (Join-Path $repoRoot "config.yaml") $stageDir
    Copy-Item (Join-Path $repoRoot "pyproject.toml") $stageDir
    Copy-Item (Join-Path $repoRoot "README.md") $stageDir
    New-Item -ItemType Directory -Path (Join-Path $stageDir "src") |
        Out-Null
    Copy-Item (Join-Path $repoRoot "src\pixstar_uploader") `
        (Join-Path $stageDir "src") -Recurse
    Get-ChildItem -Path (Join-Path $stageDir "src") -Directory `
        -Filter "__pycache__" -Recurse |
        Sort-Object { $_.FullName.Length } -Descending |
        Remove-Item -Recurse -Force
    Get-ChildItem -Path (Join-Path $stageDir "src") -File -Filter "*.pyc" -Recurse |
        Remove-Item -Force

    & $pythonPath (Join-Path $repoRoot "deploy\render_service.py") `
        --template (Join-Path $repoRoot "deploy\pixstar-uploader.service") `
        --config (Join-Path $repoRoot "config.yaml") `
        --service-output (Join-Path $stageDir "pixstar-uploader.service") `
        --metadata-output (Join-Path $stageDir "deployment.json")
    if ($LASTEXITCODE -ne 0) {
        throw "Could not render the deployment service unit and metadata."
    }

    & tar.exe -czf $archivePath -C $stageDir `
        config.yaml pyproject.toml README.md deployment.json `
        pixstar-uploader.service src
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create deployment archive (exit code $LASTEXITCODE)."
    }
    $validationCode = @"
from pathlib import Path
import sys
sys.path.insert(0, r'$repoRoot')
from deploy.deploy_archive import inspect_archive
inspect_archive(Path(sys.argv[1]))
"@
    & $pythonPath -c $validationCode $archivePath
    if ($LASTEXITCODE -ne 0) {
        throw "The deployment archive failed local validation."
    }

    $uploaded = $true
    & scp.exe @sshOptions $archivePath "${Server}:$remoteArchive"
    if ($LASTEXITCODE -ne 0) {
        throw "SCP upload failed (exit code $LASTEXITCODE)."
    }
    & ssh.exe @sshOptions -T $Server `
        "umask 077; chmod 0600 -- '$remoteArchive' && printf '%s\n' '$releaseId' | sudo -n /usr/local/sbin/pixstar-uploader-deploy --deploy"
    if ($LASTEXITCODE -ne 0) {
        throw "Remote deployment failed (exit code $LASTEXITCODE)."
    }
    $uploaded = $false
    Write-Output "Deployed tested release $releaseId to $Server."
}
finally {
    Remove-Item -Path $stageDir, $archivePath -Recurse -Force `
        -ErrorAction SilentlyContinue
    if ($uploaded) {
        & ssh.exe @sshOptions -T $Server "rm -f -- '$remoteArchive'" 2>$null |
            Out-Null
    }
}
