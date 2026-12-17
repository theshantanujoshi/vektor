"""Static parity and safety verification for the M2-C Openplanet AngelScript plugin."""

from __future__ import annotations

import re
from pathlib import Path

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "plugins" / "openplanet_vektor"
MAIN_AS = PLUGIN_DIR / "main.as"
OVERLAY_AS = PLUGIN_DIR / "overlay.as"
INFO_TOML = PLUGIN_DIR / "info.toml"


def test_openplanet_plugin_files_present_and_compatible() -> None:
    assert INFO_TOML.is_file()
    assert MAIN_AS.is_file()
    assert OVERLAY_AS.is_file()
    info_text = INFO_TOML.read_text(encoding="utf-8")
    assert 'dependencies = ["VehicleState"]' in info_text


def test_main_as_preserves_60hz_jsonl_capture_contract() -> None:
    text = MAIN_AS.read_text(encoding="utf-8")
    assert "1000.0f / 60.0f" in text
    for key in (
        r'\"type\":\"metadata\"',
        r'\"run_id\"',
        r'\"map_uid\"',
        r'\"map_name\"',
        r'\"player_id\"',
        r'\"ruleset\":\"standard_no_tas\"',
        r'\"t_ms\"',
        r'\"pos\"',
        r'\"vel\"',
        r'\"speed_ms\"',
        r'\"heading\"',
        r'\"up\"',
        r'\"steer\"',
        r'\"throttle\"',
        r'\"brake\"',
        r'\"gear\"',
        r'\"fl_surface\"',
        r'\"ground_contact\"',
    ):
        assert key in text

    # Ensure OverlayStep60Hz runs cleanly alongside WriteSample without mutating JSONL output.
    assert "OverlayUpdateIdleState(" in text
    assert "OverlayStep60Hz(" in text
    assert "OverlayRenderMenu();" in text
    assert "OverlayRender();" in text


def test_overlay_as_enforces_no_per_frame_http_and_m1_thresholds() -> None:
    text = OVERLAY_AS.read_text(encoding="utf-8")

    # IPC is strictly read-only GET /api/overlay/brief off-loop inside CoroFetchBrief.
    assert "/api/overlay/brief?map_uid=" in text
    assert "ruleset=standard_no_tas" in text
    assert "startnew(CoroFetchBrief)" in text
    assert "/verify" not in text
    assert "/analyze" not in text

    # Extract OverlayStep60Hz body and verify zero Net:: calls inside active 60 Hz tracking.
    step_match = re.search(
        r"void OverlayStep60Hz\([^)]*\)\s*\{(?P<body>.*?)^\}",
        text,
        flags=re.MULTILINE | re.DOTALL,
    )
    assert step_match is not None
    assert "Net::" not in step_match.group("body")

    # Verify M1 thresholds, 2.5s cooldown/flash, respawn threshold, and liveSupported fallback.
    assert "brake > 0.1f && Math::Abs(steer) > 0.25f" in text
    assert "throttle > 0.85f" in text
    assert "Math::Abs(steer) > 0.1f" in text
    assert "g_brief.respawnDeviationM" in text
    assert "2500" in text
    assert "liveSupported" in text
    assert 'IO::FromStorageFolder("briefs")' in text


def test_native_lap_clock_rejects_invalid_start_instead_of_timing_process_uptime() -> None:
    text = MAIN_AS.read_text(encoding="utf-8")
    clock = text.split("int CurrentRaceTimeMs(", 1)[1].split("void CloseActiveRun", 1)[0]
    assert "vis.RaceStartTime == uint(-1)" in clock
    assert "vis.RaceStartTime == 0" in clock
    assert "Time::Now - g_runWallStartMs" not in clock


def test_native_capture_publishes_only_after_result_footer_is_closed() -> None:
    text = MAIN_AS.read_text(encoding="utf-8")
    assert 'g_activePath + ".part"' in text
    close = text.split("void CloseActiveRun(", 1)[1].split("void StartNewRun", 1)[0]
    assert close.index("WriteLine(result") < close.index(".Flush()")
    assert close.index(".Flush()") < close.index(".Close()")
    assert close.index(".Close()") < close.index("IO::Move(")
