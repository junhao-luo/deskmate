# DeskMate body node (ESP32-WROOM-32, MicroPython). Runs on its own, on battery, with or without the PC.
# - Serves its own page on http://<board-ip>/ : live sensors, head camera, wheel test with a joystick.
# - Joins WIFI_SSID; when that is missing (PC hotspot off) it opens its own "DeskMate" Wi-Fi (192.168.4.1).
# - When the PC broker is reachable it also sends every reading to it and obeys face/say commands.
# Needs wifi_config.py, scd41.py, page.html and lib/ssd1306.py on the board. The old version is main_old.py.
#
# Wiring follows the soldered perfboard (30-pin board, GPIO27 broken and unused; NEXT_STEPS.md has the full map).
# Motors (PWM, IN1, IN2): FL 14/33/32, FR 25/26/4, RL 18/21/19, RR 22/23/16; servos pan 15, tilt 5; battery 34.
# Sensors: OLED + SCD41 on I2C SDA=13 SCL=17, HC-SR04 TRIG=2 ECHO=36 (VCC 3.3 V, no divider),
# photoresistor=35, TCRT5000 edge sensor AO=39. GPIO12 stays free (boot strapping pin).
# The mic and buzzer live on the head board (esp32/head).
import asyncio
import binascii
import hashlib
import framebuf
import json
import socket
import time

import machine
import network
import ssl
from machine import ADC, I2C, PWM, Pin
from umqtt.simple import MQTTClient

import ssd1306
import wifi_config

# TLS, only used when BROKER_PORT is 8883. shortcut: server certificate is not checked (CERT_NONE), add the CA file to verify it
ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ssl_ctx.verify_mode = ssl.CERT_NONE
from scd41 import SCD41

time.sleep(2)  # time to press Stop in Thonny before the program grabs the board

# Same topic names locally and on the course broker, which only accepts D1478289/aita/...
ROOT = b"D1478289/aita/esp32/deskmate/body/"
T_SENSORS, T_STATUS, T_CMD = ROOT + b"sensors", ROOT + b"status", ROOT + b"cmd"
CLIENT_ID = b"D1478289-deskmate-body"
SEND_EVERY_MS = 1000  # distance/light/edge every second; the SCD41 itself only updates every 5 s

# ---------------- hardware ----------------
# Free the bus first: a device left mid-byte by a reset can hold SDA low until it gets 9 clocks
SDA, SCL, TRIG, ECHO, LIGHT, IR = 13, 17, 2, 36, 35, 39
scl_pin = Pin(SCL, Pin.OUT, value=1)
for _ in range(9):
    scl_pin.value(0)
    time.sleep_us(5)
    scl_pin.value(1)
    time.sleep_us(5)
i2c = I2C(0, sda=Pin(SDA), scl=Pin(SCL), freq=100_000)
trig = Pin(TRIG, Pin.OUT, value=0)
echo = Pin(ECHO, Pin.IN)
light_adc = ADC(Pin(LIGHT), atten=ADC.ATTN_11DB)  # ADC1 pins keep working while Wi-Fi is on
ir_adc = ADC(Pin(IR), atten=ADC.ATTN_11DB)  # TCRT5000 AO: higher = less light reflected
# Edge threshold: the dashboard's calibrate buttons store the IR level over the table and over the edge in ir_cal.json
try:
    ir_cal = json.load(open("ir_cal.json"))
except (OSError, ValueError):
    ir_cal = {"table": 1000, "edge": 3000}  # shortcut: guess until calibrated (TCRT5000 AO rises with less reflection)


def is_edge(ir):
    """True when the IR level is closer to the 'edge' calibration than to the 'table' one."""
    mid = (ir_cal["table"] + ir_cal["edge"]) / 2
    return ir > mid if ir_cal["edge"] > ir_cal["table"] else ir < mid

found = i2c.scan()
print("I2C devices:", [hex(a) for a in found])
try:
    oled = ssd1306.SSD1306_I2C(128, 64, i2c) if 0x3C in found else None
except OSError as e:  # loose OLED wire: keep running without the face
    print("OLED init failed:", e)
    oled = None
scd = SCD41(i2c) if 0x62 in found else None
if scd:
    try:
        scd.start()
    except OSError as e:
        print("SCD41 start failed:", e)
        scd = None

face_name = "happy"


# ---------------- sensors (each returns None on failure) ----------------
def read_distance_cm():
    """HC-SR04 distance in cm, or None if no echo within 30 ms (nothing in range / unplugged)."""
    trig.value(0)
    time.sleep_us(2)
    trig.value(1)
    time.sleep_us(10)
    trig.value(0)
    t = machine.time_pulse_us(echo, 1, 30000)
    return None if t < 0 else round(t / 58.0, 1)


def read_ir():
    """TCRT5000 analog level 0-4095, averaged over 16 samples."""
    return sum(ir_adc.read() for _ in range(16)) // 16


def read_light():
    """Photoresistor level 0-4095 (higher = brighter), averaged over ~20 ms to smooth LED-lamp flicker."""
    total = 0
    for _ in range(64):
        total += light_adc.read()
        time.sleep_us(300)
    return total // 64


def safe(read_fn):
    """Run one sensor read; a broken sensor gives None instead of crashing the loop."""
    try:
        return read_fn()
    except Exception as e:
        print("sensor read failed:", e)
        return None


# ---------------- display ----------------
# Each face = (eyes, brows, mouth). Eye centres are x 40 and 88, y 22; the mouth sits around y 44.
# ellipse quadrant masks: 0b0011 = top half, 0b1100 = bottom half.
FACES = {
    "happy":     ("round", None, "smile"),
    "sleepy":    ("closed", None, "flat"),
    "sad":       ("round", "sad", "frown"),
    "worried":   ("tall", "sad", "wavy"),
    "angry":     ("round", "angry", "frown"),
    "curious":   ("curious", "raised", "o"),
    "silly":     ("wink", None, "tongue"),
    "disgusted": ("squint", "angry", "wavy"),
    "scared":    ("pupils", "sad", "big_o"),
    "nervous":   ("round", "sad", "teeth"),
    "relaxed":   ("arcs", None, "smile"),
    "shy":       ("away", None, "small_smile"),
    "straining": ("squeeze", "angry", "teeth"),
    "panic":     ("pupils", "sad", "big_o"),
    "grossed_out": ("pupils", "angry", "wavy"),
    "broke":     ("dollar", "sad", "frown"),
    "in_love":   ("hearts", None, "smile"),
    "stinky":    ("squint", "angry", "wavy"),
}


def _big_char(o, ch, x, y, s):
    """Draw one 8x8 font character scaled up s times, top-left at (x, y)."""
    fb = framebuf.FrameBuffer(bytearray(8), 8, 8, framebuf.MONO_HLSB)
    fb.text(ch, 0, 0, 1)
    for yy in range(8):
        for xx in range(8):
            if fb.pixel(xx, yy):
                o.fill_rect(x + xx * s, y + yy * s, s, s, 1)


def _sweat(o, x, y):
    o.ellipse(x, y, 3, 5, 1, True)


def _blush(o):
    for x in (26, 74):
        for dx in (0, 6, 12):
            o.line(x + dx, 40, x + dx + 4, 35, 1)


def _eyes(o, kind):
    for x in (40, 88):
        if kind == "closed":
            o.fill_rect(x - 10, 22, 20, 3, 1)
        elif kind == "tall":
            o.ellipse(x, 22, 9, 13, 1, True)
        elif kind == "squint":  # eyes half shut
            o.ellipse(x, 24, 10, 5, 1, True, 0b1100)
        elif kind == "pupils":  # wide open, small pupils
            o.ellipse(x, 22, 11, 12, 1)
            o.fill_rect(x - 2, 20, 4, 4, 1)
        elif kind == "arcs":  # content, eyes closed upward ^ ^
            o.ellipse(x, 26, 10, 7, 1, False, 0b0011)
        elif kind == "wink" and x == 88:
            o.line(78, 22, 98, 22, 1)
            o.line(78, 22, 90, 16, 1)
        elif kind == "squeeze":  # squeezed shut: > <
            d = 8 if x == 40 else -8
            o.line(x - d, 14, x + d, 22, 1)
            o.line(x + d, 22, x - d, 30, 1)
        elif kind == "dollar":
            _big_char(o, "$", x - 8, 12, 2)
        elif kind == "hearts":
            o.ellipse(x - 5, 18, 5, 5, 1, True)
            o.ellipse(x + 5, 18, 5, 5, 1, True)
            for i in range(10):
                o.hline(x - 10 + i, 20 + i, 21 - 2 * i, 1)
        elif kind == "away":  # small eyes glancing down and to the side
            o.ellipse(x - 5, 25, 6, 7, 1, True)
        elif kind == "curious" and x == 88:
            o.ellipse(x, 22, 6, 7, 1, True)  # one eye smaller
        else:
            o.ellipse(x, 22, 9, 11, 1, True)


def _brows(o, kind):
    if kind == "sad":  # inner ends up
        o.line(28, 8, 48, 4, 1)
        o.line(80, 4, 100, 8, 1)
    elif kind == "angry":  # inner ends down
        o.line(28, 3, 48, 9, 1)
        o.line(80, 9, 100, 3, 1)
    elif kind == "raised":  # one brow up
        o.line(30, 7, 50, 7, 1)
        o.line(78, 2, 98, 5, 1)


def _mouth(o, kind):
    if kind == "smile":
        o.ellipse(64, 40, 16, 8, 1, True, 0b1100)
    elif kind == "frown":
        o.ellipse(64, 50, 16, 8, 1, True, 0b0011)
    elif kind == "small_smile":
        o.ellipse(64, 42, 8, 4, 1, True, 0b1100)
    elif kind == "o":
        o.ellipse(64, 46, 4, 4, 1)
    elif kind == "big_o":
        o.ellipse(64, 46, 7, 8, 1, True)
    elif kind == "tongue":
        o.ellipse(64, 40, 16, 8, 1, True, 0b1100)
        o.ellipse(70, 49, 5, 5, 1, False, 0b1100)
    elif kind == "teeth":  # clenched grin
        o.rect(48, 40, 32, 10, 1)
        o.hline(48, 45, 32, 1)
        for x in range(54, 80, 6):
            o.vline(x, 40, 10, 1)
    elif kind == "wavy":
        for i in range(8):
            x = 48 + i * 4
            o.line(x, 44 + (i % 2) * 4, x + 4, 44 + ((i + 1) % 2) * 4, 1)
    else:
        o.fill_rect(54, 42, 20, 3, 1)


def draw_face(name, line=""):
    """Draw a face from FACES (unknown names fall back to happy) plus an optional text line."""
    global face_name
    if name not in FACES:
        name = "happy"
    face_name = name
    if not oled:
        return
    o = oled
    o.fill(0)
    eyes, brows, mouth = FACES[name]
    _eyes(o, eyes)
    _brows(o, brows)
    _mouth(o, mouth)
    if name in ("shy", "in_love", "straining"):  # blush marks (a red face, in one colour)
        _blush(o)
    if name in ("nervous", "straining", "panic"):  # sweat drop
        _sweat(o, 112, 14)
    if name in ("straining", "panic"):
        _sweat(o, 16, 14)
        _sweat(o, 118, 32)
    if name == "broke":  # tears
        for x in (36, 44, 84, 92):
            o.vline(x, 32, 8, 1)
    if name == "grossed_out":  # shock marks
        _big_char(o, "!", 108, 4, 2)
    if name == "stinky":  # wrinkled nose and stink lines
        o.line(60, 30, 64, 27, 1)
        o.line(64, 27, 68, 30, 1)
        for x in (108, 116):
            for i in range(5):
                o.line(x + (i % 2) * 3, 34 - i * 6, x + ((i + 1) % 2) * 3, 28 - i * 6, 1)
    o.text(line[:16], 0, 56)
    try:
        o.show()
    except OSError as e:
        print("OLED write failed:", e)


def draw_say(text):
    """Show a short message in double-size letters, up to 3 lines of 8 characters ("\\n" splits lines), centred."""
    if not oled:
        return
    lines = text.split("\n")[:3]
    oled.fill(0)
    oled.rect(0, 0, 128, 64, 1)
    y = (64 - 18 * len(lines)) // 2 + 1
    for line in lines:
        line = line[:8]
        x = (128 - 16 * len(line)) // 2
        for ch in line:
            _big_char(oled, ch, x, y, 2)
            x += 16
        y += 18
    try:
        oled.show()
    except OSError as e:
        print("OLED write failed:", e)


# ---------------- wheels ----------------
# name: (PWM, IN1, IN2) on the two TB6612 drivers. Left side = FL + RL, right side = FR + RR.
WHEELS = {
    "FL": (14, 33, 32),
    "FR": (25, 26, 4),
    "RL": (18, 21, 19),
    "RR": (22, 23, 16),
}
LEFT, RIGHT = ("FL", "RL"), ("FR", "RR")
DEADMAN_MS = 600  # no drive command for this long = stop (the page sends one every 150 ms while you hold)
motors = {}
for _name, (_pwm, _in1, _in2) in WHEELS.items():
    motors[_name] = (PWM(Pin(_pwm), freq=1000, duty_u16=0), Pin(_in1, Pin.OUT, value=0), Pin(_in2, Pin.OUT, value=0))
last_drive = time.ticks_ms()
edge_guard = False  # when on, forward driving stops while the edge sensor sees no table


def set_wheel(name, speed):
    """speed -100..100 (minus = backwards, 0 = stop)."""
    pwm, in1, in2 = motors[name]
    speed = max(-100, min(100, int(speed)))
    in1.value(1 if speed > 0 else 0)
    in2.value(1 if speed < 0 else 0)
    pwm.duty_u16(abs(speed) * 65535 // 100)


def stop_all():
    for name in WHEELS:
        set_wheel(name, 0)


def drive(left, right):
    """Both left wheels at one speed, both right wheels at another (tank steering)."""
    global last_drive
    last_drive = time.ticks_ms()
    if edge_guard and (left > 0 or right > 0) and reading.get("edge"):
        left = right = 0  # don't roll towards the edge
    for n in LEFT:
        set_wheel(n, left)
    for n in RIGHT:
        set_wheel(n, right)


def mecanum(forward, right, turn):
    """Mecanum wheels: forward/back, sideways (strafe) and turning at once, each -100..100."""
    global last_drive
    last_drive = time.ticks_ms()
    if edge_guard and forward > 0 and reading.get("edge"):
        forward = 0  # don't roll towards the edge
    speeds = {"FL": forward + right + turn, "FR": forward - right - turn,
              "RL": forward - right + turn, "RR": forward + right - turn}
    top = max(100, max(abs(v) for v in speeds.values()))  # scale down instead of clipping, keeps the direction
    for name, v in speeds.items():
        set_wheel(name, v * 100 // top)


stop_all()


# ---------------- commands (MQTT) ----------------
def on_cmd(topic, msg):
    """Handle {"face":..}, {"say":..}, {"ir_cal":"table"|"edge"}. Buzzer commands go to the head board."""
    global head_ip
    print("cmd:", msg)
    if topic == T_HEAD_IP:  # retained head IP from the PC broker
        head_ip = msg.decode()
        return
    try:
        cmd = json.loads(msg)
    except ValueError:
        print("bad cmd JSON")
        return
    asyncio.create_task(show_cmd(cmd))
    if cmd.get("ir_cal") in ("table", "edge"):  # store the current IR level as the table or edge reference
        calibrate_ir(cmd["ir_cal"])


async def show_cmd(cmd):
    if "say" in cmd:  # an alert: cute message first, then the face
        draw_say(cmd["say"])
        await asyncio.sleep(3)
    if "face" in cmd:
        draw_face(cmd["face"])


def calibrate_ir(which):
    level = safe(read_ir)
    if level is not None:
        ir_cal[which] = level
        with open("ir_cal.json", "w") as f:
            json.dump(ir_cal, f)
        print("IR calibration:", ir_cal)


# ---------------- network: own Wi-Fi when the usual one is missing ----------------
T_HEAD_IP = b"D1478289/aita/esp32/deskmate/head/ip"
DISCOVERY_PORT = 4210  # the head sends "deskmate-head" here so the page can show its camera
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
ap = network.WLAN(network.AP_IF)
client = None
head_ip = None
reading = {}
mode = "starting"


def my_ip():
    return wlan.ifconfig()[0] if wlan.isconnected() else ap.ifconfig()[0]


async def wifi_task():
    """Join WIFI_SSID; if that fails for 20 s, open the DeskMate Wi-Fi and stay on it.

    Retrying WIFI_SSID later would make the radio hop channels and drop the phone that is driving,
    so the board only tries the usual Wi-Fi again after a restart.
    """
    global mode
    while True:
        if not wlan.isconnected():
            try:
                wlan.connect(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)
            except OSError as e:
                print("Wi-Fi connect error:", e)
            for _ in range(80):
                if wlan.isconnected():
                    break
                await asyncio.sleep_ms(250)
        if wlan.isconnected():
            if mode != "wifi":
                if network.ipconfig("dns") == "0.0.0.0":  # some phone/PC hotspots hand out no DNS server
                    network.ipconfig(dns="8.8.8.8")
                mode = "wifi"
                print("Wi-Fi OK", my_ip())
                draw_face("happy", my_ip())
            await asyncio.sleep(5)
            continue
        if not ap.active():
            wlan.active(False)  # stop scanning for WIFI_SSID
            ap.active(True)
            ap.config(essid=wifi_config.AP_SSID, password=wifi_config.AP_PASSWORD,
                      authmode=network.AUTH_WPA2_PSK)
            mode = "own Wi-Fi"
            print("Own Wi-Fi", wifi_config.AP_SSID, "page http://" + ap.ifconfig()[0])
            draw_face("happy", ap.ifconfig()[0])
            return


def mqtt_connect():
    """One quick try to reach the PC broker; the robot works without it."""
    global client
    c = MQTTClient(CLIENT_ID, wifi_config.BROKER_HOST, port=wifi_config.BROKER_PORT, keepalive=15,
                   user=wifi_config.BROKER_USER, password=wifi_config.BROKER_PASSWORD,
                   ssl=ssl_ctx if wifi_config.BROKER_PORT == 8883 else False)
    c.set_last_will(T_STATUS, b"offline", retain=True, qos=1)
    c.set_callback(on_cmd)
    try:
        c.connect(timeout=3)  # newer umqtt: don't freeze the wheels for long if the PC is off
    except TypeError:
        c.connect()
    c.publish(T_STATUS, b"online", retain=True, qos=1)
    c.subscribe(T_CMD, qos=1)
    c.subscribe(T_HEAD_IP)
    client = c
    print("MQTT OK, publishing to", T_SENSORS)


async def mqtt_task():
    """Send each reading to the PC when it is there; retry the broker every 30 s, never while driving."""
    global client
    last_try = -30000
    while True:
        await asyncio.sleep_ms(200)
        if client is None:
            idle = time.ticks_diff(time.ticks_ms(), last_drive) > 3000
            if mode == "wifi" and idle and time.ticks_diff(time.ticks_ms(), last_try) > 30000:
                last_try = time.ticks_ms()
                try:
                    mqtt_connect()
                except Exception as e:
                    print("broker not reachable:", e)
                    client = None
            continue
        try:
            client.check_msg()  # runs on_cmd() if a command arrived
        except Exception as e:
            print("MQTT lost:", e)
            client = None


def discovery_socket():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", DISCOVERY_PORT))
    s.setblocking(False)
    return s


async def sensor_task():
    """Read every sensor once a second, keep it for the page and send it to the PC if connected."""
    global reading, head_ip, client
    co2 = temp = hum = None
    last_scd = time.ticks_ms()
    udp = discovery_socket()
    while True:
        if scd:
            try:
                r = scd.read()
                if r:
                    co2, temp, hum = r
                    last_scd = time.ticks_ms()
                elif time.ticks_diff(time.ticks_ms(), last_scd) > 8000:
                    print("SCD41 silent for 8 s (power dip reset?), restarting it")
                    scd.start()
                    co2 = temp = hum = None  # don't keep sending a stale value
                    last_scd = time.ticks_ms()
            except OSError as e:
                print("SCD41 read failed:", e)
        try:
            data, addr = udp.recvfrom(64)
            if data.startswith(b"deskmate-head"):
                head_ip = addr[0]
        except OSError:
            pass  # nothing received
        ir = safe(read_ir)
        reading = {
            "co2": co2, "temp": temp, "hum": hum,
            "dist_cm": safe(read_distance_cm),
            "light": safe(read_light),
            "ir": ir,
            "edge": None if ir is None else is_edge(ir),
            "ir_cal": ir_cal,
        }
        if client:
            try:
                client.publish(T_SENSORS, json.dumps(reading))
            except Exception as e:
                print("publish failed:", e)
                client = None
        await asyncio.sleep_ms(SEND_EVERY_MS)


async def deadman_task():
    """Stop the wheels when the page stops sending (closed tab, lost Wi-Fi)."""
    while True:
        if time.ticks_diff(time.ticks_ms(), last_drive) > DEADMAN_MS:
            stop_all()
        await asyncio.sleep_ms(100)


# ---------------- web page (works without the PC) ----------------
def query(request):
    """b'GET /drive?l=50&r=-20 HTTP/1.1' -> ('/drive', {'l': '50', 'r': '-20'})"""
    path = request.split(b" ")[1].decode() if b" " in request else "/"
    path, _, qs = path.partition("?")
    args = {}
    for part in qs.split("&"):
        k, _, v = part.partition("=")
        if k:
            args[k] = v
    return path, args


def ws_command(text):
    """One joystick message: "m,<forward>,<right>,<turn>" | "d,<left>,<right>" | "w,<wheel>,<speed>" | "s" (stop)."""
    global last_drive
    parts = text.split(",")
    if parts[0] == "m" and len(parts) == 4:
        mecanum(int(parts[1]), int(parts[2]), int(parts[3]))
    elif parts[0] == "d" and len(parts) == 3:
        drive(int(parts[1]), int(parts[2]))
    elif parts[0] == "w" and len(parts) == 3 and parts[1] in WHEELS:
        last_drive = time.ticks_ms()
        set_wheel(parts[1], int(parts[2]))
    else:
        stop_all()


async def websocket(reader, writer, key):
    """Keep one connection open for driving: no new web request per joystick move, so no lag."""
    accept = binascii.b2a_base64(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest()).strip()
    writer.write(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                 b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
    await writer.drain()
    try:
        while True:
            head = await reader.readexactly(2)
            opcode, n = head[0] & 0x0F, head[1] & 0x7F
            if n == 126:
                ext = await reader.readexactly(2)
                n = ext[0] << 8 | ext[1]
            mask = await reader.readexactly(4)  # browser frames are always masked
            data = bytearray(await reader.readexactly(n))
            for i in range(n):
                data[i] ^= mask[i & 3]
            if opcode == 8:  # close
                break
            if opcode == 1:
                ws_command(data.decode())
    except Exception as e:
        print("websocket closed:", e)
    finally:
        stop_all()  # page closed or Wi-Fi lost: stop at once


async def handle_http(reader, writer):
    global edge_guard, last_drive
    try:
        request = await reader.readline()
        key = None
        while True:
            line = await reader.readline()
            if line in (b"\r\n", b""):
                break
            if line.lower().startswith(b"sec-websocket-key:"):
                key = line.split(b":", 1)[1].strip()
        path, args = query(request)
        if path == "/ws" and key:
            await websocket(reader, writer, key)
            return
        body, ctype = b'{"ok":true}', b"application/json"
        if path == "/data":
            body = json.dumps({"reading": reading, "head_ip": head_ip, "ip": my_ip(), "mode": mode,
                               "pc": client is not None, "edge_guard": edge_guard,
                               "battery_raw": safe(battery_adc.read)}).encode()
        elif path == "/move":
            mecanum(int(args.get("f", 0)), int(args.get("r", 0)), int(args.get("t", 0)))
        elif path == "/drive":
            drive(int(args.get("l", 0)), int(args.get("r", 0)))
        elif path == "/wheel" and args.get("w") in WHEELS:
            last_drive = time.ticks_ms()
            set_wheel(args["w"], int(args.get("s", 0)))
        elif path == "/stop":
            stop_all()
        elif path == "/guard":
            edge_guard = args.get("on") == "1"
        elif path == "/face" and args.get("f") in FACES:
            draw_face(args["f"])
        elif path == "/ir_cal" and args.get("as") in ("table", "edge"):
            calibrate_ir(args["as"])
        elif path == "/":
            body, ctype = open("page.html", "rb").read(), b"text/html; charset=utf-8"
        else:
            body = b'{"error":"not found"}'
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: %s\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                     % (ctype, len(body)))
        writer.write(body)
        await writer.drain()
    except Exception as e:
        print("http error:", e)
    finally:
        writer.close()
        await writer.wait_closed()


battery_adc = ADC(Pin(34), atten=ADC.ATTN_11DB)  # battery through the divider: raw 0-4095


async def main():
    draw_face("sleepy", "starting")
    asyncio.create_task(wifi_task())
    asyncio.create_task(sensor_task())
    asyncio.create_task(mqtt_task())
    asyncio.create_task(deadman_task())
    await asyncio.start_server(handle_http, "0.0.0.0", 80)
    while True:
        await asyncio.sleep(3600)


try:
    asyncio.run(main())
finally:
    stop_all()  # never leave the wheels running after a crash or Ctrl+C
