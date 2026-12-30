[CmdletBinding()]
param(
    [string]$Server = "fritzleserver"
)

$ErrorActionPreference = "Stop"

$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$configPath = Join-Path $projectRoot "config.yaml"
$servicePath = Join-Path $PSScriptRoot "pixstar-uploader.service"
$pythonPath = Join-Path $projectRoot ".venv\Scripts\python.exe"

foreach ($requiredPath in @($configPath, $servicePath, $pythonPath)) {
    if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Required local file was not found: $requiredPath"
    }
}

$settingsJson = & $pythonPath -c 'import json,sys,yaml; c=yaml.safe_load(open(sys.argv[1], encoding="utf-8")); print(json.dumps({"roots":c["input"]["roots"], "state_dir":c["state_dir"]}))' $configPath
if ($LASTEXITCODE -ne 0) {
    throw "Could not read input and state paths from local config.yaml."
}
$settings = ($settingsJson -join "`n") | ConvertFrom-Json
if ($settings.state_dir -ne "/media/storage_media/other/pixstar-state" -or
    @($settings.roots).Count -ne 1 -or
    $settings.roots[0] -ne "/media/storage_media") {
    throw "The current systemd unit expects input root /media/storage_media and state_dir /media/storage_media/other/pixstar-state. Adjust deploy/pixstar-uploader.service for config.yaml before installing."
}

Write-Host "Checking first-install prerequisites on $Server ..."
& ssh $Server "systemctl cat pixstar-uploader.service >/dev/null 2>&1"
if ($LASTEXITCODE -eq 0) {
    throw "pixstar-uploader.service already exists on $Server; use deploy/update-server.ps1 instead."
}

$targetCheck = "test ! -e /opt/pixstar-uploader && test ! -e /etc/pixstar-uploader && test ! -e /etc/systemd/system/pixstar-uploader.service"
& ssh $Server $targetCheck
if ($LASTEXITCODE -ne 0) {
    throw "Pix-Star install paths already exist on $Server. Inspect them before installing; no files were uploaded."
}

$sourceArchive = Join-Path $env:TEMP "pixstar-uploader-source-$([guid]::NewGuid().ToString('N')).zip"
$remoteSourceStage = "/tmp/pixstar-uploader-source-$([guid]::NewGuid().ToString('N')).zip"
$remoteConfigStage = "/tmp/pixstar-uploader-config-$([guid]::NewGuid().ToString('N')).yaml"
$remoteUnitStage = "/tmp/pixstar-uploader-unit-$([guid]::NewGuid().ToString('N')).service"
$remoteExtractDir = "/tmp/pixstar-uploader-install-$([guid]::NewGuid().ToString('N'))"
$remoteArchiveName = [IO.Path]::GetFileName($sourceArchive)
$remoteConfigName = [IO.Path]::GetFileName($configPath)
$remoteUnitName = [IO.Path]::GetFileName($servicePath)

Compress-Archive -LiteralPath @(
    (Join-Path $projectRoot "src"),
    (Join-Path $projectRoot "pyproject.toml"),
    (Join-Path $projectRoot "README.md")
) -DestinationPath $sourceArchive -CompressionLevel Optimal

$remoteScript = @'
set -Eeuo pipefail

APP_DIR=/opt/pixstar-uploader
SERVICE=pixstar-uploader.service
CONFIG_DIR=/etc/pixstar-uploader
CONFIG_DEST="$CONFIG_DIR/config.yaml"
SECRETS_DEST="$CONFIG_DIR/secrets.env"
STATE_DIR=/media/storage_media/other/pixstar-state
SOURCE_STAGE=__SOURCE_STAGE__
CONFIG_STAGE=__CONFIG_STAGE__
UNIT_STAGE=__UNIT_STAGE__
EXTRACT_DIR=__EXTRACT_DIR__
UNIT_DEST=/etc/systemd/system/pixstar-uploader.service
install_started=0
install_complete=0

finish_install() {
    result=$?
    if (( result != 0 && install_started && ! install_complete )); then
        systemctl disable --now "$SERVICE" >/dev/null 2>&1 || true
        rm -f "$UNIT_DEST"
        rm -rf "$APP_DIR" "$CONFIG_DIR"
        systemctl daemon-reload >/dev/null 2>&1 || true
        echo "First installation failed; application and configuration files were removed." >&2
    fi
    rm -f "$SOURCE_STAGE" "$CONFIG_STAGE" "$UNIT_STAGE"
    rm -rf "$EXTRACT_DIR"
}
trap finish_install EXIT

if systemctl cat "$SERVICE" >/dev/null 2>&1; then
    echo "$SERVICE already exists; use deploy/update-server.ps1 instead." >&2
    exit 1
fi
if [[ -e "$APP_DIR" || -e "$CONFIG_DIR" || -e "$UNIT_DEST" ]]; then
    echo "A Pix-Star install path already exists; refusing to overwrite it." >&2
    exit 1
fi
if [[ -e /opt/filemind && "$APP_DIR" -ef /opt/filemind ]]; then
    echo "Aborting: the Pix-Star target resolves to /opt/filemind." >&2
    exit 1
fi
for staged_file in "$SOURCE_STAGE" "$CONFIG_STAGE" "$UNIT_STAGE"; do
    if [[ ! -f "$staged_file" ]]; then
        echo "Required uploaded file is missing: $staged_file" >&2
        exit 1
    fi
done
if ! command -v python3 >/dev/null 2>&1 || ! python3 -m venv --help >/dev/null 2>&1; then
    echo "Python 3 with the venv module is required on the server." >&2
    exit 1
fi

install_started=1
if ! getent group pixstar >/dev/null; then
    groupadd --system pixstar
fi
if ! id pixstar >/dev/null 2>&1; then
    useradd --system --gid pixstar --home-dir /var/lib/pixstar-uploader \
        --no-create-home --shell /usr/sbin/nologin pixstar
fi
if [[ "$(id -gn pixstar)" != pixstar ]]; then
    echo "The existing pixstar account does not use the pixstar primary group." >&2
    exit 1
fi

install -d -o pixstar -g pixstar -m 750 "$APP_DIR" "$STATE_DIR"
mkdir -p "$EXTRACT_DIR" "$CONFIG_DIR"
python3 -m zipfile -e "$SOURCE_STAGE" "$EXTRACT_DIR"
if [[ ! -d "$EXTRACT_DIR/src/pixstar_uploader" || \
    ! -f "$EXTRACT_DIR/pyproject.toml" || ! -f "$EXTRACT_DIR/README.md" ]]; then
    echo "The uploaded source archive is incomplete." >&2
    exit 1
fi
python3 -m venv "$APP_DIR/.venv"
cp -a "$EXTRACT_DIR/src" "$EXTRACT_DIR/pyproject.toml" "$EXTRACT_DIR/README.md" "$APP_DIR/"
chown -R pixstar:pixstar "$APP_DIR"
sudo -u pixstar "$APP_DIR/.venv/bin/pip" install --upgrade -e "$APP_DIR"
sudo -u pixstar "$APP_DIR/.venv/bin/pixstar-uploader" --help >/dev/null

install -o root -g pixstar -m 640 "$CONFIG_STAGE" "$CONFIG_DEST"
install -o root -g root -m 644 "$UNIT_STAGE" "$UNIT_DEST"
chown pixstar:pixstar "$STATE_DIR"
chmod 750 "$STATE_DIR"
if [[ ! -f "$SECRETS_DEST" ]]; then
    printf '%s\n' \
        '# Add PIXSTAR_USERNAME and PIXSTAR_PASSWORD, then save this file.' \
        > "$SECRETS_DEST"
fi
chown root:pixstar "$SECRETS_DEST"
chmod 640 "$SECRETS_DEST"
systemctl daemon-reload

if grep -Eq '^PIXSTAR_USERNAME=.+$' "$SECRETS_DEST" && \
    grep -Eq '^PIXSTAR_PASSWORD=.+$' "$SECRETS_DEST"; then
    systemctl enable --now "$SERVICE"
    for attempt in {1..30}; do
        if systemctl is-active --quiet "$SERVICE"; then
            break
        fi
        sleep 1
    done
    if ! systemctl is-active --quiet "$SERVICE"; then
        echo "$SERVICE did not become active after installation." >&2
        journalctl -u "$SERVICE" -n 30 --no-pager >&2 || true
        exit 1
    fi
    echo "First installation succeeded; $SERVICE is active."
else
    echo "Application and service unit installed; credentials are not configured yet."
    echo "On the server, edit the protected environment file and then start the service:"
    echo "  sudoedit /etc/pixstar-uploader/secrets.env"
    echo "  sudo systemctl enable --now pixstar-uploader.service"
fi
install_complete=1
'@

$remoteScript = $remoteScript.Replace("__SOURCE_STAGE__", $remoteSourceStage)
$remoteScript = $remoteScript.Replace("__CONFIG_STAGE__", $remoteConfigStage)
$remoteScript = $remoteScript.Replace("__UNIT_STAGE__", $remoteUnitStage)
$remoteScript = $remoteScript.Replace("__EXTRACT_DIR__", $remoteExtractDir)
$remoteScript = $remoteScript -replace "`r`n", "`n"
$encodedScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remoteScript))
$remoteCommand = "printf '%s' '$encodedScript' | base64 -d | sudo bash"

Write-Host "Installing pixstar-uploader on $Server ..."
$filesUploaded = $false
try {
    $filesUploaded = $true
    & scp -- $sourceArchive $configPath $servicePath "${Server}:/tmp/"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not upload installation files to $Server (SCP exit code $LASTEXITCODE)."
    }

    & ssh $Server "mv -- '/tmp/$remoteArchiveName' '$remoteSourceStage' && mv -- '/tmp/$remoteConfigName' '$remoteConfigStage' && mv -- '/tmp/$remoteUnitName' '$remoteUnitStage' && chmod 600 -- '$remoteSourceStage' '$remoteConfigStage' '$remoteUnitStage'"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not stage installation files on $Server (SSH exit code $LASTEXITCODE)."
    }

    & ssh -tt $Server $remoteCommand
    if ($LASTEXITCODE -ne 0) {
        throw "First installation on $Server failed (SSH exit code $LASTEXITCODE)."
    }
}
finally {
    if ($filesUploaded) {
        try {
            & ssh $Server "rm -f -- '$remoteSourceStage' '$remoteConfigStage' '$remoteUnitStage' '/tmp/$remoteArchiveName' '/tmp/$remoteConfigName' '/tmp/$remoteUnitName'" 2>$null | Out-Null
        }
        catch {
        }
    }
    Remove-Item -LiteralPath $sourceArchive -ErrorAction SilentlyContinue
}
