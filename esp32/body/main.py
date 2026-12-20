# DeskMate body node (ESP32-WROOM-32, MicroPython)
# Publishes all sensor readings as one JSON message every 5 s, and obeys
# face commands. Needs wifi_config.py, scd41.py and lib/ssd1306.py on the board.
#
# Wiring follows the soldered perfboard (30-pin board, GPIO27 broken and unused; NEXT_STEPS.md has the full map).
# Motors: front driver 25/26/4/14/32/33, rear driver 18/19/21/22/23/16; servos pan 15, tilt 5; battery 34.
# Sensors: OLED + SCD41 on I2C SDA=13 SCL=17, HC-SR04 TRIG=2 ECHO=36 (VCC 3.3 V, no divider),
# photoresistor=35, TCRT5000 edge sensor AO=39. GPIO12 stays free (boot strapping pin).
# The mic and buzzer live on the head board (esp32/head).
import framebuf
import json
import time

import machine
import network
import ssl
from machine import ADC, I2C, Pin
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


def on_cmd(topic, msg):
    """Handle {"face":"sleepy"} or {"ir_cal":"table"|"edge"}. Buzzer commands go to the head board."""
    print("cmd:", msg)
    try:
        cmd = json.loads(msg)
    except ValueError:
        print("bad cmd JSON")
        return
    if "say" in cmd:  # an alert: cute message first, then the face below
        draw_say(cmd["say"])
        time.sleep(3)
    if "face" in cmd:
        draw_face(cmd["face"])
    if cmd.get("ir_cal") in ("table", "edge"):  # store the current IR level as the table or edge reference
        level = safe(read_ir)
        if level is not None:
            ir_cal[cmd["ir_cal"]] = level
            with open("ir_cal.json", "w") as f:
                json.dump(ir_cal, f)
            print("IR calibration:", ir_cal)


# ---------------- network ----------------
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
client = None


def connect():
    """(Re)connect Wi-Fi and MQTT, waiting 1, 2, 4 ... up to 30 s between tries. Never gives up."""
    global client
    delay = 1
    fails = 0
    while True:
        try:
            if not wlan.isconnected():
                draw_face("sad", "wifi...")
                wlan.connect(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)
                for _ in range(40):
                    if wlan.isconnected():
                        break
                    time.sleep_ms(250)
            if wlan.isconnected():
                if network.ipconfig("dns") == "0.0.0.0":  # some phone/PC hotspots hand out no DNS server
                    network.ipconfig(dns="8.8.8.8")
                print("Wi-Fi OK", wlan.ifconfig()[0])
                draw_face("sad", "broker...")
                c = MQTTClient(CLIENT_ID, wifi_config.BROKER_HOST, port=wifi_config.BROKER_PORT, keepalive=15,
                               user=wifi_config.BROKER_USER, password=wifi_config.BROKER_PASSWORD,
                               ssl=ssl_ctx if wifi_config.BROKER_PORT == 8883 else False)
                c.set_last_will(T_STATUS, b"offline", retain=True, qos=1)
                c.set_callback(on_cmd)
                c.connect()
                c.publish(T_STATUS, b"online", retain=True, qos=1)
                c.subscribe(T_CMD, qos=1)
                client = c
                print("MQTT OK, publishing to", T_SENSORS)
                draw_face("happy", wlan.ifconfig()[0])
                return
        except Exception as e:
            print("connect failed:", e)
            fails += 1
            # Wi-Fi can report "connected" while the link is dead (seen 2026-12-19: stuck on "broker...").
            if fails % 3 == 0:
                print("dropping Wi-Fi to reconnect it")
                wlan.disconnect()
            if fails >= 12:  # about 5 minutes of failures: start clean
                machine.reset()
        print("retry in", delay, "s")
        time.sleep(delay)
        delay = min(delay * 2, 30)


# ---------------- main loop ----------------
draw_face("sleepy", "starting")
connect()
co2 = temp = hum = None
last_scd = time.ticks_ms()
last_send = time.ticks_ms()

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

    if time.ticks_diff(time.ticks_ms(), last_send) >= SEND_EVERY_MS:
        last_send = time.ticks_ms()
        ir = safe(read_ir)
        reading = {
            "co2": co2,
            "temp": temp,
            "hum": hum,
            "dist_cm": safe(read_distance_cm),
            "light": safe(read_light),
            "ir": ir,
            "edge": None if ir is None else is_edge(ir),
            "ir_cal": ir_cal,
        }
        msg = json.dumps(reading)
        print(msg)
        try:
            client.publish(T_SENSORS, msg)
        except Exception as e:
            print("publish failed:", e)
            connect()

    try:
        client.check_msg()  # runs on_cmd() if a command arrived
    except Exception as e:
        print("MQTT lost:", e)
        connect()
    time.sleep_ms(200)
