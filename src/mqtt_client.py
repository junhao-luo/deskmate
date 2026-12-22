"""MQTT link between the PC and DeskMate: subscribe to readings and status, publish alerts and commands."""
import json
import os
import threading
import time

import paho.mqtt.client as mqtt

ROOT = "D1478289/aita/esp32/deskmate/"
BROKER = os.environ.get("DESKMATE_BROKER", "127.0.0.1")  # Mosquitto on this PC
PORT = int(os.environ.get("DESKMATE_PORT", "1883"))
SUBSCRIPTIONS = [ROOT + "+/sensors", ROOT + "+/status", ROOT + "head/sound"]


def parse_message(topic, payload):
    """Split an MQTT message into (node, kind, data).

    "…/body/sensors" with a JSON body gives ("body", "sensors", {...}); a status gives the plain text.
    A broken JSON body gives data None instead of raising, so one bad message cannot stop the program.
    """
    node, kind = topic[len(ROOT):].split("/", 1) if topic.startswith(ROOT) else ("?", topic)
    text = payload.decode("utf-8", errors="replace")
    if kind == "status":
        return node, kind, text
    try:
        return node, kind, json.loads(text)
    except ValueError:
        return node, kind, None


def connect_with_backoff(client, host=BROKER, port=PORT, attempt=0, max_attempts=6, base_delay=1.0,
                         sleep=time.sleep):
    """Connect to the broker, retrying with a doubling delay. Returns True once connected, False after giving up.

    Recursive: each failed attempt calls itself with attempt + 1. Base cases: success, or attempt
    reaching max_attempts. Delays are 1, 2, 4, 8, 16 s, capped at 30 s.
    """
    if attempt >= max_attempts:
        print(f"Broker {host}:{port} unreachable after {max_attempts} tries; running offline")
        return False
    try:
        client.connect(host, port, keepalive=30)
        return True
    except OSError as e:
        delay = min(base_delay * 2 ** attempt, 30)
        print(f"Broker not reachable ({e}); retry {attempt + 1}/{max_attempts - 1} in {delay:.0f} s")
        sleep(delay)
        return connect_with_backoff(client, host, port, attempt + 1, max_attempts, base_delay, sleep)


def make_client(on_data, client_id="D1478289-deskmate-pc"):
    """Return a paho client that calls on_data(node, kind, data) for each message it receives.

    After the first connect, paho keeps reconnecting by itself (1 to 30 s apart) if the broker goes away.
    """
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(c, userdata, flags, reason, props):
        for t in SUBSCRIPTIONS:
            c.subscribe(t, qos=1)

    def on_disconnect(c, userdata, flags, reason, props):
        if reason != 0:
            print(f"\n[broker lost: {reason}; reconnecting]")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    client.on_message = lambda c, u, m: on_data(*parse_message(m.topic, m.payload))
    return client


def publish_alert(client, alert):
    """Send an alert dict to …/pc/alert (shown as a pop-up on the dashboard)."""
    client.publish(ROOT + "pc/alert", json.dumps(alert, ensure_ascii=False), qos=1)


def send_command(client, node, cmd):
    """Send a command dict to …/<node>/cmd, e.g. send_command(c, "body", {"face": "sad"})."""
    client.publish(ROOT + node + "/cmd", json.dumps(cmd), qos=1)


PC_TONES = {  # (Hz, ms), the same patterns as the buzzer in esp32/head/main.py
    "alert": [(1800, 150), (1800, 150), (1800, 300)],
    "chirp": [(2500, 100), (3200, 100)],
}


def pc_beep(name):
    """Play a tone pattern on the PC speaker without holding up the caller."""
    def play():
        try:
            import winsound  # Windows only
            for freq, ms in PC_TONES.get(name, []):
                winsound.Beep(freq, ms)
        except (ImportError, RuntimeError) as e:
            print("PC sound failed:", e)
    threading.Thread(target=play).start()


def react(client, alert, pc_sound=False):
    """Publish an alert and make the robot react: buzzer, cute text, face; optionally beep on the PC too."""
    import rules  # local import keeps this module usable without rules in tests
    publish_alert(client, alert)
    screen_cmd, sound_cmd = rules.reaction_for(alert)
    if screen_cmd:  # to both boards directly: the one with the OLED draws it
        send_command(client, "head", {**sound_cmd, **screen_cmd})
        send_command(client, "body", {**screen_cmd, "alert": True})
        if pc_sound:
            pc_beep(sound_cmd["buzzer"])


if __name__ == "__main__":
    # Watch everything for 20 s: a quick check that the boards and the broker are alive.
    c = make_client(lambda node, kind, data: print(f"{node:5} {kind:8} {data}"))
    if connect_with_backoff(c):
        c.loop_start()
        time.sleep(20)
        c.loop_stop()
