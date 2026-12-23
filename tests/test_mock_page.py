import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import mock_page  # noqa: E402
import rules  # noqa: E402

T = rules.DEFAULT_THRESHOLDS


def test_sensor_values_use_the_real_limits():
    assert mock_page.alerts_for({"sensor": "co2", "value": "1600"}, T)[0]["type"] == "co2_high"
    assert mock_page.alerts_for({"sensor": "co2", "value": 600}, T) == []


def test_every_button_has_a_reaction_and_is_marked_simulated():
    for event in mock_page.EVENTS:
        alert = mock_page.alerts_for({"event": event}, T)[0]
        assert event in rules.REACTIONS and "Simulated" in alert["msg"]


def test_bad_input_is_rejected():
    for bad in ({"sensor": "co2", "value": ""}, {"sensor": "x", "value": 1}, {"event": "x"}):
        with pytest.raises((ValueError, KeyError)):
            mock_page.alerts_for(bad, T)
