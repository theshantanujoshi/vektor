"""Isolated M2-C overlay preferences persisted at ~/.vektor/overlay_prefs.json."""

from __future__ import annotations

import os
import tempfile
import threading
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class MapOverlayPin(BaseModel):
    """Operator-pinned comparability context and optional target hypothesis for a map."""

    model_config = ConfigDict(frozen=True)

    comparability_key: str
    hypothesis_id: str | None = None
    updated_at: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class OverlayPrefs(BaseModel):
    """Persistent M2-C overlay settings and per-map operator pins."""

    model_config = ConfigDict(frozen=True)

    lookahead_m: float = Field(default=120.0, ge=10.0, le=500.0)
    flash_duration_s: float = Field(default=2.5, ge=0.5, le=10.0)
    respawn_deviation_m: float = Field(default=25.0, ge=5.0, le=150.0)
    sample_step_m: float = Field(default=2.0, ge=1.0, le=10.0)
    pinned_by_map: dict[str, MapOverlayPin] = Field(default_factory=dict)


class OverlayPrefsStore:
    """Thread-safe JSON store at ~/.vektor/overlay_prefs.json (0 impact on vektor.db/watcher.db)."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.prefs_path = self.base_dir / "overlay_prefs.json"
        self._lock = threading.Lock()

    def load(self) -> OverlayPrefs:
        with self._lock:
            if not self.prefs_path.is_file():
                return OverlayPrefs()
            raw = self.prefs_path.read_text(encoding="utf-8")
            if not raw.strip():
                return OverlayPrefs()
            return OverlayPrefs.model_validate_json(raw)

    def _save_locked(self, prefs: OverlayPrefs) -> OverlayPrefs:
        payload = prefs.model_dump_json(indent=2)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.base_dir), prefix=".overlay_prefs_", suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
            os.replace(tmp_name, self.prefs_path)
        except Exception:
            if Path(tmp_name).exists():
                Path(tmp_name).unlink(missing_ok=True)
            raise
        return prefs

    def get_pin(self, map_uid: str) -> MapOverlayPin | None:
        return self.load().pinned_by_map.get(map_uid)

    def pin_map(
        self,
        map_uid: str,
        *,
        comparability_key: str,
        hypothesis_id: str | None = None,
    ) -> OverlayPrefs:
        with self._lock:
            current = (
                OverlayPrefs.model_validate_json(self.prefs_path.read_text(encoding="utf-8"))
                if self.prefs_path.is_file() and self.prefs_path.read_text(encoding="utf-8").strip()
                else OverlayPrefs()
            )
            pins = dict(current.pinned_by_map)
            pins[map_uid] = MapOverlayPin(
                comparability_key=comparability_key,
                hypothesis_id=hypothesis_id,
            )
            updated = current.model_copy(update={"pinned_by_map": pins})
            return self._save_locked(updated)

    def clear_pin(self, map_uid: str) -> OverlayPrefs:
        with self._lock:
            if not self.prefs_path.is_file():
                return OverlayPrefs()
            current = OverlayPrefs.model_validate_json(
                self.prefs_path.read_text(encoding="utf-8")
            )
            pins = dict(current.pinned_by_map)
            pins.pop(map_uid, None)
            updated = current.model_copy(update={"pinned_by_map": pins})
            return self._save_locked(updated)
