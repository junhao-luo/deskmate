# DeskMate body node (ESP32-WROOM-32, MicroPython)
# Publishes all sensor readings as one JSON message every 5 s, and obeys
# buzzer / face commands. Needs wifi_config.py, scd41.py and lib/ssd1306.py on the board.
#
# Wiring (see README): OLED + SCD41 on I2C SDA=21 SCL=22, HC-SR04 TRIG=23 ECHO=34
# (through a 1k/2k divider), photoresistor=35, INMP441 mic SCK=32 WS=33 SD=36,
# TCRT5000 edge sensor DO=39, passive buzzer=4.
import array
import json
import time

import machine
import network
import ssl
from machine import ADC, I2C, I2S, PWM, Pin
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
i2c = I2C(0, sda=Pin(21), scl=Pin(22), freq=100_000)
trig = Pin(23, Pin.OUT, value=0)
echo = Pin(34, Pin.IN)
light_adc = ADC(Pin(35), atten=ADC.ATTN_11DB)  # ADC1 pins keep working while Wi-Fi is on
edge_ir = Pin(39, Pin.IN)  # TCRT5000 DO: 0 = sees the table, 1 = no reflection (edge)
mic = I2S(0, sck=Pin(32), ws=Pin(33), sd=Pin(36), mode=I2S.RX, bits=32,
          format=I2S.MONO, rate=16000, ibuf=8000)  # INMP441, L/R pin tied to GND
mic_buf = array.array("i", bytes(4 * 800))  # 800 samples = 50 ms at 16 kHz
buzzer = PWM(Pin(4), freq=1000, duty_u16=0)

found = i2c.scan()
print("I2C devices:", [hex(a) for a in found])
oled = ssd1306.SSD1306_I2C(128, 64, i2c) if 0x3C in found else None
scd = SCD41(i2c) if 0x62 in found else None
if scd:
    try:
        scd.start()
    except OSError as e:
        print("SCD41 start failed:", e)
        scd = None

muted = False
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


def read_mic_level():
    """Loudness over 50 ms as the peak-to-peak of the INMP441 samples, scaled to about 0-65535."""
    mic.readinto(mic_buf)
    return (max(mic_buf) - min(mic_buf)) >> 16  # samples are 24-bit values in the top of 32 bits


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


# ---------------- actuators ----------------
TONES = {
    "alert": [(1800, 150), (0, 80), (1800, 150), (0, 80), (1800, 300)],
    "chirp": [(2500, 60), (3200, 60)],
    "ok": [(1200, 100), (1600, 150)],
}


def beep(name):
    """Play a named tone pattern on the passive buzzer (blocks for well under 1 s)."""
    if muted:
        return
    for freq, ms in TONES.get(name, []):
        if freq:
            buzzer.freq(freq)
            buzzer.duty_u16(32768)
        else:
            buzzer.duty_u16(0)
        time.sleep_ms(ms)
    buzzer.duty_u16(0)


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
    o.show()


def on_cmd(topic, msg):
    """Handle a JSON command such as {"buzzer":"alert"}, {"face":"sleepy"} or {"mute":true}."""
    global muted
    print("cmd:", msg)
    try:
        cmd = json.loads(msg)
    except ValueError:
        print("bad cmd JSON")
        return
    if "mute" in cmd:
        muted = bool(cmd["mute"])
    if "face" in cmd:
        draw_face(cmd["face"])
    if "buzzer" in cmd:
        beep(cmd["buzzer"])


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
                beep("ok")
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
        reading = {
            "co2": co2,
            "temp": temp,
            "hum": hum,
            "dist_cm": safe(read_distance_cm),
            "light": safe(read_light),
            "mic": safe(read_mic_level),
            "edge": edge_ir.value() == 1,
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
