# pixstar-uploader

A small, well-tested Linux service (systemd daemon) that watches one or more
**read-only** input folders and uploads new images to a
[Pix-Star](https://www.pix-star.com) digital photo frame. The local folder
structure is mapped onto Pix-Star albums.

The normative project requirements are documented in
[`REQUIREMENTS.md`](REQUIREMENTS.md).

## What it does

- Watches the input folder(s) and uploads any new image after its settle period
  (inotify via [watchdog](https://pypi.org/project/watchdog/)) plus a periodic
  safety scan that catches anything events miss (service downtime, remounts,
  bulk copies).
- **Never writes to the input folders.** All bookkeeping lives in a separate,
  writable `state_dir`.
- One album per folder. The album name is the folder path relative to its
  input root, joined with `_`:

  ```
  root  = /media/storage_media
  file  = /media/storage_media/2002/Kuba/Varadero/Strand.jpg
  album = "2002_Kuba_Varadero"
  ```

  Only the images directly inside a folder belong to its album; sub-folders are
  their own albums.
- Creates albums on the frame on demand (if they don't exist yet) and skips
  images that were already uploaded.
- Honours a `.pixstarignore` file with the **exact same syntax as
  `.gitignore`** (including `!` re-includes), so you can exclude or include
  files and folders.
- Warns when a folder exceeds the Pix-Star album limit (3000 images) but still
  uploads everything.
- Files directly in an input root use the `Unsorted` catch-all album by
  default; this can be changed or disabled with `root_album_name`.
- Has a dedicated **delete-all-albums** feature to wipe the frame before a
  fresh upload.
- Input folders, filters, intervals and other runtime options are configured
  in YAML. Pix-Star credentials are supplied only through environment
  variables.
- Supports an explicit, dry-run-by-default account mirror for a dedicated
  Pix-Star account.
- Uses rotating local application logs while retaining stdout/journald output.

## How "already uploaded" is tracked

Because the input folders are read-only, the record of what has been uploaded
is kept as one small JSON **marker file per album** under `state_dir`, e.g.
`state_dir/2002_Kuba_Varadero.json`. This needs no network round-trip, so it is
fast even for large libraries.

To **re-upload a single folder**, delete its marker file — the uploader will
treat that folder as new on the next scan/event. To re-upload everything, use
`delete-albums` (or `run --reset`), which clears all markers and the frame.

## Installation

```bash
python3.11 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e .                   # add ".[dev]" for the test/lint tooling
```

## Configuration

Copy the example and edit it:

```bash
cp config.example.yaml config.yaml
chmod 600 config.yaml              # it can contain private local paths
```

Set both `PIXSTAR_USERNAME` and `PIXSTAR_PASSWORD` in the process environment;
credential fields in YAML are rejected. For systemd, use a root-owned
environment file as shown in the unit. See [`config.example.yaml`](config.example.yaml)
for the other options.

`state_dir` must be separate from every input root. Like filemind's hidden
runtime directory below `/opt/filemind`, the example uses
`/opt/pixstar-uploader/.pixstar`. Relative `logging.file` paths are resolved
below that directory.

By default, the tool only uploads new filenames. To keep tracked Pix-Star
photos aligned with file moves, renames, and content changes, set
`sync.mode: "mirror"` in the configuration. Mirror mode defaults to
`sync.dry_run: true` so planned changes can be reviewed before setting it to
`false` to apply them. This is an account-wide mirror: when applied, every
Pix-Star album and photo not represented by the scanned local folders is
deleted, including manually added or previously untracked content. Use this
only when the Pix-Star account is dedicated to this source tree. If an input
root is unavailable, the mirror aborts without changing Pix-Star. If an
individual file cannot be read, other files and albums continue to synchronize,
but remote deletions are deferred for that file's album until a complete scan
succeeds.

## Usage

```bash
# Run the daemon (watch + periodic safety scan) — this is what systemd starts:
pixstar-uploader run --config /etc/pixstar-uploader/config.yaml

# One-shot scan-and-upload, then exit (handy for testing or cron):
pixstar-uploader scan --config config.yaml

# Delete ALL albums on the frame and clear local markers (destructive):
pixstar-uploader delete-albums --yes --config config.yaml

# Wipe the frame and then upload everything fresh (explicit confirmation):
pixstar-uploader run --reset --yes --config config.yaml
```

`python -m pixstar_uploader …` works as well.

## Remote installation and operation

The supported server targets are Ubuntu 22.04, 24.04, and 26.04. The operator uses
Windows PowerShell with `ssh.exe`, `scp.exe`, `tar.exe`, PowerShell 7, and the
workspace virtual environment. SSH host-key checking and SSH keys are used;
credentials for Pix-Star and passwords for SSH/sudo must not be committed.

Create the ignored local target configuration:

```powershell
Copy-Item .\deploy\target.example.json .\deploy\target.json
```

Edit `deploy/target.json` so that `Server` is the SSH alias and
`RemoteLogDirectory` is the active log directory on that server. Installation,
updates, log downloads, and audits all use this one file. Passing `-Server` to
a script is supported only as an explicit override; no server is hard-coded.
For an existing installation whose state still lies under an input root,
`LegacyStateDirectory` records that one-time source. The installer copies its
regular files into the new separate state directory and leaves the source
untouched.

### Initial installation or repair

From Windows PowerShell:

```powershell
.\deploy\install-server.ps1
```

The installer validates and displays `config.yaml` and requires the exact
confirmation `YES` before it can start a new service. It validates the Ubuntu
release, creates or repairs the service account, application, virtual
environment, protected directories, systemd unit, and restricted deployment
wrapper. Re-running it preserves an existing active config, `secrets.env`,
markers, logs, and other runtime data. If `LegacyStateDirectory` is configured,
the installer copies markers and logs from that read-only legacy location into
`/opt/pixstar-uploader/.pixstar`; identical files are reused, conflicts and
symlinks stop the installation, and the source files are not changed or
deleted. Incorrect managed components are reconciled instead of treating an
existing installation as fatal.

On a first installation without credentials, the service is intentionally not
started. Configure the protected file on the server and then enable it:

```bash
sudoedit /etc/pixstar-uploader/secrets.env
sudo systemctl enable --now pixstar-uploader.service
```

The file must contain:

```dotenv
PIXSTAR_USERNAME=your-username
PIXSTAR_PASSWORD=your-password
```

Do not put credentials in `config.yaml`. The secret file is root-owned and
readable by the Pix-Star service account.

The systemd unit is rendered from the active `config.yaml`. Its input roots are
read-only; only the configured `state_dir` is writable under
`ProtectSystem=strict`.

### Updating the server

Install the one-time deployment wrapper through `install-server.ps1`, then run:

```powershell
.\deploy\update-server.ps1
```

The updater validates the archive and replaces the managed source, package
metadata, active `config.yaml`, and rendered service unit through a fixed,
passwordless sudo wrapper. The wrapper verifies archive ownership and mode,
updates dependencies, backs up the previous managed state, restarts the
service, and restores the previous release when verification fails. It never
receives or packages Pix-Star credentials.

To verify only the non-interactive deployment path:

```powershell
.\deploy\update-server.ps1 -CheckOnly
```

### Downloading and auditing logs

Download the current and rotated application logs, recent systemd journal, and
service status:

```powershell
.\deploy\download-logs.ps1
```

Files are extracted into a timestamped `pixstar-uploader-logs-*` directory.
Use `-Since`, `-Lines`, or `-OutputDirectory` to adjust the request. Add
`-UseSudo` only when the configured SSH account needs non-interactive
sudo access for the log directory or journal:

```powershell
.\deploy\download-logs.ps1 -Since "6 hours ago" -Lines 5000 -OutputDirectory "$env:USERPROFILE\Downloads\pixstar-logs"
```

Logs can contain paths, filenames, usernames, and other personal or operational
data. Review them locally. Redaction is best-effort and is not a substitute for
operator consent.

Run the manually triggered audit with explicit consent to transfer redacted
log excerpts to Copilot:

```powershell
.\deploy\run-daily-audit.ps1 -AllowLogUpload
```

The audit downloads logs from the centrally configured target and performs the
AI review in a disposable snapshot of the isolated Git worktree. The audit agent
may create only a new root-level `tests/test_*.py` file; existing tests,
implementation, configuration, and operational files are protected. A finding
must demonstrate an actual requirement mismatch with a test that fails on the
current implementation. Coverage-only tests for behavior that already works are
not repair findings. The persistent audit worktree receives the new test only
after the red test is confirmed. Repair follows only after that red test;
pre-commit, all Python tests, and all PowerShell tests then have to pass. The
normal command never commits or pushes. Add `-EnableDeploy` only when a
successfully repaired release should be deployed to the configured server;
deployment is followed by a fresh log download and read-only service audit.

Previous dirty audit worktrees are preserved rather than overwritten when the
main commit advances. On Windows, the runner creates an independent
copy-verified Git snapshot instead of renaming the registered worktree, so
staged, unstaged, untracked, and ignored state survives file-lock timing. The
old registration is removed only after content, status, index, and state hashes
match. Reports, patches, agent findings, and preserved snapshots are stored
under `%LOCALAPPDATA%\pixstar-uploader\daily-audit`.

To register the same workflow as a daily interactive Windows task:

```powershell
.\deploy\register-daily-audit.ps1
```

Registering it is explicit consent to send redacted recent log excerpts to
Copilot at each run. Keep the signing-in account and its SSH/Copilot sessions
available; no Windows password is stored.

> inotify is reliable on a local filesystem such as an ext4/btrfs mdadm RAID-1
> over USB. It is only unreliable on *network* mounts (NFS/CIFS). The periodic
> safety scan covers the remaining edge cases.

## Development

```bash
pip install -e ".[dev]"
pre-commit install
.\.venv\Scripts\python.exe -m pytest tests -q
pwsh -NoProfile -Command '$r = Invoke-Pester -Script .\deploy\tests -PassThru; if ($r.FailedCount) { exit 1 }'
pre-commit run --all-files
```

The full gate includes Python tests, deployment/audit PowerShell tests, Black,
Ruff, private-key detection, YAML/TOML/JSON validation, and Bash/PowerShell
syntax checks. Python tests use fake HTTP sessions and recorded HTML fixtures;
no real credentials or network access are required.

### Project layout

```
src/pixstar_uploader/
  config.py          # YAML loading + validation
  ignore.py          # .pixstarignore (gitignore semantics, via pathspec)
  naming.py          # folder path -> album name
  scanner.py         # read-only walk, grouping files into albums
  state.py           # per-album JSON markers (the upload record)
  uploader.py        # orchestration: create albums, upload new files
  service.py         # daemon: watch + periodic scan + signals
  watcher.py         # inotify/watchdog adapter
  cli.py             # run / scan / delete-albums
  pixstar/           # Pix-Star web client (HTTP + HTML parsing)
tests/               # one test module per source module
deploy/              # installation, update, logs, audit, and script tests
```

Each module is unit-tested in isolation; the Pix-Star client is tested against
recorded HTML fixtures and a fake HTTP session, so the suite needs no network.
