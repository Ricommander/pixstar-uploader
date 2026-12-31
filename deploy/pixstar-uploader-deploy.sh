#!/usr/bin/env bash
set -Eeuo pipefail
umask 077

readonly APP_DIR="/opt/pixstar-uploader"
readonly CONFIG_DIR="/etc/pixstar-uploader"
readonly CONFIG_PATH="$CONFIG_DIR/config.yaml"
readonly UNIT_PATH="/etc/systemd/system/pixstar-uploader.service"
readonly VALIDATOR="/usr/local/libexec/pixstar-uploader-deploy-archive.py"
readonly SERVICE_NAME="pixstar-uploader"
readonly SERVICE_USER="pixstar"
readonly SERVICE_GROUP="pixstar"

fail() {
    printf 'pixstar-uploader deploy: %s\n' "$1" >&2
    exit 1
}

if [[ "${1:-}" == "--check" ]]; then
    [[ $# -eq 1 ]] || fail "--check accepts no additional arguments"
    [[ $EUID -eq 0 ]] || fail "must run as root"
    [[ -d "$APP_DIR/src/pixstar_uploader" && ! -L "$APP_DIR/src" ]] ||
        fail "managed application source is missing"
    [[ -x "$APP_DIR/.venv/bin/python" && ! -L "$APP_DIR/.venv" ]] ||
        fail "application virtual environment is missing or is a symlink"
    [[ -f "$APP_DIR/pyproject.toml" ]] || fail "application metadata is missing"
    [[ -f "$CONFIG_PATH" && ! -L "$CONFIG_PATH" ]] || fail "active configuration is missing"
    [[ -f "$UNIT_PATH" && ! -L "$UNIT_PATH" ]] || fail "systemd unit is missing"
    [[ -f "$VALIDATOR" ]] || fail "deployment archive validator is missing"
    systemctl is-enabled --quiet "$SERVICE_NAME" ||
        fail "service is not enabled at boot"
    systemctl is-active --quiet "$SERVICE_NAME" ||
        fail "service is not active"
    printf 'pixstar-uploader deploy wrapper is ready.\n'
    exit 0
fi

[[ $EUID -eq 0 ]] || fail "must run as root"
[[ $# -eq 1 && "$1" == "--deploy" ]] || fail "expected the fixed --deploy operation"
[[ -n "${SUDO_USER:-}" ]] || fail "SUDO_USER is required"
id -u "$SUDO_USER" >/dev/null 2>&1 || fail "unknown invoking user"
IFS= read -r release_id || fail "release ID must be provided on standard input"
if IFS= read -r extra_input; then
    fail "expected exactly one release ID on standard input"
fi
[[ "$release_id" =~ ^[0-9a-f]{32}$ ]] ||
    fail "release ID must be 32 lowercase hexadecimal characters"
command -v python3 >/dev/null 2>&1 || fail "python3 is required"
command -v systemctl >/dev/null 2>&1 || fail "systemctl is required"
id "$SERVICE_USER" >/dev/null 2>&1 || fail "service user is missing"

readonly ARCHIVE="/tmp/pixstar-uploader-deploy-$release_id.tar.gz"
readonly STAGING="$APP_DIR/.deploy-staging-$release_id"
readonly BACKUP_DIR="/var/backups/pixstar-uploader-deploy/$release_id"
readonly RESTORE_CONFIG="$CONFIG_DIR/.config.restore-$release_id"
readonly RESTORE_UNIT="/etc/systemd/system/.pixstar-uploader.restore-$release_id"
readonly NEW_CONFIG="$CONFIG_DIR/.config.yaml.new-$release_id"
readonly NEW_UNIT="/etc/systemd/system/.pixstar-uploader.service.new-$release_id"
service_stopped=0
new_files_installed=0
archive_owned=0
committed=0

rollback() {
    status=$?
    trap - EXIT
    if [[ "$status" -ne 0 && "$committed" -ne 1 ]]; then
        systemctl stop "$SERVICE_NAME" >/dev/null 2>&1 || true
        if [[ "$new_files_installed" -eq 1 && -d "$BACKUP_DIR" ]]; then
            rm -rf -- "$APP_DIR/src"
            [[ ! -e "$BACKUP_DIR/src" ]] || cp -a "$BACKUP_DIR/src" "$APP_DIR/src"
            for name in pyproject.toml README.md; do
                rm -f -- "$APP_DIR/$name"
                [[ ! -e "$BACKUP_DIR/$name" ]] || cp -a "$BACKUP_DIR/$name" "$APP_DIR/$name"
            done
            if [[ -f "$BACKUP_DIR/config.yaml" ]]; then
                cp -a "$BACKUP_DIR/config.yaml" "$RESTORE_CONFIG"
                mv -f -- "$RESTORE_CONFIG" "$CONFIG_PATH"
            fi
            if [[ -f "$BACKUP_DIR/pixstar-uploader.service" ]]; then
                cp -a "$BACKUP_DIR/pixstar-uploader.service" "$RESTORE_UNIT"
                mv -f -- "$RESTORE_UNIT" "$UNIT_PATH"
            fi
            systemctl daemon-reload >/dev/null 2>&1 || true
            "$APP_DIR/.venv/bin/python" -m pip install --force-reinstall \
                "$APP_DIR" >/dev/null 2>&1 || true
        fi
        if [[ "$service_stopped" -eq 1 ]]; then
            systemctl start "$SERVICE_NAME" >/dev/null 2>&1 || true
        fi
    fi
    rm -rf -- "$STAGING" "$RESTORE_CONFIG" "$RESTORE_UNIT" "$NEW_CONFIG" "$NEW_UNIT"
    if [[ "$archive_owned" -eq 1 ]]; then
        rm -f -- "$ARCHIVE"
    fi
    exit "$status"
}
trap rollback EXIT

[[ -f "$ARCHIVE" && ! -L "$ARCHIVE" ]] ||
    fail "upload archive is missing or is not a regular file"
[[ "$(stat -c '%u' -- "$ARCHIVE")" == "$(id -u "$SUDO_USER")" ]] ||
    fail "upload archive is not owned by the invoking SSH user"
archive_mode="$(stat -c '%a' -- "$ARCHIVE")"
(( (8#$archive_mode & 077) == 0 )) ||
    fail "upload archive must not be accessible to other users"
(( $(stat -c '%s' -- "$ARCHIVE") <= 104857600 )) ||
    fail "upload archive exceeds 100 MiB"
archive_owned=1

[[ ! -e "$STAGING" ]] || fail "deployment staging path already exists"
[[ ! -e "$BACKUP_DIR" ]] || fail "deployment backup path already exists"
[[ -x "$APP_DIR/.venv/bin/python" && ! -L "$APP_DIR/.venv" ]] ||
    fail "application virtual environment is missing or is a symlink"
[[ -f "$CONFIG_PATH" && ! -L "$CONFIG_PATH" ]] ||
    fail "active configuration is missing or is a symlink"
[[ -f "$UNIT_PATH" && ! -L "$UNIT_PATH" ]] ||
    fail "active systemd unit is missing or is a symlink"

install -d -o root -g root -m 0700 "$STAGING" "$BACKUP_DIR"
python3 "$VALIDATOR" "$ARCHIVE" "$STAGING"

metadata="$(
    python3 - "$STAGING/deployment.json" <<'PY'
import json
import pathlib
import sys

data = json.load(open(sys.argv[1], encoding="utf-8"))
state = data.get("state_dir")
roots = data.get("input_roots")
if not isinstance(state, str) or not state.startswith("/") or state == "/":
    raise SystemExit("invalid state_dir in deployment metadata")
if not isinstance(roots, list) or not roots or not all(
    isinstance(root, str) and root.startswith("/") and root != "/" for root in roots
):
    raise SystemExit("invalid input_roots in deployment metadata")
if any("\n" in path or "\r" in path or "\0" in path for path in [state, *roots]):
    raise SystemExit("deployment paths contain control characters")
state_path = pathlib.PurePosixPath(state)
for root in roots:
    root_path = pathlib.PurePosixPath(root)
    if state_path == root_path or root_path in state_path.parents:
        raise SystemExit("deployment state_dir is inside an input root")
print(state)
print(json.dumps(state))
print(" ".join(json.dumps(root) for root in roots))
PY
)" || fail "deployment metadata is invalid"
mapfile -t metadata_lines <<< "$metadata"
[[ "${#metadata_lines[@]}" -eq 3 ]] || fail "deployment metadata is incomplete"
state_dir="${metadata_lines[0]}"
quoted_state="${metadata_lines[1]}"
quoted_roots="${metadata_lines[2]}"
[[ ! -L "$state_dir" ]] || fail "deployment state_dir must not be a symlink"
grep -Fqx 'User=pixstar' "$STAGING/pixstar-uploader.service" ||
    fail "systemd unit has an unexpected service user"
grep -Fqx 'Group=pixstar' "$STAGING/pixstar-uploader.service" ||
    fail "systemd unit has an unexpected service group"
grep -Fqx \
    'ExecStart=/opt/pixstar-uploader/.venv/bin/pixstar-uploader run --config /etc/pixstar-uploader/config.yaml' \
    "$STAGING/pixstar-uploader.service" ||
    fail "systemd unit has an unexpected command"
grep -Fqx "ReadWritePaths=$quoted_state" "$STAGING/pixstar-uploader.service" ||
    fail "systemd unit does not match deployment state_dir"
grep -Fqx "ReadOnlyPaths=$quoted_roots" "$STAGING/pixstar-uploader.service" ||
    fail "systemd unit does not match deployment input roots"

for path in src pyproject.toml README.md; do
    [[ ! -e "$APP_DIR/$path" ]] || cp -a "$APP_DIR/$path" "$BACKUP_DIR/$path"
done
cp -a "$CONFIG_PATH" "$BACKUP_DIR/config.yaml"
cp -a "$UNIT_PATH" "$BACKUP_DIR/pixstar-uploader.service"

service_stopped=1
systemctl stop "$SERVICE_NAME"
new_files_installed=1
rm -rf -- "$APP_DIR/src"
cp -a "$STAGING/src" "$APP_DIR/src"
install -o root -g "$SERVICE_GROUP" -m 0640 \
    "$STAGING/pyproject.toml" "$APP_DIR/pyproject.toml"
install -o root -g "$SERVICE_GROUP" -m 0640 \
    "$STAGING/README.md" "$APP_DIR/README.md"
chown -R "root:$SERVICE_GROUP" "$APP_DIR/src"
find "$APP_DIR/src" -type d -exec chmod 0750 {} +
find "$APP_DIR/src" -type f -exec chmod 0640 {} +
"$APP_DIR/.venv/bin/python" -m pip install \
    --force-reinstall "$APP_DIR"
"$APP_DIR/.venv/bin/pixstar-uploader" --help >/dev/null

install -d -o "$SERVICE_USER" -g "$SERVICE_GROUP" -m 0750 "$state_dir"
install -o root -g "$SERVICE_GROUP" -m 0640 \
    "$STAGING/config.yaml" "$NEW_CONFIG"
install -o root -g root -m 0644 \
    "$STAGING/pixstar-uploader.service" "$NEW_UNIT"
mv -f -- "$NEW_CONFIG" "$CONFIG_PATH"
mv -f -- "$NEW_UNIT" "$UNIT_PATH"
systemctl daemon-reload
systemctl enable "$SERVICE_NAME"
systemctl start "$SERVICE_NAME"
for _attempt in {1..30}; do
    if systemctl is-active --quiet "$SERVICE_NAME"; then
        break
    fi
    sleep 1
done
systemctl is-active --quiet "$SERVICE_NAME" ||
    fail "service did not become active after deployment"

committed=1
service_stopped=0
printf 'Deployed pixstar-uploader release %s; rollback files remain at %s.\n' \
    "$release_id" "$BACKUP_DIR"
