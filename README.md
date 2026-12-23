# DeskMate

DeskMate is an ESP32 desk buddy that watches your air, light, distance and posture, and reminds you to take care of yourself while you work.

115-1 Basic Computer Programming (I), final project · 羅俊豪 · D1478289

**This version runs on breadboards.** The body is an ESP32-C3 with the sensors and the screen, and the head is an ESP32-S3 with a camera. The table-edge sensor, microphone and buzzer do not work yet. The wheels, moving head and 3D-printed casing are the next step.

## 1. The situation it solves

When I work at my desk, I forget everything else. Hours pass without water or standing up, the room gets dark while the laptop stays bright, and CO₂ builds up behind a closed window. Phone reminders do not help much: I swipe them away, and they cannot see me or the room.

> As a student who gets stuck in work mode, I want a desk buddy that reminds me to drink water, stand up, turn on a lamp, open the window and fix my posture, because when I focus I forget all of these.

| Reminder | Measured by | Default limit |
|---|---|---|
| Open the window | SCD41 | CO₂ above 1000 ppm, stronger above 1500 ppm |
| Sit back | HC-SR04 | Closer than 40 cm |
| Sit back | Camera | Face 30 % wider than normal for 10 s |
| Turn on a lamp | Photoresistor | Light below 100 (range 0 to 4095) |
| Sit up straight | Camera | 30 s of bad posture |
| Drink water | Camera | No drink seen for 45 min |
| Stand up | Camera | Seated for 50 min |
| Take a break | Pomodoro timer | 25 min of work, 5 min of break |

For each reminder, DeskMate shows a short message and then a face on the OLED, and the dashboard shows a pop-up. The PC can also beep. The same reminder waits at least 120 s before it repeats.

## 2. Parts and wiring

| Part | Quantity |
|---|---|
| NodeMCU ESP32-C3F-Kit (body) | 1 |
| Freenove ESP32-S3 WROOM CAM (head) | 1 |
| GPIO extension board for the ESP32-S3 | 1 |
| DFRobot SCD41 (CO₂, temperature, humidity) | 1 |
| SSD1306 OLED, 0.96", 128×64 | 1 |
| HC-SR04 distance sensor | 1 |
| Photoresistor and 10 kΩ resistor | 1 each |
| TCRT5000 table-edge sensor (not working yet) | 1 |
| Breadboard | 3 |
| USB cable | 2 |
| Jumper wires | 1 set |

| Component | Component pin | ESP32 pin | Voltage | Note |
|---|---|---|---|---|
| **Body: ESP32-C3F-Kit** | | | | |
| SCD41 | SDA / SCL | GPIO7 / GPIO6 | 3.3 V | I²C address 0x62 |
| SSD1306 OLED | SDA / SCL | GPIO7 / GPIO6 | 3.3 V | Same I²C bus, address 0x3C |
| HC-SR04 | TRIG / ECHO | GPIO3 / GPIO10 | 3.3 V | At 3.3 V, ECHO needs no voltage divider |
| Photoresistor | Middle of the divider | GPIO1 | 3.3 V | 10 kΩ to GND, higher = brighter |
| TCRT5000 | AO | GPIO4 | 3.3 V | Wired, not working yet |
| **Head: ESP32-S3 CAM** | | | | |
| Camera | On the board | Built in | 5 V USB | Video over Wi-Fi |

Each board gets 5 V from its own USB cable. The 3.3 V pin of the ESP32-C3 feeds all the sensors and the screen.

**Check the pin labels on the ESP32-C3F-Kit.** On my board the labels do not match the GPIO numbers: the ECHO wire in the `IO9` row is GPIO10, and the light wire in the `IO0` row is GPIO1. The table shows the real GPIO numbers.

![Breadboard wiring](docs/breadboard_wiring.png)

## 3. Architecture and exploded view

![System and network architecture](docs/architecture.png)

The two boards send their readings over Wi-Fi to Mosquitto on the PC. Python decides when to remind me and logs the readings, and Node-RED shows the dashboard. The camera stream goes directly to the browser over HTTP.

![Exploded view of the breadboard build](docs/exploded_view.png)

## 4. MQTT topic plan

All topics start with `D1478289/aita/esp32/deskmate/`. [docs/topics.md](docs/topics.md) has the details and what happens when a connection drops.

| Topic | Direction | Example payload | QoS | Retain | Description |
|---|---|---|---|---|---|
| `body/sensors` | Body → broker | `{"co2": 812, "temp": 24.6, "dist_cm": 42.5, "light": 2075}` | 0 | No | All readings, every second |
| `body/status` | Body → broker | `online` / `offline` | 1 | Yes | Last will |
| `body/cmd` | Python, dashboard → body | `{"say": "Drink\nsome\nwater~", "face": "happy"}` | 1 | No | Message, then a face |
| `head/status` | Head → broker | `online` / `offline` | 1 | Yes | Last will |
| `head/ip` | Head → broker | `192.168.x.x` | 1 | Yes | Address of the camera |
| `head/sound` | Head → broker | `{"mic": 180}` | 0 | No | Sound level (no signal yet) |
| `head/cmd` | Python → head | `{"buzzer": "alert"}` | 1 | No | Buzzer (not working yet), message and face |
| `pc/alert` | Python → dashboard | `{"type": "co2_high", "value": 1650, "msg": "..."}` | 1 | No | Pop-up |

- Readings use QoS 0, because a new one comes every second.
- Status is retained and has a last will, so the dashboard shows `offline` when a board disappears.
- Commands are not retained, or the robot would repeat them after every reconnect.

## 5. Installation and run steps

You need Windows, [uv](https://docs.astral.sh/uv/), [Mosquitto](https://mosquitto.org/), [Node-RED](https://nodered.org/) and [Thonny](https://thonny.org/).

**1. Get the code and its packages**

```
git clone https://github.com/junhao-luo/deskmate.git
cd deskmate
uv sync
```

If `uv sync` reports a hardlink error, which can happen in a OneDrive folder, run `uv sync --link-mode=copy`.

**2. Let the boards reach Mosquitto.** Add these two lines to `mosquitto.conf`, then restart Mosquitto. They allow connections without a password, so use them only on your own network.

```
listener 1883 0.0.0.0
allow_anonymous true
```

**3. Fill in your settings.** Copy `esp32/wifi_config.example.py` to `esp32/wifi_config.py`. Enter a 2.4 GHz Wi-Fi and the IP address of the PC on that Wi-Fi. Git ignores this file.

**4. Upload the files to the boards with Thonny**

| Board | Firmware | Files |
|---|---|---|
| Body | [MicroPython for ESP32-C3](https://micropython.org/download/ESP32_GENERIC_C3/) | `main.py`, `scd41.py` and `page.html` from `esp32/body/`, `face.py` from `esp32/head/`, `wifi_config.py`, and `ssd1306.py` in `lib/` |
| Head | [micropython-camera-API](https://github.com/cnadler86/micropython-camera-API/releases), `firmware-v1.29.0-FREENOVE_ESP32S3_CAM.bin` | `main.py` and `face.py` from `esp32/head/`, `wifi_config.py`, and `ssd1306.py` in `lib/` |

`ssd1306.py` is in `esp32/head/lib/`. Restart both boards after the upload.

**5. Start the PC program**

```
uv run src/main.py
```

It opens a menu with the live view, limits, Pomodoro timer, daily statistics, faces and PC beep. While it runs, it checks every reading and saves one row every 5 s to `data/readings.csv`. The PC beep is off at first: turn it on with number 6. Light sensors differ, so read the light value in a bright and a dark room, then set the limit in between with number 2.

**6. Open the dashboard.** In Node-RED, install [node-red-dashboard](https://flows.nodered.org/node/node-red-dashboard) from **Manage palette**, import `node-red/flow.json` and press **Deploy**. Then open <http://localhost:1880/ui>. The copy to the course broker needs your own login in the "ClearSky" broker node. Everything else works without it.

**7. Start the camera reminders.** Create the folder `deskmate_models` in your Windows user folder and save these two files in it: [pose_landmarker_lite.task](https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/latest/pose_landmarker_lite.task) and [efficientdet_lite2.tflite](https://storage.googleapis.com/mediapipe-models/object_detector/efficientdet_lite2/float32/latest/efficientdet_lite2.tflite). Then run this in a second terminal:

```
uv run src/vision.py
```

My trained posture model is not in the repository, because it was made from recordings of me. Without it, the program uses fixed posture rules.

**No hardware?** `src/main.py` still starts. Without a broker it tries four times and then runs offline. With a broker, `uv run src/mock_page.py` opens a test page on <http://localhost:8002> that sends simulated values through the real reminder rules.

**Run the tests**

```
uv run --with pytest pytest tests
```

### Folders

| Folder | Contents |
|---|---|
| `esp32/` | MicroPython code for the body and the head |
| `src/` | Python program for the PC |
| `node-red/` | Node-RED flow (`flow.json`) and the scripts that build and deploy it |
| `docs/` | Diagrams and the topic plan |
| `slides/` | Slides as PDF and PowerPoint |
| `tests/` | Automated tests |
| `video/` | Demo video, only in the submitted zip |

## 6. Known issues and future work

**Known issues**

- The table-edge sensor, microphone and buzzer give no usable signal in this build. The PC beeps instead of the buzzer.
- My first body board, a 30-pin ESP32, stopped working the night before the deadline. The ESP32-C3 that replaced it has too few pins for the wheels and servos. The code for them is still in `esp32/body/main.py`, but it does not run on the ESP32-C3.
- The Pomodoro timer is only checked when a reading arrives. If the body is offline, the reminder waits.
- The last face stays on the OLED after the problem is solved.
- The camera program expects its models in the Windows user folder.
- Local MQTT has no password.

**Next: the full robot**

- A new 30-pin ESP32 on the soldered perfboard, with the wheels and the moving head
- The 3D-printed casing
- A working edge sensor, microphone and buzzer

**Later ideas, not built yet:** pet mode, a snooze button, a daily water goal, eye-rest reminders and a comfort score.

## 7. References and AI usage statement

**References**

- [MicroPython documentation](https://docs.micropython.org/en/latest/)
- [Eclipse Paho for Python](https://pypi.org/project/paho-mqtt/)
- [Eclipse Mosquitto](https://mosquitto.org/) and [Node-RED](https://nodered.org/)
- [MediaPipe Pose Landmarker](https://ai.google.dev/edge/mediapipe/solutions/vision/pose_landmarker) and [Object Detector](https://ai.google.dev/edge/mediapipe/solutions/vision/object_detector)
- [micropython-camera-API](https://github.com/cnadler86/micropython-camera-API)
- [DFRobot SCD41](https://wiki.dfrobot.com/sen0536)
- [FFmpeg](https://ffmpeg.org/)
- 115-1 course slides, 周永振 老師

The sources of the 3D models in the pictures are on the last slide.

**AI usage statement**

- **Tool:** Claude (Anthropic)
- **Used for:** planning the schedule and pin plan; drafting and debugging the MicroPython, Python and Node-RED code; flashing and testing the boards; finding causes of hardware problems; the 3D casing model and diagrams; drafting the slides, notes and this README
- **What I did, changed and verified myself:** I chose the problem and the features, wired both builds and moved the sensors, checked the buzzer, screen and sensors on the real hardware, recorded the posture and drinking clips that train the camera model, measured the parts for the casing, and corrected the plan, pins and alert behaviour when they did not fit.
