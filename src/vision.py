"""Camera reminders: drink water, posture and stand-up, from the head camera stream.

Run:  uv run src/vision.py   (the head camera must be online; MediaPipe models are in %USERPROFILE%\\deskmate_models)

The rules below are pure functions and a small tracker, so tests/test_vision.py can check them with assert
and no camera. Only run() needs OpenCV and MediaPipe, and imports them late.

Tuned on the real camera (2026-12-20, head looking up at the user, about 1 frame/s):
upright neck ratio 0.73-0.98, slouched 0.55-0.69; a sideways lean tilts the shoulders 10-12 degrees.
The pose model often loses the person when a hand or cup is near the face, so presence and drinking
also use the object detector's "person" and "cup"/"bottle" boxes.
"""
import json
import math
import os
import statistics
import time

import mqtt_client
import rules

# MediaPipe pose landmark numbers
NOSE, L_EAR, R_EAR, L_SHOULDER, R_SHOULDER, L_WRIST, R_WRIST = 0, 7, 8, 11, 12, 15, 16
MOUTH_L, MOUTH_R = 9, 10
DRINK_OBJECTS = {"cup", "bottle", "wine glass"}
# the detector often calls a cup held to the face a "cell phone"; it only counts when right at the mouth
MOUTH_ONLY_OBJECTS = {"cell phone"}
MODEL_DIR = os.path.join(os.environ.get("USERPROFILE", "."), "deskmate_models")
ABSENT_S = 120          # not seen this long = the person left, so the sitting timer restarts
DRINK_WRIST = 0.9       # a drink needs a wrist this near the mouth, in shoulder widths (clips: drinks 0.4-0.7, false ones 1.4+)
DRINK_HOLD_S = 1.0      # a cup at the face this long counts as a drink
BASELINE_FRAMES = 20    # the first 20 frames with a pose set this person's upright neck ratio
SLOUCH_FACTOR = 0.89    # neck ratio below 89% of the upright baseline = slouching (live: upright 0.92, slouch 0.76-0.81)
SLOUCH_RATIO = 0.65     # used until the baseline is learned
CLOSE_FACTOR = 1.3      # face (ear to ear) 30% wider than when sitting normally = leaning in to the screen
CLOSE_S = 10            # leaning in this long gives the too-close reminder
TILT_DEG = 10           # shoulder line tilted more than this = leaning to one side
MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "vision_model.npz")
UPPER_BODY = range(17)  # pose landmarks 0-16: face, shoulders, arms, hands
CALIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "vision_calib.json")


def calibrate(samples):
    """Work out posture limits from labelled samples (dicts with "label", "neck", "tilt").

    Returns {"baseline", "slouch_factor", "tilt_deg"}: each limit sits halfway between the
    upright values and the slouch / lean values, so both sides have the same margin.
    Missing labels keep the defaults.
    """
    def vals(label, key):
        return [s[key] for s in samples if s["label"] == label and s.get(key) is not None]
    up_neck, slouch_neck = vals("upright", "neck"), vals("slouch", "neck")
    up_tilt, lean_tilt = vals("upright", "tilt"), vals("lean", "tilt")
    out = {"baseline": None, "slouch_factor": SLOUCH_FACTOR, "tilt_deg": TILT_DEG,
           "face_base": statistics.median(vals("upright", "face")) if vals("upright", "face") else None}
    if up_neck:
        out["baseline"] = round(statistics.median(up_neck), 3)
        if slouch_neck:
            limit = (out["baseline"] + statistics.median(slouch_neck)) / 2
            out["slouch_factor"] = round(limit / out["baseline"], 3)
    if up_tilt and lean_tilt:
        out["tilt_deg"] = round((max(up_tilt) + statistics.median(lean_tilt)) / 2, 1)
    return out


def features(points, objects):
    """One frame as a list of numbers for the learned model, or None without both shoulders.

    Upper-body landmarks are measured from the middle of the shoulders and divided by the
    shoulder width, so the numbers don't change when the person sits nearer or further away.
    Two extra numbers: is a cup held at the face (0/1), and how near the closest wrist is to the mouth.
    """
    if L_SHOULDER not in points or R_SHOULDER not in points:
        return None
    cx, cy = _mid(points[L_SHOULDER], points[R_SHOULDER])
    width = math.dist(points[L_SHOULDER], points[R_SHOULDER]) or 1e-6
    out = []
    for i in UPPER_BODY:
        x, y = points.get(i, (cx, cy))
        out += [(x - cx) / width, (y - cy) / width]
    mouth = _mid(points[MOUTH_L], points[MOUTH_R]) if MOUTH_L in points and MOUTH_R in points else (cx, cy)
    wrists = [math.dist(points[w], mouth) / width for w in (L_WRIST, R_WRIST) if w in points]
    out += [float(observe(points, objects)["drinking"]), min(wrists, default=3.0)]
    return out


class PoseModel:
    """k-nearest-neighbours: a new frame gets the label most of its k closest recorded frames have.

    Plain numpy, no training step beyond storing the frames, so it is easy to explain and to retrain.
    """

    def __init__(self, X, y, k=5):
        import numpy as np
        self.X, self.y, self.k = np.asarray(X, float), list(y), k
        self.mean, self.std = self.X.mean(axis=0), self.X.std(axis=0) + 1e-6  # scale every number the same

    def predict(self, feats):
        import numpy as np
        d = np.linalg.norm((self.X - self.mean) / self.std - (np.asarray(feats, float) - self.mean) / self.std, axis=1)
        nearest = [self.y[i] for i in np.argsort(d)[:self.k]]
        return max(set(nearest), key=nearest.count)

    def save(self, path=MODEL_PATH):
        import numpy as np
        np.savez(path, X=self.X, y=np.array(self.y), k=self.k)

    @staticmethod
    def load(path=MODEL_PATH):
        """The saved model, or None when nothing was trained yet."""
        import numpy as np
        try:
            d = np.load(path)
        except OSError:
            return None
        return PoseModel(d["X"], [str(v) for v in d["y"]], int(d["k"]))


def load_calib(path=CALIB_PATH):
    """The saved calibration from the recording page, or {} when there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _mid(a, b):
    return ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)


def observe(points, objects):
    """Turn one frame into an observation dict.

    points: {landmark number: (x, y)} from the pose model, 0..1 image coordinates, {} when it saw nobody.
    objects: list of (label, (x0, y0, x1, y1)) boxes from the object detector, 0..1 image coordinates.
    Returns {"present", "neck", "tilt", "drinking"}; neck and tilt are None without a pose.
    """
    people = [box for label, box in objects if label == "person"]
    cups = [box for label, box in objects if label in DRINK_OBJECTS]
    obs = {"present": bool(points) or bool(people), "neck": None, "tilt": None, "drinking": False, "face": None}
    if L_EAR in points and R_EAR in points:
        obs["face"] = math.dist(points[L_EAR], points[R_EAR])  # grows as the person comes nearer the camera
    # a cup or bottle in the top half of a person box: held at the face
    for x0, y0, x1, y1 in people:
        for c in cups:
            cx, cy = (c[0] + c[2]) / 2, (c[1] + c[3]) / 2
            if x0 <= cx <= x1 and y0 <= cy <= y0 + (y1 - y0) / 2:
                obs["drinking"] = True
    if L_SHOULDER in points and R_SHOULDER in points:
        ls, rs = points[L_SHOULDER], points[R_SHOULDER]
        width = math.dist(ls, rs) or 1e-6
        tilt = abs(math.degrees(math.atan2(rs[1] - ls[1], rs[0] - ls[0])))
        obs["tilt"] = min(tilt, 180 - tilt)
        if L_EAR in points and R_EAR in points:
            obs["neck"] = (_mid(ls, rs)[1] - _mid(points[L_EAR], points[R_EAR])[1]) / width
        mouth = _mid(points[MOUTH_L], points[MOUTH_R]) if MOUTH_L in points and MOUTH_R in points else points.get(NOSE)
        for label, (x0, y0, x1, y1) in objects:
            if mouth and label in DRINK_OBJECTS | MOUTH_ONLY_OBJECTS \
                    and math.dist(((x0 + x1) / 2, (y0 + y1) / 2), mouth) < 0.5 * width:
                obs["drinking"] = True
        for wrist in (points.get(L_WRIST), points.get(R_WRIST)):
            if mouth and wrist and math.dist(wrist, mouth) < 0.6 * width and cups:
                obs["drinking"] = True
    return obs


class Tracker:
    """Keeps the timers (last drink, time seated, bad posture) and learns the upright neck ratio."""

    def __init__(self, thresholds, now, calib=None):
        self.t = {**rules.DEFAULT_THRESHOLDS, **thresholds}
        calib = calib or {}
        self.slouch_factor = calib.get("slouch_factor", SLOUCH_FACTOR)
        self.tilt_deg = calib.get("tilt_deg", TILT_DEG)
        self.last_drink = now
        self.drinks_today = 0
        self.seated_since = None
        self.last_seen = None
        self.bad_since = None
        self.drink_since = None
        self.necks = []        # neck ratios of the first frames, for the baseline
        self.baseline = calib.get("baseline")  # None: learn it from the first frames
        self.faces = []        # face widths of the first frames, for the normal sitting distance
        self.face_base = calib.get("face_base")
        self.close_since = None

    def too_close(self, obs):
        """True when the face looks clearly bigger than at the normal sitting distance."""
        if obs.get("label") == "close":  # the learned model decided
            return True
        if obs.get("face") is None:
            return False
        if self.face_base is None:
            self.faces.append(obs["face"])
            if len(self.faces) >= BASELINE_FRAMES:
                self.face_base = statistics.median(self.faces)
            return False
        return obs["face"] > CLOSE_FACTOR * self.face_base

    def bad_posture(self, obs):
        """True when the shoulders tilt or the neck ratio is clearly below this person's upright value."""
        if obs.get("label"):  # the learned model decided
            return obs["label"] in ("slouch", "lean")
        if obs["tilt"] is not None and obs["tilt"] > self.tilt_deg:
            return True
        if obs["neck"] is None:
            return False
        if self.baseline is None:
            self.necks.append(obs["neck"])
            if len(self.necks) >= BASELINE_FRAMES:
                self.baseline = statistics.median(self.necks)
            return obs["neck"] < SLOUCH_RATIO
        return obs["neck"] < self.slouch_factor * self.baseline

    def update(self, obs, now):
        """Feed one observation; return a list of alert dicts (the caller applies the cooldown)."""
        alerts = []
        if not obs["present"]:
            return alerts
        if self.seated_since is None or now - self.last_seen > ABSENT_S:
            self.seated_since = now          # came back after a break: new sitting period
        self.last_seen = now
        if obs["neck"] is not None or obs["tilt"] is not None:  # posture only judged when the pose is seen
            self.bad_since = (self.bad_since or now) if self.bad_posture(obs) else None
        self.close_since = (self.close_since or now) if self.too_close(obs) else None
        if obs["drinking"]:
            self.drink_since = self.drink_since or now
            if now - self.drink_since >= DRINK_HOLD_S and self.last_drink < self.drink_since:
                self.last_drink = now
                self.drinks_today += 1
        else:
            self.drink_since = None
        if self.bad_since is not None and now - self.bad_since >= self.t["posture_s"]:
            alerts.append({"type": "posture", "value": round(now - self.bad_since),
                           "msg": "Slouching: sit up straight"})
        if self.close_since is not None and now - self.close_since >= CLOSE_S:
            alerts.append({"type": "too_close", "value": round(now - self.close_since),
                           "msg": "Leaning in to the screen (camera): sit back"})
        if now - self.seated_since >= self.t["stand_min"] * 60:
            alerts.append({"type": "stand_up", "value": round((now - self.seated_since) / 60),
                           "msg": f"Seated {(now - self.seated_since) / 60:.0f} min: stand up and stretch"})
        if now - self.last_drink >= self.t["water_min"] * 60:
            alerts.append({"type": "water", "value": round((now - self.last_drink) / 60),
                           "msg": f"No drink for {(now - self.last_drink) / 60:.0f} min: drink some water"})
        return alerts


def load_models():
    """Load the MediaPipe pose and object models (needs opencv-python and mediapipe)."""
    from mediapipe.tasks.python import BaseOptions, vision
    pose = vision.PoseLandmarker.create_from_options(vision.PoseLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=os.path.join(MODEL_DIR, "pose_landmarker_lite.task"))))
    det = vision.ObjectDetector.create_from_options(vision.ObjectDetectorOptions(
        base_options=BaseOptions(model_asset_path=os.path.join(MODEL_DIR, "efficientdet_lite2.tflite")),
        score_threshold=0.3))
    return pose, det


def analyse(models, frame, learned=None):
    """Run both models on one BGR camera frame. Returns (obs, points, objects).

    With a learned PoseModel, obs also gets "label" (upright / slouch / lean / drinking),
    and a "drinking" label counts as drinking when a wrist is near the mouth.
    """
    import cv2
    import mediapipe as mp
    pose, det = models
    h, w = frame.shape[:2]
    img = mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(frame, cv2.COLOR_BGR2RGB))
    res = pose.detect(img)
    points = {i: (p.x, p.y) for i, p in enumerate(res.pose_landmarks[0])} if res.pose_landmarks else {}
    objects = []
    for d in det.detect(img).detections:
        b = d.bounding_box
        objects.append((d.categories[0].category_name,
                        (b.origin_x / w, b.origin_y / h, (b.origin_x + b.width) / w, (b.origin_y + b.height) / h)))
    obs = observe(points, objects)
    feats = features(points, objects) if learned else None
    if feats is not None:
        obs["label"] = learned.predict(feats)
        if obs["label"] == "drinking":
            if feats[-1] < DRINK_WRIST:
                obs["drinking"] = True
            else:
                obs["label"] = None  # no hand at the mouth: not a drink, the posture rules decide
    return obs, points, objects


def frames(head_ip, every_s=0.5):
    """Yield camera frames from the head stream, at most one per every_s seconds; reconnects when lost."""
    import cv2
    url = f"http://{head_ip}/stream"
    cap, last = cv2.VideoCapture(url), 0.0
    while True:
        ok, frame = cap.read()
        if not ok:
            print("stream lost, retrying in 3 s")
            cap.release()
            time.sleep(3)
            cap = cv2.VideoCapture(url)
            continue
        if time.time() - last >= every_s:  # skip frames: the models need about 0.5-1 s per frame anyway
            last = time.time()
            yield frame


def run(head_ip, client, thresholds, on_obs=None):
    """Read the camera stream about once a second and send reminders (Ctrl+C to stop).

    on_obs, if given, is called with (obs, tracker) after every frame, e.g. to show it on a page.
    """
    models = load_models()
    tracker, last_sent = Tracker(thresholds, time.time(), load_calib()), {}
    learned = PoseModel.load()
    print("using the learned model" if learned else "no learned model yet: using the fixed rules")
    for frame in frames(head_ip):
        obs = analyse(models, frame, learned)[0]
        if on_obs:
            on_obs(obs, tracker)
        for alert in rules.due_alerts(tracker.update(obs, time.time()), last_sent):
            print(f"[vision] {alert['msg']}")
            if client:
                mqtt_client.react(client, alert, thresholds.get("pc_sound"))


def get_head_ip(timeout=10):
    """Read the head's IP from the retained …/head/ip message (or the DESKMATE_HEAD_IP variable)."""
    if os.environ.get("DESKMATE_HEAD_IP"):
        return os.environ["DESKMATE_HEAD_IP"]
    import paho.mqtt.client as mqtt
    got = []
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    c.on_connect = lambda cl, u, f, rc, p: cl.subscribe(mqtt_client.ROOT + "head/ip")
    c.on_message = lambda cl, u, m: got.append(m.payload.decode())
    try:
        c.connect(mqtt_client.BROKER, mqtt_client.PORT)
    except OSError:
        return None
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

    def show(obs, tracker):
        neck = "-" if obs["neck"] is None else f"{obs['neck']:.2f}"
        tilt = "-" if obs["tilt"] is None else f"{obs['tilt']:.0f}°"
        base = "learning" if tracker.baseline is None else f"{tracker.baseline:.2f}"
        print(f"present={obs['present']!s:5} neck={neck:5} (upright {base}) tilt={tilt:4} "
              f"drinking={obs['drinking']!s:5} drinks today={tracker.drinks_today}")

    print(f"Watching http://{ip}/stream (Ctrl+C to stop)")
    try:
        run(ip, cli, storage.load_thresholds(), on_obs=show)
    except KeyboardInterrupt:
        print("stopped")
