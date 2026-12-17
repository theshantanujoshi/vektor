"""Capture-first, single-owner CPU intelligence background service."""

from __future__ import annotations

import json
import logging
import math
import os
import sqlite3
import threading
import time
from pathlib import Path

from vektor.watcher.locking import WatcherLock

# Set before the lazy numerical imports below; runtime pools are limited by the engine too.
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
    os.environ[_name] = "1"

_logger = logging.getLogger(__name__)


class IntelligenceLock(WatcherLock):
    """The watcher byte-range locking protocol on a separate intelligence.lock file."""

    def __init__(
        self, lock_path: Path | None = None, *, home: Path | None = None, mode: str = "embedded"
    ):
        base = Path(home or os.environ.get("VEKTOR_HOME", Path.home() / ".vektor"))
        super().__init__(lock_path or base / "intelligence.lock", mode=mode)


class IntelligenceWorkerService:
    """Serial retraining; checks capture before every bounded heavy estimator operation.

    CPU estimators cannot be interrupted mid-fit. A newly started capture is observed
    at the next boundary; no further fit is started. No GPU allocation is performed.
    """

    def __init__(
        self,
        *,
        engine,
        home: Path | None = None,
        watch_sources=(),
        capture_active=None,
        capture_sentinel: Path | None = None,
        lock: IntelligenceLock | None = None,
        poll_interval_s: float = 5.0,
        idle_grace_s: float = 2.0,
        drift_threshold: float = 0.2,
    ):
        self.engine = engine
        self.home = Path(home or engine.home)
        self.watch_sources = tuple(Path(p) for p in watch_sources)
        self.capture_active = capture_active
        self.capture_sentinel = Path(capture_sentinel or self.home / "capture.active")
        self.lock = lock or IntelligenceLock(home=self.home)
        self.poll_interval_s = max(0.05, poll_interval_s)
        self.idle_grace_s = max(0.0, idle_grace_s)
        self.drift_threshold = drift_threshold
        self._last_capture = -math.inf
        self._stop = threading.Event()
        self._wakeup = threading.Event()
        self._mutex = threading.RLock()
        self._thread: threading.Thread | None = None
        self._force = False
        self._last_run_ids: set[str] | None = None
        self.last_error: str | None = None

    def _capture_paths(self):
        paths = list(self.watch_sources)
        watcher_db = self.home / "watcher.db"
        if watcher_db.is_file():
            with sqlite3.connect(watcher_db.resolve().as_uri() + "?mode=ro", uri=True) as conn:
                paths.extend(
                    Path(r[0])
                    for r in conn.execute("SELECT root_path FROM watch_sources WHERE enabled=1")
                )
        from vektor.watcher.db import default_openplanet_runs_dir

        if not self.watch_sources:
            paths.append(default_openplanet_runs_dir())
        return paths

    def is_capture_active(self) -> bool:
        try:
            active = bool(self.capture_active and self.capture_active())
            active |= self.capture_sentinel.exists()
            if not active:
                # Presence is deliberately conservative; stale .part files defer training
                # until explicitly recovered, rather than mistaking a paused capture for idle.
                active = any(
                    next(p.rglob("*.part"), None) is not None
                    for p in self._capture_paths()
                    if p.exists()
                )
        except (OSError, sqlite3.Error, RuntimeError):
            active = True  # An unavailable capture signal cannot authorize heavy work.
        if active:
            self._last_capture = time.monotonic()
        return active or time.monotonic() - self._last_capture < self.idle_grace_s

    @staticmethod
    def should_retrain(n_train: int, new_runs: int, *, stale=False, drift_exceeded=False):
        return bool(stale or drift_exceeded or new_runs >= max(5, math.ceil(0.15 * n_train)))

    def _needs_training(self):
        manifest = self.engine.extractor.manifest()
        with sqlite3.connect(self.engine.intelligence_db) as conn:
            conn.row_factory = sqlite3.Row
            models = conn.execute("SELECT * FROM intel_models ORDER BY trained_at DESC").fetchall()
        latest = {}
        for model in models:
            latest.setdefault(
                (model["comparability_key"], model["player_id"], model["model_kind"]), model
            )
        if not latest:
            current = set(manifest.run_ids)
            if self._last_run_ids is None or not self._last_run_ids <= current:
                return True
            return self.should_retrain(len(self._last_run_ids), len(current - self._last_run_ids))
        _, rows = self.engine.extractor.extract()
        from vektor.intelligence.models import FEATURE_NAMES, population_stability_index

        for (key, player, _), model in latest.items():
            trained = set(json.loads(model["training_run_ids_json"]))
            eligible = set(manifest.run_ids)
            scoped = [
                r
                for r in rows
                if r["player_id"] == player
                and (r["comparability_key"] == key or key.startswith("pooled:"))
            ]
            current = {r["run_id"] for r in scoped}
            if model["stale"] or not trained <= eligible:
                return True
            if self.should_retrain(len(trained), len(current - trained)):
                return True
            # Only examine new rows: historical data would hide a recent distribution shift.
            fresh = [r for r in scoped if r["run_id"] not in trained]
            if fresh:
                try:
                    bundle = self.engine.load_artifact(model["model_id"])
                except ValueError:
                    return True
                reference = bundle["reference_features"]
                drift = {
                    feature: population_stability_index(
                        reference[:, i], [r[feature] for r in fresh]
                    )
                    for i, feature in enumerate(FEATURE_NAMES)
                }
                if max(drift.values(), default=0) > self.drift_threshold:
                    return True
        # New scopes may have no previously trained model.
        known = {(key, player) for key, player, _ in latest}
        for model in latest.values():
            if model["comparability_key"].startswith("pooled:"):
                trained = set(json.loads(model["training_run_ids_json"]))
                known.update(
                    (r["comparability_key"], r["player_id"]) for r in rows if r["run_id"] in trained
                )
        return any((r["comparability_key"], r["player_id"]) not in known for r in rows)

    def run_once(self):
        with self._mutex:
            already_owned = self.lock.acquired
            if not self.lock.acquire():
                return {"status": "locked"}
            try:
                if self.is_capture_active():
                    return {"status": "capture_deferred"}
                if not self._force and not self._needs_training():
                    return {"status": "unchanged"}
                result = self.engine.run(
                    should_yield=lambda: self._stop.is_set() or self.is_capture_active()
                )
                if not result.get("heavy_deferred"):
                    self._force = False
                    self._last_run_ids = set(self.engine.extractor.manifest().run_ids)
                return {"status": "processed", **result}
            finally:
                if not already_owned:
                    self.lock.release()

    def retrain_now(self):
        """Request retraining; the capture gate always takes precedence."""
        with self._mutex:
            self._force = True
        self._wakeup.set()
        if not self.is_running:
            return self.run_once()
        return {"status": "queued"}

    def reset_models(self):
        """Invalidate models transactionally; retained files remain audit evidence."""
        with self._mutex, sqlite3.connect(self.engine.intelligence_db) as conn:
            conn.execute("UPDATE intel_models SET stale=1, invalidated_reason='manual_reset'")
            for table in ("intel_anomalies", "intel_baselines", "intel_insights"):
                conn.execute(f"UPDATE {table} SET stale=1")
            self._force = True
        self._wakeup.set()

    @property
    def is_running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self):
        with self._mutex:
            if self.is_running:
                return True
            if not self.lock.acquire():
                return False
            self._stop.clear()
            self._thread = threading.Thread(
                target=self._run_loop, name="vektor-intelligence", daemon=True
            )
            try:
                self._thread.start()
            except RuntimeError:
                self.lock.release()
                raise
            return True

    def _run_loop(self):
        try:
            while not self._stop.is_set():
                try:
                    self.run_once()
                    self.last_error = None
                except Exception as exc:  # Keep a transient DB/model failure from killing service.
                    self.last_error = str(exc)
                    _logger.exception("Intelligence worker iteration failed")
                self._wakeup.wait(self.poll_interval_s)
                self._wakeup.clear()
        finally:
            self.lock.release()

    def stop(self, *, timeout_s: float = 5.0):
        self._stop.set()
        self._wakeup.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=timeout_s)
            if thread.is_alive():
                return False  # Keep lock until the actual worker exits.
        self._thread = None
        self.lock.release()
        return True
