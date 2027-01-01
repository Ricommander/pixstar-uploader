# pixstar-uploader Requirements

This document is the authoritative source for pixstar-uploader's product and
operational requirements. The README is for installation, configuration, and
usage guidance; it may link here but must not maintain a separate normative
feature list.

It is a specification, not a claim that all requirements have already been
implemented. Clearly distinguish required behavior from currently implemented
capabilities.

Existing written requirements take precedence over additional behavior inferred
only from the current implementation. If implementation or tests disagree with
a requirement, record the discrepancy and resolve it deliberately rather than
silently changing the requirement.

Tests must express and verify the requirements. When a test contradicts an
applicable requirement, correct the test to match that requirement; do not
change a requirement merely to make a test pass or weaken valid regression
coverage.

## Versioning Policy

- The package follows Semantic Versioning (`MAJOR.MINOR.PATCH`). The canonical
  version is `__version__` in `src/pixstar_uploader/__init__.py`; setuptools
  reads the package version from that attribute for builds.
- Every assistant-made project change set increments the version exactly once.
  Documentation, test, maintenance, and backward-compatible fixes increment
  `PATCH`; backward-compatible user-facing functionality increments `MINOR`;
  incompatible API, configuration, or behavior changes increment `MAJOR`.
  Read-only analysis and changes the assistant did not make do not trigger a
  version bump.
- The running CLI logs the package version immediately after configuration is
  loaded, so systemd logs identify which release is running.

## Functional Requirements

1. **Delete all Pix-Star content completely**
   - On explicit request, the tool can delete all albums and all images from the
     Pix-Star account.
   - Deletion must not run unintentionally during normal startup or upload and
     must require explicit confirmation.
   - Local source files remain unchanged; only content in the Pix-Star account
     is deleted.

2. **Create albums from the source folder structure**
   - The Pix-Star album for images in a source folder is derived from that
     folder's path relative to the source root.
   - Folder names are joined with `_` in path order. This mapping is the
     default and cannot be configured. For example,
     `<source root>/2010/Japan/Kamamoto` maps to the album
     `2010_Japan_Kamamoto`.

3. **Preserve image filenames**
   - Each image keeps its filename, including its extension, when uploaded.

4. **Read credentials from environment variables**
   - The Pix-Star account username and password are read from the environment
     variables `PIXSTAR_USERNAME` and `PIXSTAR_PASSWORD`.
   - Credentials must not be stored in versioned configuration files or
     elsewhere in the repository. Example configuration files contain only
     placeholders or no credentials.

5. **Scan multiple source folders and supported images**
   - One or more source folders can be configured. Each source folder is
     scanned independently.
   - Source folders and their files are strictly read-only. Scanning,
     filtering, uploading, and error handling must not create, modify, or
     delete files there.
   - Only files with a configured image extension are considered. By default,
     `.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp`, and `.webp` are allowed. Extension
     matching is case-insensitive.
   - A configurable minimum file size can exclude smaller files from upload.
     The default value, `0`, disables this filter.
   - Images directly inside the source root are assigned to the configured
     catch-all album `Unsorted`. If this is configured as `null`, these images
     are skipped.

6. **Filter files and folders with `.pixstarignore`**
   - Each source folder can use a `.pixstarignore` file with Gitignore syntax,
     including negation rules that re-include previously ignored paths.
   - Ignored directories are not traversed during scans.
   - Filtering rules apply to both full scans and incoming filesystem events.

7. **Track images that have already been uploaded**
   - Upload progress is stored as one JSON marker per album in the configured
     `state_dir`, separate from source folders. Markers track source paths,
     filenames, content hashes, and Pix-Star photo IDs when known. The service
     must be able to write to this directory.
   - An image is marked immediately and atomically after a successful upload.
     Failed uploads are not marked as complete and can be retried during a
     later scan.
   - Filenames already in a marker are skipped in subsequent scans. If an
     album's marker is manually removed, its images can be uploaded again.
   - `state_dir` must not be inside a source folder or contain a source folder.
     Invalid configurations are rejected.

8. **Create albums as needed and handle image limits**
   - Before uploading, the tool checks whether the target album already exists
     in the Pix-Star account. Missing albums are created automatically.
   - If a source folder exceeds the configured album image limit (3000 by
     default), a warning is issued. Upload continues for all eligible images.
   - An error for an individual image is logged; processing continues with the
     remaining images.

9. **Provide one-shot and continuous synchronization**
   - A one-shot scan uploads all eligible images that are not already marked,
     then exits.
   - The continuous service starts with a full scan and can additionally
     detect new, changed, or moved files through filesystem events.
   - Before uploading an image detected through an event, the service waits for
     a configurable quiet period after the last change so an ongoing copy is
     not uploaded prematurely.
   - A full safety scan also runs at configurable intervals while the service
     is running. It can be disabled with an interval of `0`. By default, event
     processing is enabled, the quiet period is 5 seconds, and the safety scan
     runs every 300 seconds.
   - The service shuts down cleanly on SIGINT or SIGTERM and finishes
     processing filesystem events that have already been received.

10. **Require explicit confirmation for destructive account operations**
    - The one-shot `scan` command scans and uploads, then exits; `run` starts
      the continuous service.
    - The `delete-albums` command deletes all Pix-Star albums only with the
      explicit `--yes` confirmation. Without confirmation, the action is
      refused.
    - `run --reset --yes` provides an explicitly confirmed upload reset: all
      Pix-Star albums are deleted before the first scan. Without `--yes`, the
      reset is refused.
    - All commands accept a configuration path through `--config`; the
      default is `config.yaml`. The CLI also provides a version output.

11. **Configure operation and report errors clearly**
    - Other runtime options are read from a YAML configuration file. These
      include the Pix-Star server address and timeouts (60 seconds by default
      for requests; at least 300 seconds for image uploads), filtering and
      album options, monitoring intervals, and logging settings.
    - Missing or invalid required values and invalid data types are reported
      as configuration errors; the service does not start.
    - Log messages are written to standard output and can also be written to a
      configured rotating log file inside `state_dir`. Relative log paths are
      resolved relative to `state_dir`. The log level, maximum file size, and
      number of retained rotated files are configurable.
    - A systemd unit is provided for Linux. It starts after the network is
      available, can restart the service after a failure, and restricts write
      access to the state directory; input folders are treated as read-only.

12. **Optionally mirror the complete Pix-Star account to local files**
    - The default upload mode remains non-destructive. In mirror mode, the
      latest complete scan of configured input roots is authoritative for the
      entire Pix-Star account, not only content represented by local markers.
    - Renamed, moved, or content-changed files are uploaded to their current
      album/name and previous remote copies are removed.
    - Every remote album absent from the local scan is deleted, including
      manually created or previously untracked albums. Remote photos absent
      from a locally represented album are also deleted, including untracked
      photos. The Pix-Star account must be dedicated to these source folders.
    - A missing input root aborts the mirror before making remote changes. If
      an individual file cannot be read, synchronization continues for other
      files and albums, but remote deletions are deferred for that file's
      album until a complete scan succeeds.
    - Setting `sync.mode` to `mirror` is an explicit opt-in and defaults to a
      dry-run. Only setting `sync.dry_run` to `false` applies the planned remote
      changes. Dry-run does not modify Pix-Star or local markers.
    - Filesystem events trigger a full scan in mirror mode so moves and
      deletions are detected.

## Operational and Quality Requirements

### Remote Installation and Operation

- From Windows PowerShell, support initial installation, deployment,
  configuration, updates, and operation of pixstar-uploader on a new or
  existing supported Ubuntu Linux server over SSH, without requiring the
  operator to log in to the server interactively. Support Ubuntu 22.04, 24.04,
  and 26.04, and document the prerequisites, authentication, required
  privileges, and commands.
- Maintain the target server and its deployment-specific settings in one
  central configuration location used consistently by installation,
  deployment, log retrieval, maintenance, and audit. Changing the target there
  must allow the same workflow to operate on another supported Ubuntu server
  without editing scripts. Do not hard-code a particular server as a
  prerequisite.
- Before applying changes, inspect the existing installation and its
  prerequisites. Repeated runs must converge on the intended state: retain
  correct components, install missing components, and repair incorrect or
  incomplete managed components instead of aborting merely because something
  already exists. Verify dependencies, configuration, permissions, service
  setup, startup on boot, and the running service; report changes and failures
  explicitly.
- Preserve source files, upload markers, logs, credentials, and other runtime
  data during installation, repair, and deployment. Treat the bundled local
  `config.yaml` as the intended active application configuration for runtime
  updates; do not silently overwrite unrelated server configuration or user
  data. Stop with an actionable error if a conflict cannot be safely repaired.
- When moving legacy runtime state from a location inside an input root to a
  separate `state_dir`, copy regular marker and log files to the new location
  without modifying or deleting the legacy source. Preserve identical existing
  files, reject conflicting destination files or symlinks, and activate the
  migrated configuration only after validation succeeds.
- Before the first service start on a new server, display the local application
  configuration in Windows PowerShell and require explicit operator
  confirmation; if confirmation is withheld, do not start the service. This
  does not change the configuration replacement behavior for later runtime
  updates.
- Authenticate the server and protect credentials and privileged operations. Do
  not require secrets to be stored in scripts or committed configuration.
  Report missing access, unsupported systems, unavailable prerequisites, and
  failed verification rather than reporting success.

### Manually Triggered Log Audit and Repair

- Provide a manually started Windows PowerShell workflow that downloads current
  and rotated pixstar-uploader application and service logs from the centrally
  configured server without an interactive server login.
- Verify real operation on the live server using its service status and logs,
  including follow-up log auditing after a deployment or restart. Live
  observation supplements, rather than replaces, the required local regression
  tests and quality checks. Do not alter or delete source files, upload markers,
  local state, or Pix-Star content merely to perform a live test, and do not
  infer correct operation solely from an absence of logged errors.
- Make the downloaded logs available for an AI-assisted review against these
  requirements. Produce an actionable findings list with supporting evidence,
  distinguish confirmed errors from suspected issues and missing evidence, and
  report when the review or download cannot be completed.
- Run the AI audit phase in a disposable isolated worktree snapshot. It may
  create only new root-level `tests/test_*.py` files and must not change
  existing tests, implementation, documentation, configuration, deployment
  scripts, or Git metadata. A finding is repairable only when the new test is
  expected to fail for a requirement mismatch on the current implementation;
  a coverage-only test for already-correct behavior is not a repair finding.
  Invalid agent changes must never contaminate the persistent audit worktree.
- Handle logs as potentially sensitive: protect local and transferred data,
  avoid exposing secrets or unrelated personal information, and require
  explicit consent before sending log content to an external AI service.
- When the main commit advances, allow a new audit to start without discarding
  changes or other files in the previous audit worktree. Preserve them with
  their audit state and clearly report their location for later review. On
  Windows, preservation must not depend on renaming the registered Git
  worktree: create an independent verified snapshot, retain ignored, untracked,
  staged, and unstaged data, copy the exact index, and deregister the old
  worktree only after verification succeeds.
- For confirmed, fixable findings, apply the project quality workflow below,
  deploy the validated changes to the same configured server, restart the
  service, and verify that it is running. Report findings that remain
  unresolved and any failed deployment or verification; do not claim successful
  repair or restart when it could not be verified. Preserve source files,
  upload markers, runtime data, and Pix-Star content throughout.

### Development and Documentation Quality

- For every implemented script and code change, first review and update
  relevant requirements; then write focused tests for the requirements or
  regression and demonstrate that they fail before implementation. Implement
  the change, run the configured pre-commit hooks for security and code quality
  without errors or warnings, run all project test suites without failures,
  update the affected documentation, and perform the final cleanup below.
- Maintain security and code-quality pre-commit hooks for the languages and
  scripts in the project. If a required hook, tool, or test cannot run, or
  produces errors or warnings, report the limitation and do not claim the
  quality gate passed.
- Keep operational and user documentation aligned with the actual
  implementation, configuration, prerequisites, and commands. Clearly
  distinguish desired requirements from implemented capabilities; update
  affected documentation as part of every behavior change.
- As the final work step, inspect the project for files and scripts made
  unnecessary, obsolete, or outdated, including remnants of removed
  requirements, and remove those confirmed to be unnecessary. Check current
  requirements, code, tests, configuration, documentation, and operational
  entry points before removal; lack of documentation alone does not establish
  that a file is unused. Document files that are still needed but undocumented.
  Preserve source files, credentials, local configuration, upload markers,
  runtime data, and unrelated work; ask before deletion if ownership, use, or
  safety is uncertain. After removal, update affected references and rerun the
  relevant checks so cleanup cannot leave broken behavior or documentation.
