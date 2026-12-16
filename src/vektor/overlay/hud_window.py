"""Zero-dependency Windows click-through topmost GDI HUD for Borderless Trackmania."""

from __future__ import annotations

import ctypes
import re
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass

from vektor.adapters.trackmania.map_names import map_display_name
from vektor.overlay.datasender import LiveHudSnapshot
from vektor.overlay.hud_background import load_background_bitmap


@dataclass(frozen=True, slots=True)
class HudDisplayLines:
    """Platform-independent formatted text lines & severity tags rendered by the HUD."""

    visible: bool
    mode_tag: str
    header: str
    metrics_line: str
    line_offset_fraction: float
    line_label: str
    cue_title: str | None = None
    cue_body: str | None = None
    flash_verdict: str | None = None
    flash_headline: str | None = None
    flash_detail: str | None = None
    footer: str = ""
    primary_label: str = "Lap time"
    primary_value: str = "—"
    speed_value: str = ""
    comparison_label: str = ""
    has_reference: bool = False
    reference_available: bool = False
    coaching_message: str = "Finish the lap to save"
    coaching_hint: str = "Set a reference in lap review"


def _segment_label(identifier: str) -> str:
    match = re.fullmatch(r"seg_(\d+)_(.+)", identifier)
    if match:
        kind = " ".join(reversed(match[2].split("_")))
        return f"Segment {int(match[1])} · {kind}"
    if re.fullmatch(r"S\d+", identifier):
        return f"Segment {int(identifier[1:])}"
    return "Track segment"


def _map_label(snap: LiveHudSnapshot) -> str:
    return map_display_name(snap.map_name, snap.map_uid)


def format_hud_state(snap: LiveHudSnapshot) -> HudDisplayLines:
    """Project LiveHudSnapshot into the horizontal driving instrument strip."""
    if not snap.connected:
        return HudDisplayLines(
            visible=False,
            mode_tag="OFFLINE",
            header="Waiting for DataSender (127.0.0.1:28765)",
            metrics_line="",
            line_offset_fraction=0.5,
            line_label="",
        )

    if not snap.has_vehicle:
        return HudDisplayLines(
            visible=False,
            mode_tag="IDLE",
            header=_map_label(snap),
            metrics_line="",
            line_offset_fraction=0.5,
            line_label="",
        )

    fr = snap.frame
    mode_tag = fr.mode.upper() if fr is not None else ("FINISH" if snap.is_finished else "CAPTURE")
    header = _map_label(snap)
    primary_label = "Lap time"
    primary_value = f"{max(0, snap.t_ms) / 1000:.3f} s" if snap.t_ms is not None else "—"
    comparison_label = "Recording lap" if snap.recording_samples else "Ready to record"
    has_reference = fr is not None and fr.delta_ms is not None
    reference_available = snap.brief_status == "ready" or fr is not None
    coaching_message = (
        "Follow your reference line" if reference_available else "Finish the lap to save"
    )
    coaching_hint = (
        "Waiting for the next coaching cue"
        if reference_available
        else "Set a reference in lap review"
    )
    if has_reference:
        primary_label = "Pace vs reference"
        primary_value = f"{fr.delta_ms / 1000:+.3f} s"
        comparison_label = "Reference line"
    elif snap.brief_status == "no_reference":
        comparison_label = "Record a reference to compare pace"
    if (fr is not None and fr.mode == "prestart") or (snap.t_ms is not None and snap.t_ms < 0):
        mode_tag = "PRESTART"
        primary_label = "Ready for your next lap"
        primary_value = "Ready"
        coaching_message = "Ready for your next lap"
        coaching_hint = "Start when ready"

    if fr is not None and fr.delta_ms is not None:
        dt_sign = "+" if fr.delta_ms >= 0 else "-"
        speed_delta = fr.delta_speed_kmh or 0.0
        dv_sign = "+" if speed_delta >= 0 else "-"
        metrics_line = (
            f"Pace {dt_sign}{abs(fr.delta_ms) / 1000.0:.2f}s   "
            f"dV {dv_sign}{abs(speed_delta):.1f} km/h   "
            f"{fr.s_m:.0f}m ({fr.speed_kmh:.0f} km/h)"
        )
        lat = fr.lateral_offset_vs_line_m or 0.0
        frac = max(0.0, min(1.0, 0.5 + lat / 10.0))
        line_label = f"Line {lat:+.2f} m"
    else:
        t_txt = f"{snap.t_ms / 1000.0:.2f}s" if snap.t_ms is not None else "--"
        metrics_line = (
            f"Speed {snap.speed_kmh:.1f} km/h   Time {t_txt}   Rec {snap.recording_samples}"
        )
        frac = 0.5
        line_label = f"Capture {snap.recording_samples} samples"

    cue_title = None
    cue_body = None
    if fr is not None and fr.active_cue is not None:
        c = fr.active_cue
        cue_title = _segment_label(c.segment_id)
        cue_body = re.sub(
            r"\bseg_\d+_[a-z]+(?:_[a-z]+)*\b", lambda match: _segment_label(match[0]), c.short_drill
        )

    flash_verdict = None
    flash_headline = None
    flash_detail = None
    if fr is not None and fr.flash is not None:
        flash_verdict = fr.flash.verdict.upper()
        flash_headline = fr.flash.headline.replace(
            fr.flash.segment_id, _segment_label(fr.flash.segment_id)
        )
        flash_detail = fr.flash.detail

    footer_parts = []
    if snap.capture_error:
        footer_parts.append(snap.capture_error)
        coaching_message = "Recording paused"
        coaching_hint = "Check storage, then restart capture"
        mode_tag = "PAUSED"
        cue_title = cue_body = flash_headline = flash_detail = flash_verdict = None
    if not snap.mlfeed_available:
        footer_parts.append("Race timing unavailable · check MLFeed")
    if fr is not None and fr.respawn_resets > 0:
        footer_parts.append(f"{fr.respawn_resets} respawns")

    visible = True
    if snap.is_finished and flash_headline is None and not snap.capture_error:
        visible = False

    return HudDisplayLines(
        visible=visible,
        mode_tag=mode_tag,
        header=header,
        metrics_line=metrics_line,
        line_offset_fraction=frac,
        line_label=line_label,
        cue_title=cue_title,
        cue_body=cue_body,
        flash_verdict=flash_verdict,
        flash_headline=flash_headline,
        flash_detail=flash_detail,
        footer=" | ".join(footer_parts),
        primary_label=primary_label,
        primary_value=primary_value,
        speed_value=f"{snap.speed_kmh:.0f} km/h",
        comparison_label=comparison_label,
        has_reference=has_reference,
        reference_available=reference_available,
        coaching_message=coaching_message,
        coaching_hint=coaching_hint,
    )


def _build_win32_apis():  # pragma: no cover - Windows-only ctypes bindings
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.SetTimer.argtypes = [wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p]
    user32.SetTimer.restype = ctypes.c_size_t
    user32.KillTimer.argtypes = [wintypes.HWND, ctypes.c_size_t]

    gdi32.CreateSolidBrush.argtypes = [wintypes.COLORREF]
    gdi32.CreateSolidBrush.restype = wintypes.HBRUSH
    gdi32.CreateFontW.argtypes = [
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPCWSTR,
    ]
    gdi32.CreateFontW.restype = wintypes.HFONT
    gdi32.SelectObject.argtypes = [wintypes.HDC, ctypes.c_void_p]
    gdi32.SelectObject.restype = ctypes.c_void_p
    gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
    gdi32.DeleteObject.restype = wintypes.BOOL
    gdi32.SetBkMode.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.SetBkMode.restype = ctypes.c_int
    gdi32.SetTextColor.argtypes = [wintypes.HDC, wintypes.COLORREF]
    gdi32.SetTextColor.restype = wintypes.COLORREF
    gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
    gdi32.CreateCompatibleDC.restype = wintypes.HDC
    gdi32.DeleteDC.argtypes = [wintypes.HDC]
    gdi32.BitBlt.argtypes = [
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HDC,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.DWORD,
    ]
    gdi32.BitBlt.restype = wintypes.BOOL

    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.DefWindowProcW.restype = ctypes.c_ssize_t
    user32.RegisterClassExW.argtypes = [ctypes.c_void_p]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.SetLayeredWindowAttributes.argtypes = [
        wintypes.HWND,
        wintypes.COLORREF,
        ctypes.c_ubyte,
        wintypes.DWORD,
    ]
    user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetWindowPos.argtypes = [
        wintypes.HWND,
        wintypes.HWND,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.UINT,
    ]
    user32.SetWindowPos.restype = wintypes.BOOL
    user32.InvalidateRect.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.RECT),
        wintypes.BOOL,
    ]
    user32.InvalidateRect.restype = wintypes.BOOL
    user32.BeginPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.BeginPaint.restype = wintypes.HDC
    user32.EndPaint.argtypes = [wintypes.HWND, ctypes.c_void_p]
    user32.EndPaint.restype = wintypes.BOOL
    user32.FillRect.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.HBRUSH,
    ]
    user32.FillRect.restype = ctypes.c_int
    user32.FrameRect.argtypes = [
        wintypes.HDC,
        ctypes.POINTER(wintypes.RECT),
        wintypes.HBRUSH,
    ]
    user32.FrameRect.restype = ctypes.c_int
    user32.DrawTextW.argtypes = [
        wintypes.HDC,
        wintypes.LPCWSTR,
        ctypes.c_int,
        ctypes.POINTER(wintypes.RECT),
        wintypes.UINT,
    ]
    user32.DrawTextW.restype = ctypes.c_int
    user32.GetMessageW.argtypes = [
        ctypes.POINTER(wintypes.MSG),
        wintypes.HWND,
        wintypes.UINT,
        wintypes.UINT,
    ]
    user32.GetMessageW.restype = wintypes.BOOL
    user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.TranslateMessage.restype = wintypes.BOOL
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
    user32.DispatchMessageW.restype = ctypes.c_ssize_t
    user32.PostMessageW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.PostQuitMessage.restype = None

    return user32, gdi32, kernel32


def _trackmania_is_foreground(user32, kernel32) -> bool:
    """Match the foreground executable, never a browser title containing Trackmania."""
    from ctypes import wintypes

    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return False
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    process = kernel32.OpenProcess(0x1000, False, pid.value)  # QUERY_LIMITED_INFORMATION
    if not process:
        return False
    try:
        name = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(name))
        if not kernel32.QueryFullProcessImageNameW(process, 0, name, ctypes.byref(size)):
            return False
        return name.value.rsplit("\\", 1)[-1].casefold() == "trackmania.exe"
    finally:
        kernel32.CloseHandle(process)


class Win32OverlayHud:
    """Click-through topmost transparent GDI HUD rendered natively via Windows user32/gdi32."""

    _WM_APP_REFRESH = 0x8000

    def __init__(
        self,
        *,
        x: int | None = None,
        y: int = 24,
        width: int = 1000,
        height: int = 104,
        alpha: int = 248,
        foreground_check: Callable[[], bool] | None = None,
    ) -> None:
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.alpha = max(80, min(255, alpha))
        self._foreground_check = foreground_check
        self._lock = threading.Lock()
        self._lines = HudDisplayLines(
            visible=False,
            mode_tag="IDLE",
            header="vektor",
            metrics_line="",
            line_offset_fraction=0.5,
            line_label="",
        )
        self._stop_event = threading.Event()
        self._hwnd: int | None = None
        self._ready = threading.Event()
        self._thread: threading.Thread | None = None
        self._error: Exception | None = None
        self._wndproc_ref: object | None = None
        self._win32 = _build_win32_apis() if sys.platform == "win32" else None

    def start(self) -> None:
        if sys.platform != "win32":
            return
        self._thread = threading.Thread(
            target=self._run_window_loop, name="vektor-hud", daemon=True
        )
        self._thread.start()
        self._ready.wait(timeout=3.0)
        if self._error is not None:
            raise self._error

    def update(self, snapshot: LiveHudSnapshot) -> None:
        lines = format_hud_state(snapshot)
        with self._lock:
            self._lines = lines
        hwnd = self._hwnd
        if (
            hwnd is not None
            and not self._stop_event.is_set()
            and sys.platform == "win32"
            and self._win32 is not None
        ):
            user32 = self._win32[0]
            user32.PostMessageW(hwnd, self._WM_APP_REFRESH, 1 if lines.visible else 0, 0)

    def close(self) -> None:
        self._stop_event.set()
        hwnd = self._hwnd
        self._hwnd = None
        if hwnd is not None and sys.platform == "win32" and self._win32 is not None:
            user32 = self._win32[0]
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _run_window_loop(self) -> None:  # pragma: no cover - requires interactive Win32 desktop
        from ctypes import wintypes

        assert self._win32 is not None
        user32, gdi32, kernel32 = self._win32

        wndproc_type = ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t,
            wintypes.HWND,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        )

        class WNDCLASSEXW(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.UINT),
                ("style", wintypes.UINT),
                ("lpfnWndProc", wndproc_type),
                ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int),
                ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HANDLE),
                ("hCursor", wintypes.HANDLE),
                ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR),
                ("lpszClassName", wintypes.LPCWSTR),
                ("hIconSm", wintypes.HANDLE),
            ]

        class PAINTSTRUCT(ctypes.Structure):
            _fields_ = [
                ("hdc", wintypes.HDC),
                ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT),
                ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32),
            ]

        def rgb(r: int, g: int, b: int) -> int:
            return r | (g << 8) | (b << 16)

        screen_width = user32.GetSystemMetrics(0)
        self.width = min(self.width, max(1, screen_width - 48))
        background_bitmap = load_background_bitmap(self.width, self.height)
        background_dc = gdi32.CreateCompatibleDC(None) if background_bitmap else None
        background_previous = (
            gdi32.SelectObject(background_dc, background_bitmap) if background_dc else None
        )
        bg_brush = gdi32.CreateSolidBrush(rgb(18, 18, 18))
        border_brush = gdi32.CreateSolidBrush(rgb(82, 82, 80))
        bar_bg_brush = gdi32.CreateSolidBrush(rgb(75, 75, 72))
        bar_tick_brush = gdi32.CreateSolidBrush(rgb(178, 178, 170))
        bar_fg_brush = gdi32.CreateSolidBrush(rgb(245, 245, 242))
        bar_warn_brush = gdi32.CreateSolidBrush(rgb(245, 158, 11))
        font_mode = gdi32.CreateFontW(-13, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        font_header = gdi32.CreateFontW(-14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        font_primary = gdi32.CreateFontW(-30, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, "Bahnschrift")
        font_metric = gdi32.CreateFontW(-20, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, "Bahnschrift")
        font_small = gdi32.CreateFontW(-14, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        font_micro = gdi32.CreateFontW(-12, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        gdi_objects = (
            background_bitmap,
            bg_brush,
            border_brush,
            bar_bg_brush,
            bar_tick_brush,
            bar_fg_brush,
            bar_warn_brush,
            font_mode,
            font_header,
            font_primary,
            font_metric,
            font_small,
            font_micro,
        )

        def paint_hud(hwnd: int) -> None:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            if not hdc:
                return
            rc = wintypes.RECT(0, 0, self.width, self.height)
            user32.FillRect(hdc, ctypes.byref(rc), bg_brush)
            if background_dc:
                gdi32.BitBlt(hdc, 0, 0, self.width, self.height, background_dc, 0, 0, 0x00CC0020)
            user32.FrameRect(hdc, ctypes.byref(rc), border_brush)
            gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
            initial_obj = gdi32.SelectObject(hdc, font_header)

            with self._lock:
                lines = self._lines

            def draw_text(
                text: str,
                left: int,
                top: int,
                right: int,
                height: int,
                color: int,
                font: int,
                align: int = 0,
                wrap: bool = False,
            ) -> None:
                if not text:
                    return
                gdi32.SelectObject(hdc, font)
                gdi32.SetTextColor(hdc, color)
                box = wintypes.RECT(left, top, right, top + height)
                flags = 0x00008010 if wrap else 0x00008020
                user32.DrawTextW(hdc, text, -1, ctypes.byref(box), flags | align)

            # Five fixed zones keep telemetry and coaching in stable positions.
            track_end = int(self.width * 0.21)
            pace_end = int(self.width * 0.40)
            speed_end = int(self.width * 0.52)
            line_end = int(self.width * 0.69)
            muted = rgb(220, 220, 215)
            white = rgb(248, 250, 252)
            cobalt = rgb(245, 245, 242)
            for edge in (track_end, pace_end, speed_end, line_end):
                divider = wintypes.RECT(edge, 18, edge + 1, self.height - 18)
                user32.FillRect(hdc, ctypes.byref(divider), border_brush)

            mode = {"CAPTURE": "RECORDING", "RACING": "LIVE", "PRESTART": "READY"}.get(
                lines.mode_tag, lines.mode_tag
            )
            draw_text(f"vektor  /  {mode}", 16, 15, track_end - 14, 20, cobalt, font_mode)
            draw_text(lines.header, 16, 43, track_end - 14, 24, white, font_small)
            draw_text("Local telemetry", 16, 72, track_end - 14, 18, muted, font_micro)
            primary_color = white
            draw_text(lines.primary_label, track_end + 16, 15, pace_end - 12, 19, muted, font_micro)
            draw_text(
                lines.primary_value,
                track_end + 14,
                37,
                pace_end - 12,
                38,
                primary_color,
                font_primary,
            )
            pace_note = (
                "Behind reference" if lines.primary_value.startswith("+") else "Ahead of reference"
            )
            if not lines.has_reference:
                pace_note = (
                    "Recording lap"
                    if lines.comparison_label == "Recording lap"
                    else "No reference yet"
                )
            if lines.reference_available and not lines.has_reference:
                pace_note = (
                    "Start when ready" if lines.mode_tag == "PRESTART" else "Waiting for pace"
                )
            draw_text(pace_note, track_end + 16, 76, pace_end - 12, 16, muted, font_micro)
            draw_text("Speed", pace_end + 16, 15, speed_end - 12, 19, muted, font_micro)
            draw_text(
                lines.speed_value.removesuffix(" km/h"),
                pace_end + 16,
                38,
                speed_end - 12,
                32,
                white,
                font_metric,
            )
            draw_text("km/h", pace_end + 16, 76, speed_end - 12, 16, muted, font_micro)

            draw_text("Line position", speed_end + 16, 15, line_end - 14, 19, muted, font_micro)
            if lines.has_reference:
                rail_left, rail_right, rail_top = speed_end + 16, line_end - 16, 52
                rail = wintypes.RECT(rail_left, rail_top, rail_right, rail_top + 4)
                user32.FillRect(hdc, ctypes.byref(rail), bar_bg_brush)
                center = (rail_left + rail_right) // 2
                tick = wintypes.RECT(center, rail_top - 4, center + 1, rail_top + 8)
                user32.FillRect(hdc, ctypes.byref(tick), bar_tick_brush)
                px = int(rail_left + (rail_right - rail_left) * lines.line_offset_fraction)
                marker = wintypes.RECT(
                    max(rail_left, px - 2), rail_top - 3, min(rail_right, px + 3), rail_top + 7
                )
                far_off_line = abs(lines.line_offset_fraction - 0.5) > 0.35
                user32.FillRect(
                    hdc, ctypes.byref(marker), bar_warn_brush if far_off_line else bar_fg_brush
                )
                draw_text(lines.line_label, rail_left, 76, rail_right, 16, muted, font_micro)
            else:
                draw_text("—", speed_end + 16, 38, line_end - 14, 30, muted, font_metric)
                draw_text(
                    "Starts with lap" if lines.reference_available else "Needs a reference",
                    speed_end + 16,
                    76,
                    line_end - 14,
                    16,
                    muted,
                    font_micro,
                )

            coach_left, coach_right = line_end + 16, self.width - 16
            if lines.flash_headline:
                verdict = lines.flash_verdict or "Feedback"
                color = (
                    rgb(52, 211, 153)
                    if verdict == "PASSED"
                    else rgb(251, 113, 133)
                    if verdict == "MISSED"
                    else cobalt
                )
                draw_text(verdict.capitalize(), coach_left, 15, coach_right, 19, color, font_mode)
                draw_text(
                    lines.flash_headline,
                    coach_left,
                    37,
                    coach_right,
                    36,
                    white,
                    font_small,
                    wrap=True,
                )
                draw_text(
                    lines.flash_detail or "", coach_left, 76, coach_right, 16, muted, font_micro
                )
            elif lines.cue_title:
                draw_text(lines.cue_title, coach_left, 15, coach_right, 19, cobalt, font_mode)
                draw_text(
                    lines.cue_body or "",
                    coach_left,
                    37,
                    coach_right,
                    36,
                    white,
                    font_small,
                    wrap=True,
                )
                draw_text(
                    lines.footer or "Focus on the next corner",
                    coach_left,
                    76,
                    coach_right,
                    16,
                    muted,
                    font_micro,
                )
            else:
                draw_text("Coaching", coach_left, 15, coach_right, 19, cobalt, font_mode)
                draw_text(
                    lines.coaching_message, coach_left, 42, coach_right, 23, white, font_small
                )
                draw_text(
                    lines.footer or lines.coaching_hint,
                    coach_left,
                    76,
                    coach_right,
                    16,
                    muted,
                    font_micro,
                )

            if initial_obj:
                gdi32.SelectObject(hdc, initial_obj)
            user32.EndPaint(hwnd, ctypes.byref(ps))

        hwnd_topmost = ctypes.c_void_p(-1)
        shown = False

        def refresh_visibility(hwnd: int, *, repaint: bool = False) -> None:
            nonlocal shown
            with self._lock:
                requested = self._lines.visible
            focused = (
                self._foreground_check()
                if self._foreground_check is not None
                else _trackmania_is_foreground(user32, kernel32)
            )
            visible = requested and focused
            if visible and not shown:
                user32.SetWindowPos(
                    hwnd,
                    hwnd_topmost,
                    0,
                    0,
                    0,
                    0,
                    0x0002 | 0x0001 | 0x0010 | 0x0040,
                )
            elif shown and not visible:
                user32.ShowWindow(hwnd, 0)
            if visible and (repaint or not shown):
                user32.InvalidateRect(hwnd, None, True)
            shown = visible

        def wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == self._WM_APP_REFRESH:
                refresh_visibility(hwnd, repaint=True)
                return 0
            if msg == 0x0113:  # WM_TIMER; Alt-Tab also works when telemetry is quiet.
                refresh_visibility(hwnd)
                return 0
            if msg == 0x000F:  # WM_PAINT
                paint_hud(hwnd)
                return 0
            if msg == 0x0010:  # WM_CLOSE
                user32.KillTimer(hwnd, 1)
                user32.DestroyWindow(hwnd)
                return 0
            if msg == 0x0002:  # WM_DESTROY
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

        cb = wndproc_type(wnd_proc)
        self._wndproc_ref = cb
        h_inst = None
        cls_name = f"VektorOverlayHud_{id(self)}"
        registered = False
        try:
            h_inst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSEXW(
                cbSize=ctypes.sizeof(WNDCLASSEXW),
                style=0x0003,
                lpfnWndProc=cb,
                cbClsExtra=0,
                cbWndExtra=0,
                hInstance=h_inst,
                hIcon=None,
                hCursor=None,
                hbrBackground=bg_brush,
                lpszMenuName=None,
                lpszClassName=cls_name,
                hIconSm=None,
            )
            if not user32.RegisterClassExW(ctypes.byref(wc)):
                raise RuntimeError(f"RegisterClassExW failed: {ctypes.get_last_error()}")
            registered = True
            ex_style = 0x08000000 | 0x00080000 | 0x00000080 | 0x00000020 | 0x00000008
            # NOACTIVATE | LAYERED | TOOLWINDOW | TRANSPARENT | TOPMOST
            if self.x is None:
                self.x = max(0, (screen_width - self.width) // 2)
            hwnd = user32.CreateWindowExW(
                ex_style,
                cls_name,
                "vektor Coaching HUD",
                0x80000000,  # WS_POPUP
                self.x,
                self.y,
                self.width,
                self.height,
                None,
                None,
                h_inst,
                None,
            )
            if not hwnd:
                raise RuntimeError(f"CreateWindowExW failed: {ctypes.get_last_error()}")
            user32.SetLayeredWindowAttributes(hwnd, 0, self.alpha, 0x00000002)  # LWA_ALPHA
            self._hwnd = hwnd
            if not user32.SetTimer(hwnd, 1, 100, None):
                user32.DestroyWindow(hwnd)
                self._hwnd = None
                raise RuntimeError("HUD foreground visibility timer could not start")
        except Exception as exc:
            self._error = exc
            self._ready.set()
            if registered and h_inst is not None:
                user32.UnregisterClassW(cls_name, h_inst)
            if background_dc:
                gdi32.SelectObject(background_dc, background_previous)
                gdi32.DeleteDC(background_dc)
            for gdi_obj in gdi_objects:
                if gdi_obj:
                    gdi32.DeleteObject(gdi_obj)
            return

        self._ready.set()
        msg_struct = wintypes.MSG()
        while not self._stop_event.is_set():
            res = user32.GetMessageW(ctypes.byref(msg_struct), None, 0, 0)
            if res <= 0:
                break
            user32.TranslateMessage(ctypes.byref(msg_struct))
            user32.DispatchMessageW(ctypes.byref(msg_struct))

        if registered and h_inst is not None:
            user32.UnregisterClassW(cls_name, h_inst)
        if background_dc:
            gdi32.SelectObject(background_dc, background_previous)
            gdi32.DeleteDC(background_dc)
        for gdi_obj in gdi_objects:
            if gdi_obj:
                gdi32.DeleteObject(gdi_obj)
