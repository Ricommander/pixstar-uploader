[CmdletBinding()]
param(
    [string]$Server = "fritzleserver"
)

$ErrorActionPreference = "Stop"

$configPath = Join-Path $PSScriptRoot "..\config.yaml"
if (-not (Test-Path -LiteralPath $configPath -PathType Leaf)) {
    throw "Local config.yaml was not found at $configPath."
}
$configPath = (Resolve-Path -LiteralPath $configPath).Path
$projectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "Checking pixstar-uploader installation on $Server ..."
$preflightCommand = "sudo bash -c 'if ! systemctl cat pixstar-uploader.service >/dev/null 2>&1; then echo SERVICE_MISSING; exit 10; fi; if [[ ! -d /opt/pixstar-uploader || ! -x /opt/pixstar-uploader/.venv/bin/pip || ! -x /opt/pixstar-uploader/.venv/bin/pixstar-uploader ]]; then echo INSTALL_MISSING; exit 11; fi'"
& ssh -tt $Server $preflightCommand
$preflightExitCode = $LASTEXITCODE
if ($preflightExitCode -eq 10) {
    throw "pixstar-uploader.service is not installed on $Server. No files were uploaded and no service was stopped; this updater only updates an existing installation."
}
if ($preflightExitCode -eq 11) {
    throw "The application or virtual environment is missing on $Server. No files were uploaded and no service was stopped; install pixstar-uploader before running this updater."
}
if ($preflightExitCode -ne 0) {
    throw "Could not verify the installation on $Server (SSH exit code $preflightExitCode). No files were uploaded and no service was stopped."
}

$sourceArchive = Join-Path $env:TEMP "pixstar-uploader-source-$([guid]::NewGuid().ToString('N')).zip"
$remoteConfigStage = "/tmp/pixstar-uploader-config-$([guid]::NewGuid().ToString('N')).yaml"
$remoteSourceStage = "/tmp/pixstar-uploader-source-$([guid]::NewGuid().ToString('N')).zip"

Compress-Archive -LiteralPath @(
    (Join-Path $projectRoot "src"),
    (Join-Path $projectRoot "pyproject.toml"),
    (Join-Path $projectRoot "README.md")
) -DestinationPath $sourceArchive -CompressionLevel Optimal

$remoteScript = @'
set -Eeuo pipefail

APP_DIR=/opt/pixstar-uploader
SERVICE=pixstar-uploader.service
CONFIG_STAGE=__CONFIG_STAGE__
SOURCE_STAGE=__SOURCE_STAGE__
CONFIG_DEST=/etc/pixstar-uploader/config.yaml
CONFIG_NEW="${CONFIG_DEST}.new"
CONFIG_BACKUP=""
CONFIG_REPLACED=0
SOURCE_DIR="/tmp/pixstar-uploader-source-extract-__RUN_ID__"
SOURCE_BACKUP="${APP_DIR}.backup.$(date +%Y%m%d%H%M%S)"
SOURCE_REPLACED=0
service_stopped=0

restart_after_error() {
    result=$?
    if (( result != 0 )); then
        if (( SOURCE_REPLACED )); then
            for path in src pyproject.toml README.md; do
                rm -rf -- "$APP_DIR/$path"
                if [[ -e "$SOURCE_BACKUP/$path" ]]; then
                    mv "$SOURCE_BACKUP/$path" "$APP_DIR/$path" || true
                fi
            done
            rmdir "$SOURCE_BACKUP" 2>/dev/null || true
            echo "Restored the previous application files." >&2
        fi
        if (( CONFIG_REPLACED )); then
            if [[ -n "$CONFIG_BACKUP" && -f "$CONFIG_BACKUP" ]]; then
                if cp -a "$CONFIG_BACKUP" "${CONFIG_DEST}.restore" && \
                    mv -f "${CONFIG_DEST}.restore" "$CONFIG_DEST"; then
                    echo "Restored the previous server configuration." >&2
                else
                    echo "Could not restore the previous server configuration." >&2
                fi
            else
                rm -f "$CONFIG_DEST" || true
            fi
        fi
        if (( service_stopped )); then
            echo "Update failed; attempting to start the service again." >&2
            systemctl start "$SERVICE" || true
        fi
    fi
    rm -f "$CONFIG_STAGE" "$CONFIG_NEW" "$SOURCE_STAGE" || true
    rm -rf "$SOURCE_DIR" || true
}
trap restart_after_error EXIT

if [[ ! -f "$CONFIG_STAGE" || ! -f "$SOURCE_STAGE" ]]; then
    echo "Uploaded config.yaml or source archive is missing on the server." >&2
    exit 1
fi
if [[ ! -d "$APP_DIR" ]]; then
    echo "Application directory $APP_DIR does not exist." >&2
    exit 1
fi
APP_USER=$(stat -c '%U' "$APP_DIR")
if [[ ! -x "$APP_DIR/.venv/bin/pip" || ! -x "$APP_DIR/.venv/bin/pixstar-uploader" ]]; then
    echo "The virtual environment or pixstar-uploader executable is missing under $APP_DIR/.venv." >&2
    exit 1
fi
if [[ -e /opt/filemind && "$APP_DIR" -ef /opt/filemind ]]; then
    echo "Aborting: the Pix-Star target resolves to /opt/filemind." >&2
    exit 1
fi
if ! systemctl cat "$SERVICE" >/dev/null 2>&1; then
    echo "The systemd service $SERVICE is not installed." >&2
    exit 1
fi

echo "Stopping $SERVICE ..."
service_stopped=1
systemctl stop "$SERVICE"

echo "Staging application files from the local workspace ..."
"$APP_DIR/.venv/bin/python" -m zipfile -e "$SOURCE_STAGE" "$SOURCE_DIR"
if [[ ! -d "$SOURCE_DIR/src/pixstar_uploader" || \
    ! -f "$SOURCE_DIR/pyproject.toml" || ! -f "$SOURCE_DIR/README.md" ]]; then
    echo "The uploaded source archive is incomplete." >&2
    exit 1
fi
mkdir -p "$SOURCE_BACKUP"
for path in src pyproject.toml README.md; do
    if [[ -e "$APP_DIR/$path" ]]; then
        cp -a "$APP_DIR/$path" "$SOURCE_BACKUP/$path"
    fi
done
SOURCE_REPLACED=1
for path in src pyproject.toml README.md; do
    if [[ -e "$APP_DIR/$path" ]]; then
        rm -rf -- "$APP_DIR/$path"
    fi
    mv "$SOURCE_DIR/$path" "$APP_DIR/$path"
done
chown -R "$APP_USER" "$APP_DIR/src" "$APP_DIR/pyproject.toml" "$APP_DIR/README.md"

echo "Installing the application from the local workspace ..."
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pip" install --upgrade --force-reinstall -e "$APP_DIR"
sudo -u "$APP_USER" "$APP_DIR/.venv/bin/pixstar-uploader" --help >/dev/null

SERVICE_GROUP=$(systemctl show -p Group --value "$SERVICE")
if [[ -z "$SERVICE_GROUP" ]]; then
    SERVICE_USER=$(systemctl show -p User --value "$SERVICE")
    if [[ -n "$SERVICE_USER" ]]; then
        SERVICE_GROUP=$(id -gn "$SERVICE_USER")
    else
        SERVICE_GROUP=root
    fi
fi
if ! getent group "$SERVICE_GROUP" >/dev/null; then
    echo "The service group $SERVICE_GROUP does not exist." >&2
    exit 1
fi

echo "Installing the uploaded configuration ..."
if [[ ! -d "$(dirname "$CONFIG_DEST")" ]]; then
    install -d -o root -g root -m 755 "$(dirname "$CONFIG_DEST")"
fi
if [[ -f "$CONFIG_DEST" ]]; then
    CONFIG_BACKUP="${CONFIG_DEST}.backup.$(date +%Y%m%d%H%M%S)"
    cp -a "$CONFIG_DEST" "$CONFIG_BACKUP"
fi
install -o root -g "$SERVICE_GROUP" -m 640 "$CONFIG_STAGE" "$CONFIG_NEW"
mv -f "$CONFIG_NEW" "$CONFIG_DEST"
CONFIG_REPLACED=1

echo "Starting $SERVICE ..."
systemctl start "$SERVICE"
for attempt in {1..30}; do
    if systemctl is-active --quiet "$SERVICE"; then
        break
    fi
    sleep 1
done

if ! systemctl is-active --quiet "$SERVICE"; then
    echo "$SERVICE did not become active after the update." >&2
    journalctl -u "$SERVICE" -n 30 --no-pager >&2 || true
    exit 1
fi

service_stopped=0
CONFIG_REPLACED=0
SOURCE_REPLACED=0
echo "Update succeeded. Application files were deployed from the local workspace."
'@

$remoteScript = $remoteScript.Replace("__CONFIG_STAGE__", $remoteConfigStage)
$remoteScript = $remoteScript.Replace("__SOURCE_STAGE__", $remoteSourceStage)
$remoteScript = $remoteScript.Replace("__RUN_ID__", [guid]::NewGuid().ToString('N'))
$remoteScript = $remoteScript -replace "`r`n", "`n"
$encodedScript = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($remoteScript))
$remoteCommand = "printf '%s' '$encodedScript' | base64 -d | sudo bash"

Write-Host "Updating pixstar-uploader on $Server ..."
$stageUploaded = $false
try {
    $remoteArchiveName = [IO.Path]::GetFileName($sourceArchive)
    $remoteArchiveTmp = "/tmp/$remoteArchiveName"
    $stageUploaded = $true
    & scp -- $sourceArchive "${Server}:$remoteArchiveTmp"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not upload local source files to $Server (SCP exit code $LASTEXITCODE)."
    }

    & scp -- $configPath "${Server}:$remoteConfigStage"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not upload local config.yaml to $Server (SCP exit code $LASTEXITCODE)."
    }

    & ssh $Server "mv -- '$remoteArchiveTmp' '$remoteSourceStage' && chmod 600 -- '$remoteConfigStage' '$remoteSourceStage'"
    if ($LASTEXITCODE -ne 0) {
        throw "Could not secure the staged update files on $Server (SSH exit code $LASTEXITCODE)."
    }

    & ssh -tt $Server $remoteCommand
    if ($LASTEXITCODE -ne 0) {
        throw "Server update on $Server failed (SSH exit code $LASTEXITCODE)."
    }
}
finally {
    if ($stageUploaded) {
        try {
            & ssh $Server "rm -f -- '$remoteConfigStage' '$remoteSourceStage' '$remoteArchiveTmp'" 2>$null | Out-Null
        }
        catch {
        }
    }
    Remove-Item -LiteralPath $sourceArchive -ErrorAction SilentlyContinue
}
