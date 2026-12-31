[CmdletBinding()]
param(
    [string]$Server,
    [string]$LegacyStateDirectory,
    [string]$RepositoryPath,
    [string]$TargetConfigPath = (Join-Path $PSScriptRoot "target.json")
)

$ErrorActionPreference = "Stop"
$target = $null
if (-not $PSBoundParameters.ContainsKey("Server") -or
    -not $PSBoundParameters.ContainsKey("LegacyStateDirectory")) {
    Import-Module (Join-Path $PSScriptRoot "pixstar-target.psm1") -Force
    $target = Get-PixstarTarget -Path $TargetConfigPath
    if (-not $PSBoundParameters.ContainsKey("Server")) {
        $Server = $target.Server
    }
    if (-not $PSBoundParameters.ContainsKey("LegacyStateDirectory") -and
        $null -ne $target.PSObject.Properties["LegacyStateDirectory"]) {
        $LegacyStateDirectory = $target.LegacyStateDirectory
    }
}
if ([string]::IsNullOrWhiteSpace($Server)) {
    throw "A valid SSH server is required."
}
$repoRoot = if ($RepositoryPath) {
    (Resolve-Path -LiteralPath $RepositoryPath).Path
} else {
    (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$configPath = Join-Path $repoRoot "config.yaml"
$pythonPath = Join-Path $repoRoot ".venv\Scripts\python.exe"
foreach ($required in @(
        $configPath,
        (Join-Path $repoRoot "pyproject.toml"),
        (Join-Path $repoRoot "README.md"),
        (Join-Path $repoRoot "src\pixstar_uploader"),
        (Join-Path $repoRoot "deploy\install.sh"),
        (Join-Path $repoRoot "deploy\pixstar-uploader-deploy.sh"),
        (Join-Path $repoRoot "deploy\deploy_archive.py"),
        (Join-Path $repoRoot "deploy\render_service.py"),
        (Join-Path $repoRoot "deploy\migrate_state.py"),
        (Join-Path $repoRoot "deploy\pixstar-uploader.service"),
        $pythonPath
    )) {
    if (-not (Test-Path -LiteralPath $required)) {
        throw "Required installation file was not found: $required"
    }
}
foreach ($commandName in @("ssh.exe", "scp.exe", "tar.exe")) {
    if (-not (Get-Command $commandName -ErrorAction SilentlyContinue)) {
        throw "Required command not found: $commandName"
    }
}

& $pythonPath (Join-Path $repoRoot "deploy\render_service.py") `
    --template (Join-Path $repoRoot "deploy\pixstar-uploader.service") `
    --config $configPath `
    --validate-only
if ($LASTEXITCODE -ne 0) {
    throw "The local configuration is invalid. Correct it before installation."
}

Write-Host "Review the application configuration before installing on ${Server}:"
Get-Content -LiteralPath $configPath | Write-Host
if ((Read-Host "Type YES to confirm configuration and first service startup") `
        -cne "YES") {
    throw "Installation cancelled: configuration confirmation was not given."
}

$sshOptions = @(
    "-o", "BatchMode=yes",
    "-o", "StrictHostKeyChecking=yes",
    "-o", "ConnectTimeout=15",
    "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=3"
)
$remotePreflight = @(
    "test -r /etc/os-release && . /etc/os-release &&"
    'test "$ID" = ubuntu &&'
    'case "$VERSION_ID" in'
    "22.04|24.04|26.04) ;;"
    "*) exit 31 ;;"
    "esac && command -v sudo >/dev/null"
) -join " "
& ssh.exe @sshOptions -n -T $Server $remotePreflight
if ($LASTEXITCODE -ne 0) {
    throw "SSH/Ubuntu preflight failed; verify the target, trusted host key, sudo, and Ubuntu 22.04, 24.04, or 26.04."
}

$id = [guid]::NewGuid().ToString("N")
$stageDir = Join-Path $env:TEMP "pixstar-uploader-install-$id"
$archivePath = "$stageDir.tar.gz"
$remoteStage = "/tmp/pixstar-uploader-install-$id"
$remoteCreated = $false
try {
    New-Item -ItemType Directory -Path $stageDir -Force | Out-Null
    Copy-Item $configPath $stageDir
    Copy-Item (Join-Path $repoRoot "pyproject.toml") $stageDir
    Copy-Item (Join-Path $repoRoot "README.md") $stageDir
    New-Item -ItemType Directory -Path (Join-Path $stageDir "src") |
        Out-Null
    Copy-Item (Join-Path $repoRoot "src\pixstar_uploader") `
        (Join-Path $stageDir "src") -Recurse
    New-Item -ItemType Directory -Path (Join-Path $stageDir "deploy") |
        Out-Null
    foreach ($name in @(
            "install.sh",
            "pixstar-uploader-deploy.sh",
            "deploy_archive.py",
            "render_service.py",
            "migrate_state.py",
            "pixstar-uploader.service"
        )) {
        Copy-Item (Join-Path $repoRoot "deploy\$name") `
            (Join-Path $stageDir "deploy")
    }
    Get-ChildItem -Path (Join-Path $stageDir "src") -Directory `
        -Filter "__pycache__" -Recurse |
        Sort-Object { $_.FullName.Length } -Descending |
        Remove-Item -Recurse -Force
    Get-ChildItem -Path (Join-Path $stageDir "src") -File -Filter "*.pyc" -Recurse |
        Remove-Item -Force

    & $pythonPath (Join-Path $repoRoot "deploy\render_service.py") `
        --template (Join-Path $repoRoot "deploy\pixstar-uploader.service") `
        --config $configPath `
        --service-output (Join-Path $stageDir "pixstar-uploader.service") `
        --metadata-output (Join-Path $stageDir "deployment.json")
    if ($LASTEXITCODE -ne 0) {
        throw "Could not validate and render the application configuration."
    }
    & tar.exe -czf $archivePath -C $stageDir .
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create installation archive."
    }

    & ssh.exe @sshOptions -n -T $Server `
        "umask 077; mkdir -m 700 -- '$remoteStage'"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the private remote staging directory."
    }
    $remoteCreated = $true
    & scp.exe @sshOptions $archivePath "${Server}:$remoteStage/source.tar.gz"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not upload the installation archive."
    }
    $legacyEnvironment = ""
    if (-not [string]::IsNullOrWhiteSpace($LegacyStateDirectory)) {
        $legacyArgument = "'" + $LegacyStateDirectory.Replace("'", "'\''") + "'"
        $legacyEnvironment = "env PIXSTAR_LEGACY_STATE_DIR=$legacyArgument "
    }
    $remoteInstallCommand = (
        "tar -xzf '$remoteStage/source.tar.gz' -C '$remoteStage' && " +
        "sudo ${legacyEnvironment}bash '$remoteStage/deploy/install.sh'"
    )
    Write-Host "Installing or repairing pixstar-uploader on $Server..."
    & ssh.exe @sshOptions -tt $Server $remoteInstallCommand
    if ($LASTEXITCODE -ne 0) {
        throw "Remote installation failed (exit code $LASTEXITCODE)."
    }
    Write-Output "Installation or repair completed on $Server."
}
finally {
    Remove-Item -Path $stageDir, $archivePath -Recurse -Force `
        -ErrorAction SilentlyContinue
    if ($remoteCreated) {
        & ssh.exe @sshOptions -n -T $Server `
            "rm -rf -- '$remoteStage'" 2>$null | Out-Null
    }
}
