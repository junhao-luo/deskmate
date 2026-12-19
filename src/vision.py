"""Camera reminders: drink water, posture and stand-up, from the head camera stream.

Run:  uv run src/vision.py   (the head camera must be online; MediaPipe models are in %USERPROFILE%\\deskmate_models)

The rules below are pure functions and a small tracker, so tests/test_vision.py can check them with assert
and no camera. Only run() needs OpenCV and MediaPipe, and imports them late.
"""
import math
import os
import time

import mqtt_client
import rules

# MediaPipe pose landmark numbers
NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST = 0, 7, 8, 11, 12, 15, 16
MOUTH_L, MOUTH_R = 9, 10
DRINK_OBJECTS = {"cup", "bottle", "wine glass"}
MODEL_DIR = os.path.join(os.environ.get("USERPROFILE", "."), "deskmate_models")
ABSENT_S = 120          # not seen this long = the person left, so the sitting timer restarts
DRINK_HOLD_S = 1.0      # hand at the mouth with a cup this long counts as a drink
SLOUCH_RATIO = 0.35     # (shoulder y - ear y) / shoulder width; below this the head sank into the shoulders
TILT_DEG = 12           # shoulder line tilted more than this is bad posture


def _mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def observe(points, objects):
    """Turn one frame into an observation dict.

    points: {landmark number: (x, y)} in 0..1 image coordinates, {} when nobody is seen.
    objects: list of (label, (x, y)) detected cups and bottles, centre in 0..1 coordinates.
    Returns {"present", "bad_posture", "drinking"}.
    """
    if L_SHOULDER not in points or R_SHOULDER not in points:
        return {"present": False, "bad_posture": False, "drinking": False}
    ls, rs = points[L_SHOULDER], points[R_SHOULDER]
    width = math.dist(ls, rs) or 1e-6
    tilt = abs(math.degrees(math.atan2(rs[1] - ls[1], rs[0] - ls[0])))
    tilt = min(tilt, 180 - tilt)
    bad = tilt > TILT_DEG
    if L_EAR in points and R_EAR in points:
        neck = (_mid(ls, rs)[1] - _mid(points[L_EAR], points[R_EAR])[1]) / width
        bad = bad or neck < SLOUCH_RATIO
    mouth = _mid(points[MOUTH_L], points[MOUTH_R]) if MOUTH_L in points and MOUTH_R in points else points.get(NOSE)
    drinking = False
    if mouth:
        for wrist in (points.get(L_WRIST), points.get(R_WRIST)):
            if wrist and math.dist(wrist, mouth) < 0.6 * width:
                drinking = drinking or any(label in DRINK_OBJECTS and math.dist(pos, wrist) < 0.8 * width
                                           for label, pos in objects)
    return {"present": True, "bad_posture": bad, "drinking": drinking}


class Tracker:
    """Keeps the timers: last drink, how long seated, how long the posture has been bad."""

    def __init__(self, thresholds, now):
        self.t = {**rules.DEFAULT_THRESHOLDS, **thresholds}
        self.last_drink = now
        self.seated_since = None
        self.last_seen = None
        self.bad_since = None
        self.drink_since = None

    def update(self, obs, now):
        """Feed one observation; return a list of alert dicts (the caller applies the cooldown)."""
        alerts = []
        if obs["present"]:
            if self.seated_since is None or now - self.last_seen > ABSENT_S:
                self.seated_since = now          # came back after a break: new sitting period
            self.last_seen = now
            self.bad_since = (self.bad_since or now) if obs["bad_posture"] else None
            self.drink_since = (self.drink_since or now) if obs["drinking"] else None
            if self.drink_since is not None and now - self.drink_since >= DRINK_HOLD_S:
                self.last_drink = now
            if self.bad_since is not None and now - self.bad_since >= self.t["posture_s"]:
                alerts.append({"type": "posture", "value": round(now - self.bad_since),
                               "msg": "Slouching: sit up straight"})
            if now - self.seated_since >= self.t["stand_min"] * 60:
                alerts.append({"type": "stand_up", "value": round((now - self.seated_since) / 60),
                               "msg": f"Seated {(now - self.seated_since) / 60:.0f} min: stand up and stretch"})
            if now - self.last_drink >= self.t["water_min"] * 60:
                alerts.append({"type": "water", "value": round((now - self.last_drink) / 60),
                               "msg": f"No drink for {(now - self.last_drink) / 60:.0f} min: drink some water"})
        return alerts


def run(head_ip, client, thresholds):
    """Read the camera stream about twice a second and send reminders (Ctrl+C to stop)."""
    import cv2
    import mediapipe as mp
    from mediapipe.tasks.python import BaseOptions, vision

    pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=os.path.join(MODEL_DIR, "pose_landmarker_lite.task"))))
    det = vision.ObjectDetector.create_from_options(vision.ObjectDetectorOptions(
        base_options=BaseOptions(model_asset_path=os.path.join(MODEL_DIR, "efficientdet_lite0.tflite")),
        score_threshold=0.3))
    tracker, last_sent = Tracker(thresholds, time.time()), {}
    cap = cv2.VideoCapture(f"http://{head_ip}/stream")
    last = 0.0
    while True:
        ok, frame = cap.read()
        if not ok:
            print("stream lost, retrying in 3 s")
            cap.release()
            time.sleep(3)
            cap = cv2.VideoCapture(f"http://{head_ip}/stream")
            continue
        if time.time() - last < 0.5:      # skip frames: about 2 per second is enough
            continue
        last = time.time()
        img = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
        res = pose.detect(img)
        points = {i: (p.x, p.y) for i, p in enumerate(res.pose_landmarks[0])} if res.pose_landmarks else {}
        objects = [(d.categories[0].category_name, ((d.bounding_box.origin_x + d.bounding_box.width / 2) / frame.shape[1],
                                                    (d.bounding_box.origin_y + d.bounding_box.height / 2) / frame.shape[0]))
                   for d in det.detect(img).detections]
        for alert in rules.due_alerts(tracker.update(observe(points, objects), time.time()), last_sent):
            print(f"[vision] {alert['msg']}")
            mqtt_client.react(client, alert)


def get_head_ip(timeout=10):
    """Read the head's IP from the retained …/head/ip message (or the DESKMATE_HEAD_IP variable)."""
    if os.environ.get("DESKMATE_HEAD_IP"):
        return os.environ["DESKMATE_HEAD_IP"]
    import paho.mqtt.client as mqtt
    got = []
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.on_connect = lambda cl, u, f, rc, p: cl.subscribe(mqtt_client.ROOT + "head/ip")
    c.on_message = lambda cl, u, m: got.append(m.payload.decode())
    c.connect(mqtt_client.BROKER, mqtt_client.PORT)
    c.loop_start()
    end = time.time() + timeout
    while not got and time.time() < end:
        time.sleep(0.2)
    c.loop_stop()
    return got[0] if got else None


if __name__ == "__main__":
    import storage
    ip = get_head_ip()
    if not ip:
        raise SystemExit("No head camera IP: is the head board online?")
    cli = mqtt_client.make_client(lambda *a: None, client_id="dm-vision")
    if not mqtt_client.connect_with_backoff(cli):
        raise SystemExit("Broker not reachable")
    cli.loop_start()
    try:
        run(ip, cli, storage.load_thresholds())
    except KeyboardInterrupt:
        print("stopped")
