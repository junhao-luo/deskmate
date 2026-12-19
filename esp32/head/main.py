# DeskMate head node (Freenove ESP32-S3 WROOM CAM, MicroPython with the camera module)
# Firmware: firmware-v1.29.0-FREENOVE_ESP32S3_CAM.bin from cnadler86/micropython-camera-API.
# - Streams the camera as MJPEG on http://<board-ip>/stream (a single JPEG on /snap)
# - Streams the mic as raw audio on http://<board-ip>/audio (16 kHz, 16-bit, mono, little-endian)
# - Publishes the INMP441 sound level to .../head/sound every second
# - Plays buzzer tones on .../head/cmd, and keeps .../head/status online/offline (LWT)
# Wiring: INMP441 SCK=14 WS=21 SD=47 (L/R to GND, VDD to 3.3 V), passive buzzer + on GPIO 1.
import array
import asyncio
import json
import time

import micropython

import network
import ssl
from acamera import Camera, FrameSize, PixelFormat
from machine import I2S, PWM, Pin
from umqtt.simple import MQTTClient

import wifi_config

# TLS, only used when BROKER_PORT is 8883. shortcut: server certificate is not checked (CERT_NONE), add the CA file to verify it
ssl_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ssl_ctx.verify_mode = ssl.CERT_NONE

time.sleep(2)  # time to press Stop in Thonny before the program grabs the board

# Same topic names locally and on the course broker, which only accepts D1478289/aita/...
ROOT = b"D1478289/aita/esp32/deskmate/head/"
T_SOUND, T_STATUS, T_CMD, T_IP = ROOT + b"sound", ROOT + b"status", ROOT + b"cmd", ROOT + b"ip"
CLIENT_ID = b"D1478289-deskmate-head"

cam = Camera(pixel_format=PixelFormat.JPEG, frame_size=FrameSize.VGA, jpeg_quality=80, fb_count=2)
mic = I2S(0, sck=Pin(14), ws=Pin(21), sd=Pin(47), mode=I2S.RX, bits=32,
          format=I2S.MONO, rate=16000, ibuf=64000)  # 0.5 s of audio, so camera streaming can't make it drop samples
CHUNK = 512  # samples per read = 32 ms at 16 kHz
mic_buf = array.array("i", bytes(4 * CHUNK))
pcm_buf = bytearray(2 * CHUNK)
pcm_view = memoryview(pcm_buf)
audio_clients = []  # writers of open /audio requests
sound_level = 0  # loudest peak-to-peak in the last second, 0-65535
buzzer = PWM(Pin(1), freq=1000, duty_u16=0)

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


def on_cmd(topic, msg):
    """Handle {"buzzer":"alert"} or {"mute":true}."""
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


# ---------------- network ----------------
wlan = network.WLAN(network.STA_IF)
wlan.active(True)
client = None


async def connect():
    """(Re)connect Wi-Fi and MQTT, waiting 1, 2, 4 ... up to 30 s between tries. Never gives up."""
    global client
    delay = 1
    while True:
        try:
            if not wlan.isconnected():
                wlan.connect(wifi_config.WIFI_SSID, wifi_config.WIFI_PASSWORD)
                for _ in range(40):
                    if wlan.isconnected():
                        break
                    await asyncio.sleep_ms(250)
            if wlan.isconnected():
                if network.ipconfig("dns") == "0.0.0.0":  # some phone/PC hotspots hand out no DNS server
                    network.ipconfig(dns="8.8.8.8")
                c = MQTTClient(CLIENT_ID, wifi_config.BROKER_HOST, port=wifi_config.BROKER_PORT, keepalive=15,
                               user=wifi_config.BROKER_USER, password=wifi_config.BROKER_PASSWORD,
                               ssl=ssl_ctx if wifi_config.BROKER_PORT == 8883 else False)
                c.set_last_will(T_STATUS, b"offline", retain=True, qos=1)
                c.set_callback(on_cmd)
                c.connect()
                c.publish(T_STATUS, b"online", retain=True, qos=1)
                c.subscribe(T_CMD, qos=1)
                c.publish(T_IP, wlan.ifconfig()[0], retain=True, qos=1)  # the dashboard builds the stream URL from it
                client = c
                print("MQTT OK. Camera: http://%s/stream" % wlan.ifconfig()[0])
                return
        except Exception as e:
            print("connect failed:", e)
        print("retry in", delay, "s")
        await asyncio.sleep(delay)
        delay = min(delay * 2, 30)


async def mqtt_task():
    """Publish the sound level every second and poll for commands every 100 ms."""
    global sound_level
    await connect()
    last = time.ticks_ms()
    while True:
        try:
            client.check_msg()
            if time.ticks_diff(time.ticks_ms(), last) >= 1000:
                last = time.ticks_ms()
                client.publish(T_SOUND, json.dumps({"mic": sound_level}))
                sound_level = 0
        except Exception as e:
            print("MQTT lost:", e)
            await connect()
        await asyncio.sleep_ms(100)


# ---------------- camera web server ----------------
async def handle_http(reader, writer):
    """Serve /stream (MJPEG for an <img> tag), /audio (raw PCM) or /snap (one JPEG)."""
    try:
        request = await reader.readline()
        while await reader.readline() not in (b"\r\n", b""):
            pass  # skip headers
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
                # max 10 fps per viewer, so Wi-Fi has room left for the audio stream
                await asyncio.sleep_ms(max(0, 100 - time.ticks_diff(time.ticks_ms(), t0)))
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
    asyncio.create_task(mqtt_task())
    asyncio.create_task(audio_task())
    await asyncio.start_server(handle_http, "0.0.0.0", 80)
    while True:
        await asyncio.sleep(3600)


asyncio.run(main())
