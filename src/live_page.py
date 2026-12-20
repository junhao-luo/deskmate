"""A live page on this PC: http://localhost:8000 shows each reading the moment main.py receives it.

The page keeps one connection open (Server-Sent Events), so the PC pushes every reading at once
instead of the page asking again and again. Uses only the standard library.
"""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import storage

PORT = 8000
LIGHT_OK_SHARE = 0.5  # "too dark" starts at half of the light level you said is fine


def light_ok(state, lock):
    """Use the current light reading as "fine": set the too-dark limit to half of it and save it.

    Returns the new limit, or None when there is no light reading yet.
    """
    with lock:
        light = state["latest"].get("light")
        if not light:
            return None
        state["thresholds"]["light_min"] = max(1, round(light * LIGHT_OK_SHARE))
        storage.save_thresholds(state["thresholds"])
        return state["thresholds"]["light_min"]

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>DeskMate live</title>
<style>
body{font-family:system-ui,sans-serif;margin:24px;background:#f6f7f9;color:#222}
h1{font-size:22px;margin:0 0 16px} .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:12px}
.card{background:#fff;border-radius:10px;padding:14px;box-shadow:0 1px 3px #0002}
.label{font-size:13px;color:#666}.value{font-size:30px;font-weight:600;margin-top:4px}
.bad{color:#d64545}.ok{color:#2e9e44} #cam{max-width:480px;width:100%;border-radius:10px;margin-top:16px}
#alerts{margin-top:16px} #alerts div{background:#fff3f3;border-left:4px solid #d64545;padding:8px;margin:4px 0}
small{color:#888}
</style></head><body>
<h1>DeskMate live <small id="age">waiting for data…</small></h1>
<div class="grid" id="grid"></div>
<img id="cam" alt="head camera">
<p><button onclick="lightOk()" style="font-size:15px;padding:8px 12px">My room light is fine now</button> <span id="lightmsg"></span></p>
<div id="alerts"></div>
<script>
const F=[["co2","CO₂","ppm",0],["temp","Temperature","°C",1],["hum","Humidity","%",0],["dist_cm","Distance","cm",1],
 ["light","Light","",0],["edge","Table edge","",-1],["mic","Sound","",0],["body","Body","",-1],["head","Head","",-1]];
const grid=document.getElementById('grid'); let last=0;
grid.innerHTML=F.map(f=>`<div class="card"><div class="label">${f[1]}</div><div class="value" id="v_${f[0]}">–</div></div>`).join('');
const es=new EventSource('/events');
es.onmessage=e=>{const d=JSON.parse(e.data); const r=d.latest||{}; last=Date.now();
 for(const [k,,u,p] of F){const el=document.getElementById('v_'+k); let v=(k=='body'||k=='head')?d.status[k]:r[k];
  if(v===undefined||v===null){el.textContent='–';continue}
  if(k=='edge'){el.textContent=v?'EDGE!':'on table';el.className='value '+(v?'bad':'ok');continue}
  if(k=='body'||k=='head'){el.textContent=v;el.className='value '+(v=='online'?'ok':'bad');continue}
  el.textContent=(p>=0?Number(v).toFixed(p):v)+(u?' '+u:'');}
 if(d.head_ip&&!document.getElementById('cam').src) document.getElementById('cam').src='http://'+d.head_ip+'/stream';
 document.getElementById('alerts').innerHTML=(d.alerts||[]).map(a=>`<div>${a}</div>`).join('');};
async function lightOk(){const r=await (await fetch('/light-ok',{method:'POST'})).json();
 document.getElementById('lightmsg').textContent=r.light_min?`Saved: "too dark" now means light below ${r.light_min}.`:'No light reading yet.';}
setInterval(()=>{document.getElementById('age').textContent=last?`updated ${((Date.now()-last)/1000).toFixed(0)} s ago`:'waiting for data…'},500);
</script></body></html>"""


def snapshot(state, lock):
    """Copy what the page needs out of main.py's state, under its lock, as a JSON string."""
    with lock:
        return json.dumps({"latest": state["latest"], "status": state["status"],
                           "head_ip": state.get("head_ip"), "alerts": state.get("recent_alerts", [])[-5:]},
                          ensure_ascii=False)


def start(state, lock, changed, port=PORT):
    """Serve the page in a background thread. changed is a threading.Condition notified on each new reading."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep the CLI quiet
            pass

        def do_POST(self):
            if self.path != "/light-ok":
                return self.send_error(404)
            body = json.dumps({"light_min": light_ok(state, lock)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/events":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                try:
                    while True:
                        self.wfile.write(f"data: {snapshot(state, lock)}\n\n".encode())
                        self.wfile.flush()
                        with changed:
                            changed.wait(timeout=5)  # wake on a new reading, or every 5 s anyway
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    return  # the browser tab was closed
            body = PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    try:
        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"Live page not started (port {port} busy?): {e}")
        return None
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


if __name__ == "__main__":
    # Demo with fake readings: open http://localhost:8000 and watch the numbers change every second.
    import random
    demo, lk, cond = {"latest": {}, "status": {"body": "online", "head": "offline"}}, threading.Lock(), threading.Condition()
    start(demo, lk, cond)
    print(f"Demo page on http://localhost:{PORT} (Ctrl+C to stop)")
    while True:
        with lk:
            demo["latest"] = {"co2": random.randint(500, 1600), "temp": 24.3, "hum": 51, "dist_cm": random.uniform(20, 80),
                              "light": random.randint(50, 900), "edge": False, "mic": random.randint(50, 300)}
        with cond:
            cond.notify_all()
        time.sleep(1)
