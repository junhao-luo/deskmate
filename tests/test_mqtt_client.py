import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import json  # noqa: E402

import mqtt_client  # noqa: E402
from mqtt_client import ROOT, connect_with_backoff, parse_message  # noqa: E402


class FakeClient:
    """Fails the first `failures` connects, then succeeds."""

    def __init__(self, failures):
        self.failures, self.calls = failures, 0

    def connect(self, host, port, keepalive):
        self.calls += 1
        if self.calls <= self.failures:
            raise ConnectionRefusedError("broker down")


def test_backoff_retries_then_connects():
    waits = []
    c = FakeClient(failures=3)
    assert connect_with_backoff(c, sleep=waits.append) is True
    assert waits == [1, 2, 4]  # the delay doubles each time


def test_backoff_gives_up_at_base_case():
    waits = []
    c = FakeClient(failures=99)
    assert connect_with_backoff(c, max_attempts=4, sleep=waits.append) is False
    assert c.calls == 4 and waits == [1, 2, 4, 8]


def test_parse_message():
    assert parse_message(ROOT + "body/sensors", b'{"co2": 700}') == ("body", "sensors", {"co2": 700})
    assert parse_message(ROOT + "head/status", b"offline") == ("head", "status", "offline")
    assert parse_message(ROOT + "body/sensors", b"{broken") == ("body", "sensors", None)


def test_react_reaches_both_boards_and_beeps_only_when_asked(monkeypatch):
    sent, beeps = {}, []

    class Pub:
        def publish(self, topic, payload, qos=0):
            sent[topic.replace(ROOT, "")] = json.loads(payload)

    monkeypatch.setattr(mqtt_client, "pc_beep", beeps.append)
    alert = {"type": "water", "value": 45, "msg": "drink"}
    mqtt_client.react(Pub(), alert)
    assert sent["pc/alert"] == alert
    assert sent["head/cmd"] == {"buzzer": "chirp", "say": "Drink\nsome\nwater~", "face": "happy"}
    assert sent["body/cmd"] == {"say": "Drink\nsome\nwater~", "face": "happy", "alert": True}
    assert beeps == []
    mqtt_client.react(Pub(), alert, pc_sound=1)
    assert beeps == ["chirp"]
