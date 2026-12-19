# Next steps (running status, so work can resume if a session is cut off)

Due Wed 2026-12-23 17:00 Taipei. Plan doc: https://claude.ai/artifact/EAbQ7a3KCENB7TA6nx8Urb

## Official features (voice_faces.py is a toy: keep the code, leave it out of slides, video and feature lists)
Reminders for someone stuck in work mode: open a window (CO2), sit back (distance), turn on a lamp
(dark room + bright screen), table edge, Pomodoro, and from the camera: drink water, fix posture, stand up.
Each alert: head buzzer -> short cute OLED message (3 s) -> reaction face (src/rules.py REACTIONS).

- **Pet mode (new, official):** the robot moves around the desk like a cute pet: idle wandering, small wiggles and head tilts, turns toward the user (pan-tilt + camera face position), happy spin after a reaction. The underside TCRT5000 edge sensor stops it at the table edge (back up and turn), so it never drives off. Toggle: dashboard Controls page + CLI menu entry. Drive commands via body/drive, every move self-stops after ms.

## Status
- [x] Body sensors, head camera/mic/buzzer, MQTT, Node-RED pages, PC Python (main, rules, storage, mqtt_client)
- [x] Alert reactions on OLED + buzzer
- [ ] src/vision.py (NOT written yet; mediapipe+opencv added with uv; models in %USERPROFILE%\deskmate_models: pose_landmarker_lite.task, efficientdet_lite0.tflite; API: mediapipe.tasks.python.vision, no mp.solutions; head IP from retained head/ip like voice_faces.py; publish via mqtt_client.react): MediaPipe Pose + object detector on http://<head_ip>/stream (~2 fps)
      drink (wrist near mouth + cup/bottle), posture (ear-shoulder lean), stand-up (seated 50 min), camera "too close"
- [x] rules.py: "lamp" alert (dark + screen_bright), reactions for water/posture/stand_up, thresholds water_min/stand_min/posture_s; mqtt_client.react() sends alert + buzzer + OLED
- [ ] screen brightness reading: Windows WmiMonitorBrightness, add as reading["screen"] in main.py (cache 60 s)
- [ ] Motors + pan-tilt on the perfboard (Mon 12/21), dashboard drive/pan-tilt buttons
- [ ] Pet mode: body-side wander loop with edge stop, wiggle/tilt/spin moves, face-follow turn, dashboard toggle (body/cmd {"pet":true}) and CLI menu item
- [ ] Tests T1-T10 + new ones, diagrams, slides, video (Tue 12/22)

## Perfboard pin plan (car rebuild guide + today's sensors)
Assumption: the 38-pin DevKitC (CP2102) from the car guide is the body on the perfboard.
The 30-pin CH340 board has a broken GPIO27, which the FL motor needs.

| Pin | Use | Note |
|---|---|---|
| 25 / 26 / 27 | FL PWMA / AIN1 / AIN2 | Driver F |
| 14 / 32 / 33 | FR PWMB / BIN1 / BIN2 | Driver F |
| 18 / 19 / 23 | RL PWMA / AIN1 / AIN2 | Driver R |
| 4 / 16 / 17 | RR PWMB / BIN1 / BIN2 | Driver R |
| 21 / 22 | I2C SDA / SCL: OLED + SCD41 | shared bus, unchanged |
| 13 | HC-SR04 TRIG | was 23 (now RL AIN2) |
| 36 (VP) | HC-SR04 ECHO | was 34 (now battery sense) |
| 34 | battery divider 20k/10k | from car guide |
| 35 | LDR | unchanged |
| 39 (VN) | TCRT5000 AO | unchanged |
| head S3 GPIO 41 / 42 | pan / tilt servo signal | servos move the head camera, power from Mini 560 5 V |
| 3V3 | driver VCC + STBY, sensors | |
| VIN 5 V | SCD41 | |


