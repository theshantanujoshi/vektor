"""Configuration resolution and atomic prefs persistence (~/.vektor/narrator_prefs.json)."""

from __future__ import annotations

import os
import tempfile
import threading
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from vektor.narrator.models import NarratorConfig, NarratorPrefs


def _parse_bool(raw: str) -> bool:
    norm = raw.strip().lower()
    if norm in {"1", "true", "yes", "on"}:
        return True
    if norm in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"Invalid boolean string: {raw!r}")


class NarratorPrefsStore:
    """Thread-safe JSON config store at ~/.vektor/narrator_prefs.json."""

    def __init__(self, base_dir: Path) -> None:
        self.base_dir = Path(base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.prefs_path = self.base_dir / "narrator_prefs.json"
        self._lock = threading.Lock()

    def load(self) -> NarratorPrefs:
        with self._lock:
            if not self.prefs_path.is_file():
                return NarratorPrefs()
            raw = self.prefs_path.read_text(encoding="utf-8")
            if not raw.strip():
                return NarratorPrefs()
            return NarratorPrefs.model_validate_json(raw)

    def save(self, prefs: NarratorPrefs) -> NarratorPrefs:
        with self._lock:
            payload = prefs.model_dump_json(indent=2)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.base_dir), prefix=".narrator_prefs_", suffix=".tmp"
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

    def update(self, **fields: Any) -> NarratorPrefs:
        current = self.load()
        updates = {k: v for k, v in fields.items() if v is not None or k == "model"}
        raw_model = updates.get("model")
        if isinstance(raw_model, str) and not raw_model.strip():
            updates["model"] = None
        merged = current.model_validate({**current.model_dump(), **updates})
        return self.save(merged)


def resolve_narrator_config(
    prefs_store: NarratorPrefsStore,
    *,
    overrides: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> NarratorConfig:
    """Resolve effective config: defaults < narrator_prefs.json < VEKTOR_LLM_* env < overrides."""
    env = os.environ if environ is None else environ
    data: dict[str, Any] = prefs_store.load().model_dump()

    env_map: dict[str, tuple[str, Any]] = {
        "VEKTOR_LLM_BASE_URL": ("base_url", str),
        "VEKTOR_LLM_MODEL": ("model", lambda s: s.strip() or None),
        "VEKTOR_LLM_ALLOW_REMOTE": ("allow_remote", _parse_bool),
        "VEKTOR_LLM_TIMEOUT_S": ("timeout_s", float),
        "VEKTOR_LLM_MAX_CONTEXT_TOKENS": ("max_context_tokens", int),
        "VEKTOR_LLM_MAX_OUTPUT_TOKENS": ("max_output_tokens", int),
        "VEKTOR_LLM_TEMPERATURE": ("temperature", float),
        "VEKTOR_LLM_API_KEY": ("api_key", lambda s: s.strip() or None),
    }
    for env_key, (field, parser) in env_map.items():
        val = env.get(env_key)
        if val is not None and val != "":
            data[field] = parser(val)

    if overrides:
        for key, value in overrides.items():
            if value is not None:
                data[key] = value

    return NarratorConfig.model_validate(data)
