import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from rules import DEFAULT_THRESHOLDS as T, check_reading, due_alerts, pomodoro_step, start_pomodoro  # noqa: E402
import rules  # noqa: E402


def types(reading):
    return [a["type"] for a in check_reading(reading, T)]


def test_quiet_room_gives_no_alerts():
    assert types({"co2": 600, "dist_cm": 60.0, "light": 900}) == []


def test_co2_levels():
    assert types({"co2": 1200}) == ["co2_warn"]
    assert types({"co2": 1600}) == ["co2_high"]
    assert types({"co2": 1000}) == []  # exactly at the threshold is still fine


def test_too_close_and_too_dark():
    assert types({"dist_cm": 39.9, "light": 99}) == ["too_close", "too_dark"]


def test_failed_sensor_never_alerts():
    assert types({"co2": None, "dist_cm": None, "light": None}) == []


def test_alert_message_uses_precision():
    assert check_reading({"co2": 1234.6}, T)[0]["msg"].startswith("CO₂ 1235 ppm")


def test_pomodoro_cycles_work_break_work():
    s = start_pomodoro(T, now=0)
    s, a = pomodoro_step(s, T, now=60)
    assert a is None and s["phase"] == "work"
    s, a = pomodoro_step(s, T, now=25 * 60)
    assert a["type"] == "pomodoro_break" and s["phase"] == "break"
    s, a = pomodoro_step(s, T, now=30 * 60)
    assert a["type"] == "pomodoro_work" and s["phase"] == "work"


def test_cooldown_blocks_repeats():
    last = {}
    a = [{"type": "co2_high"}]
    assert due_alerts(a, last, 120, now=1000) == a
    assert due_alerts(a, last, 120, now=1100) == []
    assert due_alerts(a, last, 120, now=1121) == a


def test_edge_alert_and_reactions():
    alerts = rules.check_reading({"edge": True, "ir": 3100}, rules.DEFAULT_THRESHOLDS)
    assert [a["type"] for a in alerts] == ["table_edge"]
    body, head = rules.reaction_for(alerts[0])
    assert body["face"] == "panic" and head == {"buzzer": "alert"}
    for text, face, sound in rules.REACTIONS.values():  # every message fits the OLED in double-size letters
        assert all(len(line) <= 8 for line in text.split("\n")) and text.count("\n") <= 2
    assert rules.reaction_for({"type": "unknown"}) == (None, None)
