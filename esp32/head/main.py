# DeskMate head node (Freenove ESP32-S3 WROOM CAM, MicroPython with the camera module)
# Firmware: firmware-v1.29.0-FREENOVE_ESP32S3_CAM.bin from cnadler86/micropython-camera-API.
# - Streams the camera as MJPEG on http://<board-ip>/stream (a single JPEG on /snap)
# - Streams the mic as raw audio on http://<board-ip>/audio (16 kHz, 16-bit, mono, little-endian)
# - Publishes the INMP441 sound level to .../head/sound every second
# - Plays buzzer tones on .../head/cmd (or http://<board-ip>/beep?t=chirp), keeps .../head/status online/offline (LWT)
# - Runs on its own: joins WIFI_SSID, or the body board's own "DeskMate" Wi-Fi when the PC hotspot is off,
#   and tells the body its IP (UDP "deskmate-head" to port 4210) so the body's page can show the camera.
# The old version is main_old.py.
# - Draws the robot's face on the OLED: MQTT {"face":..,"say":..} or http://<board-ip>/show?face=..&say=..&line=..
#   (the body board sends its alerts and IP this way)
# Wiring: INMP441 SCK=14 WS=3 or 40 SD=47 (GPIO 21 is dead on this board; no SD card, it uses 40; L/R to GND, VDD to 3.3 V), passive buzzer + on GPIO 1,
# SSD1306 OLED SDA=41 SCL=42 (VCC 3.3 V). Needs face.py and lib/ssd1306.py on the board.
import array
import asyncio
import json
import time

import micropython
import socket

import network
import ssl
from acamera import Camera, FrameSize, PixelFormat
from machine import I2S, PWM, Pin, SoftI2C
from umqtt.simple import MQTTClient

import face
import wifi_config

# TLS, only used when BROKER_PORT is 8883. shortcut: server certificate is not checked (CERT_NONE), add the CA file to verify it
ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ssl_ctx.verify_mode = ssl.CERT_NONE

time.sleep(2)  # time to press Stop in Thonny before the program grabs the board

# Same topic names locally and on the course broker, which only accepts D1478289/aita/...
ROOT = b"D1478289/aita/esp32/deskmate/head/"
T_SOUND, T_STATUS, T_CMD, T_IP = ROOT + b"sound", ROOT + b"status", ROOT + b"cmd", ROOT + b"ip"
CLIENT_ID = b"D1478289-deskmate-head"

cam = Camera(pixel_format=PixelFormat.JPEG, frame_size=FrameSize.VGA, jpeg_quality=70, fb_count=2)


def open_mic():
    """Open the mic with its WS wire on GPIO 3 (breadboard) or 40: keep the pin that gives a signal, else 3."""
    test = array.array("i", bytes(4096))
    for ws in (3, 40):
        m = I2S(0, sck=Pin(14), ws=Pin(ws), sd=Pin(47), mode=I2S.RX, bits=32,
                format=I2S.MONO, rate=16000, ibuf=64000)  # 0.5 s of audio, so the camera can't make it drop samples
        for _ in range(5):  # 0.3 s: the mic needs a moment to wake up
            m.readinto(test)
        if max(test) != min(test):
            print("mic OK, WS on GPIO", ws)
            return m
        m.deinit()
        Pin(ws, Pin.IN, None)
    print("mic silent on GPIO 3 and 40")
    return I2S(0, sck=Pin(14), ws=Pin(3), sd=Pin(47), mode=I2S.RX, bits=32,
               format=I2S.MONO, rate=16000, ibuf=64000)


mic = open_mic()
CHUNK = 512  # samples per read = 32 ms at 16 kHz
mic_buf = array.array("i", bytes(4 * CHUNK))
pcm_buf = bytearray(2 * CHUNK)
pcm_view = memoryview(pcm_buf)
audio_clients = []  # writers of open /audio requests
sound_level = 0  # loudest peak-to-peak in the last second, 0-65535
buzzer = PWM(Pin(1), freq=1000, duty_u16=0)

# OLED on its own software I2C bus, so it never disturbs the camera's bus
_i2c = SoftI2C(sda=Pin(41), scl=Pin(42), freq=400_000)


def find_oled():
    """Start the screen if it answers; on battery it can power up later than the S3, so this is retried."""
    try:
        import ssd1306
        if 0x3C in _i2c.scan():
            face.init(ssd1306.SSD1306_I2C(128, 64, _i2c))
            face.draw_face(*face.last)
    except Exception as e:  # loose wire or missing driver: keep the camera running without a face
        print("OLED not found:", e)
        face.init(None)


async def oled_task():
    while True:
        if face.oled is None:
            find_oled()
        await asyncio.sleep(2)


find_oled()

# Onboard RGB LED (WS2812 on GPIO 48) and blue LED (GPIO 2) off, so they don't light up the camera image
import neopixel
rgb = neopixel.NeoPixel(Pin(48), 1)
rgb[0] = (0, 0, 0)
rgb.write()
Pin(2, Pin.OUT, value=0)
muted = False

TONES = {
    "alert": [(1800, 150), (0, 80), (1800, 150), (0, 80), (1800, 300)],
    "chirp": [(2500, 60), (3200, 60)],
    "ok": [(1200, 100), (1600, 150)],
}


async def beep(name):
    """Play a named tone pattern without stopping the camera stream."""
    if muted:
        return
    for freq, ms in TONES.get(name, []):
        if freq:
            buzzer.freq(freq)
            buzzer.duty_u16(32768)
        else:
            buzzer.duty_u16(0)
        await asyncio.sleep_ms(ms)
    buzzer.duty_u16(0)


@micropython.viper
def to_pcm16(src: ptr32, dst: ptr16, n: int):
    """32-bit I2S samples (24-bit value in the top bits) to 16-bit PCM with 4x gain, clipped."""
    for i in range(n):
        v = src[i] >> 14
        if v > 32767:
            v = 32767
        elif v < -32768:
            v = -32768
        dst[i] = v


async def audio_task():
    """Read the mic all the time: keep the sound level and feed every /audio listener."""
    global sound_level
    reader = asyncio.StreamReader(mic)
    while True:
        n = await reader.readinto(mic_buf) // 4  # may be fewer samples than the buffer holds
        if not n:
            continue
        sound_level = max(sound_level, (max(mic_buf) - min(mic_buf)) >> 16)
        if audio_clients:
            to_pcm16(mic_buf, pcm_buf, n)
            for w in audio_clients[:]:
                try:
                    w.write(pcm_view[:2 * n])
                    await asyncio.wait_for_ms(w.drain(), 2000)  # a dead listener must not freeze the mic
                except Exception:
                    audio_clients.remove(w)  # listener went away


async def show(face_name=None, say=None, line=""):
    """Optional cute message for 3 s, then the face (with an optional small text line)."""
    if say:
        face.draw_say(say)
        await asyncio.sleep(3)
    if face_name:
        face.draw_face(face_name, line)


def unquote(s):
    """URL text back to normal: '+' is a space, %0A a new line."""
    s = s.replace("+", " ")
    parts = s.split("%")
    out = parts[0]
    for p in parts[1:]:
        try:
            out += chr(int(p[:2], 16)) + p[2:]
        except ValueError:
            out += "%" + p
    return out


def on_cmd(topic, msg):
    """Handle {"buzzer":"alert"}, {"mute":true}, {"face":"sleepy"} or {"say":"Drink\nwater~","face":"happy"}."""
    global muted
    print("cmd:", msg)
    try:
        cmd = json.loads(msg)
    except ValueError:
        print("bad cmd JSON")
        return
    if "mute" in cmd:
        muted = bool(cmd["mute"])
    if "buzzer" in cmd:
        asyncio.create_task(beep(cmd["buzzer"]))
    if "face" in cmd or "say" in cmd:
        asyncio.create_task(show(cmd.get("face"), cmd.get("say"), cmd.get("line", "")))


# ---------------- network ----------------
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
client = None
DISCOVERY_PORT = 4210
body_known = False  # True once the body has sent its IP for the screen


async def wifi_task():
    """Stay on Wi-Fi: try WIFI_SSID, then the body's own DeskMate Wi-Fi, and so on."""
    nets = [(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)]
    if getattr(wifi_config, "AP_SSID", None):
        nets.append((wifi_config.AP_SSID, wifi_config.AP_PASSWORD))
    i = 0
    while True:
        if not wlan.isconnected():
            ssid, pw = nets[i % len(nets)]
            i += 1
            print("joining", ssid)
            face.draw_face("sleepy", "wifi: " + ssid)  # shows which Wi-Fi it is waiting for
            try:
                wlan.connect(ssid, pw)
            except OSError as e:
                print("Wi-Fi connect error:", e)
            for _ in range(60):
                if wlan.isconnected():
                    print("Wi-Fi OK", ssid, "camera: http://%s/stream" % wlan.ifconfig()[0])
                    face.draw_face("happy", "finding body")  # the body answers with its IP (see announce_task)
                    break
                await asyncio.sleep_ms(250)
            else:
                wlan.disconnect()
        await asyncio.sleep(3)


async def announce_task():
    """Every 5 s tell the body board where the camera is (broadcast, plus the gateway = body on its own Wi-Fi).

    "new" asks the body to send its IP for the screen; it is added until that has arrived.
    """
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    while True:
        if wlan.isconnected():
            ip, mask, gw, _ = wlan.ifconfig()
            bcast = ".".join(str(int(a) | (255 - int(m))) for a, m in zip(ip.split("."), mask.split(".")))
            for dest in (bcast, gw):
                try:
                    s.sendto(b"deskmate-head" if body_known else b"deskmate-head new", (dest, DISCOVERY_PORT))
                except OSError:
                    pass
        await asyncio.sleep(5)


def mqtt_connect():
    """One quick try to reach the PC broker; the camera and buzzer work without it."""
    global client
    if network.ipconfig("dns") == "0.0.0.0":  # some phone/PC hotspots hand out no DNS server
        network.ipconfig(dns="8.8.8.8")
    c = MQTTClient(CLIENT_ID, wifi_config.BROKER_HOST, port=wifi_config.BROKER_PORT, keepalive=15,
                   user=wifi_config.BROKER_USER, password=wifi_config.BROKER_PASSWORD,
                   ssl=ssl_ctx if wifi_config.BROKER_PORT == 8883 else False)
    c.set_last_will(T_STATUS, b"offline", retain=True, qos=1)
    c.set_callback(on_cmd)
    try:
        c.connect(timeout=3)  # newer umqtt: don't freeze the camera for long if the PC is off
    except TypeError:
        c.connect()
    c.publish(T_STATUS, b"online", retain=True, qos=1)
    c.subscribe(T_CMD, qos=1)
    c.publish(T_IP, wlan.ifconfig()[0], retain=True, qos=1)  # the dashboard builds the stream URL from it
    client = c
    print("MQTT OK")


async def mqtt_task():
    """When the PC broker is reachable: send the sound level every second and poll for commands."""
    global sound_level, client
    last, last_try = time.ticks_ms(), -30000
    while True:
        await asyncio.sleep_ms(100)
        if client is None:
            on_body_wifi = wlan.isconnected() and wlan.config("essid") == getattr(wifi_config, "AP_SSID", None)
            if wlan.isconnected() and not on_body_wifi and time.ticks_diff(time.ticks_ms(), last_try) > 30000:
                last_try = time.ticks_ms()
                try:
                    mqtt_connect()
                except Exception as e:
                    print("broker not reachable:", e)
                    client = None
            continue
        try:
            client.check_msg()
            if time.ticks_diff(time.ticks_ms(), last) >= 1000:
                last = time.ticks_ms()
                client.publish(T_SOUND, json.dumps({"mic": sound_level}))
                sound_level = 0
        except Exception as e:
            print("MQTT lost:", e)
            client = None


# ---------------- camera web server ----------------
async def handle_http(reader, writer):
    """Serve /stream (MJPEG for an <img> tag), /audio (raw PCM) or /snap (one JPEG)."""
    global body_known
    try:
        request = await reader.readline()
        while await reader.readline() not in (b"\r\n", b""):
            pass  # skip headers
        if b"/show" in request:  # GET /show?face=happy&say=Drink%0Awater&line=192.168.4.1
            q = request.split(b" ")[1].decode()
            args = {}
            for part in q.partition("?")[2].split("&"):
                k, _, v = part.partition("=")
                args[k] = unquote(v)
            if args.get("line"):
                body_known = True
            asyncio.create_task(show(args.get("face"), args.get("say"), args.get("line", "")))
            writer.write(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
            return
        if b"/beep" in request:  # e.g. GET /beep?t=chirp from the body's page
            name = request.split(b"t=")[1].split(b" ")[0].split(b"&")[0].decode() if b"t=" in request else "ok"
            asyncio.create_task(beep(name))
            writer.write(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\nContent-Length: 2\r\n\r\nok")
            await writer.drain()
            return
        if b"/audio" in request:
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/octet-stream\r\n\r\n")
            await writer.drain()
            audio_clients.append(writer)
            while writer in audio_clients:  # audio_task writes; it drops the writer when the client leaves
                await asyncio.sleep_ms(500)
            return
        if b"/stream" in request:
            writer.write(b"HTTP/1.1 200 OK\r\nAccess-Control-Allow-Origin: *\r\n"
                         b"Content-Type: multipart/x-mixed-replace; boundary=frame\r\n\r\n")
            while True:
                t0 = time.ticks_ms()
                frame = await cam.acapture()
                if frame is None:
                    continue
                writer.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame))
                writer.write(frame)
                writer.write(b"\r\n")
                await writer.drain()
                # max 20 fps per viewer, so Wi-Fi has room left for the audio stream
                await asyncio.sleep_ms(max(0, 50 - time.ticks_diff(time.ticks_ms(), t0)))
        else:
            frame = await cam.acapture()
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(frame))
            writer.write(frame)
            await writer.drain()
    except Exception as e:
        print("http client gone:", e)
    finally:
        writer.close()
        await writer.wait_closed()


async def main():
    asyncio.create_task(wifi_task())
    asyncio.create_task(announce_task())
    asyncio.create_task(mqtt_task())
    asyncio.create_task(audio_task())
    asyncio.create_task(oled_task())
    await asyncio.start_server(handle_http, "0.0.0.0", 80)
    while True:
        await asyncio.sleep(3600)


asyncio.run(main())
