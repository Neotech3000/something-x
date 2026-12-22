"""Package asset and layout helpers."""

import os
import zipfile
from pathlib import Path

from nothing_app.assets import WIDE_LAYOUT_MIN_WIDTH, headphone_png_path, is_wide_layout


def test_headphone_png_is_packaged():
    path = headphone_png_path()
    assert path is not None
    assert os.path.isfile(path)
    assert path.endswith("headphone1.png")
    data = Path(path).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    # IHDR width/height
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    assert (width, height) == (587, 640)


def test_wide_layout_threshold():
    assert is_wide_layout(WIDE_LAYOUT_MIN_WIDTH) is True
    assert is_wide_layout(WIDE_LAYOUT_MIN_WIDTH - 1) is False
    assert is_wide_layout(840) is True
    assert is_wide_layout(440) is False


def test_pyproject_includes_png_package_data():
    text = Path(__file__).resolve().parents[1].joinpath("pyproject.toml").read_text()
    assert "data/*.png" in text


def test_built_wheel_contains_headphone_png(tmp_path):
    import subprocess
    import sys

    subprocess.run(
        [sys.executable, "-m", "build", "--wheel", "--outdir", str(tmp_path)],
        cwd=str(Path(__file__).resolve().parents[1]),
        check=True,
        capture_output=True,
        text=True,
    )
    wheels = list(tmp_path.glob("*.whl"))
    assert wheels, "wheel was not produced"
    with zipfile.ZipFile(wheels[0]) as zf:
        names = zf.namelist()
    assert any(name.endswith("nothing_app/data/headphone1.png") for name in names)
