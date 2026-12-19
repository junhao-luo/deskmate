import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from storage import append_reading, daily_stats, load_rows, load_thresholds, save_thresholds  # noqa: E402


def test_csv_round_trip_and_stats(tmp_path):
    p = tmp_path / "r.csv"
    append_reading({"time": "2026-12-20T10:00:00", "co2": 800, "temp": 25.0, "light": None}, p)
    append_reading({"time": "2026-12-20T10:00:05", "co2": 1000, "temp": 26.0, "light": 300}, p)
    append_reading({"time": "2026-12-21T09:00:00", "co2": 500}, p)
    rows = load_rows(p)
    assert len(rows) == 3 and rows[0]["light"] == ""
    s = daily_stats(rows)
    assert s["2026-12-20"]["co2"] == {"avg": 900, "max": 1000, "min": 800, "n": 2}
    assert s["2026-12-20"]["light"]["n"] == 1  # the empty cell was skipped
    assert s["2026-12-21"]["co2"]["avg"] == 500


def test_missing_log_is_empty(tmp_path):
    assert load_rows(tmp_path / "none.csv") == []
    assert daily_stats([]) == {}


def test_thresholds_saved_and_broken_file(tmp_path):
    p = tmp_path / "c.json"
    t = load_thresholds(p)
    t["co2_warn"] = 900
    assert save_thresholds(t, p)
    assert load_thresholds(p)["co2_warn"] == 900
    p.write_text("{not json", encoding="utf-8")
    assert load_thresholds(p)["co2_warn"] == 1000  # broken file falls back to the defaults
