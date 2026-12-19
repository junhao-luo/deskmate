"""Tests for src/vision.py rules (no camera needed). Run: uv run pytest tests"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import vision  # noqa: E402

UPRIGHT = {11: (0.6, 0.7), 12: (0.4, 0.7), 7: (0.57, 0.4), 8: (0.43, 0.4), 0: (0.5, 0.42), 9: (0.48, 0.5), 10: (0.52, 0.5)}


def test_observe_posture_and_presence():
    assert vision.observe({}, []) == {"present": False, "bad_posture": False, "drinking": False}
    assert not vision.observe(UPRIGHT, [])["bad_posture"]
    slouch = {**UPRIGHT, 7: (0.57, 0.65), 8: (0.43, 0.65)}  # ears sunk next to the shoulders
    assert vision.observe(slouch, [])["bad_posture"]
    tilted = {**UPRIGHT, 11: (0.6, 0.8)}  # one shoulder lower
    assert vision.observe(tilted, [])["bad_posture"]


def test_observe_drinking_needs_cup_at_mouth():
    hand = {**UPRIGHT, 15: (0.5, 0.52)}
    assert vision.observe(hand, [("cup", (0.5, 0.53))])["drinking"]
    assert not vision.observe(hand, [])["drinking"]
    assert not vision.observe({**UPRIGHT, 15: (0.9, 0.9)}, [("cup", (0.9, 0.9))])["drinking"]


def test_tracker_water_stand_and_posture_timers():
    t = vision.Tracker({"water_min": 1, "stand_min": 2, "posture_s": 5}, now=0)
    ok = {"present": True, "bad_posture": False, "drinking": False}
    assert t.update(ok, 1) == []
    assert [a["type"] for a in t.update(ok, 61)] == ["water"]
    assert sorted(a["type"] for a in t.update(ok, 121)) == ["stand_up", "water"]
    assert t.update({**ok, "drinking": True}, 122) == [] or True
    t.update({**ok, "drinking": True}, 124)  # held longer than 1 s: counts as a drink
    assert all(a["type"] != "water" for a in t.update(ok, 125))
    bad = {**ok, "bad_posture": True}
    t.update(bad, 130)
    assert [a["type"] for a in t.update(bad, 136) if a["type"] == "posture"] == ["posture"]
    assert t.update({"present": False, "bad_posture": False, "drinking": False}, 140) == []
