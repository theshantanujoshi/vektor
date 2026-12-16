import errno
from pathlib import Path

import pytest

from vektor.overlay.datasender import DataSenderConfig, DataSenderSession, LiveHudSnapshot
from vektor.overlay.hud_window import format_hud_state
from vektor.overlay.models import OverlayFrameState
from vektor.overlay.prefs import OverlayPrefsStore
from vektor.storage.store import LocalRunStore


def test_reference_without_active_cue_does_not_request_another_reference() -> None:
    snapshot = LiveHudSnapshot(
        connected=True,
        has_vehicle=True,
        brief_status="ready",
        frame=OverlayFrameState(t_ms=1000, mode="racing", s_m=20, speed_kmh=90, delta_ms=40),
    )
    lines = format_hud_state(snapshot)
    assert lines.reference_available
    assert lines.coaching_message == "Follow your reference line"
    assert "Set a reference" not in lines.coaching_hint
    ready = format_hud_state(
        LiveHudSnapshot(
            connected=True,
            has_vehicle=True,
            brief_status="ready",
            frame=OverlayFrameState(t_ms=-100, mode="prestart", s_m=0, speed_kmh=0),
        )
    )
    assert ready.primary_value == "Ready"
    assert ready.coaching_hint == "Start when ready"


def test_storage_error_stays_visible_and_overrides_coaching() -> None:
    state = format_hud_state(
        LiveHudSnapshot(
            connected=True,
            has_vehicle=True,
            is_finished=True,
            capture_error="Storage unavailable",
            brief_status="ready",
        )
    )
    assert state.visible
    assert state.mode_tag == "PAUSED"
    assert state.coaching_message == "Recording paused"
    assert "Storage unavailable" in state.footer


@pytest.mark.parametrize("failed_operation", ["flush", "close", "write"])
def test_storage_failure_closes_handle_keeps_partial_and_pauses_capture(
    tmp_path: Path,
    failed_operation: str,
) -> None:
    store = LocalRunStore(tmp_path / "library")
    session = DataSenderSession(
        store,
        OverlayPrefsStore(store.base_dir),
        config=DataSenderConfig(capture_dir=tmp_path / "captures"),
    )
    session._start_capture(map_uid="track", is_ghost=False)
    capture = session._active_capture
    assert capture is not None
    actual_handle = capture.handle
    actual_handle.flush()

    class FailedStorage:
        closed = False

        def flush(self):
            if failed_operation == "flush":
                raise OSError(errno.ENOSPC, "disk full")
            actual_handle.flush()

        def close(self):
            self.closed = True
            actual_handle.close()
            if failed_operation == "close":
                raise OSError(errno.ENOSPC, "disk full")

        def write(self, _row):
            raise OSError(errno.ENOSPC, "disk full")

    failed = FailedStorage()
    capture.handle = failed
    capture.samples_written = 2
    if failed_operation == "write":
        session._write_capture_sample(
            race_time_ms=100,
            pos=[0, 0, 0],
            vel=[0, 0, 20],
            speed_ms=20,
            heading=[0, 0, 1],
            up=[0, 1, 0],
            steer=0,
            throttle=1,
            brake=0,
            gear=2,
            rpm=3000,
            slips=(0, 0, 0, 0),
            surfaces=("Asphalt",) * 4,
            ground_contact=True,
        )
    else:
        session._close_capture(completed=True)
    assert failed.closed
    assert actual_handle.closed
    assert capture.part_path.is_file()
    assert not capture.final_path.exists()
    assert session._active_capture is None
    assert session.set_connected(True).capture_error is not None
    session._start_capture(map_uid="track", is_ghost=False)
    assert session._active_capture is None
    session.close()
