"""Test page: send simulated input and watch DeskMate react as it does to a real alert.

Run:  uv run src/mock_page.py   then open http://localhost:8002
Sensor values go through the same rules and limits as real readings. Nothing is saved to data/readings.csv.
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import mqtt_client
import rules
import storage

PORT = 8002
SENSORS = {"co2": "CO₂ (ppm)", "dist_cm": "Distance 距離 (cm)", "light": "Light 光線 (0-4095)"}
START = {"co2": 1600, "dist_cm": 10, "light": 100}  # values that cross the normal limits
EVENTS = {  # alerts that come from the camera or a timer: type -> (button, message)
    "water": ("Drink water 喝水", "No drink for a while: drink some water"),
    "posture": ("Bad posture 姿勢不良", "Slouching: sit up straight"),
    "stand_up": ("Stand up 起身", "Seated for a long time: stand up and stretch"),
    "pomodoro_break": ("Pomodoro: break 番茄鐘休息", "Work done: take a break"),
    "pomodoro_work": ("Pomodoro: work 番茄鐘專注", "Break over: back to focus"),
}


def alerts_for(data, thresholds):
    """Turn one request from the page into a list of alerts, marked as simulated.

    data: {"event": alert type} or {"sensor": name, "value": number}. Bad input raises ValueError or KeyError.
    """
    if "event" in data:
        alerts = [{"type": data["event"], "value": None, "msg": EVENTS[data["event"]][1]}]
    else:
        SENSORS[data["sensor"]]  # KeyError for an unknown sensor
        alerts = rules.check_reading({data["sensor"]: float(data["value"])}, thresholds)
    return [{**a, "msg": "[Simulated 模擬] " + a["msg"]} for a in alerts]


def page():
    sliders = "".join(
        f'<div class="row"><label for="{k}">{name}</label><input id="{k}" type="number" value="{START[k]}">'
        f'<button onclick="send({{sensor:\'{k}\',value:document.getElementById(\'{k}\').value}})">Send 送出</button></div>'
        for k, name in SENSORS.items())
    buttons = "".join(f'<button onclick="send({{event:\'{k}\'}})">{name}</button>' for k, (name, _) in EVENTS.items())
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Simulated input 模擬輸入</title>
<style>
body{{font-family:system-ui,sans-serif;margin:32px auto;max-width:640px;padding:0 16px;background:#f6f7f9;color:#222}}
h1{{font-size:28px;margin:0 0 4px}} h2{{font-size:18px;margin:28px 0 8px}} p{{color:#555;margin:0}}
button{{font-size:16px;padding:12px 16px;margin:0 8px 8px 0;border:0;border-radius:8px;background:#2563a8;color:#fff;cursor:pointer}}
button:hover{{background:#1b4c82}} .row{{display:flex;align-items:center;gap:12px;margin-bottom:8px}} .row label{{width:200px}}
.row input{{font-size:16px;padding:10px;width:110px;border:1px solid #aaa;border-radius:8px}} .row button{{margin:0}}
#count{{font-size:72px;font-weight:700;line-height:1.1;min-height:80px;color:#2563a8}} button:disabled{{background:#8a94a0;cursor:default}}
#out{{margin-top:20px;min-height:24px;font-weight:600;color:#222}}
</style></head><body>
<h1>Simulated input 模擬輸入</h1><p>For testing alerts. These are not sensor readings. 測試用，不是感測器的數值。</p>
<h2>Countdown 倒數</h2><div class="row"><label for="wait">Seconds before sending 秒</label><input id="wait" type="number" min="0" max="600" value="5"><button id="cancel" onclick="stop()" disabled>Cancel 取消</button></div>
<div id="count" aria-hidden="true"></div>
<h2>Sensor value 感測數值</h2>{sliders}
<h2>Camera and timer 鏡頭與計時</h2>{buttons}
<div id="out" role="status"></div>
<script>
let timer=null; const el=i=>document.getElementById(i);
function clear(){{clearInterval(timer);timer=null;el('count').textContent='';el('cancel').disabled=true;}}
function stop(){{clear();el('out').textContent='Cancelled 已取消';}}
function send(d){{clear(); const s=Math.min(600,Math.max(0,Number(el('wait').value)||0)); if(!s)return post(d);  // a new press replaces the old countdown
 const end=Date.now()+s*1000; el('out').textContent='Waiting to send 等待送出'; el('cancel').disabled=false;
 const tick=()=>{{const left=Math.ceil((end-Date.now())/1000); if(left<=0){{clear();post(d);}}else el('count').textContent=left;}};
 timer=setInterval(tick,100); tick();}}
async function post(d){{const o=el('out');
 try{{const r=await fetch('/send',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify(d)}});
  o.textContent=(await r.json()).text;}}catch(e){{o.textContent='The program is not running.';}}}}
</script></body></html>"""


def serve(client, port=PORT):
    """Return the web server for the page; client is a connected paho client."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, code, kind, text):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", kind + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(200, "text/html", page())

        def do_POST(self):
            # only our own page sends JSON, so another website cannot trigger alerts
            if self.path != "/send" or self.headers.get("Content-Type") != "application/json":
                return self.send_error(404)
            thresholds = storage.load_thresholds()  # read each time, so new limits from main.py count at once
            try:
                data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                alerts = alerts_for(data, thresholds)
            except (ValueError, KeyError, TypeError):
                return self.reply(400, "application/json", json.dumps({"text": "Type a number first."}))
            if not client.is_connected():
                return self.reply(503, "application/json", json.dumps({"text": "Mosquitto is not connected."}))
            for a in alerts:
                mqtt_client.react(client, a, thresholds["pc_sound"])
            text = "Sent: " + alerts[0]["msg"] if alerts else "No alert: this value is within the limits."
            self.reply(200, "application/json", json.dumps({"text": text}))

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    cli = mqtt_client.make_client(lambda *a: None, "D1478289-deskmate-mock")
    if not mqtt_client.connect_with_backoff(cli):
        raise SystemExit("Broker not reachable")
    cli.loop_start()
    print(f"Simulated input page: http://localhost:{PORT}   (Ctrl+C to stop)")
    try:
        serve(cli).serve_forever()
    except KeyboardInterrupt:
        pass
