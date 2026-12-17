"""Live Starter-Access Openplanet DataSender v2.0 TCP bridge & 60 Hz JSONL recorder."""

from __future__ import annotations

import json
import logging
import os
import socket
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from vektor.adapters.trackmania.map_names import LocalMapNames, local_map_names
from vektor.overlay.compiler import (
    OverlayNoReferencesError,
    OverlayNotFoundError,
    OverlayValidationError,
    compile_overlay_brief,
)
from vektor.overlay.models import OverlayBrief, OverlayFrameState
from vektor.overlay.prefs import OverlayPrefsStore
from vektor.overlay.runtime import OverlayStateMachine
from vektor.storage.store import LocalRunStore

logger = logging.getLogger(__name__)

_SURFACE_BY_ID: dict[int, str] = {
    2: "Grass",
    3: "Ice",
    6: "DirtRoad",
    7: "Turbo",
    8: "DirtRoad",
    14: "Wood",
    17: "DirtRoad",
    20: "Grass",
    21: "Ice",
    26: "Turbo",
    28: "Air",
    30: "Turbo",
    37: "Wood",
    74: "Ice",
    76: "Grass",
    77: "Plastic",
    80: "Air",
}


def surface_name_from_id(mat: int | str | None) -> str:
    """Map EPlugSurfaceMaterialId integers cleanly into main.as surface labels."""
    if mat is None:
        return "Air"
    if isinstance(mat, str):
        stripped = mat.strip()
        if not stripped:
            return "Air"
        try:
            mat = int(stripped)
        except ValueError:
            return stripped
    if mat < 0:
        return "Air"
    return _SURFACE_BY_ID.get(mat, "Asphalt")


def _extract_vec3(raw: Any, default: tuple[float, float, float] = (0.0, 0.0, 0.0)) -> list[float]:
    if isinstance(raw, dict):
        return [
            float(raw.get("x", default[0])),
            float(raw.get("y", default[1])),
            float(raw.get("z", default[2])),
        ]
    if isinstance(raw, (list, tuple)) and len(raw) >= 3:
        return [float(raw[0]), float(raw[1]), float(raw[2])]
    return [default[0], default[1], default[2]]


def _extract_engine_race_start_time(data: dict[str, Any]) -> int | None:
    """Extract Trackmania raceStartTime from DataSender v2 nested or flat payloads."""
    engine = data.get("engine")
    if not isinstance(engine, dict):
        vs = data.get("vehicleState")
        if isinstance(vs, dict):
            engine = vs.get("engine")
    if isinstance(engine, dict) and engine.get("raceStartTime") is not None:
        return int(engine["raceStartTime"])
    return None


def _extract_wheel_metrics(
    data: dict[str, Any],
    short_key: str,
    long_key: str,
    legacy_slip_key: str,
    legacy_mat_key: str,
) -> tuple[float, str]:
    """Extract (slip, surface_name) from DataSender v2 FL/FR/RL/RR or nested vehicleState."""
    wheel = data.get(short_key)
    if not isinstance(wheel, dict):
        vs = data.get("vehicleState")
        wheels = vs.get("wheels") if isinstance(vs, dict) else None
        if isinstance(wheels, dict):
            wheel = wheels.get(long_key)
    if isinstance(wheel, dict):
        slip = float(wheel.get("slip", wheel.get("slipCoef", 0.0)))
        mat = wheel.get("mat", wheel.get("groundContactMaterial"))
        return slip, surface_name_from_id(mat)
    return float(data.get(legacy_slip_key, 0.0)), surface_name_from_id(data.get(legacy_mat_key))


@dataclass(frozen=True, slots=True)
class DataSenderConfig:
    """Connection and bridge settings for Openplanet DataSender v2.0."""

    host: str = "127.0.0.1"
    port: int = 28765
    broadcast_interval_ms: int = 16
    max_messages_per_second: int = 240
    map_uid_fallback: str | None = None
    ruleset: str = "standard_no_tas"
    auto_capture: bool = True
    capture_dir: Path | None = None
    post_finish_cooldown_s: float = 2.5


@dataclass(frozen=True, slots=True)
class LiveHudSnapshot:
    """Immutable live HUD state emitted by DataSenderSession for Win32 HUD or CLI."""

    connected: bool = False
    has_vehicle: bool = False
    map_uid: str = ""
    map_name: str | None = None
    brief_status: str = "idle"
    brief_version: str | None = None
    matched_line_id: str | None = None
    mlfeed_available: bool = True
    is_spectated_ghost: bool = False
    is_finished: bool = False
    recording_samples: int = 0
    last_saved_capture: str | None = None
    speed_kmh: float = 0.0
    t_ms: int | None = None
    frame: OverlayFrameState | None = None
    capture_error: str | None = None


@dataclass
class _ActiveCapture:
    run_id: str
    map_uid: str
    part_path: Path
    final_path: Path
    handle: Any
    samples_written: int = 0
    last_written_t_ms: int = -1
    max_speed_ms: float = 0.0
    completed: bool = False


class DataSenderSession:
    """Deterministic DataSender TCP message router driving OverlayStateMachine & 60 Hz JSONL."""

    def __init__(
        self,
        store: LocalRunStore,
        prefs_store: OverlayPrefsStore,
        *,
        config: DataSenderConfig | None = None,
        clock: Callable[[], float] = time.monotonic,
        map_names: LocalMapNames | None = None,
    ) -> None:
        self.store = store
        self.prefs_store = prefs_store
        self.config = config or DataSenderConfig()
        self._clock = clock
        self._map_names = map_names or local_map_names()

        self.connected = False
        self._mlfeed_available = True
        self._current_map_uid = (self.config.map_uid_fallback or "").strip()
        self._map_name: str | None = None
        self._brief: OverlayBrief | None = None
        self._brief_status = "waiting_map" if not self._current_map_uid else "idle"
        self._machine: OverlayStateMachine | None = None

        self._game_clock: tuple[int, int, float] | None = None
        self._ml_start_time: int | None = None
        self._ml_race_time_ms: int | None = None
        self._ml_finish_time_ms: int | None = None
        self._ml_is_finished = False
        self._ml_is_ghost = False
        self._ml_updated_at: float = -1e9

        self._last_race_start_time: int | None = None
        self._active_finished_sent = False
        self._finish_cooldown_at: float | None = None
        self._post_finish_refreshed = False

        self._active_capture: _ActiveCapture | None = None
        self._capture_error: str | None = None
        self._last_saved_capture: str | None = None
        self._last_db_check_at = -1e9
        self._last_db_token = self._read_db_state_token()
        self._latest = LiveHudSnapshot(
            map_uid=self._current_map_uid,
            brief_status=self._brief_status,
        )

        if self._current_map_uid:
            self._refresh_brief(self._current_map_uid)

    def _read_db_state_token(self) -> tuple[int, int, int, int]:
        def _stat_pair(path: Path) -> tuple[int, int]:
            try:
                st = path.stat()
                return int(st.st_mtime_ns), int(st.st_size)
            except OSError:
                return (-1, -1)

        db_m, db_s = _stat_pair(self.store.db_path)
        wal_m, wal_s = _stat_pair(self.store.db_path.with_name(f"{self.store.db_path.name}-wal"))
        return (db_m, db_s, wal_m, wal_s)

    def _maybe_refresh_brief_outside_driving(self, *, allow: bool) -> None:
        if not allow or not self._current_map_uid:
            return
        now = self._clock()
        if now - self._last_db_check_at < 2.0:
            return
        self._last_db_check_at = now
        token = self._read_db_state_token()
        if token != self._last_db_token:
            self._last_db_token = token
            self._refresh_brief(self._current_map_uid)

    @property
    def latest_snapshot(self) -> LiveHudSnapshot:
        return self._latest

    def _build_snapshot(
        self,
        *,
        has_vehicle: bool,
        is_finished: bool,
        speed_kmh: float,
        t_ms: int | None,
        frame: OverlayFrameState | None,
    ) -> LiveHudSnapshot:
        return LiveHudSnapshot(
            connected=self.connected,
            has_vehicle=has_vehicle,
            map_uid=self._current_map_uid,
            map_name=self._map_name,
            brief_status=self._brief_status,
            brief_version=self._brief.brief_version if self._brief else None,
            matched_line_id=self._brief.matched_line_id if self._brief else None,
            mlfeed_available=self._mlfeed_available,
            is_spectated_ghost=self._ml_is_ghost,
            is_finished=is_finished,
            recording_samples=self._active_capture.samples_written if self._active_capture else 0,
            last_saved_capture=self._last_saved_capture,
            speed_kmh=speed_kmh,
            t_ms=t_ms,
            frame=frame,
            capture_error=self._capture_error,
        )

    def set_connected(self, connected: bool) -> LiveHudSnapshot:
        self.connected = connected
        if not connected:
            self._close_capture()
        self._latest = self._build_snapshot(
            has_vehicle=self._latest.has_vehicle if connected else False,
            is_finished=self._active_finished_sent,
            speed_kmh=self._latest.speed_kmh if connected else 0.0,
            t_ms=self._latest.t_ms if connected else None,
            frame=self._latest.frame if connected else None,
        )
        return self._latest

    def _refresh_brief(self, map_uid: str) -> None:
        if not map_uid:
            self._brief = None
            self._machine = None
            self._brief_status = "waiting_map"
            return
        self._map_name = self._map_names.resolve(map_uid, self._map_name)
        try:
            brief = compile_overlay_brief(
                self.store,
                map_uid=map_uid,
                ruleset=self.config.ruleset,
                prefs_store=self.prefs_store,
            )
            self._brief = brief
            self._map_name = self._map_name or self._map_names.resolve(map_uid, brief.map_name)
            self._machine = OverlayStateMachine(brief)
            self._brief_status = "ready"
        except OverlayNotFoundError:
            self._brief = None
            self._machine = None
            self._brief_status = "no_runs"
        except OverlayNoReferencesError:
            self._brief = None
            self._machine = None
            self._brief_status = "no_reference"
        except OverlayValidationError:
            self._brief = None
            self._machine = None
            self._brief_status = "invalid_context"

    def _start_capture(self, map_uid: str, *, is_ghost: bool) -> None:
        self._close_capture()
        if (
            not self.config.auto_capture
            or not map_uid
            or self.config.capture_dir is None
            or self._capture_error
        ):
            return
        map_folder = self.config.capture_dir / map_uid
        stamp = int(time.time())
        ms_part = int((self._clock() * 1000.0) % 1000)
        run_id = f"ds_{map_uid}_{stamp}_{ms_part:03d}"
        part_path = map_folder / f"{run_id}.jsonl.part"
        final_path = map_folder / f"{run_id}.jsonl"
        try:
            map_folder.mkdir(parents=True, exist_ok=True)
            fh = part_path.open("w", encoding="utf-8", newline="\n")
        except OSError as exc:
            self._capture_fault(exc)
            return
        meta = {
            "type": "metadata",
            "run_id": run_id,
            "map_uid": map_uid,
            "map_name": self._map_name or map_uid,
            "player_id": "spectated_ghost" if is_ghost else "local_player",
            "game_version": "2026",
            "ruleset": self.config.ruleset,
            "is_spectated_ghost": is_ghost,
        }
        try:
            fh.write(json.dumps(meta, separators=(",", ":")) + "\n")
        except OSError as exc:
            self._capture_fault(exc)
            with suppress(OSError):
                fh.close()
            return
        self._active_capture = _ActiveCapture(
            run_id=run_id,
            map_uid=map_uid,
            part_path=part_path,
            final_path=final_path,
            handle=fh,
        )

    def _write_capture_sample(
        self,
        *,
        race_time_ms: int,
        pos: list[float],
        vel: list[float],
        speed_ms: float,
        heading: list[float],
        up: list[float],
        steer: float,
        throttle: float,
        brake: float,
        gear: int,
        rpm: float,
        slips: tuple[float, float, float, float],
        surfaces: tuple[str, str, str, str],
        ground_contact: bool,
    ) -> None:
        cap = self._active_capture
        if (
            cap is None or cap.completed or race_time_ms < 0
            or race_time_ms <= cap.last_written_t_ms
        ):
            return
        cap.last_written_t_ms = race_time_ms
        row = {
            "t_ms": race_time_ms,
            "pos": [round(pos[0], 5), round(pos[1], 5), round(pos[2], 5)],
            "vel": [round(vel[0], 5), round(vel[1], 5), round(vel[2], 5)],
            "speed_ms": round(speed_ms, 5),
            "heading": [round(heading[0], 5), round(heading[1], 5), round(heading[2], 5)],
            "up": [round(up[0], 5), round(up[1], 5), round(up[2], 5)],
            "steer": round(steer, 5),
            "throttle": round(throttle, 4),
            "brake": round(brake, 4),
            "gear": gear,
            "rpm": round(rpm, 1),
            "fl_slip": round(slips[0], 5),
            "fr_slip": round(slips[1], 5),
            "rl_slip": round(slips[2], 5),
            "rr_slip": round(slips[3], 5),
            "fl_surface": surfaces[0],
            "fr_surface": surfaces[1],
            "rl_surface": surfaces[2],
            "rr_surface": surfaces[3],
            "ground_contact": ground_contact,
        }
        try:
            cap.handle.write(json.dumps(row, separators=(",", ":")) + "\n")
        except OSError as exc:
            self._capture_fault(exc)
            self._close_capture()
            return
        cap.samples_written += 1
        cap.max_speed_ms = max(cap.max_speed_ms, speed_ms)

    def _capture_fault(self, exc: OSError) -> None:
        self._capture_error = (
            "Recording paused · storage error. Check free space and restart capture."
        )
        logger.error("Capture storage failed; partial file retained: %s", exc)

    def _close_capture(
        self, *, completed: bool | None = None, finish_time_ms: int | None = None
    ) -> None:
        cap = self._active_capture
        if cap is None:
            return
        if completed is None:
            completed = cap.completed
        self._active_capture = None
        try:
            footer: dict[str, Any] = {"type": "metadata", "completed": completed}
            if completed and finish_time_ms is not None:
                footer["finish_time_ms"] = finish_time_ms
            cap.handle.write(json.dumps(footer, separators=(",", ":")) + "\n")
            cap.handle.flush()
        except OSError as exc:
            self._capture_fault(exc)
        finally:
            try:
                cap.handle.close()
            except OSError as exc:
                self._capture_fault(exc)
        # Never publish or delete a partial capture after a failed write/flush/close.
        if self._capture_error:
            return
        should_save = cap.samples_written >= 2 and (
            completed
            or (
                not self._mlfeed_available and cap.samples_written >= 60 and cap.max_speed_ms >= 5.0
            )
        )
        try:
            if should_save:
                os.replace(cap.part_path, cap.final_path)
                self._last_saved_capture = str(cap.final_path)
            else:
                cap.part_path.unlink(missing_ok=True)
        except OSError as exc:
            self._capture_fault(exc)

    def close(self) -> None:
        self._close_capture()
        self.connected = False

    def _update_map(self, data: dict[str, Any]) -> None:
        map_uid = str(data.get("map") or "").strip() or (self.config.map_uid_fallback or "")
        if map_uid and map_uid != self._current_map_uid:
            self._close_capture()
            self._current_map_uid = map_uid
            self._map_name = None
            self._game_clock = None
            self._ml_start_time = None
            self._ml_race_time_ms = None
            self._ml_finish_time_ms = None
            self._ml_is_finished = False
            self._ml_is_ghost = False
            self._ml_updated_at = -1e9
            self._last_race_start_time = None
            self._active_finished_sent = False
            self._finish_cooldown_at = None
            self._post_finish_refreshed = False
            self._refresh_brief(map_uid)
            self._latest = self._build_snapshot(
                has_vehicle=False, is_finished=False, speed_kmh=0.0, t_ms=None, frame=None
            )

    def _handle_race_data(self, data: dict[str, Any]) -> None:
        if not data.get("available"):
            if data.get("reason") == "mlfeed_race_data_dependency_unavailable":
                self._mlfeed_available = False
            return
        self._mlfeed_available = True
        self._update_map(data)
        lp = data.get("localPlayer")
        if isinstance(lp, dict):
            self._update_finish_evidence(lp)
            if lp.get("currentRaceTime") is not None:
                self._ml_updated_at = self._clock()
                self._ml_start_time = (
                    int(lp["startTime"]) if lp.get("startTime") is not None else None
                )
                self._ml_race_time_ms = int(lp["currentRaceTime"])
            if lp.get("isFinished") is not None:
                self._ml_is_finished = bool(lp["isFinished"])
            self._ml_is_ghost = bool(lp.get("requestsSpectate", False))

    def _handle_player_cp_info(self, data: dict[str, Any]) -> None:
        if not data.get("available"):
            if data.get("reason") == "mlfeed_race_data_dependency_unavailable":
                self._mlfeed_available = False
            return
        self._mlfeed_available = True
        self._update_map(data)
        local_p = data.get("localPlayer")
        if not isinstance(local_p, dict):
            for p in data.get("players", []) or []:
                if isinstance(p, dict) and p.get("isLocalPlayer"):
                    local_p = p
                    break
        if isinstance(local_p, dict):
            self._update_finish_evidence(local_p)
            if local_p.get("currentRaceTime") is not None:
                self._ml_updated_at = self._clock()
                self._ml_start_time = (
                    int(local_p["startTime"]) if local_p.get("startTime") is not None else None
                )
                self._ml_race_time_ms = int(local_p["currentRaceTime"])
            if local_p.get("isFinished") is not None:
                self._ml_is_finished = bool(local_p["isFinished"])
            self._ml_is_ghost = bool(local_p.get("requestsSpectate", False))

    def _update_finish_evidence(self, player: dict[str, Any]) -> None:
        # FinishTime is the official MLFeed result, unlike CurrentRaceTime,
        # which can keep advancing after finish. Never borrow a previous PB or
        # infer a result from the latest sampled position/checkpoint.
        if player.get("startTime") is not None and int(player["startTime"]) != self._ml_start_time:
            self._ml_finish_time_ms = None
        if player.get("isFinished") is False:
            self._ml_finish_time_ms = None
        if player.get("isFinished") is True:
            value = player.get("finishTime")
            if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and 0 <= value < 2147483647
                and value == int(value)
            ):
                self._ml_finish_time_ms = int(value)

    def _compute_race_time_ms(
        self,
        *,
        wall_t_ms: int,
        race_start_time: int | None,
        finished: bool,
    ) -> tuple[int, bool]:
        now = self._clock()
        has_recent_ml = (
            self._mlfeed_available
            and self._ml_race_time_ms is not None
            and (now - self._ml_updated_at) <= 1.5
        )
        new_run = False
        if race_start_time is not None and race_start_time != self._last_race_start_time:
            new_run = True
            self._last_race_start_time = race_start_time
            if self._ml_start_time != race_start_time:
                self._ml_finish_time_ms = None
            self._active_finished_sent = False
            self._ml_is_finished = False
            self._finish_cooldown_at = None
            self._post_finish_refreshed = False

        # Engine start markers 0 and UINT_MAX mean the car has not been released.
        # A CP snapshot from the previous attempt can arrive after this marker.
        if race_start_time in (0, -1, 4294967295):
            return -1, new_run

        if self._game_clock is not None and race_start_time is not None:
            game_ms, sample_wall_ms, sampled_at = self._game_clock
            offset = wall_t_ms - sample_wall_ms
            if now - sampled_at <= 1.5 and abs(offset) <= 1500:
                race_t = game_ms + offset - race_start_time
                return race_t, new_run

        # Older feeds can carry a player clock without gameTime. It must belong
        # to this engine start; identity-only race messages cannot freshen it.
        matching_start = self._ml_start_time is None or self._ml_start_time == race_start_time
        if has_recent_ml and matching_start and self._ml_race_time_ms is not None:
            if self._ml_race_time_ms < 0:
                self._ml_is_finished = False
                return self._ml_race_time_ms, True
            return self._ml_race_time_ms, new_run

        # Vehicle visibility and process uptime are not proof that a lap began.
        return -1, new_run

    def _handle_vehicle_state(self, data: dict[str, Any]) -> None:
        if not data.get("available"):
            self._close_capture()
            self._maybe_refresh_brief_outside_driving(allow=True)
            self._latest = self._build_snapshot(
                has_vehicle=False,
                is_finished=self._active_finished_sent,
                speed_kmh=0.0,
                t_ms=None,
                frame=None,
            )
            return

        wall_t_ms = int(data.get("t", int(self._clock() * 1000.0)))
        race_start_time = _extract_engine_race_start_time(data)
        if race_start_time is not None and race_start_time != self._last_race_start_time:
            self._ml_is_finished = False
        matching_ml_finish = (
            self._ml_is_finished
            and self._mlfeed_available
            and self._clock() - self._ml_updated_at <= 1.5
            and (self._ml_start_time is None or self._ml_start_time == race_start_time)
        )
        finished = bool(data.get("finished", False) or matching_ml_finish)

        race_t_ms, new_run = self._compute_race_time_ms(
            wall_t_ms=wall_t_ms,
            race_start_time=race_start_time,
            finished=finished,
        )

        speed_ms = float(data.get("spd", 0.0))
        if race_t_ms < 0 or finished or speed_ms < 0.25:
            self._maybe_refresh_brief_outside_driving(allow=True)

        if race_t_ms < 0:
            self._close_capture()
        elif (new_run or self._active_capture is None) and not finished:
            if new_run and self._machine is not None:
                self._machine.reset()
            self._start_capture(self._current_map_uid, is_ghost=self._ml_is_ghost)

        pos = _extract_vec3(data.get("pos"))
        vel = _extract_vec3(data.get("worldVel"))
        heading = _extract_vec3(data.get("dir"), (0.0, 0.0, 1.0))
        up = _extract_vec3(data.get("up"), (0.0, 1.0, 0.0))
        steer = float(data.get("steer", 0.0))
        throttle = float(data.get("throttle", 0.0))
        brake = float(data.get("brake", 0.0))
        gear = int(data.get("gear", 1))
        rpm = float(data.get("rpm", 0.0))
        fl_slip, fl_surf = _extract_wheel_metrics(data, "FL", "frontLeft", "slipFL", "matFL")
        fr_slip, fr_surf = _extract_wheel_metrics(data, "FR", "frontRight", "slipFR", "matFR")
        rl_slip, rl_surf = _extract_wheel_metrics(data, "RL", "rearLeft", "slipRL", "matRL")
        rr_slip, rr_surf = _extract_wheel_metrics(data, "RR", "rearRight", "slipRR", "matRR")
        slips = (fl_slip, fr_slip, rl_slip, rr_slip)
        surfaces = (fl_surf, fr_surf, rl_surf, rr_surf)
        ground_contact = bool(data.get("groundContact", True))

        if race_t_ms >= 0 and not finished:
            self._write_capture_sample(
                race_time_ms=race_t_ms,
                pos=pos,
                vel=vel,
                speed_ms=speed_ms,
                heading=heading,
                up=up,
                steer=steer,
                throttle=throttle,
                brake=brake,
                gear=gear,
                rpm=rpm,
                slips=slips,
                surfaces=surfaces,
                ground_contact=ground_contact,
            )

        frame: OverlayFrameState | None = None
        if self._machine is not None:
            frame = self._machine.step(
                t_ms=race_t_ms,
                x=pos[0],
                y=pos[1],
                z=pos[2],
                speed_ms=speed_ms,
                steer=steer,
                throttle=throttle,
                brake=brake,
                finished=finished,
            )

        if finished:
            if not self._active_finished_sent:
                self._active_finished_sent = True
                self._finish_cooldown_at = self._clock()
                official_finish = (
                    self._ml_finish_time_ms
                    if self._ml_start_time == race_start_time
                    and self._clock() - self._ml_updated_at <= 1.5
                    else None
                )
                if self._active_capture is not None:
                    self._active_capture.completed = True
                # CP snapshots are slower than vehicle snapshots. Keep the
                # capture private until its official result arrives, or close
                # with completion alone on disconnect/restart/cooldown.
                if official_finish is not None:
                    self._close_capture(completed=True, finish_time_ms=official_finish)
            elif (
                not self._post_finish_refreshed
                and self._finish_cooldown_at is not None
                and self._clock() - self._finish_cooldown_at >= self.config.post_finish_cooldown_s
                and self._current_map_uid
            ):
                self._close_capture()
                self._post_finish_refreshed = True
                self._refresh_brief(self._current_map_uid)

        self._latest = self._build_snapshot(
            has_vehicle=True,
            is_finished=finished,
            speed_kmh=speed_ms * 3.6,
            t_ms=race_t_ms,
            frame=frame,
        )

    def handle_message(self, msg: dict[str, Any]) -> LiveHudSnapshot:
        """Process one parsed DataSender JSON message and return updated HUD state."""
        if msg.get("type") == "snapshot":
            source = msg.get("source")
            data = msg.get("data")
            if isinstance(data, dict):
                if source == "vehicle_state":
                    self._handle_vehicle_state(data)
                elif source in ("race_data", "player_cp_info"):
                    if source == "race_data":
                        self._handle_race_data(data)
                    else:
                        self._handle_player_cp_info(data)
                    if (
                        self._active_capture is not None
                        and self._active_capture.completed
                        and self._ml_finish_time_ms is not None
                        and self._ml_start_time == self._last_race_start_time
                        and self._ml_is_finished
                    ):
                        self._close_capture(completed=True, finish_time_ms=self._ml_finish_time_ms)
                    if data.get("available") and data.get("gameTime") is not None:
                        stamp = data.get("t", msg.get("t"))
                        if stamp is not None:
                            self._game_clock = (int(data["gameTime"]), int(stamp), self._clock())
                    self._latest = self._build_snapshot(
                        has_vehicle=self._latest.has_vehicle,
                        is_finished=self._active_finished_sent,
                        speed_kmh=self._latest.speed_kmh,
                        t_ms=self._latest.t_ms,
                        frame=self._latest.frame,
                    )
        return self._latest


class DataSenderClient:
    """Blocking localhost TCP JSON-lines client feeding DataSenderSession."""

    def __init__(
        self,
        session: DataSenderSession,
        *,
        on_snapshot: Callable[[LiveHudSnapshot], None] | None = None,
        stop_check: Callable[[], bool] | None = None,
    ) -> None:
        self.session = session
        self._on_snapshot = on_snapshot
        self._stop_check = stop_check or (lambda: False)

    def build_handshake_lines(self) -> list[str]:
        cfg = self.session.config
        cmds = [
            {"type": "service.start"},
            {"type": "tcp.set_broadcast_interval", "intervalMs": cfg.broadcast_interval_ms},
            {
                "type": "tcp.set_max_telemetry_messages_per_second",
                "messagesPerSecond": cfg.max_messages_per_second,
            },
            {"type": "source.set_interval", "source": "player_cp_info", "intervalMs": 50},
            {"type": "source.set_interval", "source": "race_data", "intervalMs": 100},
            {"type": "subscribe", "sources": ["vehicle_state", "race_data", "player_cp_info"]},
        ]
        return [json.dumps(c, separators=(",", ":")) + "\n" for c in cmds]

    def run(self, *, duration_s: float | None = None) -> None:
        """Connect, stream, and auto-reconnect until stopped or duration_s expires."""
        cfg = self.session.config
        deadline = (time.monotonic() + duration_s) if duration_s is not None else None
        backoff = 0.5

        while not self._stop_check():
            if deadline is not None and time.monotonic() >= deadline:
                break
            try:
                with socket.create_connection((cfg.host, cfg.port), timeout=2.0) as sock:
                    sock.settimeout(0.25)
                    self.session.set_connected(True)
                    backoff = 0.5
                    for line in self.build_handshake_lines():
                        sock.sendall(line.encode("utf-8"))
                    if self._on_snapshot:
                        self._on_snapshot(self.session.latest_snapshot)

                    buf = ""
                    while not self._stop_check():
                        if deadline is not None and time.monotonic() >= deadline:
                            break
                        try:
                            chunk = sock.recv(65536)
                        except TimeoutError:
                            continue
                        if not chunk:
                            break
                        buf += chunk.decode("utf-8", errors="replace")
                        while "\n" in buf:
                            raw_line, buf = buf.split("\n", 1)
                            text = raw_line.strip()
                            if not text:
                                continue
                            try:
                                msg = json.loads(text)
                            except json.JSONDecodeError:
                                continue
                            if isinstance(msg, dict):
                                snap = self.session.handle_message(msg)
                                if self._on_snapshot:
                                    self._on_snapshot(snap)
            except OSError:
                snap = self.session.set_connected(False)
                if self._on_snapshot:
                    self._on_snapshot(snap)
                if deadline is not None and time.monotonic() >= deadline:
                    break
                time.sleep(min(backoff, 3.0))
                backoff = min(backoff * 1.5, 3.0)
            finally:
                self.session.set_connected(False)
        self.session.close()
