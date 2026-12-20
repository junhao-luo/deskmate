"""Tests for the live page's light calibration. Run: uv run pytest tests"""
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import live_page  # noqa: E402


def test_light_ok_sets_half_of_current_light(tmp_path, monkeypatch):
    saved = {}
    monkeypatch.setattr(live_page.storage, "save_thresholds", lambda t: saved.update(t))
    state = {"latest": {"light": 90}, "thresholds": {"light_min": 100}}
    assert live_page.light_ok(state, threading.Lock()) == 45
    assert saved["light_min"] == 45 and state["thresholds"]["light_min"] == 45
    assert live_page.light_ok({"latest": {}, "thresholds": {}}, threading.Lock()) is None
