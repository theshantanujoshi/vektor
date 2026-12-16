import ctypes
import hashlib
import struct
import sys
from pathlib import Path

import pytest

from vektor.overlay.hud_background import BACKGROUND_PATH, cover_crop, load_background_bitmap


def test_photo_cover_crop_keeps_the_source_proportions() -> None:
    assert cover_crop(1500, 1000, 1000, 100) == (0, 425, 1500, 150)
    assert cover_crop(1000, 100, 500, 100) == (250, 0, 500, 100)
    assert cover_crop(1000, 104, 1000, 104) == (0, 0, 1000, 104)
    with pytest.raises(ValueError):
        cover_crop(0, 10, 1000, 104)


def test_both_huds_bundle_the_same_small_photo_strip() -> None:
    plugin = (
        Path(__file__).resolve().parents[2] / "plugins/openplanet_vektor/assets/hud-background.png"
    )
    source = BACKGROUND_PATH.read_bytes()
    assert hashlib.sha256(source).digest() == hashlib.sha256(plugin.read_bytes()).digest()
    assert source[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack("!II", source[16:24]) == (1000, 104)
    assert len(source) < 512_000


@pytest.mark.skipif(sys.platform != "win32", reason="GDI+ is Windows-only")
def test_native_photo_decodes_and_missing_or_corrupt_photo_degrades_safely(tmp_path: Path) -> None:
    bitmap = load_background_bitmap(1000, 104)
    assert bitmap
    gdi = ctypes.WinDLL("gdi32")
    gdi.DeleteObject.argtypes = [ctypes.c_void_p]
    assert gdi.DeleteObject(bitmap)
    assert load_background_bitmap(1000, 104, tmp_path / "absent.png") is None
    corrupt = tmp_path / "corrupt.png"
    corrupt.write_bytes(b"not a photograph")
    assert load_background_bitmap(1000, 104, corrupt) is None
