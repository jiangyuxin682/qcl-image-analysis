import base64
import io
import subprocess
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from ui import video_export


@pytest.mark.parametrize("horizontal", [False, True])
@pytest.mark.parametrize("vertical", [False, True])
def test_timelapse_frame_and_pixel_ticks_flip_together(
    monkeypatch, horizontal, vertical
):
    pixels = np.array([[0, 85], [170, 255]], dtype=np.uint8)
    buf = io.BytesIO()
    Image.fromarray(pixels).save(buf, format="PNG")
    frame = {
        "png": base64.b64encode(buf.getvalue()),
        "width": 2,
        "height": 2,
        "vmin": 0,
        "vmax": 1,
    }
    video = {
        "kind": "raw",
        "wavenumber": 1555,
        "low": 0,
        "high": 100,
        "frames": [frame],
    }
    ticks = {"mt": {}, "rm": {}}
    draw_text = ImageDraw.ImageDraw.text

    def record_ticks(draw, xy, text, **kwargs):
        anchor = kwargs.get("anchor")
        if anchor in ticks and text in ("0", "1"):
            ticks[anchor][text] = xy
        return draw_text(draw, xy, text, **kwargs)

    def check_frame(cmd, **kwargs):
        output = Path(cmd[-1])
        with Image.open(output.with_name("000000.png")) as image:
            # Tick centers correspond to the original pixel coordinates.
            xs = [ticks["mt"][str(i)][0] for i in range(2)]
            ys = [ticks["rm"][str(i)][1] for i in range(2)]
            assert (xs[0] > xs[1]) == horizontal
            assert (ys[0] > ys[1]) == vertical
            actual = [[image.getpixel((int(x), int(y)))[0] for x in xs] for y in ys]
            np.testing.assert_array_equal(actual, pixels)
        output.write_bytes(b"encoded")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(ImageDraw.ImageDraw, "text", record_ticks)
    monkeypatch.setattr(video_export, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(subprocess, "run", check_frame)
    result = video_export.encode_video(
        video, 4, ["pattern0"], flip_horizontal=horizontal, flip_vertical=vertical
    )
    assert result == b"encoded"


@pytest.mark.parametrize("flip_h,flip_v", [(True, False), (False, True), (True, True)])
def test_segmentation_movie_preserves_order_and_mirrors_overlays(
    monkeypatch, flip_h, flip_v
):
    from ui.app_tracking import Workspace, render_movie

    w = Workspace()
    raw = np.zeros((2, 12, 15), np.float32)
    raw[0, 2:10, 0:3] = 1
    raw[1, 2:10, 12:15] = 1
    w.load_array(raw, None)
    w.masks = dict(enumerate(raw.astype(np.int32)))

    def check(cmd, **kwargs):
        output = Path(cmd[-1])
        filters = cmd[cmd.index("-vf") + 1].split(",")
        assert ("hflip" in filters) == flip_h
        assert ("vflip" in filters) == flip_v
        for i, edge in enumerate([0, 14]):
            with Image.open(output.with_name(f"{i:06d}.png")) as image:
                assert image.getpixel((edge, 5)) == (191, 85, 255)
                expected = [(51, 244, 184), (255, 89, 89)][i]
                assert image.getpixel((2 if not i else 12, 5)) == expected
        output.write_bytes(b"encoded")
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(video_export, "find_ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(subprocess, "run", check)
    movie = render_movie(
        w,
        {
            "fps": 4,
            "mode": "Quality",
            "flipH": flip_h,
            "flipV": flip_v,
            "frameColors": [{"1": "good"}, {"1": "low"}],
        },
    )
    assert movie == b"encoded"
