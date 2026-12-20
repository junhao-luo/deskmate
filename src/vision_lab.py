"""Vision recording page: http://localhost:8001

Shows the head camera with the pose drawn on it and the live numbers. Press a button
(Upright, Slouch, Lean, Drinking) and the page records that pose for 10 s.
"Save calibration" works out the posture limits and writes data/vision_calib.json,
which vision.py loads on start. Every sample is also kept in data/vision_samples.csv.

Run:  uv run src/vision_lab.py
"""
import csv
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import vision

PORT = 8001
RECORD_S = 10
LABELS = ["upright", "slouch", "lean", "drinking"]
DATA = Path(__file__).resolve().parents[1] / "data"
SAMPLES_CSV = DATA / "vision_samples.csv"

lab = {"obs": None, "jpeg": None, "label": None, "until": 0.0, "samples": [], "calib": vision.load_calib()}
lock = threading.Lock()
new_frame = threading.Condition()


def summary(samples):
    """Per label: sample count, median neck and tilt, and how often drinking was seen."""
    out = {}
    for label in LABELS:
        rows = [s for s in samples if s["label"] == label]
        necks = sorted(s["neck"] for s in rows if s["neck"] is not None)
        tilts = sorted(s["tilt"] for s in rows if s["tilt"] is not None)
        out[label] = {"n": len(rows),
                      "neck": round(necks[len(necks) // 2], 2) if necks else None,
                      "tilt": round(tilts[len(tilts) // 2], 1) if tilts else None,
                      "drink_pct": round(100 * sum(s["drinking"] for s in rows) / len(rows)) if rows else None}
    return out


def draw(frame, points, objects):
    """Draw shoulders, ears and the detector boxes on the frame, and return it as JPEG bytes."""
    import cv2
    h, w = frame.shape[:2]
    for label, (x0, y0, x1, y1) in objects:
        colour = (0, 200, 0) if label in vision.DRINK_OBJECTS else (200, 120, 0)
        cv2.rectangle(frame, (int(x0 * w), int(y0 * h)), (int(x1 * w), int(y1 * h)), colour, 2)
        cv2.putText(frame, label, (int(x0 * w) + 4, int(y0 * h) + 18), cv2.FONT_HERSHEY_SIMPLEX, 0.6, colour, 2)
    px = {k: (int(x * w), int(y * h)) for k, (x, y) in points.items()}
    for a, b in ((vision.L_SHOULDER, vision.R_SHOULDER), (vision.L_EAR, vision.R_EAR)):
        if a in px and b in px:
            cv2.line(frame, px[a], px[b], (0, 220, 255), 3)
    for k in (vision.NOSE, vision.L_WRIST, vision.R_WRIST):
        if k in px:
            cv2.circle(frame, px[k], 6, (255, 0, 255), -1)
    return cv2.imencode(".jpg", frame)[1].tobytes()


def camera_loop(head_ip):
    """Analyse frames forever; while a label is being recorded, keep each observation as a sample."""
    models = vision.load_models()
    for frame in vision.frames(head_ip, every_s=0.3):
        obs, points, objects = vision.analyse(models, frame)
        jpeg = draw(frame, points, objects)
        with lock:
            lab["obs"], lab["jpeg"] = obs, jpeg
            if lab["label"] and time.time() < lab["until"]:
                lab["samples"].append({"time": round(time.time(), 1), "label": lab["label"], **obs})
            elif lab["label"]:
                lab["label"] = None  # the 10 s are over
        with new_frame:
            new_frame.notify_all()


def save():
    """Write the calibration json and append the samples to the csv. Returns the calibration."""
    with lock:
        samples = list(lab["samples"])
    calib = vision.calibrate(samples)
    DATA.mkdir(exist_ok=True)
    Path(vision.CALIB_PATH).write_text(json.dumps(calib, indent=2), encoding="utf-8")
    new_file = not SAMPLES_CSV.exists()
    with open(SAMPLES_CSV, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["time", "label", "present", "neck", "tilt", "drinking"])
        if new_file:
            w.writeheader()
        w.writerows(samples)
    with lock:
        lab["calib"] = calib
    return calib


PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>DeskMate vision lab</title>
<style>
body{font-family:system-ui,sans-serif;margin:20px;background:#f6f7f9;color:#222}
.row{display:flex;gap:20px;flex-wrap:wrap} img{width:560px;max-width:100%;border-radius:10px;background:#000}
.card{background:#fff;border-radius:10px;padding:14px;box-shadow:0 1px 3px #0002;min-width:300px}
button{font-size:16px;padding:10px 14px;margin:4px;border:0;border-radius:8px;background:#3b6fd6;color:#fff;cursor:pointer}
button:disabled{background:#aaa} #save{background:#2e9e44} table{border-collapse:collapse;margin-top:8px}
td,th{padding:4px 10px;text-align:right;border-bottom:1px solid #eee} th:first-child,td:first-child{text-align:left}
.big{font-size:22px;font-weight:600} #rec{color:#d64545;font-weight:600;height:24px}
</style></head><body>
<h2>DeskMate vision lab</h2>
<div class="row">
 <img src="/video" alt="head camera">
 <div class="card">
  <div>Live: <span class="big" id="live">waiting for camera…</span></div>
  <div id="rec"></div>
  <p>Hold each pose, then press its button. It records for 10 s.</p>
  <div id="buttons"></div>
  <table id="sum"></table>
  <p><button id="save" onclick="save()">Save calibration</button> <button onclick="clearAll()" style="background:#888">Clear samples</button></p>
  <div id="calib"></div>
 </div>
</div>
<script>
const LABELS=["upright","slouch","lean","drinking"];
document.getElementById('buttons').innerHTML=LABELS.map(l=>`<button onclick="rec('${l}')">${l[0].toUpperCase()+l.slice(1)}</button>`).join('');
const f=(v,d)=>v===null||v===undefined?'–':Number(v).toFixed(d);
async function rec(l){await fetch('/record?label='+l,{method:'POST'});}
async function save(){const r=await (await fetch('/save',{method:'POST'})).json(); show(r);}
async function clearAll(){if(confirm('Delete the samples recorded in this session?'))await fetch('/clear',{method:'POST'});}
function show(c){document.getElementById('calib').innerHTML=c&&c.slouch_factor?`Saved: upright neck <b>${f(c.baseline,2)}</b>, slouch below <b>${Math.round(c.slouch_factor*100)}%</b> of it, lean above <b>${f(c.tilt_deg,1)}°</b>. vision.py uses this next time it starts.`:'';}
async function tick(){try{const s=await (await fetch('/state')).json(); const o=s.obs;
 document.getElementById('live').textContent=o?(o.present?`neck ${f(o.neck,2)} · tilt ${f(o.tilt,0)}° · ${o.drinking?'DRINKING':'not drinking'}`:'nobody seen'):'waiting for camera…';
 document.getElementById('rec').textContent=s.label?`● Recording "${s.label}": ${s.left} s left`:'';
 document.querySelectorAll('#buttons button').forEach(b=>b.disabled=!!s.label);
 document.getElementById('sum').innerHTML='<tr><th>Pose</th><th>Samples</th><th>Neck</th><th>Tilt</th><th>Drink seen</th></tr>'+
  LABELS.map(l=>{const r=s.summary[l];return `<tr><td>${l}</td><td>${r.n}</td><td>${f(r.neck,2)}</td><td>${f(r.tilt,1)}</td><td>${r.drink_pct===null?'–':r.drink_pct+'%'}</td></tr>`}).join('');
 show(s.calib);}catch(e){} setTimeout(tick,500);}
tick();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body, ctype="application/json"):
        body = body if isinstance(body, bytes) else body.encode()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/state":
            with lock:
                state = {"obs": lab["obs"], "label": lab["label"], "left": max(0, round(lab["until"] - time.time())),
                         "summary": summary(lab["samples"]), "calib": lab["calib"]}
            return self.reply(json.dumps(state))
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
        if url.path == "/record":
            label = parse_qs(url.query).get("label", [""])[0]
            if label not in LABELS:  # only the four known poses
                return self.reply(json.dumps({"error": "unknown label"}))
            with lock:
                lab["label"], lab["until"] = label, time.time() + RECORD_S
            return self.reply(json.dumps({"ok": True}))
        if url.path == "/save":
            return self.reply(json.dumps(save()))
        if url.path == "/clear":
            with lock:
                lab["samples"] = []
            return self.reply(json.dumps({"ok": True}))
        self.send_error(404)


if __name__ == "__main__":
    ip = vision.get_head_ip()
    if not ip:
        raise SystemExit("No head camera IP: is the head board online?")
    threading.Thread(target=camera_loop, args=(ip,), daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    server.daemon_threads = True
    print(f"Vision lab on http://localhost:{PORT} (camera {ip}, Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("stopped")
