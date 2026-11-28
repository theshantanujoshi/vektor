"""Zero-dependency Windows click-through topmost GDI HUD for Borderless Trackmania."""

from __future__ import annotations

import ctypes
import sys
import threading
from dataclasses import dataclass

from vektor.overlay.datasender import LiveHudSnapshot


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


def format_hud_state(snap: LiveHudSnapshot) -> HudDisplayLines:
    """Project LiveHudSnapshot into crisp single-card display lines cleanly."""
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
            header=snap.map_name or snap.map_uid or "Trackmania Menu",
            metrics_line="",
            line_offset_fraction=0.5,
            line_label="",
        )

    fr = snap.frame
    mode_tag = (
        fr.mode.upper()
        if fr is not None
        else ("FINISH" if snap.is_finished else "CAPTURE")
    )
    map_label = snap.map_name or snap.map_uid or "unknown map"
    line_tag = f"[{snap.matched_line_id}]" if snap.matched_line_id else f"[{snap.brief_status}]"
    header = f"{mode_tag}  {map_label}  {line_tag}"

    if fr is not None and fr.delta_ms is not None and fr.delta_speed_kmh is not None:
        dt_sign = "+" if fr.delta_ms >= 0 else "-"
        dv_sign = "+" if fr.delta_speed_kmh >= 0 else "-"
        metrics_line = (
            f"Pace {dt_sign}{abs(fr.delta_ms) / 1000.0:.2f}s   "
            f"dV {dv_sign}{abs(fr.delta_speed_kmh):.1f} km/h   "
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
        cue_title = f"Cue ({c.segment_id}) [{c.cue_start_m:.0f}-{c.s_end_m:.0f}m]"
        cue_body = c.short_drill

    flash_verdict = None
    flash_headline = None
    flash_detail = None
    if fr is not None and fr.flash is not None:
        flash_verdict = fr.flash.verdict.upper()
        flash_headline = fr.flash.headline
        flash_detail = fr.flash.detail

    footer_parts = [f"rec:{snap.recording_samples}"]
    if not snap.mlfeed_available:
        footer_parts.append("no-mlfeed")
    if fr is not None and fr.respawn_resets > 0:
        footer_parts.append(f"respawns:{fr.respawn_resets}")

    visible = True
    if snap.is_finished and flash_headline is None:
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
    )


def _build_win32_apis():  # pragma: no cover - Windows-only ctypes bindings
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE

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


class Win32OverlayHud:
    """Click-through topmost transparent GDI HUD rendered natively via Windows user32/gdi32."""

    _WM_APP_REFRESH = 0x8000

    def __init__(
        self,
        *,
        x: int = 36,
        y: int = 36,
        width: int = 440,
        height: int = 208,
        alpha: int = 232,
    ) -> None:
        self.x = x
        self.y = y
        self.width = width
        self.height = height
        self.alpha = max(80, min(255, alpha))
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

        bg_brush = gdi32.CreateSolidBrush(rgb(15, 20, 32))
        border_brush = gdi32.CreateSolidBrush(rgb(75, 92, 231))
        bar_bg_brush = gdi32.CreateSolidBrush(rgb(36, 44, 62))
        bar_fg_brush = gdi32.CreateSolidBrush(rgb(96, 165, 250))
        font_bold = gdi32.CreateFontW(-15, 0, 0, 0, 700, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")
        font_mono = gdi32.CreateFontW(-14, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 4, 0, "Consolas")
        font_small = gdi32.CreateFontW(-12, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 4, 0, "Segoe UI")

        def paint_hud(hwnd: int) -> None:
            ps = PAINTSTRUCT()
            hdc = user32.BeginPaint(hwnd, ctypes.byref(ps))
            if not hdc:
                return
            rc = wintypes.RECT(0, 0, self.width, self.height)
            user32.FillRect(hdc, ctypes.byref(rc), bg_brush)
            user32.FrameRect(hdc, ctypes.byref(rc), border_brush)
            gdi32.SetBkMode(hdc, 1)  # TRANSPARENT
            initial_obj = gdi32.SelectObject(hdc, font_bold)

            with self._lock:
                lines = self._lines

            def draw_line(text: str, top: int, color: int, font: int) -> None:
                gdi32.SelectObject(hdc, font)
                gdi32.SetTextColor(hdc, color)
                box = wintypes.RECT(14, top, self.width - 14, top + 24)
                user32.DrawTextW(hdc, text, -1, ctypes.byref(box), 0x00008020)

            draw_line(lines.header, 10, rgb(249, 250, 251), font_bold)
            draw_line(lines.metrics_line, 36, rgb(147, 197, 253), font_mono)

            bar_rc = wintypes.RECT(14, 64, self.width - 14, 74)
            user32.FillRect(hdc, ctypes.byref(bar_rc), bar_bg_brush)
            px = int(14 + (self.width - 28) * lines.line_offset_fraction)
            marker = wintypes.RECT(max(14, px - 4), 63, min(self.width - 14, px + 4), 75)
            user32.FillRect(hdc, ctypes.byref(marker), bar_fg_brush)
            draw_line(lines.line_label, 78, rgb(156, 163, 175), font_small)

            if lines.cue_title:
                draw_line(lines.cue_title, 102, rgb(147, 197, 253), font_bold)
                draw_line(lines.cue_body or "", 122, rgb(243, 244, 246), font_small)

            if lines.flash_headline:
                color = rgb(156, 163, 175)
                if lines.flash_verdict == "PASSED":
                    color = rgb(52, 211, 153)
                elif lines.flash_verdict == "MISSED":
                    color = rgb(251, 113, 133)
                draw_line(
                    f"[{lines.flash_verdict}] {lines.flash_headline}",
                    144,
                    color,
                    font_bold,
                )
                draw_line(lines.flash_detail or "", 162, rgb(209, 213, 219), font_small)

            if lines.footer:
                draw_line(lines.footer, 182, rgb(107, 114, 128), font_small)

            if initial_obj:
                gdi32.SelectObject(hdc, initial_obj)
            user32.EndPaint(hwnd, ctypes.byref(ps))

        hwnd_topmost = ctypes.c_void_p(-1)

        def wnd_proc(hwnd: int, msg: int, wparam: int, lparam: int) -> int:
            if msg == self._WM_APP_REFRESH:
                if wparam:
                    user32.SetWindowPos(
                        hwnd,
                        hwnd_topmost,
                        0,
                        0,
                        0,
                        0,
                        0x0002 | 0x0001 | 0x0010 | 0x0040,
                    )
                    user32.InvalidateRect(hwnd, None, True)
                else:
                    user32.ShowWindow(hwnd, 0)  # SW_HIDE
                return 0
            if msg == 0x000F:  # WM_PAINT
                paint_hud(hwnd)
                return 0
            if msg == 0x0010:  # WM_CLOSE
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
        except Exception as exc:
            self._error = exc
            self._ready.set()
            if registered and h_inst is not None:
                user32.UnregisterClassW(cls_name, h_inst)
            for gdi_obj in (
                bg_brush,
                border_brush,
                bar_bg_brush,
                bar_fg_brush,
                font_bold,
                font_mono,
                font_small,
            ):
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
        for gdi_obj in (
            bg_brush,
            border_brush,
            bar_bg_brush,
            bar_fg_brush,
            font_bold,
            font_mono,
            font_small,
        ):
            if gdi_obj:
                gdi32.DeleteObject(gdi_obj)
