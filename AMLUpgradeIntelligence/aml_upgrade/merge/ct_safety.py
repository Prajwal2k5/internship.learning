
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from aml_upgrade.merge.ct_generator import run_ct_generation


BACKUP_SCHEMA_VERSION = 1


def _sha256(path: Path) -> str:
    """Calculate the SHA-256 hash of a file."""
    digest = hashlib.sha256()

    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)

    return digest.hexdigest()


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    """Write JSON data to a file."""
    path.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )


def _safe_files(root: Path) -> list[Path]:
    """Return regular files while rejecting symlinks."""
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"Directory is missing or unsafe: {root}")

    files: list[Path] = []

    for current, directories, filenames in os.walk(
        root,
        followlinks=False,
    ):
        current_path = Path(current)

        for name in directories:
            candidate = current_path / name

            if candidate.is_symlink():
                raise ValueError(
                    f"Symlink directory is not allowed: {candidate}"
                )

        for name in filenames:
            candidate = current_path / name

            if candidate.is_symlink() or not candidate.is_file():
                raise ValueError(
                    f"Non-regular file is not allowed: {candidate}"
                )

            files.append(candidate)

    return sorted(files)


def _paths_overlap(first: Path, second: Path) -> bool:
    """Check whether two resolved paths overlap."""
    return (
        first == second
        or first.is_relative_to(second)
        or second.is_relative_to(first)
    )


def _create_backup(
    source_dir: Path,
    backup_dir: Path,
) -> dict[str, Any]:
    """Create a staged, hash-verified backup."""
    if source_dir.is_symlink():
        raise ValueError("CT source directory cannot be a symlink.")

    if backup_dir.exists() or backup_dir.is_symlink():
        raise FileExistsError(
            f"Backup destination already exists: {backup_dir}"
        )

    source_dir = source_dir.resolve()
    backup_dir = backup_dir.resolve()

    if not source_dir.is_dir():
        raise FileNotFoundError(
            f"CT directory not found: {source_dir}"
        )

    if _paths_overlap(source_dir, backup_dir):
        raise ValueError(
            "Backup directory must be separate from the CT directory."
        )

    source_files = _safe_files(source_dir)

    backup_dir.parent.mkdir(parents=True, exist_ok=True)

    staging = Path(
        tempfile.mkdtemp(
            prefix="ct_backup_staging_",
            dir=str(backup_dir.parent),
        )
    )

    try:
        payload_dir = staging / "payload"
        payload_dir.mkdir()

        records: list[dict[str, Any]] = []

        for source_file in source_files:
            relative = source_file.relative_to(source_dir)
            target_file = payload_dir / relative

            target_file.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            shutil.copy2(source_file, target_file)

            records.append(
                {
                    "path": relative.as_posix(),
                    "size": source_file.stat().st_size,
                    "sha256": _sha256(source_file),
                }
            )

        manifest = {
            "schema_version": BACKUP_SCHEMA_VERSION,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "source_directory": str(source_dir),
            "file_count": len(records),
            "files": records,
        }

        _write_json(
            staging / "backup_manifest.json",
            manifest,
        )

        # Verify the copied files before publishing the backup.
        for record in records:
            copied_file = payload_dir / PurePosixPath(record["path"])

            if (
                not copied_file.is_file()
                or copied_file.stat().st_size != record["size"]
                or _sha256(copied_file) != record["sha256"]
            ):
                raise ValueError(
                    f"Backup copy verification failed: {record['path']}"
                )

        if backup_dir.exists():
            raise FileExistsError(
                f"Backup destination already exists: {backup_dir}"
            )

        os.replace(staging, backup_dir)

        return {
            "status": "BACKUP_CREATED",
            "backup_dir": str(backup_dir),
            "files_backed_up": len(records),
        }

    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

        raise


def create_ct_backup(
    ct_directory: str | Path,
    backup_directory: str | Path,
) -> dict[str, Any]:
    """
    Create a new immutable, hash-verified copy of a generated CT.

    Existing backup directories are never overwritten.
    """
    return _create_backup(
        Path(ct_directory),
        Path(backup_directory),
    )


def _verify_backup(
    backup_dir: Path,
) -> tuple[dict[str, Any], Path]:
    """Verify the backup manifest and every payload file."""
    if backup_dir.is_symlink():
        raise ValueError("Backup directory cannot be a symlink.")

    backup_dir = backup_dir.resolve()

    if not backup_dir.is_dir():
        raise FileNotFoundError(
            f"Backup directory not found: {backup_dir}"
        )

    manifest_path = backup_dir / "backup_manifest.json"
    payload_dir = backup_dir / "payload"

    if (
        manifest_path.is_symlink()
        or not manifest_path.is_file()
        or payload_dir.is_symlink()
        or not payload_dir.is_dir()
    ):
        raise ValueError(
            "Backup is missing its manifest or payload directory."
        )

    manifest = json.loads(
        manifest_path.read_text(encoding="utf-8")
    )

    if manifest.get("schema_version") != BACKUP_SCHEMA_VERSION:
        raise ValueError(
            "Unsupported CT backup schema version."
        )

    records = manifest.get("files")

    if not isinstance(records, list):
        raise ValueError(
            "Backup manifest has an invalid files list."
        )

    expected: dict[str, dict[str, Any]] = {}

    for record in records:
        if not isinstance(record, dict):
            raise ValueError(
                "Backup manifest contains an invalid file record."
            )

        relative_text = record.get("path")

        if not isinstance(relative_text, str) or not relative_text:
            raise ValueError(
                "Backup manifest contains an invalid file path."
            )

        relative = PurePosixPath(relative_text)

        if (
            not relative.parts
            or relative.is_absolute()
            or ".." in relative.parts
            or "\\" in relative_text
        ):
            raise ValueError(
                "Backup manifest contains an unsafe file path."
            )

        key = relative.as_posix()

        if key in expected:
            raise ValueError(
                "Backup manifest contains duplicate file paths."
            )

        if (
            not isinstance(record.get("size"), int)
            or record["size"] < 0
            or not isinstance(record.get("sha256"), str)
        ):
            raise ValueError(
                f"Invalid backup metadata for: {key}"
            )

        expected[key] = record

    actual_files = _safe_files(payload_dir)

    actual = {
        path.relative_to(payload_dir).as_posix(): path
        for path in actual_files
    }

    if set(actual) != set(expected):
        raise ValueError(
            "Backup file list does not match its manifest."
        )

    for relative, record in expected.items():
        path = actual[relative]

        if path.stat().st_size != record["size"]:
            raise ValueError(
                f"Backup file size mismatch: {relative}"
            )

        if _sha256(path) != record["sha256"]:
            raise ValueError(
                f"Backup hash mismatch: {relative}"
            )

    if manifest.get("file_count") != len(expected):
        raise ValueError(
            "Backup file count does not match its manifest."
        )

    source_directory = manifest.get("source_directory")

    if not isinstance(source_directory, str) or not source_directory:
        raise ValueError(
            "Backup manifest has an invalid source directory."
        )

    return manifest, payload_dir


def restore_ct_backup(
    backup_directory: str | Path,
    recovery_backup_directory: str | Path,
    *,
    expected_ct_directory: str | Path | None = None,
) -> dict[str, Any]:
    """
    Restore a verified backup to its recorded original CT directory.

    Before restoration:
    1. Verify the source backup.
    2. Check the intended destination.
    3. Create a recovery backup of the current CT.
    4. Stage and verify the restore.
    5. Replace the destination safely.

    Deployment approval is never granted by this operation.
    """
    backup_dir = Path(backup_directory)

    manifest, payload_dir = _verify_backup(backup_dir)

    destination = Path(
        manifest["source_directory"]
    ).resolve()

    recovery_dir = Path(
        recovery_backup_directory
    ).resolve()

    # Require an explicit destination match when supplied.
    if expected_ct_directory is not None:
        expected_destination = Path(
            expected_ct_directory
        ).resolve()

        if expected_destination != destination:
            raise ValueError(
                "Backup destination does not match the "
                "explicitly expected CT directory."
            )

    backup_dir = backup_dir.resolve()

    if _paths_overlap(backup_dir, destination):
        raise ValueError(
            "Backup and restore destination must be separate."
        )

    if _paths_overlap(recovery_dir, destination):
        raise ValueError(
            "Recovery backup must be separate from the CT directory."
        )

    if _paths_overlap(recovery_dir, backup_dir):
        raise ValueError(
            "Recovery backup must be separate from the source backup."
        )

    if not destination.is_dir() or destination.is_symlink():
        raise FileNotFoundError(
            f"Original CT directory is missing or unsafe: {destination}"
        )

    displaced = destination.with_name(
        destination.name + ".pre_restore"
    )

    if displaced.exists() or displaced.is_symlink():
        raise FileExistsError(
            f"Restore safety path already exists: {displaced}"
        )

    current_files = _safe_files(destination)

    if not current_files:
        raise ValueError(
            "Current CT directory is empty; refusing automatic restore."
        )

    # Preserve the current CT before replacing it.
    recovery_result = _create_backup(
        destination,
        recovery_dir,
    )

    staging = Path(
        tempfile.mkdtemp(
            prefix="ct_restore_staging_",
            dir=str(destination.parent),
        )
    )

    try:
        # Copy the verified backup into a staging directory.
        for source_file in _safe_files(payload_dir):
            relative = source_file.relative_to(payload_dir)
            target_file = staging / relative

            target_file.parent.mkdir(
                parents=True,
                exist_ok=True,
            )

            shutil.copy2(source_file, target_file)

        # Verify every staged file before touching the current CT.
        for record in manifest["files"]:
            target_file = staging / PurePosixPath(record["path"])

            if (
                not target_file.is_file()
                or target_file.stat().st_size != record["size"]
                or _sha256(target_file) != record["sha256"]
            ):
                raise ValueError(
                    "Staged restore verification failed: "
                    f"{record['path']}"
                )

        staged_files = _safe_files(staging)

        if len(staged_files) != manifest["file_count"]:
            raise ValueError(
                "Staged restore file count does not match the backup."
            )

        # Move the current CT aside before publishing the restored CT.
        os.replace(destination, displaced)

        try:
            os.replace(staging, destination)

        except Exception:
            # Restore the current CT if publishing the staged copy fails.
            os.replace(displaced, destination)
            raise

        # The restore is published. Remove the displaced old directory.
        shutil.rmtree(displaced)

        return {
            "status": "ROLLBACK_COMPLETED",
            "restored_directory": str(destination),
            "files_restored": manifest["file_count"],
            "recovery_backup": recovery_result["backup_dir"],
            "deployment_ready": False,
        }

    except Exception:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)

        # If publication failed after the original CT was moved,
        # put the original directory back.
        if displaced.exists() and not destination.exists():
            os.replace(displaced, destination)

        raise


def run_ct_dry_run(
    manifest_path: str | Path,
    journal_path: str | Path,
    review_queue_path: str | Path,
) -> dict[str, Any]:
    """
    Preview CT generation in temporary storage.

    No permanent Customer Target output is published.
    """
    with tempfile.TemporaryDirectory(
        prefix="aml_ct_dry_run_"
    ) as temporary_root:

        preview_output = (
            Path(temporary_root) / "CustomerTargetPreview"
        )

        result = run_ct_generation(
            manifest_path=manifest_path,
            journal_path=journal_path,
            review_queue_path=review_queue_path,
            output_dir=preview_output,
        )

        report_path = (
            preview_output / "ct_generation_report.json"
        )

        report = json.loads(
            report_path.read_text(encoding="utf-8")
        )

        return {
            "status": "DRY_RUN_COMPLETED",
            "dry_run": True,
            "output_published": False,
            "temporary_output_deleted": True,
            "xml_files_previewed": result["xml_files_generated"],
            "xml_files_validated": result["xml_files_validated"],
            "show_help_updates_previewed": (
                result["show_help_updates_applied"]
            ),
            "show_help_updates_skipped": (
                result["show_help_updates_skipped"]
            ),
            "permission_updates_previewed": (
                result["permission_updates_applied"]
            ),
            "review_queue_items": result["review_queue_items"],
            "deployment_ready": False,
            "preview_report": report,
        }


def main() -> None:
    """Command-line interface for CT safety operations."""
    parser = argparse.ArgumentParser(
        description="AML Customer Target safety operations."
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    # Dry-run command.
    dry = commands.add_parser(
        "dry-run",
        help="Preview CT generation without publishing output.",
    )

    dry.add_argument("--manifest", required=True)
    dry.add_argument("--journal", required=True)
    dry.add_argument("--review", required=True)

    # Backup command.
    backup = commands.add_parser(
        "backup",
        help="Create a verified CT backup.",
    )

    backup.add_argument(
        "--ct-directory",
        required=True,
    )

    backup.add_argument(
        "--backup-directory",
        required=True,
    )

    # Rollback command.
    rollback = commands.add_parser(
        "rollback",
        help="Restore a verified CT backup.",
    )

    rollback.add_argument(
        "--backup-directory",
        required=True,
    )

    rollback.add_argument(
        "--recovery-directory",
        required=True,
    )

    rollback.add_argument(
        "--expected-ct-directory",
        required=True,
        help="Expected original CT directory recorded in the backup.",
    )

    args = parser.parse_args()

    if args.command == "dry-run":
        result = run_ct_dry_run(
            manifest_path=args.manifest,
            journal_path=args.journal,
            review_queue_path=args.review,
        )

    elif args.command == "backup":
        result = create_ct_backup(
            ct_directory=args.ct_directory,
            backup_directory=args.backup_directory,
        )

    elif args.command == "rollback":
        result = restore_ct_backup(
            backup_directory=args.backup_directory,
            recovery_backup_directory=args.recovery_directory,
            expected_ct_directory=args.expected_ct_directory,
        )

    else:
        parser.error("Unsupported command.")
        return

    print(
        json.dumps(
            result,
            indent=2,
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
