"""Tests for src/vision.py rules (no camera needed). Run: uv run pytest tests"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import vision  # noqa: E402

# An upright person: shoulders level at y=0.7, ears at y=0.4 (neck ratio 1.5), mouth at y=0.5
UPRIGHT = {11: (0.6, 0.7), 12: (0.4, 0.7), 7: (0.57, 0.4), 8: (0.43, 0.4), 0: (0.5, 0.42), 9: (0.48, 0.5), 10: (0.52, 0.5)}
PERSON_BOX = ("person", (0.2, 0.2, 0.8, 1.0))
NOBODY = {"present": False, "neck": None, "tilt": None, "drinking": False, "face": None}


def test_observe_measures_neck_tilt_and_presence():
    assert vision.observe({}, []) == NOBODY
    o = vision.observe(UPRIGHT, [])
    assert o["present"] and abs(o["neck"] - 1.5) < 1e-9 and o["tilt"] < 1
    assert vision.observe({**UPRIGHT, 11: (0.6, 0.8)}, [])["tilt"] > vision.TILT_DEG  # one shoulder lower
    assert vision.observe({}, [PERSON_BOX])["present"]  # pose lost, but the detector still sees a person


def test_observe_drinking():
    cup_at_face = ("cup", (0.45, 0.35, 0.55, 0.45))
    assert vision.observe({}, [PERSON_BOX, cup_at_face])["drinking"]
    cup_on_desk = ("cup", (0.45, 0.85, 0.55, 0.95))  # in the bottom half of the person box
    assert not vision.observe({}, [PERSON_BOX, cup_on_desk])["drinking"]
    assert vision.observe({**UPRIGHT, 15: (0.5, 0.52)}, [("bottle", (0.0, 0.0, 0.1, 0.1))])["drinking"]  # wrist at mouth
    assert not vision.observe({**UPRIGHT, 15: (0.5, 0.52)}, [])["drinking"]  # no cup, just a hand


def test_tracker_learns_baseline_then_flags_slouch():
    t = vision.Tracker({"posture_s": 5}, now=0)
    up = {"present": True, "neck": 0.80, "tilt": 2, "drinking": False}
    for i in range(vision.BASELINE_FRAMES):
        t.update(up, i)
    assert abs(t.baseline - 0.80) < 1e-9
    assert not t.bad_posture({**up, "neck": 0.72})  # 0.72 is above 89% of 0.80 (0.712)
    slouch = {**up, "neck": 0.60}
    t.update(slouch, 30)
    assert [a["type"] for a in t.update(slouch, 36)] == ["posture"]
    assert t.update(up, 37) == []  # sitting up again clears it


def test_tracker_water_and_stand_timers():
    t = vision.Tracker({"water_min": 1, "stand_min": 2, "posture_s": 999}, now=0)
    ok = {"present": True, "neck": None, "tilt": None, "drinking": False}
    assert t.update(ok, 1) == []
    assert [a["type"] for a in t.update(ok, 61)] == ["water"]
    assert sorted(a["type"] for a in t.update(ok, 121)) == ["stand_up", "water"]
    t.update({**ok, "drinking": True}, 122)
    t.update({**ok, "drinking": True}, 123)  # held 1 s: one drink
    assert t.drinks_today == 1
    assert all(a["type"] != "water" for a in t.update(ok, 124))
    assert t.update(NOBODY, 200) == []
    t.update(ok, 400)  # back after more than ABSENT_S: a new sitting period starts
    assert t.seated_since == 400

def test_calibrate_puts_limits_halfway():
    samples = ([{"label": "upright", "neck": 0.9, "tilt": t} for t in (1, 2, 4)]
               + [{"label": "slouch", "neck": 0.7, "tilt": 2}] * 3
               + [{"label": "lean", "neck": 0.85, "tilt": 16}] * 3)
    c = vision.calibrate(samples)
    assert c["baseline"] == 0.9 and abs(c["slouch_factor"] - 0.889) < 1e-3  # limit 0.8 = 89% of 0.9
    assert c["tilt_deg"] == 10.0  # halfway between upright max 4 and lean 16
    assert vision.calibrate([])["baseline"] is None  # nothing recorded: defaults
    t = vision.Tracker({}, 0, c)
    assert t.baseline == 0.9 and t.bad_posture({"neck": 0.75, "tilt": 2}) and not t.bad_posture({"neck": 0.85, "tilt": 2})

def test_features_and_learned_model():
    assert vision.features({}, []) is None  # no shoulders: frame skipped
    f = vision.features(UPRIGHT, [])
    assert len(f) == 2 * 17 + 2 and f[2 * 11] == 0.5  # left shoulder sits half a shoulder-width right of the middle
    far = {k: (0.5 + (x - 0.5) / 2, 0.5 + (y - 0.5) / 2) for k, (x, y) in UPRIGHT.items()}  # same pose, further away
    assert all(abs(a - b) < 1e-9 for a, b in zip(vision.features(far, []), f))
    slouch = {**UPRIGHT, 7: (0.57, 0.6), 8: (0.43, 0.6), 0: (0.5, 0.62)}  # head dropped forward
    X = [vision.features(UPRIGHT, [])] * 5 + [vision.features(slouch, [])] * 5
    m = vision.PoseModel(X, ["upright"] * 5 + ["slouch"] * 5)
    assert m.predict(vision.features({**slouch, 0: (0.5, 0.6)}, [])) == "slouch"
    t = vision.Tracker({}, 0)
    assert t.bad_posture({"label": "slouch", "neck": 1.5, "tilt": 0})  # the model's label wins over the rules
    assert not t.bad_posture({"label": "upright", "neck": 0.1, "tilt": 40})

def test_phone_at_mouth_counts_as_cup():
    phone_at_mouth = ("cell phone", (0.45, 0.45, 0.55, 0.55))  # centre (0.5, 0.5) is the mouth
    assert vision.observe(UPRIGHT, [phone_at_mouth])["drinking"]
    phone_in_hand = ("cell phone", (0.45, 0.85, 0.55, 0.95))  # held low, scrolling
    assert not vision.observe(UPRIGHT, [PERSON_BOX, phone_in_hand])["drinking"]


def test_camera_too_close():
    t = vision.Tracker({"posture_s": 999}, now=0)
    normal = {"present": True, "neck": None, "tilt": None, "drinking": False, "face": 0.14}
    for i in range(vision.BASELINE_FRAMES):
        t.update(normal, i)
    assert abs(t.face_base - 0.14) < 1e-9
    near = {**normal, "face": 0.20}  # 43% bigger: leaning in
    assert t.update(near, 30) == []
    assert [a["type"] for a in t.update(near, 41)] == ["too_close"]
    assert t.update(normal, 42) == []  # sat back
    assert vision.observe(UPRIGHT, [])["face"] - 0.14 < 1e-9
    assert vision.Tracker({}, 0).too_close({"label": "close"})
