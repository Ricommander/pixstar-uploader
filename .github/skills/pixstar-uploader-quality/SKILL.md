---
name: pixstar-uploader-quality
description: "Use for every request in the pixstar-uploader project involving code, tests, behavior, configuration, documentation, review, or maintenance. Check project requirements, preserve safety invariants, and verify the result before reporting completion."
---

# Pix-Star Uploader: Requirements and Quality

Apply this workflow to every request in this repository. Meet the user's
specific goal while preserving existing behavior, data safety, and
maintainability. Do not claim a requirement is verified if it could not be
checked; state the limitation instead.

## Project Contract

Treat `REQUIREMENTS.md` as the normative specification for project behavior and
check the applicable requirements for each change. Use `README.md` and
`pyproject.toml` as the overview for usage, setup, and tooling. Read the
affected code and related tests for every change. Inspect other configuration
or systemd files only when relevant to the request.

## Versioning

For every assistant-made project change set, follow the versioning policy in
`REQUIREMENTS.md` and bump the canonical `__version__` in
`src/pixstar_uploader/__init__.py` exactly once. `pyproject.toml` derives its
package version from that attribute. Use PATCH for fixes, documentation, tests,
and maintenance; MINOR for backward-compatible functionality; MAJOR for
breaking API, configuration, or behavior changes. Read-only analysis and edits
made by the user or other tools do not trigger a bump. Verify the CLI logs the
version on startup.

Preserve these invariants unless the request explicitly requires changing them:

- Input folders and their files are strictly read-only. Scanning, ignoring,
	uploading, and error handling must not create, modify, or delete anything
	there.
- Upload markers and other mutable local state live only in the configured,
	separate `state_dir`.
- Successfully uploaded files are reliably marked locally; a file error must
	never be recorded as a successful upload.
- `.pixstarignore` follows Gitignore syntax, including re-include rules.
	Album mapping, ordering, filtering, and event handling must remain
	consistent when changed.
- Network access belongs in the Pix-Star client. Tests use fake sessions and
	recorded HTML fixtures; they must not require real credentials or network
	access.
- Destructive actions such as deleting albums or markers must follow the
	existing explicit confirmation and CLI contract. The opt-in
	`sync.mode: mirror` treats configured input folders as authoritative for the
	entire Pix-Star account and may delete untracked/manual albums and photos.
	Mirror defaults to dry-run; apply changes only when
	`sync.dry_run: false` is explicitly configured. Never reconcile or delete
	remote content after a missing input root. If one source file is unreadable,
	continue healthy work but defer remote deletions for its album until a
	complete scan succeeds.
- The configured Pix-Star album limit produces a warning. Change this only
	when explicitly requested as a product requirement.

## Workflow

1. Derive verifiable acceptance criteria from the request and applicable
	 requirements in `REQUIREMENTS.md`. If anything is unclear, inspect the
	 nearest implementation path, caller, or test and resolve only the smallest
	 necessary assumption.
2. Follow the code path that controls the behavior. Read only the relevant
	 modules, tests, and public CLI or configuration interface. Avoid unrelated
	 exploration and changes.
3. Form one falsifiable hypothesis about the behavior and identify a cheap
	 check that could disprove it. Make the smallest suitable change and preserve
	 public APIs unless the request requires otherwise.
4. Add or update focused tests for new behavior, edge cases, and failure paths.
	 For safety-related changes, explicitly verify that input folders remain
	 unchanged and state remains within `state_dir`.
5. Run the narrowest relevant test first. Then run the full test suite
	 (`pytest`) when the scope and environment allow. For affected Python files,
	 also run Ruff and Black according to project configuration. Clearly report
	 checks that could not be run.
6. Check for unintended side effects, especially around configuration
	 defaults, paths, error handling, upload retries, and destructive CLI
	 commands. Update `REQUIREMENTS.md`, the README, or examples when behavior or
	 configuration changes.
7. Close with a concise summary and concrete test results. State remaining
	 risks or unverified acceptance criteria.

## Technical Conventions

- Supported Python version: 3.10 or newer. Source is under
	`src/pixstar_uploader/`; tests are under `tests/`.
- Follow existing type annotations and module boundaries. Reuse existing
	abstractions and test fixtures instead of introducing parallel mechanisms.
- Formatting: Black, line length 88. Linting: Ruff with the rules configured
	in `pyproject.toml`.
- Add dependencies only when the standard library or existing dependencies
	cannot reasonably meet the requirement; document them in project
	configuration.
- Do not modify credentials, local `config.yaml`, generated artifacts, or
	unrelated user changes as part of an unrelated task.
