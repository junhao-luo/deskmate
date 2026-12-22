"""DeskMate PC program: logs readings, sends reminders, and gives a small CLI menu.

Run with:  uv run src/main.py
While the menu is open, every body reading is logged to data/readings.csv and checked against the
thresholds; a crossed threshold sends a reminder to the dashboard (…/pc/alert).
"""
import threading
import time
from datetime import datetime

import live_page
import mqtt_client
import rules
import storage
import vision

FACES = ["happy", "sad", "worried", "angry", "curious", "silly", "disgusted", "scared", "nervous",
         "relaxed", "shy", "sleepy"]
THRESHOLD_LABELS = {
    "co2_warn": "CO₂ warning (ppm)",
    "co2_alert": "CO₂ alert (ppm)",
    "dist_min": "Too close below (cm)",
    "light_min": "Too dark below (0-4095)",
    "work_min": "Pomodoro work (min)",
    "break_min": "Pomodoro break (min)",
    "water_min": "Water reminder after (min)",
    "posture_s": "Posture reminder after (s)",
    "stand_min": "Stand-up reminder after (min)",
}
HISTORY_MAX = 3600  # one hour of readings at one per second
LOG_EVERY_S = 5     # csv gets one row every 5 s, matching the CO2 sensor

state = {
    "latest": {},        # newest reading (dict)
    "history": [],       # list of recent readings
    "status": {},        # node -> "online" / "offline"
    "mic": None,         # newest head sound level
    "pomodoro": None,    # see rules.pomodoro_step
    "last_sent": {},     # alert type -> time sent, for the cooldown
    "thresholds": storage.load_thresholds(),
    "client": None,      # paho client, or None when running offline
    "last_log": 0.0,     # time of the last csv row
    "recent_alerts": [], # newest reminder texts, for the live page
    "head_ip": None,     # head camera IP, for the live page
}
lock = threading.Lock()
changed = threading.Condition()  # wakes the live page when something new arrives


# ---------------- background: called by the MQTT thread ----------------
def handle_alerts(alerts):
    """Print each alert, send it to the dashboard, and make the robot react: buzzer, OLED message, then a face."""
    for a in rules.due_alerts(alerts, state["last_sent"]):
        print(f"\n[{datetime.now():%H:%M:%S}] REMINDER: {a['msg']}")
        state["recent_alerts"] = (state["recent_alerts"] + [f"{datetime.now():%H:%M:%S} {a['msg']}"])[-5:]
        c = state["client"]
        if c is None:
            continue
        mqtt_client.react(c, a, state["thresholds"]["pc_sound"])


def on_data(node, kind, data):
    """Handle one MQTT message: keep status and mic level, and log and check each body reading."""
    try:
        _on_data(node, kind, data)
    finally:
        with changed:
            changed.notify_all()


def _on_data(node, kind, data):
    with lock:
        if kind == "status":
            state["status"][node] = data
            return
        if kind == "sound" and isinstance(data, dict):
            state["mic"] = data.get("mic")
            return
        if node != "body" or kind != "sensors" or not isinstance(data, dict):
            return
        reading = {"time": datetime.now().isoformat(timespec="seconds"), **data, "mic": state["mic"]}
        state["latest"] = reading
        state["history"] = (state["history"] + [reading])[-HISTORY_MAX:]
        if time.time() - state["last_log"] >= LOG_EVERY_S:
            state["last_log"] = time.time()
            storage.append_reading(reading)
        alerts = rules.check_reading(reading, state["thresholds"])
        state["pomodoro"], p_alert = rules.pomodoro_step(state["pomodoro"], state["thresholds"])
        if p_alert:
            alerts.append(p_alert)
        handle_alerts(alerts)


# ---------------- input helpers ----------------
def ask_number(prompt, lo, hi, integer=False):
    """Ask until the user types a number between lo and hi; return it, or None on an empty answer."""
    while True:
        text = input(prompt).strip()  # EOFError (input closed) goes up to main(), which quits
        if text == "":
            return None
        try:
            value = int(text) if integer else float(text)
        except ValueError:
            print(f"  '{text}' is not a {'whole ' if integer else ''}number, try again")
            continue
        if lo <= value <= hi:
            return value
        print(f"  Please enter a value from {lo} to {hi}")


def fmt(value, spec, unit=""):
    """Format a reading for display; a failed sensor (None) shows as 'n/a'."""
    return "n/a" if value is None else f"{value:{spec}}{unit}"


# ---------------- menu actions ----------------
def live_view():
    """Print the newest reading every 2 s until Ctrl+C."""
    print("Live view, Ctrl+C to go back to the menu")
    try:
        while True:
            with lock:
                r, s, p = dict(state["latest"]), dict(state["status"]), state["pomodoro"]
            if not r:
                print("  waiting for the first reading...")
            else:
                pomo = "" if p is None else f"  pomodoro {p['phase']} {max(0, p['ends'] - time.time()) / 60:.1f} min left"
                print(f"  {r['time'][11:]}  CO₂ {fmt(r.get('co2'), '.0f', ' ppm')}  "
                      f"temp {fmt(r.get('temp'), '.1f', ' °C')}  hum {fmt(r.get('hum'), '.0f', ' %')}  "
                      f"dist {fmt(r.get('dist_cm'), '.1f', ' cm')}  light {fmt(r.get('light'), '.0f')}  "
                      f"mic {fmt(r.get('mic'), '.0f')}  body {s.get('body', '?')}  head {s.get('head', '?')}{pomo}")
            time.sleep(2)
    except KeyboardInterrupt:
        print()


def set_thresholds():
    """Let the user change one threshold at a time and save them to config.json."""
    keys = list(THRESHOLD_LABELS)
    while True:
        t = state["thresholds"]
        for i, k in enumerate(keys, 1):
            print(f"  {i}. {THRESHOLD_LABELS[k]:26} {t[k]:g}")
        choice = ask_number("Number to change (Enter = back): ", 1, len(keys), integer=True)
        if choice is None:
            return
        key = keys[choice - 1]
        value = ask_number(f"New {THRESHOLD_LABELS[key]}: ", 1, 5000)
        if value is None:
            continue
        with lock:
            t[key] = value
        if storage.save_thresholds(t):
            print(f"  Saved: {THRESHOLD_LABELS[key]} = {value:g}")


def pomodoro():
    """Start or stop the Pomodoro timer."""
    with lock:
        p = state["pomodoro"]
        if p is None:
            state["pomodoro"] = rules.start_pomodoro(state["thresholds"])
            print(f"  Pomodoro started: {state['thresholds']['work_min']:.0f} min of work")
        else:
            state["pomodoro"] = None
            print("  Pomodoro stopped")


def show_stats():
    """Print the average, max and min of every logged field, per day."""
    stats = storage.daily_stats(storage.load_rows())
    if not stats:
        print("  No readings logged yet")
        return
    for day, fields in sorted(stats.items()):
        print(f"  {day}")
        for field, s in fields.items():
            print(f"    {field:8} avg {s['avg']:8.1f}   max {s['max']:8.1f}   min {s['min']:8.1f}   ({s['n']} readings)")


def send_command():
    """Send a face or buzzer command to the robot."""
    c = state["client"]
    if c is None:
        print("  Offline: no broker, so commands cannot be sent")
        return
    options = [("body", {"face": f}, f"face: {f}") for f in FACES] + [
        ("head", {"buzzer": "alert"}, "buzzer: alert"), ("head", {"buzzer": "chirp"}, "buzzer: chirp")]
    for i, (_, _, label) in enumerate(options, 1):
        print(f"  {i:2}. {label}")
    choice = ask_number("Command number (Enter = back): ", 1, len(options), integer=True)
    if choice is not None:
        node, cmd, label = options[choice - 1]
        mqtt_client.send_command(c, node, cmd)
        print(f"  Sent {label}")


def pc_sound():
    """Turn the PC speaker beep for alerts on or off."""
    with lock:
        t = state["thresholds"]
        t["pc_sound"] = 0 if t["pc_sound"] else 1
    storage.save_thresholds(t)
    print(f"  PC speaker beep for alerts: {'on' if t['pc_sound'] else 'off'}")
    if t["pc_sound"]:
        mqtt_client.pc_beep("chirp")


MENU = {
    1: ("Live view", live_view),
    2: ("Set thresholds", set_thresholds),
    3: ("Start / stop Pomodoro", pomodoro),
    4: ("Daily stats", show_stats),
    5: ("Send command", send_command),
    6: ("PC speaker beep on / off", pc_sound),
}


def main():
    client = mqtt_client.make_client(on_data)
    if mqtt_client.connect_with_backoff(client, max_attempts=4):
        client.loop_start()
        state["client"] = client
        print(f"Connected to {mqtt_client.BROKER}; logging to {storage.CSV_PATH}")
        threading.Thread(target=lambda: state.update(head_ip=vision.get_head_ip()), daemon=True).start()
    if live_page.start(state, lock, changed):
        print(f"Live page: http://localhost:{live_page.PORT}")
    try:
        while True:
            print("\nDeskMate")
            for n, (label, _) in MENU.items():
                print(f"  {n}. {label}")
            print("  0. Quit")
            choice = ask_number("Choose: ", 0, len(MENU), integer=True)
            if choice == 0:
                break
            if choice is not None:
                MENU[choice][1]()
    except (EOFError, KeyboardInterrupt):
        print()
    if state["client"]:
        state["client"].loop_stop()
        state["client"].disconnect()
    print("Bye")


if __name__ == "__main__":
    main()
