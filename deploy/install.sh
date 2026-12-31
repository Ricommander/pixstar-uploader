#!/usr/bin/env bash
set -Eeuo pipefail
umask 022

readonly APP_DIR="/opt/pixstar-uploader"
readonly CONFIG_DIR="/etc/pixstar-uploader"
readonly CONFIG_PATH="$CONFIG_DIR/config.yaml"
readonly SECRETS_PATH="$CONFIG_DIR/secrets.env"
readonly SERVICE_NAME="pixstar-uploader"
readonly SERVICE_USER="pixstar"
readonly SERVICE_GROUP="pixstar"
readonly WRAPPER_PATH="/usr/local/sbin/pixstar-uploader-deploy"
readonly VALIDATOR_PATH="/usr/local/libexec/pixstar-uploader-deploy-archive.py"
readonly SUDOERS_PATH="/etc/sudoers.d/pixstar-uploader-deploy"
readonly UNIT_PATH="/etc/systemd/system/$SERVICE_NAME.service"
readonly SOURCE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
readonly RUN_ID="$(date -u +%Y%m%d%H%M%S)"
readonly BACKUP_DIR="/var/backups/pixstar-uploader-install/$RUN_ID"
readonly LEGACY_STATE_DIR="${PIXSTAR_LEGACY_STATE_DIR:-}"

fail() {
    printf 'pixstar-uploader install: %s\n' "$1" >&2
    exit 1
}

[[ $EUID -eq 0 ]] || fail "run with sudo from the SSH deployment account"
[[ -n "${SUDO_USER:-}" && "$SUDO_USER" != "root" ]] ||
    fail "SUDO_USER must be the non-root SSH deployment account"
[[ "$SUDO_USER" =~ ^[a-z_][a-z0-9_-]*[$]?$ ]] ||
    fail "unsupported SSH account name"
[[ -r /etc/os-release ]] || fail "could not identify the server operating system"
. /etc/os-release
[[ "$ID" == "ubuntu" ]] || fail "only Ubuntu is supported"
case "$VERSION_ID" in
    22.04|24.04|26.04) ;;
    *) fail "unsupported Ubuntu version $VERSION_ID; use 22.04, 24.04, or 26.04" ;;
esac

for required in \
    "$SOURCE_ROOT/config.yaml" \
    "$SOURCE_ROOT/pyproject.toml" \
    "$SOURCE_ROOT/README.md" \
    "$SOURCE_ROOT/pixstar-uploader.service" \
    "$SOURCE_ROOT/deployment.json" \
    "$SOURCE_ROOT/src/pixstar_uploader/__init__.py" \
    "$SOURCE_ROOT/deploy/pixstar-uploader-deploy.sh" \
    "$SOURCE_ROOT/deploy/deploy_archive.py" \
    "$SOURCE_ROOT/deploy/render_service.py" \
    "$SOURCE_ROOT/deploy/migrate_state.py" \
    "$SOURCE_ROOT/deploy/pixstar-uploader.service"; do
    [[ -f "$required" && ! -L "$required" ]] ||
        fail "installation source is incomplete: $required"
done

for command in systemctl visudo runuser getent; do
    command -v "$command" >/dev/null 2>&1 || fail "required command is missing: $command"
done
if ! command -v python3 >/dev/null 2>&1 ||
    ! python3 -m venv --help >/dev/null 2>&1; then
    command -v apt-get >/dev/null 2>&1 ||
        fail "Python 3 venv is missing and apt-get is unavailable"
    apt-get update
    apt-get install -y python3 python3-venv
fi

if ! getent group "$SERVICE_GROUP" >/dev/null; then
    groupadd --system "$SERVICE_GROUP"
fi
if ! id "$SERVICE_USER" >/dev/null 2>&1; then
    useradd --system --gid "$SERVICE_GROUP" \
        --home-dir /opt/pixstar-uploader --no-create-home \
        --shell /usr/sbin/nologin "$SERVICE_USER"
fi
[[ "$(id -gn "$SERVICE_USER")" == "$SERVICE_GROUP" ]] ||
    fail "existing $SERVICE_USER account does not use group $SERVICE_GROUP"
[[ ! -L "$APP_DIR" ]] || fail "$APP_DIR must not be a symlink"
[[ ! -L "$APP_DIR/.venv" ]] || fail "$APP_DIR/.venv must not be a symlink"
[[ ! -L "$CONFIG_DIR" ]] || fail "$CONFIG_DIR must not be a symlink"
[[ ! -L "$CONFIG_PATH" ]] || fail "$CONFIG_PATH must not be a symlink"
[[ ! -L "$SECRETS_PATH" ]] || fail "$SECRETS_PATH must not be a symlink"
if [[ -n "$LEGACY_STATE_DIR" && ( "$LEGACY_STATE_DIR" != /* || "$LEGACY_STATE_DIR" == "/" ) ]]; then
    fail "PIXSTAR_LEGACY_STATE_DIR must be a safe absolute Linux path"
fi

install -d -o root -g root -m 0755 "$APP_DIR" "$CONFIG_DIR"
install -d -o root -g root -m 0700 \
    "$(dirname "$BACKUP_DIR")" "$BACKUP_DIR"

if [[ -e "$BACKUP_DIR" && -n "$(find "$BACKUP_DIR" -mindepth 1 -print -quit)" ]]; then
    fail "installation backup directory is not empty"
fi
for path in src pyproject.toml README.md; do
    [[ ! -e "$APP_DIR/$path" ]] ||
        cp -a "$APP_DIR/$path" "$BACKUP_DIR/$path"
done
[[ ! -f "$CONFIG_PATH" ]] || cp -a "$CONFIG_PATH" "$BACKUP_DIR/config.yaml"
[[ ! -f "$UNIT_PATH" ]] || cp -a "$UNIT_PATH" "$BACKUP_DIR/pixstar-uploader.service"
for managed in "$WRAPPER_PATH" "$VALIDATOR_PATH" "$SUDOERS_PATH"; do
    if [[ -f "$managed" ]]; then
        backup_name="${managed//\//_}"
        cp -a "$managed" "$BACKUP_DIR/$backup_name"
    fi
done

service_was_active=0
if systemctl cat "$SERVICE_NAME" >/dev/null 2>&1; then
    if systemctl is-active --quiet "$SERVICE_NAME"; then
        service_was_active=1
        systemctl stop "$SERVICE_NAME"
    fi
fi

committed=0
config_created=0
secrets_created=0
unit_tmp="$APP_DIR/.pixstar-uploader.service.$RUN_ID"
metadata_tmp="$APP_DIR/.deployment.$RUN_ID.json"
migrated_config="$CONFIG_DIR/.config.migrated-$RUN_ID.yaml"
sudoers_tmp=""
rollback_install() {
    status=$?
    trap - EXIT
    if [[ "$status" -ne 0 && "$committed" -ne 1 ]]; then
        systemctl stop "$SERVICE_NAME" >/dev/null 2>&1 || true
        for path in src pyproject.toml README.md; do
            rm -rf -- "$APP_DIR/$path"
            [[ ! -e "$BACKUP_DIR/$path" ]] ||
                cp -a "$BACKUP_DIR/$path" "$APP_DIR/$path"
        done
        if [[ -f "$BACKUP_DIR/pyproject.toml" ]]; then
            "$APP_DIR/.venv/bin/python" -m pip install --force-reinstall \
                "$APP_DIR" >/dev/null 2>&1 || true
        fi
        if [[ -f "$BACKUP_DIR/config.yaml" ]]; then
            cp -a "$BACKUP_DIR/config.yaml" "$CONFIG_PATH" || true
        elif [[ "$config_created" -eq 1 ]]; then
            rm -f -- "$CONFIG_PATH" || true
        fi
        if [[ "$secrets_created" -eq 1 ]]; then
            rm -f -- "$SECRETS_PATH" || true
        fi
        if [[ -f "$BACKUP_DIR/pixstar-uploader.service" ]]; then
            cp -a "$BACKUP_DIR/pixstar-uploader.service" "$UNIT_PATH" || true
        else
            rm -f -- "$UNIT_PATH" || true
        fi
        for managed in "$WRAPPER_PATH" "$VALIDATOR_PATH" "$SUDOERS_PATH"; do
            backup_name="${managed//\//_}"
            if [[ -f "$BACKUP_DIR/$backup_name" ]]; then
                install -D -o root -g root \
                    -m "$(stat -c '%a' "$BACKUP_DIR/$backup_name")" \
                    "$BACKUP_DIR/$backup_name" "$managed" || true
            elif [[ -e "$managed" ]]; then
                rm -f -- "$managed" || true
            fi
        done
        systemctl daemon-reload >/dev/null 2>&1 || true
        if [[ "$service_was_active" -eq 1 ]]; then
            systemctl start "$SERVICE_NAME" >/dev/null 2>&1 || true
        fi
    fi
    rm -rf -- "$APP_DIR/.src.new-$RUN_ID"
    rm -f -- "$unit_tmp" "$metadata_tmp" "$migrated_config"
    [[ -z "$sudoers_tmp" ]] || rm -f -- "$sudoers_tmp"
    exit "$status"
}
trap rollback_install EXIT

rm -rf -- "$APP_DIR/.src.new-$RUN_ID"
cp -a "$SOURCE_ROOT/src" "$APP_DIR/.src.new-$RUN_ID"
rm -rf -- "$APP_DIR/src"
mv "$APP_DIR/.src.new-$RUN_ID" "$APP_DIR/src"
install -o root -g "$SERVICE_GROUP" -m 0640 \
    "$SOURCE_ROOT/pyproject.toml" "$APP_DIR/pyproject.toml"
install -o root -g "$SERVICE_GROUP" -m 0640 \
    "$SOURCE_ROOT/README.md" "$APP_DIR/README.md"
chown -R "root:$SERVICE_GROUP" "$APP_DIR/src"
find "$APP_DIR/src" -type d -exec chmod 0750 {} +
find "$APP_DIR/src" -type f -exec chmod 0640 {} +

if [[ ! -x "$APP_DIR/.venv/bin/python" ]]; then
    rm -rf -- "$APP_DIR/.venv"
    python3 -m venv "$APP_DIR/.venv"
fi
"$APP_DIR/.venv/bin/python" -m pip install \
    --upgrade --force-reinstall "$APP_DIR"
"$APP_DIR/.venv/bin/pixstar-uploader" --help >/dev/null

target_state_dir="$(
    "$APP_DIR/.venv/bin/python" \
        "$SOURCE_ROOT/deploy/migrate_state.py" \
        read-config-state "$SOURCE_ROOT/config.yaml"
)"
if [[ ! -f "$CONFIG_PATH" ]]; then
    config_created=1
    install -o root -g "$SERVICE_GROUP" -m 0640 \
        "$SOURCE_ROOT/config.yaml" "$CONFIG_PATH"
elif [[ -n "$LEGACY_STATE_DIR" ]]; then
    active_state_dir="$(
        "$APP_DIR/.venv/bin/python" \
            "$SOURCE_ROOT/deploy/migrate_state.py" \
            read-config-state "$CONFIG_PATH"
    )"
    if [[ "$active_state_dir" == "$LEGACY_STATE_DIR" ]]; then
        "$APP_DIR/.venv/bin/python" \
            "$SOURCE_ROOT/deploy/migrate_state.py" \
            migrate-config "$CONFIG_PATH" "$migrated_config" \
            "$LEGACY_STATE_DIR" "$target_state_dir"
        install -o root -g "$SERVICE_GROUP" -m 0640 \
            "$migrated_config" "$CONFIG_PATH"
        rm -f -- "$migrated_config"
        printf 'Migrated active configuration state_dir from %s to %s.\n' \
            "$LEGACY_STATE_DIR" "$target_state_dir"
    elif [[ "$active_state_dir" != "$target_state_dir" ]]; then
        printf 'Preserved active configuration at %s with separate state_dir %s.\n' \
            "$CONFIG_PATH" "$active_state_dir"
    else
        printf 'Active configuration already uses %s.\n' "$target_state_dir"
    fi
else
    printf 'Preserved existing active configuration at %s.\n' "$CONFIG_PATH"
fi
if [[ ! -f "$SECRETS_PATH" ]]; then
    secrets_created=1
    install -o root -g "$SERVICE_GROUP" -m 0640 /dev/null "$SECRETS_PATH"
    printf '%s\n' \
        '# Add PIXSTAR_USERNAME and PIXSTAR_PASSWORD, then save this file.' \
        > "$SECRETS_PATH"
fi
chown root:"$SERVICE_GROUP" "$CONFIG_PATH" "$SECRETS_PATH"
chmod 0640 "$CONFIG_PATH" "$SECRETS_PATH"

"$APP_DIR/.venv/bin/python" "$SOURCE_ROOT/deploy/render_service.py" \
    --template "$SOURCE_ROOT/deploy/pixstar-uploader.service" \
    --config "$CONFIG_PATH" \
    --service-output "$unit_tmp" \
    --metadata-output "$metadata_tmp"
mapfile -t runtime_paths < <(
    python3 - "$metadata_tmp" <<'PY'
import json
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
print(data["state_dir"])
for root in data["input_roots"]:
    print(root)
PY
)
[[ "${#runtime_paths[@]}" -ge 2 ]] ||
    fail "rendered deployment metadata is incomplete"
state_dir="${runtime_paths[0]}"
[[ "$state_dir" != "/" && "$state_dir" == /* && ! -L "$state_dir" ]] ||
    fail "configured state_dir is not a safe real absolute path"
for input_root in "${runtime_paths[@]:1}"; do
    runuser -u "$SERVICE_USER" -- test -d "$input_root" ||
        fail "configured input root is unavailable to $SERVICE_USER: $input_root"
    runuser -u "$SERVICE_USER" -- test -r "$input_root" ||
        fail "configured input root is not readable by $SERVICE_USER: $input_root"
done
install -d -o "$SERVICE_USER" -g "$SERVICE_GROUP" -m 0750 "$state_dir"
if [[ -n "$LEGACY_STATE_DIR" && "$LEGACY_STATE_DIR" != "$state_dir" ]]; then
    "$APP_DIR/.venv/bin/python" \
        "$SOURCE_ROOT/deploy/migrate_state.py" \
        copy-data "$LEGACY_STATE_DIR" "$state_dir"
    chown -R "$SERVICE_USER:$SERVICE_GROUP" "$state_dir"
    chmod -R u+rwX,g+rX,o-rwx "$state_dir"
    printf 'Legacy state was copied from %s; the source was not modified.\n' \
        "$LEGACY_STATE_DIR"
fi

install -o root -g root -m 0750 \
    "$SOURCE_ROOT/deploy/pixstar-uploader-deploy.sh" "$WRAPPER_PATH"
install -d -o root -g root -m 0755 /usr/local/libexec
install -o root -g root -m 0644 \
    "$SOURCE_ROOT/deploy/deploy_archive.py" "$VALIDATOR_PATH"
sudoers_tmp="$(mktemp /etc/sudoers.d/.pixstar-uploader-deploy.XXXXXX)"
{
    printf '%s ALL=(root) NOPASSWD: %s --check\n' "$SUDO_USER" "$WRAPPER_PATH"
    printf '%s ALL=(root) NOPASSWD: %s --deploy\n' "$SUDO_USER" "$WRAPPER_PATH"
} > "$sudoers_tmp"
chmod 0440 "$sudoers_tmp"
visudo -cf "$sudoers_tmp"
install -o root -g root -m 0440 "$sudoers_tmp" "$SUDOERS_PATH"
rm -f -- "$sudoers_tmp"

install -o root -g root -m 0644 "$unit_tmp" "$UNIT_PATH"
rm -f -- "$unit_tmp" "$metadata_tmp"
systemctl daemon-reload

if grep -Eq '^PIXSTAR_USERNAME=.+$' "$SECRETS_PATH" &&
    grep -Eq '^PIXSTAR_PASSWORD=.+$' "$SECRETS_PATH"; then
    systemctl enable --now "$SERVICE_NAME"
    for _attempt in {1..30}; do
        if systemctl is-active --quiet "$SERVICE_NAME"; then
            break
        fi
        sleep 1
    done
    systemctl is-active --quiet "$SERVICE_NAME" ||
        fail "service did not become active after installation"
    "$WRAPPER_PATH" --check
    printf 'SERVICE_STATUS=active\n'
else
    systemctl disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
    printf 'Credentials are not configured at %s; service was not started.\n' \
        "$SECRETS_PATH"
    printf 'SERVICE_STATUS=pending-credentials\n'
fi

committed=1
printf 'Installation reconciled successfully for SSH account %s.\n' "$SUDO_USER"
printf 'Runtime data at %s and credentials/configuration were preserved.\n' \
    "$state_dir"
