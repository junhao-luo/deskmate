"""Reminder rules: turn one sensor reading into a list of alerts.

Every function here is pure (no MQTT, no files), so tests/test_rules.py can check it with assert.
"""
import time

DEFAULT_THRESHOLDS = {
    "co2_warn": 1000,    # ppm: open a window soon
    "co2_alert": 1500,   # ppm: open a window now
    "dist_min": 40,      # cm: closer than this is too close to the screen
    "light_min": 100,    # 0-4095 photoresistor level: below this the desk is too dark
    "work_min": 25,      # Pomodoro work minutes
    "break_min": 5,      # Pomodoro break minutes
    "water_min": 45,     # minutes without a seen drink before the water reminder
    "stand_min": 50,     # minutes seated before the stand-up reminder
    "posture_s": 30,     # seconds of bad posture before the posture reminder
    "screen_bright": 50, # % laptop brightness above which a dark room needs a lamp
    "pc_sound": 0,       # 1 = the PC speaker also beeps for every alert (when the robot's buzzer can't)
}


def check_reading(reading, thresholds):
    """Return a list of alert dicts for one reading.

    reading: dict from the body, e.g. {"co2": 1200, "dist_cm": 35.0, "light": 80}; a field may be None
             when its sensor failed, and None never triggers an alert.
    thresholds: dict with the keys of DEFAULT_THRESHOLDS.
    Each alert is {"type": ..., "value": ..., "msg": ...}.
    """
    alerts = []
    co2 = reading.get("co2")
    if co2 is not None:
        if co2 > thresholds["co2_alert"]:
            alerts.append({"type": "co2_high", "value": co2, "msg": f"CO₂ {co2:.0f} ppm: open a window now"})
        elif co2 > thresholds["co2_warn"]:
            alerts.append({"type": "co2_warn", "value": co2, "msg": f"CO₂ {co2:.0f} ppm: air the room soon"})
    dist = reading.get("dist_cm")
    if dist is not None and dist < thresholds["dist_min"]:
        alerts.append({"type": "too_close", "value": dist, "msg": f"{dist:.1f} cm from the screen: sit back"})
    light = reading.get("light")
    if light is not None and light < thresholds["light_min"]:
        screen = reading.get("screen")  # laptop brightness in %, None when unknown
        if screen is not None and screen >= thresholds.get("screen_bright", 50):
            alerts.append({"type": "lamp", "value": light,
                           "msg": f"Dark room, screen {screen:.0f}% bright: turn on a lamp"})
        else:
            alerts.append({"type": "too_dark", "value": light, "msg": f"Light {light:.0f}: turn on a lamp"})
    if reading.get("edge") is True:
        alerts.append({"type": "table_edge", "value": reading.get("ir"), "msg": "DeskMate is at the table edge!"})
    return alerts


# How the robot reacts to each alert: a short cute OLED message (at most 8 characters a line,
# since it is drawn in double-size letters), then a face, plus a buzzer sound on the head.
REACTIONS = {
    "co2_high": ("Stuffy!\nOpen a\nwindow~", "worried", "alert"),
    "co2_warn": ("Air is\ngetting\nstale~", "nervous", "chirp"),
    "too_close": ("Too\nclose!\nBack up~", "scared", "chirp"),
    "too_dark": ("So dark\nLamp\nplease!", "sleepy", "chirp"),
    "lamp": ("Lamp\nplease!\nOuch~", "sleepy", "chirp"),
    "water": ("Drink\nsome\nwater~", "happy", "chirp"),
    "posture": ("Sit up\nstraight", "worried", "chirp"),
    "stand_up": ("Stretch\ntime!", "curious", "chirp"),
    "table_edge": ("Help!\nEdge!!", "panic", "alert"),
    "pomodoro_break": ("Break\ntime!", "relaxed", "chirp"),
    "pomodoro_work": ("Back to\nwork!", "curious", "chirp"),
}


def reaction_for(alert):
    """Return (screen command, sound command) for an alert, or (None, None) for an unknown type."""
    if alert["type"] not in REACTIONS:
        return None, None
    text, face, sound = REACTIONS[alert["type"]]
    return {"say": text, "face": face}, {"buzzer": sound}


def pomodoro_step(state, thresholds, now=None):
    """Advance a Pomodoro timer and return (new_state, alert or None).

    state: None when no Pomodoro runs, else {"phase": "work" | "break", "ends": unix time}.
    When a phase ends, the next one starts and an alert says so.
    """
    now = time.time() if now is None else now
    if state is None or now < state["ends"]:
        return state, None
    if state["phase"] == "work":
        new = {"phase": "break", "ends": now + thresholds["break_min"] * 60}
        return new, {"type": "pomodoro_break", "value": thresholds["break_min"],
                     "msg": f"Work done: take a {thresholds['break_min']:.0f} min break"}
    new = {"phase": "work", "ends": now + thresholds["work_min"] * 60}
    return new, {"type": "pomodoro_work", "value": thresholds["work_min"],
                 "msg": f"Break over: {thresholds['work_min']:.0f} min of focus"}


def start_pomodoro(thresholds, now=None):
    """Return a new Pomodoro state in its work phase."""
    now = time.time() if now is None else now
    return {"phase": "work", "ends": now + thresholds["work_min"] * 60}


def due_alerts(alerts, last_sent, cooldown_s=120, now=None):
    """Keep only alerts whose type was not sent in the last cooldown_s seconds, and update last_sent.

    last_sent: dict alert type -> unix time it was last sent (changed in place).
    Without this, a CO₂ level that stays high would send a reminder every 5 s.
    """
    now = time.time() if now is None else now
    due = []
    for a in alerts:
        if now - last_sent.get(a["type"], 0) >= cooldown_s:
            last_sent[a["type"]] = now
            due.append(a)
    return due


if __name__ == "__main__":
    sample = {"co2": 1620, "dist_cm": 32.5, "light": 60}
    for alert in check_reading(sample, DEFAULT_THRESHOLDS):
        print(alert["msg"])
