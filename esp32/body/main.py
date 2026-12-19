# DeskMate body node (ESP32-WROOM-32, MicroPython)
# Publishes all sensor readings as one JSON message every 5 s, and obeys
# face commands. Needs wifi_config.py, scd41.py and lib/ssd1306.py on the board.
#
# Wiring (see README): OLED + SCD41 on I2C SDA=21 SCL=22, HC-SR04 TRIG=23 ECHO=34
# (VCC 3.3 V, no divider), photoresistor=35, TCRT5000 edge sensor AO=39.
# The mic and buzzer live on the head board (esp32/head).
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
SEND_EVERY_MS = 5000

# ---------------- hardware ----------------
# Free the bus first: a device left mid-byte by a reset can hold SDA low until it gets 9 clocks
scl_pin = Pin(22, Pin.OUT, value=1)
for _ in range(9):
    scl_pin.value(0)
    time.sleep_us(5)
    scl_pin.value(1)
    time.sleep_us(5)
i2c = I2C(0, sda=Pin(21), scl=Pin(22), freq=100_000)
trig = Pin(23, Pin.OUT, value=0)
echo = Pin(34, Pin.IN)
light_adc = ADC(Pin(35), atten=ADC.ATTN_11DB)  # ADC1 pins keep working while Wi-Fi is on
ir_adc = ADC(Pin(39), atten=ADC.ATTN_11DB)  # TCRT5000 AO: higher = less light reflected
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
def draw_face(name, line=""):
    """Draw one of: happy, sleepy, worried, sad (plus an optional text line) on the OLED."""
    global face_name
    face_name = name
    if not oled:
        return
    o = oled
    o.fill(0)
    if name == "sleepy":  # closed eyes
        o.fill_rect(30, 22, 20, 3, 1)
        o.fill_rect(78, 22, 20, 3, 1)
    else:
        o.ellipse(40, 22, 9, 11 if name != "worried" else 13, 1, True)
        o.ellipse(88, 22, 9, 11 if name != "worried" else 13, 1, True)
    if name == "worried":  # slanted brows
        o.line(28, 6, 48, 10, 1)
        o.line(100, 6, 80, 10, 1)
    if name == "happy":
        o.ellipse(64, 40, 16, 8, 1, True, 0b1100)  # bottom half = smile
    elif name == "sad":
        o.ellipse(64, 50, 16, 8, 1, True, 0b0011)  # top half = frown
    else:
        o.fill_rect(54, 42, 20, 3, 1)
    o.text(line[:16], 0, 56)
    try:
        o.show()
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
