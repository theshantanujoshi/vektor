"""Decode and shade the supplied HUD photograph once using Windows GDI+."""

from __future__ import annotations

import ctypes
import logging
import sys
from pathlib import Path

BACKGROUND_PATH = Path(__file__).with_name("assets") / "hud-background.png"


def cover_crop(source_width: int, source_height: int, width: int, height: int) -> tuple[int, ...]:
    """Centre-crop to the bar's aspect ratio without distorting the photograph."""
    if min(source_width, source_height, width, height) <= 0:
        raise ValueError("Image dimensions must be positive")
    ratio = width / height
    if source_width / source_height > ratio:
        cropped_width = max(1, round(source_height * ratio))
        return (source_width - cropped_width) // 2, 0, cropped_width, source_height
    cropped_height = max(1, round(source_width / ratio))
    return 0, (source_height - cropped_height) // 2, source_width, cropped_height


def load_background_bitmap(
    width: int,
    height: int,
    path: Path = BACKGROUND_PATH,
    *,
    scrim_alpha: int = 184,
) -> int | None:
    """Return an owned HBITMAP, or let the HUD use its solid fallback if unavailable.

    The caller must DeleteObject the returned handle. Image decoding, scaling and
    the 72% black readability scrim happen once, outside the telemetry/paint loop.
    """
    if sys.platform != "win32" or not path.is_file():
        return None
    pointer = ctypes.c_void_p
    integer = ctypes.c_int
    uint = ctypes.c_uint
    api = ctypes.WinDLL("gdiplus")
    signatures = {
        "GdiplusStartup": [ctypes.POINTER(ctypes.c_size_t), pointer, pointer],
        "GdiplusShutdown": [ctypes.c_size_t],
        "GdipLoadImageFromFile": [ctypes.c_wchar_p, ctypes.POINTER(pointer)],
        "GdipGetImageWidth": [pointer, ctypes.POINTER(uint)],
        "GdipGetImageHeight": [pointer, ctypes.POINTER(uint)],
        "GdipCreateBitmapFromScan0": [integer] * 4 + [pointer, ctypes.POINTER(pointer)],
        "GdipGetImageGraphicsContext": [pointer, ctypes.POINTER(pointer)],
        "GdipSetInterpolationMode": [pointer, integer],
        "GdipGraphicsClear": [pointer, uint],
        "GdipDrawImageRectRectI": [pointer, pointer] + [integer] * 9 + [pointer] * 3,
        "GdipCreateSolidFill": [uint, ctypes.POINTER(pointer)],
        "GdipFillRectangleI": [pointer, pointer] + [integer] * 4,
        "GdipCreateHBITMAPFromBitmap": [pointer, ctypes.POINTER(pointer), uint],
        "GdipDeleteBrush": [pointer],
        "GdipDeleteGraphics": [pointer],
        "GdipDisposeImage": [pointer],
    }
    for name, arguments in signatures.items():
        function = getattr(api, name)
        function.argtypes = arguments
        function.restype = integer

    class StartupInput(ctypes.Structure):
        _fields_ = [
            ("version", uint),
            ("callback", pointer),
            ("suppress_thread", integer),
            ("suppress_codecs", integer),
        ]

    def checked(status: int) -> None:
        if status:
            raise ValueError(f"GDI+ image status {status}")

    token = ctypes.c_size_t()
    source, bitmap, graphics, brush, result = (pointer() for _ in range(5))
    try:
        checked(api.GdiplusStartup(ctypes.byref(token), ctypes.byref(StartupInput(1)), None))
        checked(api.GdipLoadImageFromFile(str(path), ctypes.byref(source)))
        source_width, source_height = uint(), uint()
        checked(api.GdipGetImageWidth(source, ctypes.byref(source_width)))
        checked(api.GdipGetImageHeight(source, ctypes.byref(source_height)))
        checked(
            api.GdipCreateBitmapFromScan0(
                width,
                height,
                0,
                0x26200A,
                None,
                ctypes.byref(bitmap),
            )
        )
        checked(api.GdipGetImageGraphicsContext(bitmap, ctypes.byref(graphics)))
        checked(api.GdipGraphicsClear(graphics, 0xFF000000))
        checked(api.GdipSetInterpolationMode(graphics, 7))
        crop = cover_crop(source_width.value, source_height.value, width, height)
        checked(
            api.GdipDrawImageRectRectI(
                graphics,
                source,
                0,
                0,
                width,
                height,
                *crop,
                2,
                None,
                None,
                None,
            )
        )
        checked(api.GdipCreateSolidFill(scrim_alpha << 24, ctypes.byref(brush)))
        checked(api.GdipFillRectangleI(graphics, brush, 0, 0, width, height))
        checked(api.GdipCreateHBITMAPFromBitmap(bitmap, ctypes.byref(result), 0xFF000000))
        return result.value
    except (OSError, ValueError):
        logging.getLogger(__name__).warning(
            "HUD photo unavailable; using solid background", exc_info=True
        )
        return None
    finally:
        if brush:
            api.GdipDeleteBrush(brush)
        if graphics:
            api.GdipDeleteGraphics(graphics)
        if bitmap:
            api.GdipDisposeImage(bitmap)
        if source:
            api.GdipDisposeImage(source)
        if token.value:
            api.GdiplusShutdown(token)
