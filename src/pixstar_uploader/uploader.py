"""Album synchronisation: turn scanned batches into Pix-Star uploads.

The uploader is the orchestration layer between the local view of the world
(:class:`AlbumBatch` plus the :class:`ManifestStore`) and the remote Pix-Star
:class:`PixstarClient`. It is deliberately free of any scanning or scheduling
logic so it can be unit-tested with fake collaborators.
"""

from __future__ import annotations

import hashlib
import logging
import mimetypes
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .models import AlbumBatch
from .pixstar import Album, Photo, PixstarClient, PixstarError
from .state import ManifestStore, TrackedFile

logger = logging.getLogger(__name__)

_DEFAULT_MIME = "image/jpeg"


@dataclass
class UploadResult:
    """Outcome for a single album batch."""

    album_name: str
    uploaded: int = 0
    skipped: int = 0
    failed: int = 0
    deleted_photos: int = 0
    deleted_albums: int = 0


@dataclass
class UploadSummary:
    """Aggregated outcome of a sync run."""

    results: list[UploadResult] = field(default_factory=list)

    @property
    def uploaded(self) -> int:
        return sum(r.uploaded for r in self.results)

    @property
    def skipped(self) -> int:
        return sum(r.skipped for r in self.results)

    @property
    def failed(self) -> int:
        return sum(r.failed for r in self.results)

    @property
    def deleted_photos(self) -> int:
        return sum(r.deleted_photos for r in self.results)

    @property
    def deleted_albums(self) -> int:
        return sum(r.deleted_albums for r in self.results)


@dataclass(frozen=True)
class _DesiredPhoto:
    path: Path
    record: TrackedFile


@dataclass
class _MirrorGroup:
    incoming: list[_DesiredPhoto] = field(default_factory=list)
    stale: list[TrackedFile] = field(default_factory=list)
    deletions: list[Photo] = field(default_factory=list)
    updates: list[tuple[TrackedFile, TrackedFile]] = field(default_factory=list)
    blocked: bool = False


@dataclass
class _MirrorAlbum:
    album_name: str
    album: Album | None
    photos: list[Photo]
    groups: dict[str, _MirrorGroup]
    delete_entirely: bool = False
    protect_remote: bool = False


class Uploader:
    """Uploads new files of each batch, recording progress in the manifest."""

    def __init__(
        self,
        client: PixstarClient,
        state: ManifestStore,
        *,
        album_image_limit: int = 3000,
    ) -> None:
        self._client = client
        self._state = state
        self._album_image_limit = album_image_limit

    def sync(
        self,
        batches: list[AlbumBatch],
        *,
        mirror: bool = False,
        dry_run: bool = False,
        should_stop: Callable[[], bool] | None = None,
    ) -> UploadSummary:
        """Upload new files or reconcile tracked Pix-Star content."""

        if mirror:
            return self._sync_mirror(batches, dry_run=dry_run, should_stop=should_stop)

        summary = UploadSummary()
        if not batches:
            return summary

        # Fetch the remote album list once and keep it updated as we create new
        # albums, so we never re-query per batch.
        index = self._client.albums_by_name()
        for batch in batches:
            if should_stop is not None and should_stop():
                break
            summary.results.append(self._sync_batch(batch, index, should_stop))
        return summary

    def _sync_mirror(
        self,
        batches: list[AlbumBatch],
        *,
        dry_run: bool,
        should_stop: Callable[[], bool] | None = None,
    ) -> UploadSummary:
        summary = UploadSummary()
        results: dict[str, UploadResult] = {}
        incomplete_albums: set[str] = set()
        unreadable_names: dict[str, set[str]] = defaultdict(set)
        local_album_names = {batch.album_name for batch in batches}
        desired: dict[str, dict[str, list[_DesiredPhoto]]] = defaultdict(
            lambda: defaultdict(list)
        )
        batch_by_path = {path: batch for batch in batches for path in batch.files}

        for batch in batches:
            result = results.setdefault(
                batch.album_name, UploadResult(batch.album_name)
            )
            if len(batch.files) > self._album_image_limit:
                logger.warning(
                    "folder %s has %d images, exceeding the Pix-Star album limit of "
                    "%d; uploading all of them anyway",
                    batch.source_folder,
                    len(batch.files),
                    self._album_image_limit,
                )
            for path in batch.files:
                if should_stop is not None and should_stop():
                    summary.results = list(results.values())
                    return summary
                try:
                    digest = _file_sha256(path)
                except OSError as exc:
                    logger.error("could not read %s for mirror sync: %s", path, exc)
                    result.failed += 1
                    incomplete_albums.add(batch.album_name)
                    unreadable_names[batch.album_name].add(path.name)
                    continue
                desired[batch.album_name][path.name].append(
                    _DesiredPhoto(
                        path=path,
                        record=TrackedFile(
                            path=str(path.resolve()), name=path.name, sha256=digest
                        ),
                    )
                )

        remote_index = self._client.albums_by_name()
        album_names = (
            self._state.tracked_albums() | local_album_names | set(remote_index)
        )
        if not album_names:
            return summary
        plans: list[_MirrorAlbum] = []

        for album_name in sorted(album_names):
            result = results.setdefault(album_name, UploadResult(album_name))
            album = remote_index.get(album_name)
            delete_entirely = album is not None and album_name not in local_album_names
            photos = (
                self._client.album_photos(album)
                if album is not None and not delete_entirely
                else []
            )
            old_by_name: dict[str, list[TrackedFile]] = defaultdict(list)
            for record in self._state.tracked_files(album_name):
                old_by_name[record.name].append(record)

            groups: dict[str, _MirrorGroup] = {}
            photos_by_name: dict[str, list[Photo]] = defaultdict(list)
            photos_by_id = {photo.id: photo for photo in photos}
            for photo in photos:
                photos_by_name[photo.name].append(photo)
            all_names = (
                set(old_by_name)
                | set(desired.get(album_name, {}))
                | set(photos_by_name)
                | unreadable_names.get(album_name, set())
            )

            for name in sorted(all_names):
                old = old_by_name.get(name, [])
                wanted = desired.get(album_name, {}).get(name, [])
                remote = photos_by_name.get(name, [])
                group = _MirrorGroup()
                groups[name] = group

                if name in unreadable_names.get(album_name, set()):
                    group.blocked = True
                    logger.warning(
                        "deferring mirror reconciliation for unreadable file %s/%s",
                        album_name,
                        name,
                    )
                    continue

                old_keys = Counter(_record_key(item) for item in old)
                wanted_keys = Counter(_record_key(item.record) for item in wanted)
                if old and old_keys == wanted_keys and len(remote) == len(old):
                    result.skipped += len(wanted)
                    if len(old) == 1 and len(remote) == 1:
                        updated = TrackedFile(
                            path=old[0].path,
                            name=old[0].name,
                            sha256=old[0].sha256,
                            remote_id=remote[0].id,
                        )
                        if updated != old[0]:
                            group.updates.append((old[0], updated))
                    continue

                if len(wanted) > 1:
                    matched_records: list[TrackedFile] = []
                    retained_photo_ids: set[str] = set()
                    for wanted_photo in wanted:
                        matched = next(
                            (
                                record
                                for record in old
                                if record not in matched_records
                                and _record_key(record)
                                == _record_key(wanted_photo.record)
                            ),
                            None,
                        )
                        if matched is None:
                            group.incoming.append(wanted_photo)
                            continue
                        remote_photo = (
                            photos_by_id.get(matched.remote_id)
                            if matched.remote_id is not None
                            else None
                        )
                        if remote_photo is None:
                            group.incoming.append(wanted_photo)
                            continue
                        matched_records.append(matched)
                        retained_photo_ids.add(remote_photo.id)
                    group.stale = [
                        record for record in old if record not in matched_records
                    ]
                    group.deletions = [
                        photo for photo in remote if photo.id not in retained_photo_ids
                    ]
                elif not old:
                    if remote:
                        group.deletions = list(remote)
                        group.incoming = list(wanted)
                    else:
                        group.incoming = list(wanted)
                else:
                    desired_record = wanted[0].record if wanted else None
                    matched_old = next(
                        (
                            record
                            for record in old
                            if desired_record is not None
                            and _record_key(record) == _record_key(desired_record)
                        ),
                        None,
                    )
                    stale_records = [record for record in old if record != matched_old]
                    photo_by_record: dict[TrackedFile, Photo] = {}
                    claimed_photo_ids: set[str] = set()
                    for record in old:
                        if record.remote_id is None:
                            continue
                        photo = photos_by_id.get(record.remote_id)
                        if photo is not None:
                            photo_by_record[record] = photo
                            claimed_photo_ids.add(photo.id)

                    untracked_records = [
                        record
                        for record in old
                        if record.remote_id is None and record not in photo_by_record
                    ]
                    unclaimed_photos = [
                        photo for photo in remote if photo.id not in claimed_photo_ids
                    ]
                    if untracked_records and unclaimed_photos:
                        if len(untracked_records) == 1 and len(unclaimed_photos) == 1:
                            record = untracked_records[0]
                            photo = unclaimed_photos[0]
                            photo_by_record[record] = photo
                            claimed_photo_ids.add(photo.id)
                            updated = TrackedFile(
                                path=record.path,
                                name=record.name,
                                sha256=record.sha256,
                                remote_id=photo.id,
                            )
                            group.updates.append((record, updated))
                        elif (
                            not wanted
                            and len(untracked_records) == len(unclaimed_photos)
                            and len(untracked_records) == len(old)
                        ):
                            group.deletions = list(unclaimed_photos)
                            claimed_photo_ids.update(
                                photo.id for photo in unclaimed_photos
                            )
                            photo_by_record.update(
                                zip(untracked_records, unclaimed_photos, strict=True)
                            )
                        else:
                            group.blocked = True

                    if not group.blocked:
                        unknown_photos = [
                            photo
                            for photo in remote
                            if photo.id not in claimed_photo_ids
                        ]
                        incoming = []
                        if wanted and (
                            matched_old is None or matched_old not in photo_by_record
                        ):
                            incoming = list(wanted)
                        group.incoming = incoming
                        group.stale = stale_records
                        group.deletions.extend(
                            photo_by_record[record]
                            for record in stale_records
                            if record in photo_by_record
                        )
                        group.deletions.extend(unknown_photos)
                        if matched_old is not None and matched_old in photo_by_record:
                            result.skipped += 1

                if group.blocked:
                    group.incoming.clear()
                    group.stale.clear()
                    group.deletions.clear()
                    group.updates.clear()
                    result.failed += max(1, len(wanted))
                    logger.warning(
                        "mirror sync for %s/%s is ambiguous or conflicts with an "
                        "unmanaged Pix-Star photo; leaving it unchanged",
                        album_name,
                        name,
                    )
            plans.append(
                _MirrorAlbum(
                    album_name,
                    album,
                    photos,
                    groups,
                    delete_entirely=delete_entirely,
                    protect_remote=album_name in incomplete_albums,
                )
            )

        for album_name in sorted(incomplete_albums):
            logger.warning(
                "continuing mirror sync, but preserving remote content in album %r "
                "because at least one source file could not be read",
                album_name,
            )

        planned_uploads = sum(
            len(group.incoming)
            for plan in plans
            for group in plan.groups.values()
            if not group.blocked
        )
        planned_photo_deletions = sum(
            len(group.deletions)
            for plan in plans
            if not plan.protect_remote and not plan.delete_entirely
            for group in plan.groups.values()
            if not group.blocked
        )
        planned_album_deletions = sum(plan.delete_entirely for plan in plans)
        logger.info(
            "mirror plan: local_albums=%d remote_albums=%d uploads=%d "
            "photos_to_delete=%d albums_to_delete=%d protected_albums=%d dry_run=%s",
            len(local_album_names),
            len(remote_index),
            planned_uploads,
            planned_photo_deletions,
            planned_album_deletions,
            len(incomplete_albums),
            dry_run,
        )

        if dry_run:
            self._log_mirror_plan(plans)
            summary.results = list(results.values())
            return summary

        # Upload to every destination before removing stale photos from any album.
        successful_uploads: dict[tuple[str, str], list[_DesiredPhoto]] = defaultdict(
            list
        )
        completed_uploads = 0
        for plan in plans:
            if should_stop is not None and should_stop():
                break
            result = results[plan.album_name]
            incoming = [
                photo
                for group in plan.groups.values()
                if not group.blocked
                for photo in group.incoming
            ]
            if not incoming:
                continue
            try:
                album = plan.album or self._ensure_album(plan.album_name, remote_index)
            except PixstarError as exc:
                result.failed += len(incoming)
                logger.error(
                    "could not ensure album %r exists: %s", plan.album_name, exc
                )
                continue
            plan.album = album
            for photo in incoming:
                if should_stop is not None and should_stop():
                    break
                if self._upload_file(album, photo.path, batch_by_path[photo.path]):
                    result.uploaded += 1
                    successful_uploads[(plan.album_name, photo.record.name)].append(
                        photo
                    )
                else:
                    result.failed += 1
                completed_uploads += 1
                if completed_uploads % 100 == 0 or completed_uploads == planned_uploads:
                    logger.info(
                        "mirror upload progress: %d/%d attempts complete "
                        "(uploaded=%d failed=%d)",
                        completed_uploads,
                        planned_uploads,
                        sum(item.uploaded for item in results.values()),
                        sum(item.failed for item in results.values()),
                    )

        for plan in plans:
            if plan.album is None:
                continue
            uploaded_names = {
                name
                for album_name, name in successful_uploads
                if album_name == plan.album_name
            }
            if not uploaded_names:
                continue
            try:
                after_upload = self._client.album_photos(plan.album)
            except PixstarError as exc:
                logger.error("could not verify uploads in %r: %s", plan.album_name, exc)
                continue
            original_photo_ids = {photo.id for photo in plan.photos}
            new_photos_by_name: dict[str, list[Photo]] = defaultdict(list)
            for photo in after_upload:
                if photo.id not in original_photo_ids:
                    new_photos_by_name[photo.name].append(photo)
            for name in uploaded_names:
                candidates = new_photos_by_name.get(name, [])
                uploads = successful_uploads[(plan.album_name, name)]
                if len(candidates) == len(uploads):
                    for desired_photo, remote_photo in zip(
                        uploads, candidates, strict=True
                    ):
                        try:
                            self._state.mark_uploaded(
                                plan.album_name,
                                desired_photo.record.name,
                                source_folder=desired_photo.path.parent,
                                source_path=desired_photo.path.resolve(),
                                sha256=desired_photo.record.sha256,
                                remote_id=remote_photo.id,
                            )
                        except OSError as exc:
                            plan.protect_remote = True
                            results[plan.album_name].failed += 1
                            logger.error(
                                "could not record verified upload marker for %s in "
                                "album %r: %s",
                                desired_photo.path,
                                plan.album_name,
                                exc,
                            )

        if should_stop is not None and should_stop():
            summary.results = list(results.values())
            return summary

        for plan in plans:
            if should_stop is not None and should_stop():
                break
            result = results[plan.album_name]
            if plan.delete_entirely:
                try:
                    self._client.delete_albums([plan.album])
                except PixstarError as exc:
                    result.failed += 1
                    logger.error(
                        "could not delete remote-only album %r: %s",
                        plan.album_name,
                        exc,
                    )
                    continue
                result.deleted_albums += 1
                try:
                    self._state.clear_album(plan.album_name)
                except OSError as exc:
                    result.failed += 1
                    logger.error(
                        "could not clear marker for deleted album %r: %s",
                        plan.album_name,
                        exc,
                    )
                logger.info("deleted remote-only Pix-Star album %r", plan.album_name)
                continue
            records = self._state.tracked_files(plan.album_name)
            changed = False
            for name, group in plan.groups.items():
                if group.blocked:
                    continue
                for previous, updated in group.updates:
                    try:
                        records[records.index(previous)] = updated
                        changed = True
                    except ValueError:
                        pass
                if group.incoming and len(
                    successful_uploads.get((plan.album_name, name), [])
                ) != len(group.incoming):
                    continue
                if plan.protect_remote:
                    continue
                if group.deletions:
                    try:
                        self._client.delete_photos(plan.album, group.deletions)
                        result.deleted_photos += len(group.deletions)
                        logger.info(
                            "removed %d stale photo(s) from album %r",
                            len(group.deletions),
                            plan.album_name,
                        )
                    except PixstarError as exc:
                        result.failed += max(1, len(group.deletions))
                        logger.error(
                            "could not remove stale photos from %r: %s",
                            plan.album_name,
                            exc,
                        )
                        continue
                if group.stale:
                    stale_keys = Counter(_record_key(item) for item in group.stale)
                    remaining = []
                    for record in records:
                        key = _record_key(record)
                        if stale_keys[key]:
                            stale_keys[key] -= 1
                            changed = True
                        else:
                            remaining.append(record)
                    records = remaining

            if changed:
                try:
                    self._state.set_tracked_files(plan.album_name, records)
                except OSError as exc:
                    result.failed += 1
                    logger.error(
                        "could not update marker for album %r: %s",
                        plan.album_name,
                        exc,
                    )

            if (
                not desired.get(plan.album_name)
                and not plan.protect_remote
                and plan.album_name in self._state.tracked_albums()
            ):
                if plan.album is None:
                    try:
                        self._state.clear_album(plan.album_name)
                    except OSError as exc:
                        result.failed += 1
                        logger.error(
                            "could not clear missing marker for album %r: %s",
                            plan.album_name,
                            exc,
                        )
                    continue
                try:
                    remaining_photos = self._client.album_photos(plan.album)
                except PixstarError as exc:
                    logger.error(
                        "could not verify empty album %r: %s", plan.album_name, exc
                    )
                    continue
                if not remaining_photos:
                    try:
                        self._client.delete_albums([plan.album])
                    except PixstarError as exc:
                        result.failed += 1
                        logger.error(
                            "could not delete empty managed album %r: %s",
                            plan.album_name,
                            exc,
                        )
                        continue
                    result.deleted_albums += 1
                    try:
                        self._state.clear_album(plan.album_name)
                    except OSError as exc:
                        result.failed += 1
                        logger.error(
                            "could not clear marker for empty album %r: %s",
                            plan.album_name,
                            exc,
                        )
                    logger.info(
                        "deleted empty managed Pix-Star album %r", plan.album_name
                    )
                else:
                    logger.warning(
                        "keeping managed album %r because it contains untracked photos",
                        plan.album_name,
                    )

        summary.results = list(results.values())
        return summary

    def _log_mirror_plan(self, plans: list[_MirrorAlbum]) -> None:
        for plan in plans:
            if plan.protect_remote:
                logger.info(
                    "dry run: would defer remote deletions in album %r because a "
                    "source file could not be read",
                    plan.album_name,
                )
            if plan.delete_entirely:
                logger.info(
                    "dry run: would delete Pix-Star album absent from local sources %r",
                    plan.album_name,
                )
                continue
            for _name, group in plan.groups.items():
                if group.blocked:
                    continue
                for photo in group.incoming:
                    logger.info(
                        "dry run: would upload %s -> album %r",
                        photo.path,
                        plan.album_name,
                    )
                if not plan.protect_remote:
                    for photo in group.deletions:
                        logger.info(
                            "dry run: would delete %s from album %r",
                            photo.name,
                            plan.album_name,
                        )
            if plan.album is not None and not any(
                group.blocked for group in plan.groups.values()
            ):
                desired_album = any(
                    group.incoming or not group.stale for group in plan.groups.values()
                )
                deleted_ids = {
                    photo.id
                    for group in plan.groups.values()
                    for photo in group.deletions
                }
                remains = any(photo.id not in deleted_ids for photo in plan.photos)
                if not desired_album and not remains:
                    logger.info(
                        "dry run: would delete empty managed album %r", plan.album_name
                    )
            elif (
                plan.album is None
                and plan.album_name in self._state.tracked_albums()
                and not any(group.incoming for group in plan.groups.values())
                and not any(group.blocked for group in plan.groups.values())
            ):
                logger.info(
                    "dry run: would clear missing managed album marker %r",
                    plan.album_name,
                )

    def _sync_batch(
        self,
        batch: AlbumBatch,
        index: dict[str, Album],
        should_stop: Callable[[], bool] | None = None,
    ) -> UploadResult:
        result = UploadResult(album_name=batch.album_name)

        already = self._state.uploaded_names(batch.album_name)
        pending = [f for f in batch.files if f.name not in already]
        result.skipped = len(batch.files) - len(pending)

        if len(batch.files) > self._album_image_limit:
            logger.warning(
                "folder %s has %d images, exceeding the Pix-Star album limit of "
                "%d; uploading all of them anyway",
                batch.source_folder,
                len(batch.files),
                self._album_image_limit,
            )

        if not pending:
            return result

        try:
            album = self._ensure_album(batch.album_name, index)
        except PixstarError as exc:
            logger.error("could not ensure album %r exists: %s", batch.album_name, exc)
            result.failed = len(pending)
            return result

        for file_path in pending:
            if should_stop is not None and should_stop():
                break
            if self._upload_file(album, file_path, batch):
                result.uploaded += 1
            else:
                result.failed += 1
        return result

    def _ensure_album(self, name: str, index: dict[str, Album]) -> Album:
        album = index.get(name)
        if album is not None:
            return album
        album = self._client.create_album(name)
        index[name] = album
        logger.info("created album %r", name)
        return album

    def _upload_file(self, album: Album, file_path: Path, batch: AlbumBatch) -> bool:
        mime_type, _ = mimetypes.guess_type(file_path.name)
        try:
            digest = _file_sha256(file_path)
            with open(file_path, "rb") as handle:
                self._client.upload_photo(
                    album, handle, file_path.name, mime_type or _DEFAULT_MIME
                )
        except (PixstarError, OSError) as exc:
            logger.error("failed to upload %s: %s", file_path, exc)
            return False

        # Record success immediately so an interrupted run never re-uploads a
        # file that already made it to the frame.
        try:
            self._state.mark_uploaded(
                batch.album_name,
                file_path.name,
                source_folder=batch.source_folder,
                source_path=file_path.resolve(),
                sha256=digest,
            )
        except OSError as exc:
            logger.error("could not record upload marker for %s: %s", file_path, exc)
            return False
        logger.info("uploaded %s -> album %r", file_path.name, batch.album_name)
        return True


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _record_key(record: TrackedFile) -> tuple[str | None, str, str | None]:
    return record.path, record.name, record.sha256
