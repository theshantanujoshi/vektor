"""File cleanup within trusted observation and telemetry capture roots."""

from __future__ import annotations

import stat
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from vektor.practice.deletion_models import SourceFileDeletionResult, UnsafeSourcePathError


def check_cleanup_path(raw_path: str, roots: Iterable[Path], suffixes: Iterable[str]) -> Path:
    path = Path(raw_path)
    if (
        not path.is_absolute()
        or raw_path.startswith(("\\\\", "//"))
        or ".." in path.parts
        or ":" in raw_path[len(path.drive):]
        or path.suffix.lower() not in suffixes
    ):
        raise UnsafeSourcePathError("Invalid absolute telemetry path")
    if not any(path.is_relative_to(root.absolute()) for root in roots):
        raise UnsafeSourcePathError("Path is outside the registered cleanup directories")
    reparse_point = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    for enclosing in reversed(path.parents):
        info = enclosing.lstat()
        if not stat.S_ISDIR(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & reparse_point
        ):
            raise UnsafeSourcePathError(f"Unsafe cleanup ancestor: {enclosing}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if not stat.S_ISREG(info.st_mode) or getattr(info, "st_file_attributes", 0) & reparse_point:
        raise UnsafeSourcePathError("Cleanup target must be a regular file")
    return path


def unlink_capture(
    raw_path: str,
    kind: Literal["obs_npz", "source_capture"],
    roots: Iterable[Path],
    suffixes: Iterable[str],
    *,
    validate_identity: Callable[[Path], None] | None = None,
) -> SourceFileDeletionResult:
    try:
        path = check_cleanup_path(raw_path, roots, suffixes)
        try:
            if validate_identity is not None:
                validate_identity(path)
            path.unlink()
        except FileNotFoundError:
            return SourceFileDeletionResult(file_path=raw_path, file_kind=kind,
                                            status="already_missing")
    except UnsafeSourcePathError as exc:
        return SourceFileDeletionResult(file_path=raw_path, file_kind=kind,
                                        status="rejected_unsafe", detail=str(exc))
    except OSError as exc:
        return SourceFileDeletionResult(file_path=raw_path, file_kind=kind,
                                        status="failed_transient", detail=str(exc))
    return SourceFileDeletionResult(file_path=raw_path, file_kind=kind, status="unlinked")
