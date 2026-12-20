"""Line up sound and picture in a DeskMate recording, after it is recorded.

The head camera's picture reaches the PC later than its sound, so a raw recording is out of sync.
A clap test measures that delay once: clap where the camera can see your hands, the clap is a
sharp spike in the sound and a burst of motion in the picture, and the gap between them is the delay.
Every later recording is shifted by that saved delay (a stream copy, so it takes a second or two).

Run:
  uv run src/av_sync.py calibrate CLIP.mp4   measure the delay from a clap test and save it
  uv run src/av_sync.py fix RAW.mp4 OUT.mp4  write OUT.mp4 with the saved delay applied
  uv run src/av_sync.py measure CLIP.mp4     print the claps found, save nothing

Node-RED runs `fix` after every recording and `calibrate` after a clap test.
"""
import json
import os
import subprocess
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
OFFSET_FILE = os.path.join(HERE, "..", "data", "av_offset.json")
RATE = 16000            # audio is decoded to 16 kHz mono for the clap search
FRAME_W, FRAME_H = 64, 48
CLAP_LEVEL = 0.5        # a clap is louder than half of the loudest sound in the clip
CLAP_GAP_S = 2.0        # two claps must be at least this far apart
SEARCH_BEFORE_S = 1.0   # look for the picture's clap from 1 s before the sound's clap...
SEARCH_AFTER_S = 2.0    # ...to 2 s after it (the picture usually arrives late)


def run(args):
    """Run ffmpeg/ffprobe and return stdout as bytes; raise with its error text if it fails."""
    p = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=300)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.decode(errors="replace").strip()[-300:])
    return p.stdout


def read_audio(path):
    """Audio as float samples in -1..1 at RATE Hz, with times counted like the video's (from 0)."""
    raw = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-map", "0:a:0",
               "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"])
    start = stream_start(path, "a")
    return np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0, start


def stream_start(path, kind):
    """When the stream's first packet is stamped (seconds), so audio and video share one clock."""
    out = run(["ffprobe", "-v", "error", "-select_streams", kind + ":0",
               "-show_entries", "stream=start_time", "-of", "csv=p=0", path]).decode().strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


def read_video(path):
    """Small grey frames and the real time of each one (the head camera's frame rate varies)."""
    times = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                 "frame=best_effort_timestamp_time", "-of", "csv=p=0", path]).decode().split()
    raw = run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", path, "-map", "0:v:0",
               "-vf", f"scale={FRAME_W}:{FRAME_H},format=gray", "-fps_mode", "passthrough",
               "-f", "rawvideo", "-"])
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, FRAME_H, FRAME_W).astype(np.float32)
    t = np.array([float(x) for x in times[:len(frames)] if x not in ("", "N/A")])
    return frames[:len(t)], t


def find_claps(samples, start=0.0):
    """Times (s) where claps start: the first loud sample of each spike; spikes are at least CLAP_GAP_S apart."""
    level = np.abs(samples)
    if len(level) == 0 or level.max() < 0.05:
        return []
    loud = np.flatnonzero(level >= CLAP_LEVEL * level.max())
    claps, last = [], -1e9
    for i in loud:
        if (i - last) / RATE >= CLAP_GAP_S:
            claps.append(start + i / RATE)
        last = i
    return claps


def motion(frames):
    """How much each frame changed from the one before it (0 for the first frame)."""
    if len(frames) < 2:
        return np.zeros(len(frames))
    diff = np.abs(np.diff(frames, axis=0)).mean(axis=(1, 2))
    return np.concatenate([[0.0], diff])


def video_clap(times, moves, sound_t):
    """Time of the biggest motion near a clap heard at sound_t, or None if no frames are near it."""
    near = (times >= sound_t - SEARCH_BEFORE_S) & (times <= sound_t + SEARCH_AFTER_S)
    if not near.any():
        return None
    idx = np.flatnonzero(near)
    return float(times[idx[np.argmax(moves[idx])]])


def measure(path):
    """List of (sound time, picture time, delay) for each clap found. Delay > 0: picture is late."""
    samples, a_start = read_audio(path)
    frames, times = read_video(path)
    moves = motion(frames)
    result = []
    for s in find_claps(samples, a_start):
        v = video_clap(times, moves, s)
        if v is not None:
            result.append((s, v, v - s))
    return result


def load_offset():
    """Saved delay in seconds (picture later than sound), or None if no clap test was done."""
    try:
        with open(OFFSET_FILE, encoding="utf-8") as f:
            return float(json.load(f)["video_delay_s"])
    except (OSError, ValueError, KeyError):
        return None


def save_offset(delay, claps):
    os.makedirs(os.path.dirname(OFFSET_FILE), exist_ok=True)
    with open(OFFSET_FILE, "w", encoding="utf-8") as f:
        json.dump({"video_delay_s": round(delay, 3), "claps": [[round(x, 3) for x in c] for c in claps]}, f, indent=2)


def shift_args(raw, out, delay):
    """ffmpeg command that moves the picture `delay` seconds earlier (or later if negative), no re-encode."""
    base = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y"]
    if delay >= 0:   # picture late: start the sound later by the same amount
        inputs = ["-i", raw, "-itsoffset", f"{delay:.3f}", "-i", raw, "-map", "0:v:0", "-map", "1:a:0"]
    else:            # sound late: start the picture later instead
        inputs = ["-itsoffset", f"{-delay:.3f}", "-i", raw, "-i", raw, "-map", "0:v:0", "-map", "1:a:0"]
    return base + inputs + ["-c", "copy", "-avoid_negative_ts", "make_zero", "-movflags", "+faststart", out]


def fix(raw, out):
    delay = load_offset()
    if delay is None:
        os.replace(raw, out)
        return "Saved " + out + " (no clap test yet, so not synced)"
    run(shift_args(raw, out, delay))
    os.remove(raw)
    return f"Saved {out} (picture moved {delay * 1000:+.0f} ms)"


def calibrate(path):
    claps = measure(path)
    if not claps:
        return False, "No clap found. Clap loudly where the camera can see your hands, then try again."
    delays = [d for _, _, d in claps]
    delay = float(np.median(delays))
    save_offset(delay, claps)
    text = f"Delay {delay * 1000:.0f} ms from {len(claps)} clap(s) ({', '.join(f'{d * 1000:.0f}' for d in delays)} ms)"
    if len(delays) > 1 and max(delays) - min(delays) > 0.15:
        text += ". The claps disagree by more than 0.15 s, so the delay drifts during a recording"
    return True, text


def main(argv):
    try:
        if len(argv) == 2 and argv[0] in ("calibrate", "measure"):
            if argv[0] == "measure":
                for s, v, d in measure(argv[1]):
                    print(f"sound {s:.3f} s  picture {v:.3f} s  delay {d * 1000:.0f} ms")
                return 0
            ok, text = calibrate(argv[1])
            print(text)
            return 0 if ok else 1
        if len(argv) == 3 and argv[0] == "fix":
            print(fix(argv[1], argv[2]))
            return 0
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as e:
        print("Sync failed: " + str(e))
        return 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
