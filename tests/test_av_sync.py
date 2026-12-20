"""Tests for src/av_sync.py. The clip tests make a fake clap clip with ffmpeg. Run: uv run pytest tests"""
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import av_sync  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not on PATH")


def test_find_claps_returns_the_start_of_each_spike():
    s = np.zeros(av_sync.RATE * 10, dtype=np.float32)
    s[av_sync.RATE * 2: av_sync.RATE * 2 + 800] = 0.9      # clap at 2.0 s
    s[av_sync.RATE * 7: av_sync.RATE * 7 + 800] = -0.8     # clap at 7.0 s
    s[av_sync.RATE * 4] = 0.1                              # quiet noise is not a clap
    assert av_sync.find_claps(s, start=0.5) == [2.5, 7.5]
    assert av_sync.find_claps(np.zeros(100, dtype=np.float32)) == []


def test_video_clap_picks_biggest_motion_near_the_sound():
    times = np.arange(0, 5, 0.1)
    moves = np.zeros(len(times))
    moves[23] = 9.0   # at 2.3 s
    moves[45] = 50.0  # at 4.5 s, too far from a clap heard at 2.0 s
    assert abs(av_sync.video_clap(times, moves, 2.0) - 2.3) < 1e-9
    assert av_sync.video_clap(times, moves, 20.0) is None


def test_shift_args_delays_the_late_side():
    late_picture = av_sync.shift_args("r.mp4", "o.mp4", 0.3)
    assert late_picture[late_picture.index("-itsoffset") + 1] == "0.300"
    assert late_picture.index("-itsoffset") > late_picture.index("-i")  # offset is on the 2nd input (sound)
    late_sound = av_sync.shift_args("r.mp4", "o.mp4", -0.2)
    assert late_sound[late_sound.index("-itsoffset") + 1] == "0.200"
    assert late_sound.index("-itsoffset") < late_sound.index("-i")      # offset is on the 1st input (picture)


def make_clip(path, sound_claps, picture_claps, length=10):
    """A black 10 fps clip with a white flash at each picture clap and a short beep at each sound clap."""
    flash = "+".join(f"between(t,{t},{t + 0.15})" for t in picture_claps)
    beep = "+".join(f"between(t,{t},{t + 0.05})" for t in sound_claps)
    subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                    "-f", "lavfi", "-i", f"color=black:s=160x120:r=10:d={length}",
                    "-f", "lavfi", "-i", f"sine=f=1000:r=16000:d={length}:samples_per_frame=160",
                    "-vf", f"drawbox=c=white:t=fill:enable='{flash}'",
                    "-af", f"volume='{beep}':eval=frame",  # silent except the beeps
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True, timeout=60)


@needs_ffmpeg
def test_measure_and_fix_line_up_a_late_picture(tmp_path, monkeypatch):
    monkeypatch.setattr(av_sync, "OFFSET_FILE", str(tmp_path / "av_offset.json"))
    raw = tmp_path / "raw.mp4"
    make_clip(raw, sound_claps=[2.0, 7.0], picture_claps=[2.3, 7.3])

    ok, text = av_sync.calibrate(str(raw))
    assert ok, text
    assert abs(av_sync.load_offset() - 0.3) <= 0.1, text   # one frame at 10 fps

    out = tmp_path / "out.mp4"
    av_sync.fix(str(raw), str(out))
    assert not raw.exists()
    for _, _, delay in av_sync.measure(str(out)):
        assert abs(delay) <= 0.1


@needs_ffmpeg
def test_fix_without_a_clap_test_keeps_the_recording(tmp_path, monkeypatch):
    monkeypatch.setattr(av_sync, "OFFSET_FILE", str(tmp_path / "none.json"))
    raw, out = tmp_path / "raw.mp4", tmp_path / "out.mp4"
    make_clip(raw, [2.0], [2.0], length=4)
    assert "not synced" in av_sync.fix(str(raw), str(out))
    assert out.exists() and not raw.exists()
