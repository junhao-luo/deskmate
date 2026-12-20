"""Vision lab: record short videos of each action, then teach DeskMate from them.

Open http://localhost:8001
1. Pick an action (Upright, Slouch, Lean, Drinking, Close = leaning in to the screen) and press Record: the head camera is
   saved for 10 s to data/clips/<action>/<time>.mp4. Record a few clips of each, in different ways.
2. Press Train: every clip is run through the pose and cup models, each frame becomes a list of
   numbers (vision.features), and the frames are saved as a k-nearest-neighbours model
   in data/vision_model.npz. The page shows how often it guesses clips it has not seen.
3. The live view then shows what the model thinks you are doing. vision.py uses it on start.

Run:  uv run src/vision_lab.py
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import vision

PORT = 8001
RECORD_S = 10
TRAIN_EVERY = 2  # use every 2nd video frame when training
LABELS = ["upright", "slouch", "lean", "drinking", "close"]
CLIPS = Path(__file__).resolve().parents[1] / "data" / "clips"

lab = {"obs": None, "jpeg": None, "frame": None, "points": {}, "objects": [], "label": None, "until": 0.0, "writer": None,
       "learned": vision.PoseModel.load(), "train": "", "accuracy": None}
lock = threading.Lock()
new_frame = threading.Condition()
models_lock = threading.Lock()  # the MediaPipe models are shared by the camera and the trainer


def clip_list():
    """{action: [clip file names]} for every recorded clip."""
    return {l: sorted(p.name for p in (CLIPS / l).glob("*.mp4")) for l in LABELS}


def draw(frame, points, objects, label):
    """Draw shoulders, ears, wrists, detector boxes and the model's guess; return JPEG bytes."""
    import cv2
    frame = frame.copy()
    h, w = frame.shape[:2]
    for name, (x0, y0, x1, y1) in objects:
        colour = (0, 200, 0) if name in vision.DRINK_OBJECTS else (200, 120, 0)
        cv2.rectangle(frame, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), colour, 2)
        cv2.putText(frame, name, (int(x0 * w) + 4, int(y0 * h) + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colour, 2)
    px = {k: (int(x * w), int(y * h)) for k, (x, y) in points.items()}
    for a, b in ((vision.L_SHOULDER, vision.R_SHOULDER), (vision.L_EAR, vision.R_EAR)):
        if a in px and b in px:
            cv2.line(frame, px[a], px[b], (0, 220, 255), 3)
    for k in (vision.NOSE, vision.L_WRIST, vision.R_WRIST):
        if k in px:
            cv2.circle(frame, px[k], 6, (255, 0, 255), -1)
    if label:
        cv2.putText(frame, label.upper(), (12, h - 16), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 0, 255), 3)
    return cv2.imencode(".jpg", frame)[1].tobytes()


def camera_loop(head_ip):
    """Read every camera frame: write it to the open clip and show it with the newest AI result drawn on.

    The AI runs in its own thread (ai_loop), so slow models never hold up the video or the clips.
    """
    import cv2
    url = f"http://{head_ip}/stream"
    cap = cv2.VideoCapture(url)
    while True:
        ok, frame = cap.read()
        if not ok:
            time.sleep(2)
            cap = cv2.VideoCapture(url)
            continue
        with lock:
            if isinstance(lab["writer"], str):
                h, w = frame.shape[:2]
                lab["writer"] = cv2.VideoWriter(lab["writer"], cv2.VideoWriter_fourcc(*"mp4v"), 10, (w, h))
            if lab["writer"] is not None:
                if time.time() < lab["until"]:
                    lab["writer"].write(frame)
                else:  # 10 s are over: close the clip
                    lab["writer"].release()
                    lab["writer"], lab["label"] = None, None
            lab["frame"] = frame
            points, objects, obs = lab["points"], lab["objects"], lab["obs"]
        jpeg = draw(frame, points, objects, (obs or {}).get("label"))
        with lock:
            lab["jpeg"] = jpeg
        with new_frame:
            new_frame.notify_all()


def ai_loop(models):
    """Analyse the newest camera frame again and again, as fast as the models allow."""
    while True:
        with lock:
            frame, learned = lab["frame"], lab["learned"]
        if frame is None:
            time.sleep(0.2)
            continue
        with models_lock:
            obs, points, objects = vision.analyse(models, frame, learned)
        with lock:
            lab["obs"], lab["points"], lab["objects"] = obs, points, objects


def start_recording(label):
    """Start a new clip for this action; the camera loop fills it for RECORD_S seconds."""
    folder = CLIPS / label
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / time.strftime("%Y%m%d-%H%M%S.mp4")
    with lock:  # the camera loop opens the file on the next frame, at that frame's size
        lab["label"], lab["until"], lab["writer"] = label, time.time() + RECORD_S, str(path)


def clip_features(models, path):
    """The feature rows of one clip (frames where no shoulders are seen are skipped)."""
    import cv2
    cap, rows, n = cv2.VideoCapture(str(path)), [], 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        n += 1
        if n % TRAIN_EVERY:
            continue
        with models_lock:
            _, points, objects = vision.analyse(models, frame)
        f = vision.features(points, objects)
        if f is not None:
            rows.append(f)
    cap.release()
    return rows


def leave_one_clip_out(per_clip):
    """Accuracy on unseen clips: train without one clip, guess that clip's frames, repeat for every clip."""
    right = total = 0
    for i, (label, rows) in enumerate(per_clip):
        X = [r for j, (_, rs) in enumerate(per_clip) if j != i for r in rs]
        y = [l for j, (l, rs) in enumerate(per_clip) if j != i for _ in rs]
        if not rows or len(set(y)) < 2:
            continue
        m = vision.PoseModel(X, y)
        right += sum(m.predict(r) == label for r in rows)
        total += len(rows)
    return round(100 * right / total) if total else None


def train(models):
    """Turn every clip into feature rows, save the model and work out its accuracy."""
    per_clip = []
    clips = [(l, CLIPS / l / name) for l, names in clip_list().items() for name in names]
    for i, (label, path) in enumerate(clips, 1):
        with lock:
            lab["train"] = f"Reading clip {i} of {len(clips)}…"
        per_clip.append((label, clip_features(models, path)))
    X = [r for _, rows in per_clip for r in rows]
    y = [l for l, rows in per_clip for _ in rows]
    if len(set(y)) < 2:
        with lock:
            lab["train"] = "Record clips of at least two actions first."
        return
    with lock:
        lab["train"] = "Checking accuracy…"
    acc = leave_one_clip_out(per_clip)
    model = vision.PoseModel(X, y)
    model.save()
    with lock:
        lab["learned"], lab["accuracy"] = model, acc
        lab["train"] = f"Trained on {len(X)} frames from {len(clips)} clips."


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>DeskMate vision lab</title>
<style>
body{font-family:system-ui,sans-serif;margin:20px;background:#f6f7f9;color:#222}
.row{display:flex;gap:20px;flex-wrap:wrap;align-items:flex-start} img{width:600px;max-width:100%;border-radius:10px;background:#000}
.card{background:#fff;border-radius:10px;padding:16px;box-shadow:0 1px 3px #0002;min-width:320px;max-width:440px}
button{font-size:15px;padding:9px 13px;margin:3px;border:0;border-radius:8px;background:#3b6fd6;color:#fff;cursor:pointer}
button:disabled{background:#bbb;cursor:default} .sel{outline:3px solid #f2a900}
#recbtn{background:#d64545} #trainbtn{background:#2e9e44} .del{background:none;color:#d64545;padding:0 6px;font-size:14px}
.big{font-size:22px;font-weight:600} #rec{color:#d64545;font-weight:600;min-height:22px} ul{margin:4px 0 10px;padding-left:18px}
h3{margin:14px 0 4px;font-size:15px} small{color:#777}
</style></head><body>
<h2>DeskMate vision lab</h2>
<div class="row">
 <img src="/video" alt="head camera">
 <div class="card">
  <div>Model sees: <span class="big" id="guess">–</span></div>
  <div><small id="live"></small></div>
  <h3>1. Record</h3>
  <div id="acts"></div>
  <button id="recbtn" onclick="rec()">● Record 10 s</button>
  <div id="rec"></div>
  <small>Record 3 or more clips per action. Move a little within each clip and vary it between clips.</small>
  <h3>2. Train</h3>
  <button id="trainbtn" onclick="train()">Train</button> <span id="train"></span>
  <h3>Clips</h3>
  <div id="clips"></div>
 </div>
</div>
<script>
const LABELS=["upright","slouch","lean","drinking","close"]; let act="upright";
const cap=s=>s[0].toUpperCase()+s.slice(1);
function acts(){document.getElementById('acts').innerHTML=LABELS.map(l=>`<button class="${l==act?'sel':''}" onclick="act='${l}';acts()">${cap(l)}</button>`).join('');}
acts();
const post=(u)=>fetch(u,{method:'POST'});
async function rec(){await post('/record?label='+act);}
async function train(){await post('/train');}
async function del(l,n){if(confirm('Delete clip '+n+'?'))await post('/delete?label='+l+'&name='+encodeURIComponent(n));}
const f=(v,d)=>v===null||v===undefined?'–':Number(v).toFixed(d);
async function tick(){try{const s=await (await fetch('/state')).json(); const o=s.obs;
 document.getElementById('guess').textContent=!o?'waiting for camera…':!o.present?'nobody':(o.label?cap(o.label):'(not trained yet)');
 document.getElementById('live').textContent=o&&o.present?`neck ${f(o.neck,2)} · tilt ${f(o.tilt,0)}° · cup at face: ${o.drinking?'yes':'no'}`:'';
 document.getElementById('rec').textContent=s.label?`● Recording "${s.label}": ${s.left} s left`:'';
 document.getElementById('recbtn').disabled=!!s.label||s.training;
 document.getElementById('trainbtn').disabled=s.training||!!s.label;
 document.getElementById('train').textContent=s.train+(s.accuracy!==null?` Guesses unseen clips right ${s.accuracy}% of the time.`:'');
 document.getElementById('clips').innerHTML=LABELS.map(l=>`<b>${cap(l)}</b> (${s.clips[l].length})<ul>`+
   s.clips[l].map(n=>`<li><a href="/clip/${l}/${n}" target="_blank">${n}</a><button class="del" onclick="del('${l}','${n}')">✕</button></li>`).join('')+'</ul>').join('');
}catch(e){} setTimeout(tick,500);}
tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    trainer = None  # the training thread, while it runs

    def log_message(self, *args):
        pass

    def reply(self, body, ctype="application/json"):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def clip_path(self, label, name):
        """The clip's path, only if it is a real clip inside data/clips (no ../ tricks)."""
        p = (CLIPS / label / name).resolve()
        return p if label in LABELS and p.parent == (CLIPS / label).resolve() and p.suffix == ".mp4" and p.exists() else None

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/state":
            training = Handler.trainer is not None and Handler.trainer.is_alive()
            with lock:
                state = {"obs": lab["obs"], "label": lab["label"], "left": max(0, round(lab["until"] - time.time())),
                         "clips": clip_list(), "train": lab["train"], "accuracy": lab["accuracy"], "training": training}
            return self.reply(json.dumps(state))
        if path.startswith("/clip/"):
            parts = path.split("/")
            p = self.clip_path(parts[2], parts[3]) if len(parts) == 4 else None
            return self.reply(p.read_bytes(), "video/mp4") if p else self.send_error(404)
        if path == "/video":  # MJPEG: one JPEG part per analysed frame
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            try:
                while True:
                    with new_frame:
                        new_frame.wait(timeout=5)
                    with lock:
                        jpeg = lab["jpeg"]
                    if jpeg:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                                         + str(len(jpeg)).encode() + b"\r\n\r\n" + jpeg + b"\r\n")
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                return
        return self.reply(PAGE, "text/html; charset=utf-8")

    def do_POST(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        busy = Handler.trainer is not None and Handler.trainer.is_alive()
        if url.path == "/record" and q.get("label") in LABELS and not busy and lab["writer"] is None:
            start_recording(q["label"])
        elif url.path == "/train" and not busy:
            Handler.trainer = threading.Thread(target=train, args=(MODELS,), daemon=True)
            Handler.trainer.start()
        elif url.path == "/delete":
            p = self.clip_path(q.get("label", ""), q.get("name", ""))
            if p:
                p.unlink()
        return self.reply(json.dumps({"ok": True}))


if __name__ == "__main__":
    ip = vision.get_head_ip()
    if not ip:
        raise SystemExit("No head camera IP: is the head board online?")
    MODELS = vision.load_models()
    threading.Thread(target=camera_loop, args=(ip,), daemon=True).start()
    threading.Thread(target=ai_loop, args=(MODELS,), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    print(f"Vision lab on http://localhost:{PORT} (camera {ip}, Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
