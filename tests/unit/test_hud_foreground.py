import sys
import time

import pytest

from vektor.overlay.datasender import LiveHudSnapshot
from vektor.overlay.hud_window import Win32OverlayHud


@pytest.mark.skipif(sys.platform != "win32", reason="Native window visibility requires Windows")
def test_alt_tab_hides_hud_and_return_restores_it_without_new_telemetry() -> None:
    foreground = [False]
    hud = Win32OverlayHud(foreground_check=lambda: foreground[0])
    hud.start()
    user32 = hud._win32[0]
    from ctypes import wintypes

    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL

    def expect_visible(expected):
        deadline = time.monotonic() + 2
        while bool(user32.IsWindowVisible(hud._hwnd)) != expected and time.monotonic() < deadline:
            time.sleep(0.02)
        assert bool(user32.IsWindowVisible(hud._hwnd)) == expected

    try:
        hud.update(LiveHudSnapshot(connected=True, has_vehicle=True, t_ms=500, speed_kmh=120))
        time.sleep(0.15)
        expect_visible(False)
        foreground[0] = True
        expect_visible(True)
        foreground[0] = False
        expect_visible(False)
        foreground[0] = True
        expect_visible(True)
        hud.update(LiveHudSnapshot(connected=True, has_vehicle=False))
        expect_visible(False)
    finally:
        hud.close()
