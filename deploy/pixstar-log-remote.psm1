function New-PixstarLogArchiveScript {
    [CmdletBinding()]
    param(
        [switch]$UseSudo
    )

    $sudo = if ($UseSudo) { "sudo -n " } else { "" }
    $sudoValidate = if ($UseSudo) { "sudo -n true" } else { ":" }
    $script = @'
set -euo pipefail
log_dir="$1"
since="$2"
lines="$3"
archive="$4"
work_dir="$(mktemp -d /tmp/pixstar-uploader-logs.XXXXXX)"
trap 'rm -rf "$work_dir"' EXIT
@@SUDO_VALIDATE@@

mapfile -d '' log_files < <(
    if @@SUDO@@test -d "$log_dir"; then
        @@SUDO@@find "$log_dir" -maxdepth 1 -type f \
            \( -name 'pixstar-uploader.log*' -o -name 'uploader.log*' \) \
            -printf '%f\0'
    fi
)
if [[ "${#log_files[@]}" -gt 0 ]]; then
    @@SUDO@@tar -czf - -C "$log_dir" -- "${log_files[@]}" \
        > "$work_dir/application-logs.tar.gz"
else
    printf 'No configured pixstar-uploader application logs were found in %s.\n' \
        "$log_dir" > "$work_dir/application-logs-missing.txt"
fi

@@SUDO@@journalctl -u pixstar-uploader.service --since "$since" -n "$lines" \
    --no-pager --output=short-iso-precise \
    > "$work_dir/pixstar-uploader-journal.log"
@@SUDO@@systemctl status pixstar-uploader.service --no-pager \
    > "$work_dir/pixstar-uploader-status.txt" 2>&1 || true
tar -czf "$archive" -C "$work_dir" .
chmod 0600 "$archive"
printf 'Created Pix-Star service log archive.\n'
'@

    return $script.
        Replace("@@SUDO_VALIDATE@@", $sudoValidate).
        Replace("@@SUDO@@", $sudo)
}

Export-ModuleMember -Function New-PixstarLogArchiveScript
