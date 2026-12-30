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
- Has a dedicated **delete-all-albums** feature to wipe the frame before a
  fresh upload.
- Input folders, filters, intervals and other runtime options are configured
  in YAML. Pix-Star credentials are supplied only through environment
  variables.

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

## Running as a systemd service

A unit file is provided in [`deploy/pixstar-uploader.service`](deploy/pixstar-uploader.service):

```bash
sudo cp deploy/pixstar-uploader.service /etc/systemd/system/
# provision its User/Group, config, and required secrets.env first, then:
sudo systemctl daemon-reload
sudo systemctl enable --now pixstar-uploader.service
journalctl -u pixstar-uploader.service -f
```

For a new server, use the first-time installer below; it provisions these paths
and the service account for the included unit.

The unit is hardened so the service can only write to its `state_dir`; the
input roots are mounted read-only as far as the service is concerned.

### First-Time Server Installation

On a server without an existing Pix-Star service, run the installer from
Windows PowerShell:

```powershell
.\deploy\install-server.ps1
```

It installs the workspace source, virtual environment, config, and systemd
unit. If credentials are not already configured, edit
`/etc/pixstar-uploader/secrets.env` on the server with `PIXSTAR_USERNAME` and
`PIXSTAR_PASSWORD`, then enable the service:

```bash
sudoedit /etc/pixstar-uploader/secrets.env
sudo systemctl enable --now pixstar-uploader.service
```

The environment file must contain these assignments (replace the placeholders
in the server-side editor):

```dotenv
PIXSTAR_USERNAME=your-username
PIXSTAR_PASSWORD=your-password
```

The credentials file is owned by root and readable only by the Pix-Star service
account. Do not put credentials in `config.yaml`.

### Updating the Server

From Windows PowerShell, run the included updater (SSH access and sudo
privileges on the server are required):

```powershell
.\deploy\update-server.ps1
```

It updates an existing installation by deploying the workspace's application
source files to `/opt/pixstar-uploader`,
reinstalls the package in its virtual environment, and copies the workspace's
`config.yaml` to `/etc/pixstar-uploader/config.yaml`. The previous application
files and configuration are backed up and restored if the service does not
start. The updater requires an existing `pixstar-uploader.service` and virtual
environment; it does not perform first-time installation, require a Git
checkout on the server, or modify `/opt/filemind`.

### Downloading Logs

Download the last 24 hours (up to 2000 lines) of the systemd journal and
service status from Windows PowerShell. The script prepares a `.tar.gz` archive
on the server, downloads it with SCP, and extracts it locally:

```powershell
.\deploy\download-logs.ps1
```

By default, files are extracted into a timestamped `pixstar-uploader-logs-*`
directory under the current directory. To request a different period, line
limit, or output directory, use for example:

```powershell
.\deploy\download-logs.ps1 -Since "6 hours ago" -Lines 5000 -OutputDirectory "$env:USERPROFILE\Downloads\pixstar-logs"
```

Review the downloaded file before sharing; logs may contain local paths,
Pix-Star usernames, or other operational details.

> inotify is reliable on a local filesystem such as an ext4/btrfs mdadm RAID-1
> over USB. It is only unreliable on *network* mounts (NFS/CIFS). The periodic
> safety scan covers the remaining edge cases.

## Development

```bash
pip install -e ".[dev]"
pre-commit install         # black + ruff on every commit
pytest                     # run the test suite
pre-commit run --all-files # format + lint everything
```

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
```

Each module is unit-tested in isolation; the Pix-Star client is tested against
recorded HTML fixtures and a fake HTTP session, so the suite needs no network.
