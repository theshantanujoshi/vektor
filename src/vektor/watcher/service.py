"""Operational folder watcher orchestration with settle gating, dedup, and recovery."""

from __future__ import annotations

import contextlib
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

from vektor.pipeline import analyze_run_against_references, ingest_run
from vektor.practice.fingerprint import DeletedRunTombstoneError
from vektor.practice.tombstones import RunPendingDeletionError, list_pending_delete_run_ids
from vektor.storage.store import LocalRunStore
from vektor.watcher.db import (
    AnalysisStatus,
    IngestReceiptRecord,
    WatchedSourceRecord,
    WatcherStore,
    configure_wal_sqlite,
    normalize_path,
    normalize_path_str,
    utc_now_iso,
)
from vektor.watcher.readiness import (
    SUPPORTED_TELEMETRY_EXTENSIONS,
    IgnoredCaptureError,
    PermanentCaptureError,
    TransientReadinessError,
    probe_telemetry_file,
)

_logger = logging.getLogger(__name__)


@dataclass
class _PendingCandidate:
    path: Path
    source_id: str
    last_size: int
    last_mtime_ns: int
    stable_since: float


class _TelemetryEventHandler(FileSystemEventHandler):
    """Watchdog bridge forwarding relevant telemetry filesystem events into candidate queue."""

    def __init__(self, on_path: Callable[[Path], None], on_delete: Callable[[Path], None]) -> None:
        self._on_path = on_path
        self._on_delete = on_delete

    @staticmethod
    def _is_candidate(src_path: str | bytes) -> Path | None:
        raw = src_path.decode("utf-8", errors="ignore") if isinstance(src_path, bytes) else src_path
        path = Path(raw)
        if path.suffix.lower() not in SUPPORTED_TELEMETRY_EXTENSIONS:
            return None
        return path

    def on_created(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        candidate = self._is_candidate(event.src_path)
        if candidate is not None:
            self._on_path(candidate)

    def on_modified(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        candidate = self._is_candidate(event.src_path)
        if candidate is not None:
            self._on_path(candidate)

    def on_moved(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        src = self._is_candidate(event.src_path)
        if src is not None:
            self._on_delete(src)
        dest_path = getattr(event, "dest_path", None)
        if dest_path is not None:
            dst = self._is_candidate(dest_path)
            if dst is not None:
                self._on_path(dst)

    def on_deleted(self, event: FileSystemEvent) -> None:
        if event.is_directory:
            return
        src = self._is_candidate(event.src_path)
        if src is not None:
            self._on_delete(src)


class TelemetryWatcherService:
    """Single-owner filesystem watcher enforcing M2-B readiness, idempotency, and invariants."""

    def __init__(
        self,
        *,
        run_store: LocalRunStore,
        watcher_store: WatcherStore,
        owner_mode: str = "embedded",
        settle_seconds: float = 1.75,
        sweep_interval_seconds: float = 1.0,
        full_scan_interval_seconds: float = 12.0,
        max_transient_retries: int = 5,
        retry_base_seconds: float = 1.0,
        scan_existing_default: bool = True,
        on_ingested: Callable[[str], None] | None = None,
        on_stopped: Callable[[], None] | None = None,
    ) -> None:
        self.run_store = run_store
        self.watcher_store = watcher_store
        self.owner_mode = owner_mode
        self.settle_seconds = max(0.0, float(settle_seconds))
        self.sweep_interval_seconds = max(0.05, float(sweep_interval_seconds))
        self.full_scan_interval_seconds = max(0.5, float(full_scan_interval_seconds))
        self.max_transient_retries = max(1, int(max_transient_retries))
        self.retry_base_seconds = max(0.05, float(retry_base_seconds))
        self.scan_existing_default = scan_existing_default
        self._on_ingested = on_ingested
        self._on_stopped = on_stopped

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._wakeup = threading.Event()
        self._paused = False
        self._worker: threading.Thread | None = None
        self._observer: Any = None
        self._watched_dirs: dict[str, tuple[str, bool, Any]] = {}
        self._pending: dict[str, _PendingCandidate] = {}
        self._baseline_skip: dict[str, tuple[int, int]] = {}
        self._initialized_new_only_sources: set[str] = set()
        self._last_full_scan_mono = 0.0

    @property
    def is_running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    @property
    def is_paused(self) -> bool:
        return self._paused

    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def start(self) -> None:
        """Start background watchdog observer and settle/reconciliation worker."""
        if self.is_running:
            return
        configure_wal_sqlite(self.run_store.db_path)
        self._stop_event.clear()
        self._sync_observer_watches()
        self._record_baseline_skips()
        self.watcher_store.set_runtime_state(
            owner_mode="external" if self.owner_mode == "external" else "embedded",
            owner_pid=os.getpid(),
            state="paused" if self._paused else "running",
        )
        self._worker = threading.Thread(
            target=self._run_loop, name="vektor-watcher", daemon=True
        )
        self._worker.start()

    def stop(self, *, timeout_s: float = 5.0) -> bool:
        """Request shutdown; keep ownership until the worker actually exits."""
        self._stop_event.set()
        self._wakeup.set()
        if self._worker is not None:
            self._worker.join(timeout=timeout_s)
            if self._worker.is_alive():
                return False
            self._worker = None
        self._stop_observer()
        try:
            self.watcher_store.set_runtime_state(
                owner_mode="disabled",
                owner_pid=None,
                state="disabled",
            )
        except Exception:  # pragma: no cover - defensive shutdown guard
            _logger.debug("Ignoring watcher state update failure during shutdown", exc_info=True)

        return True

    def pause(self) -> None:
        self._paused = True
        self.watcher_store.set_runtime_state(
            owner_mode="external" if self.owner_mode == "external" else "embedded",
            owner_pid=os.getpid(),
            state="paused",
        )

    def resume(self) -> None:
        self._paused = False
        self.watcher_store.set_runtime_state(
            owner_mode="external" if self.owner_mode == "external" else "embedded",
            owner_pid=os.getpid(),
            state="running",
        )
        self.trigger_rescan()

    def trigger_rescan(self) -> None:
        """Schedule an immediate directory walk + settle evaluation."""
        with self._lock:
            self._last_full_scan_mono = 0.0
        self._sync_observer_watches()
        self._wakeup.set()

    def enqueue_retry(self, source_paths: list[str] | None = None) -> list[str]:
        """Reset failed/ignored receipts back to pending and re-enqueue on next sweep."""
        reset_paths = self.watcher_store.reset_receipts_for_retry(source_paths)
        sources = {s.source_id: s for s in self.watcher_store.list_sources(enabled_only=True)}
        now_mono = time.monotonic()
        with self._lock:
            for sp in reset_paths:
                path = Path(sp)
                rec = self.watcher_store.get_receipt(sp)
                if rec is None or rec.source_id not in sources or not path.is_file():
                    continue
                st = path.stat()
                self._pending[sp] = _PendingCandidate(
                    path=path,
                    source_id=rec.source_id,
                    last_size=int(st.st_size),
                    last_mtime_ns=int(st.st_mtime_ns),
                    stable_since=now_mono - self.settle_seconds,
                )
        self.trigger_rescan()
        return reset_paths

    def run_once(self, *, wait_for_settle: bool = True) -> dict[str, int]:
        """Execute one deterministic reconciliation + settle pass cleanly."""
        configure_wal_sqlite(self.run_store.db_path)
        self._record_baseline_skips()
        self._scan_all_sources(update_baseline_only=False)
        if wait_for_settle and self.settle_seconds > 0 and self._pending:
            time.sleep(self.settle_seconds + 0.02)
        summary = self._process_pending_once(force_ready_if_wait_elapsed=wait_for_settle)
        self.watcher_store.set_runtime_state(
            owner_mode="external" if self.owner_mode == "external" else "embedded",
            owner_pid=os.getpid(),
            state="paused" if self._paused else "running",
            last_scan_at=utc_now_iso(),
        )
        return summary

    # ------------------------------------------------------------------
    # Internal orchestration
    # ------------------------------------------------------------------
    def _run_loop(self) -> None:
        try:
            while not self._stop_event.is_set():
                try:
                    now_mono = time.monotonic()
                    if not self._paused:
                        self._sync_observer_watches()
                        if (
                            now_mono - self._last_full_scan_mono
                        ) >= self.full_scan_interval_seconds:
                            self._scan_all_sources(update_baseline_only=False)
                            self._last_full_scan_mono = time.monotonic()
                        self._process_pending_once()
                        self.watcher_store.set_runtime_state(
                            owner_mode="external" if self.owner_mode == "external" else "embedded",
                            owner_pid=os.getpid(),
                            state="paused" if self._paused else "running",
                            last_scan_at=utc_now_iso(),
                            bump_revision=False,
                        )
                except Exception as exc:  # pragma: no cover - defensive background guard
                    _logger.exception("Watcher sweep error: %s", exc)
                    try:
                        self.watcher_store.set_runtime_state(
                            owner_mode="external" if self.owner_mode == "external" else "embedded",
                            owner_pid=os.getpid(),
                            state="error",
                            last_error=str(exc),
                        )
                    except Exception:
                        _logger.exception("Could not persist watcher failure; retrying next sweep")
                self._wakeup.wait(timeout=self.sweep_interval_seconds)
                self._wakeup.clear()
        finally:
            self._stop_observer()
            if self._on_stopped is not None:
                self._on_stopped()

    def _stop_observer(self) -> None:
        if self._observer is not None:
            try:
                self._observer.stop()
                self._observer.join(timeout=3.0)
            except Exception:
                pass
            self._observer = None
        self._watched_dirs.clear()

    def _sync_observer_watches(self) -> None:
        sources = self.watcher_store.list_sources(enabled_only=True)
        desired: dict[str, WatchedSourceRecord] = {}
        for src in sources:
            if Path(src.root_path).is_dir():
                desired[src.source_id] = src

        if self._observer is None and desired:
            self._observer = Observer()
            self._observer.daemon = True
            self._observer.start()

        if self._observer is None:
            return

        for sid in list(self._watched_dirs):
            old_path, old_rec, watch_handle = self._watched_dirs[sid]
            cur = desired.get(sid)
            if cur is None or cur.root_path != old_path or cur.recursive != old_rec:
                with contextlib.suppress(Exception):
                    self._observer.unschedule(watch_handle)
                del self._watched_dirs[sid]

        handler = _TelemetryEventHandler(self._on_fs_candidate, self._on_fs_deleted)
        for sid, src in desired.items():
            if sid not in self._watched_dirs:
                try:
                    handle = self._observer.schedule(
                        handler, src.root_path, recursive=src.recursive
                    )
                    self._watched_dirs[sid] = (src.root_path, src.recursive, handle)
                except Exception as exc:
                    _logger.warning("Failed scheduling watch for %s: %s", src.root_path, exc)

    def _match_source_for_path(self, path: Path) -> WatchedSourceRecord | None:
        resolved = normalize_path(path)
        for src in self.watcher_store.list_sources(enabled_only=True):
            root = normalize_path(src.root_path)
            if not resolved.is_relative_to(root):
                continue
            if not src.recursive and resolved.parent != root:
                continue
            return src
        return None

    def _on_fs_candidate(self, path: Path) -> None:
        src = self._match_source_for_path(path)
        if src is None:
            return
        self._record_candidate(path, src.source_id)
        self._wakeup.set()

    def _on_fs_deleted(self, path: Path) -> None:
        key = normalize_path_str(path)
        with self._lock:
            self._pending.pop(key, None)
            self._baseline_skip.pop(key, None)
        rec = self.watcher_store.get_receipt(key)
        if rec is not None:
            # Operational tombstone only: NEVER delete ingested runs from vektor.db.
            self.watcher_store.mark_source_missing(key, missing=True)

    def _record_baseline_skips(self) -> None:
        for src in self.watcher_store.list_sources(enabled_only=True):
            effective_scan = self.scan_existing_default and src.scan_existing
            if effective_scan or src.source_id in self._initialized_new_only_sources:
                continue
            self._initialized_new_only_sources.add(src.source_id)
            root = Path(src.root_path)
            if not root.is_dir():
                continue
            for file_path in self._iter_telemetry_files(root, recursive=src.recursive):
                key = normalize_path_str(file_path)
                if key in self._baseline_skip:
                    continue
                if self.watcher_store.get_receipt(key) is not None:
                    continue
                try:
                    st = file_path.stat()
                    self._baseline_skip[key] = (int(st.st_size), int(st.st_mtime_ns))
                except OSError:
                    continue

    @staticmethod
    def _iter_telemetry_files(root: Path, *, recursive: bool) -> list[Path]:
        if not root.is_dir():
            return []
        iterator = root.rglob("*") if recursive else root.glob("*")
        out: list[Path] = []
        for entry in iterator:
            try:
                if entry.is_file() and entry.suffix.lower() in SUPPORTED_TELEMETRY_EXTENSIONS:
                    out.append(entry)
            except OSError:
                continue
        return sorted(out)

    def _record_candidate(self, path: Path, source_id: str) -> None:
        try:
            st = path.stat()
        except OSError:
            return
        key = normalize_path_str(path)
        size = int(st.st_size)
        mtime_ns = int(st.st_mtime_ns)

        baseline = self._baseline_skip.get(key)
        if baseline == (size, mtime_ns):
            return
        if baseline is not None:
            # Modified after --new-only startup snapshot; now eligible for ingest.
            self._baseline_skip.pop(key, None)

        rec = self.watcher_store.get_receipt(key)
        if rec is not None and rec.source_missing:
            self.watcher_store.mark_source_missing(key, missing=False)

        if (
            rec is not None
            and rec.status in ("ingested", "duplicate", "failed", "ignored")
            and rec.file_size == size
            and rec.mtime_ns == mtime_ns
        ):
            return

        now_mono = time.monotonic()
        with self._lock:
            existing = self._pending.get(key)
            if existing is None or existing.last_size != size or existing.last_mtime_ns != mtime_ns:
                self._pending[key] = _PendingCandidate(
                    path=path,
                    source_id=source_id,
                    last_size=size,
                    last_mtime_ns=mtime_ns,
                    stable_since=now_mono,
                )

    def _scan_all_sources(self, *, update_baseline_only: bool) -> None:
        self._record_baseline_skips()
        sources = self.watcher_store.list_sources(enabled_only=True)
        seen_paths: set[str] = set()
        for src in sources:
            root = Path(src.root_path)
            if not root.is_dir():
                continue
            for file_path in self._iter_telemetry_files(root, recursive=src.recursive):
                key = normalize_path_str(file_path)
                seen_paths.add(key)
                if not update_baseline_only:
                    self._record_candidate(file_path, src.source_id)

        # Reconcile receipts whose files disappeared offline (never deleting from vektor.db).
        active_source_ids = {s.source_id for s in sources}
        for rec in self.watcher_store.list_all_receipts():
            if rec.source_id not in active_source_ids:
                continue
            exists = Path(rec.source_path).is_file()
            if not exists and not rec.source_missing:
                self.watcher_store.mark_source_missing(rec.source_path, missing=True)
            elif exists and rec.source_missing:
                self.watcher_store.mark_source_missing(rec.source_path, missing=False)

    def _process_pending_once(self, *, force_ready_if_wait_elapsed: bool = False) -> dict[str, int]:
        counts = {"ingested": 0, "duplicate": 0, "failed": 0, "ignored": 0, "pending": 0}
        with self._lock:
            items = list(self._pending.items())

        now_mono = time.monotonic()
        now_epoch = time.time()
        sources = {s.source_id: s for s in self.watcher_store.list_sources(enabled_only=True)}

        for key, cand in items:
            src = sources.get(cand.source_id)
            if src is None or not cand.path.is_file():
                with self._lock:
                    self._pending.pop(key, None)
                continue

            try:
                st = cand.path.stat()
            except OSError:
                with self._lock:
                    self._pending.pop(key, None)
                continue

            cur_size = int(st.st_size)
            cur_mtime = int(st.st_mtime_ns)
            if cur_size != cand.last_size or cur_mtime != cand.last_mtime_ns:
                with self._lock:
                    self._pending[key] = _PendingCandidate(
                        path=cand.path,
                        source_id=cand.source_id,
                        last_size=cur_size,
                        last_mtime_ns=cur_mtime,
                        stable_since=now_mono,
                    )
                counts["pending"] += 1
                continue

            receipt = self.watcher_store.get_receipt(key)
            if (
                receipt is not None
                and receipt.status == "pending_settle"
                and now_epoch < receipt.next_retry_at
            ):
                counts["pending"] += 1
                continue

            settled = (now_mono - cand.stable_since) >= self.settle_seconds
            if not force_ready_if_wait_elapsed and not settled:
                counts["pending"] += 1
                continue

            outcome = self._process_settled_file(key, cand, src, receipt)
            counts[outcome] = counts.get(outcome, 0) + 1
            if outcome != "pending":
                with self._lock:
                    self._pending.pop(key, None)

        return counts

    def _resolve_collision_safe_run_id(
        self,
        *,
        source_path: str,
        candidate_run_id: str,
        content_sha256: str,
        existing_receipt: IngestReceiptRecord | None,
    ) -> str | None:
        # Changed bytes are a new capture, even when the source path reuses its ID.
        def _is_taken(rid: str) -> bool:
            try:
                self.run_store.load_run(rid)
                return True
            except KeyError:
                pass
            owners = self.watcher_store.find_ingested_by_run_id(rid)
            return any(o.source_path != source_path for o in owners)

        if not _is_taken(candidate_run_id):
            return None

        disambiguated = f"{candidate_run_id}_{content_sha256[:8]}"
        if not _is_taken(disambiguated):
            return disambiguated

        idx = 2
        while _is_taken(f"{disambiguated}_{idx}"):
            idx += 1
        return f"{disambiguated}_{idx}"

    def _run_with_sqlite_retry(self, fn: Callable[[], Any]) -> Any:
        for attempt in range(5):
            try:
                return fn()
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower() and "busy" not in str(exc).lower():
                    raise
                if attempt == 4:
                    raise TransientReadinessError(f"SQLite busy during ingestion: {exc}") from exc
                time.sleep(0.05 * (2**attempt))

    def _process_settled_file(
        self,
        key: str,
        cand: _PendingCandidate,
        src: WatchedSourceRecord,
        existing: IngestReceiptRecord | None,
    ) -> str:
        attempt = (existing.attempt_count if existing is not None else 0) + 1
        budget_left = attempt <= self.max_transient_retries

        try:
            probe = probe_telemetry_file(
                cand.path,
                role=src.role,
                partial_retry_budget_left=budget_left,
            )
        except TransientReadinessError as exc:
            if budget_left:
                backoff = min(60.0, self.retry_base_seconds * (2 ** (attempt - 1)))
                self.watcher_store.upsert_receipt(
                    key,
                    source_id=src.source_id,
                    status="pending_settle",
                    file_size=cand.last_size,
                    mtime_ns=cand.last_mtime_ns,
                    attempt_count=attempt,
                    next_retry_at=time.time() + backoff,
                    last_error=str(exc),
                )
                return "pending"
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="failed",
                file_size=cand.last_size,
                mtime_ns=cand.last_mtime_ns,
                attempt_count=attempt,
                last_error=str(exc),
            )
            return "failed"
        except IgnoredCaptureError as exc:
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="ignored",
                file_size=cand.last_size,
                mtime_ns=cand.last_mtime_ns,
                attempt_count=attempt,
                last_error=str(exc),
            )
            return "ignored"
        except PermanentCaptureError as exc:
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="failed",
                file_size=cand.last_size,
                mtime_ns=cand.last_mtime_ns,
                attempt_count=attempt,
                last_error=str(exc),
            )
            return "failed"

        if (
            existing is not None
            and existing.status == "ingested"
            and existing.content_sha256 == probe.content_sha256
        ):
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="ingested",
                file_size=probe.file_size,
                mtime_ns=probe.mtime_ns,
                content_sha256=probe.content_sha256,
                run_id=existing.run_id,
                is_reference=existing.is_reference,
                analysis_status=existing.analysis_status,
                attempt_count=attempt,
            )
            return "ingested"

        dup = self.watcher_store.find_ingested_by_sha256(probe.content_sha256, exclude_path=key)
        if dup is not None:
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="duplicate",
                file_size=probe.file_size,
                mtime_ns=probe.mtime_ns,
                content_sha256=probe.content_sha256,
                run_id=dup.run_id,
                duplicate_of_path=dup.source_path,
                is_reference=probe.is_reference,
                attempt_count=attempt,
                last_error=f"Duplicate content SHA-256 already ingested from {dup.source_path}",
            )
            return "duplicate"

        resolved_run_id = self._resolve_collision_safe_run_id(
            source_path=key,
            candidate_run_id=probe.candidate_run_id,
            content_sha256=probe.content_sha256,
            existing_receipt=existing,
        )

        try:
            saved = self._run_with_sqlite_retry(
                lambda: ingest_run(
                    self.run_store,
                    cand.path,
                    player_id=probe.player_id,
                    is_reference=probe.is_reference,
                    run_id=resolved_run_id,
                )
            )
        except TransientReadinessError as exc:
            backoff = min(60.0, self.retry_base_seconds * (2 ** (attempt - 1)))
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="pending_settle",
                file_size=probe.file_size,
                mtime_ns=probe.mtime_ns,
                content_sha256=probe.content_sha256,
                attempt_count=attempt,
                next_retry_at=time.time() + backoff,
                last_error=str(exc),
            )
            return "pending"
        except DeletedRunTombstoneError:
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="ignored",
                file_size=probe.file_size,
                mtime_ns=probe.mtime_ns,
                content_sha256=probe.content_sha256,
                run_id=resolved_run_id or probe.candidate_run_id,
                is_reference=probe.is_reference,
                attempt_count=attempt,
                last_error="deleted_by_operator",
            )
            return "ignored"
        except Exception as exc:
            self.watcher_store.upsert_receipt(
                key,
                source_id=src.source_id,
                status="failed",
                file_size=probe.file_size,
                mtime_ns=probe.mtime_ns,
                content_sha256=probe.content_sha256,
                attempt_count=attempt,
                last_error=f"M1 ingestion error: {exc}",
            )
            return "failed"

        analysis_status: AnalysisStatus = "not_requested"
        analysis_error: str | None = None
        if src.auto_analyze and not saved.context.is_reference:
            try:
                deleting_ids = list_pending_delete_run_ids(self.run_store.base_dir)
                refs = [
                    r
                    for r in self.run_store.list_runs(
                        comparability_key=saved.context.comparability_key(), is_reference=True
                    )
                    if r.run_id not in deleting_ids
                ]
                if not refs:
                    analysis_status = "skipped_no_refs"
                else:
                    self._run_with_sqlite_retry(
                        lambda: analyze_run_against_references(
                            self.run_store,
                            player_run_id=saved.run_id,
                        )
                    )
                    analysis_status = "analyzed"
            except RunPendingDeletionError as exc:
                analysis_status = "skipped_no_refs"
                analysis_error = f"Auto-analyze skipped during pending deletion: {exc}"
            except ValueError as exc:
                if "No comparable reference runs found" in str(exc):
                    analysis_status = "skipped_no_refs"
                else:
                    analysis_status = "failed"
                    analysis_error = f"Auto-analyze failed: {exc}"
            except Exception as exc:
                # Keep saved run intact; store analysis error in operational receipt only.
                analysis_status = "failed"
                analysis_error = f"Auto-analyze failed: {exc}"

        self.watcher_store.upsert_receipt(
            key,
            source_id=src.source_id,
            status="ingested",
            file_size=probe.file_size,
            mtime_ns=probe.mtime_ns,
            content_sha256=probe.content_sha256,
            run_id=saved.run_id,
            is_reference=saved.context.is_reference,
            analysis_status=analysis_status,
            attempt_count=attempt,
            last_error=analysis_error,
        )
        if self._on_ingested is not None:
            with contextlib.suppress(Exception):
                self._on_ingested(saved.run_id)
        return "ingested"
