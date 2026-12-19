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

## Build order (user wants ALL of these as official features)
PC side first (cheap), motion on Monday 12/21:
1. [x] CO2 / too close / lamp / table edge / Pomodoro alerts with buzzer + OLED text + face
2. [x] vision.py: drink water, posture, stand-up (tests pass; live camera check still to do)
3. [ ] Snooze button (dashboard + CLI, silences all reminders 10 min) and daily water goal (count seen drinks, show x/8 on the dashboard)
4. [ ] Eye rest 20-20-20: every 20 min of seated time, "look far away 20 s"
5. [ ] Noise warning from the head mic level (rule + threshold in config)
6. [ ] Comfort score 0-100 from CO2, temperature, humidity, light and noise (one function, dashboard gauge)
7. [ ] Daily summary from data/readings.csv (avg/max/min plus alerts count) printed at quit / menu item
8. [ ] Away mode: no person seen for ABSENT_S, so reminders pause and the face sleeps
9. [ ] Screen brightness reading for the lamp rule (WmiMonitorBrightness, reading["screen"])
10. [ ] Motors + pan-tilt on the perfboard, dashboard drive/pan-tilt buttons (Mon)
11. [ ] Pet mode (wander, wiggle, head tilt, turn toward user, happy spin; dashboard toggle + CLI item)
12. [ ] Edge guard: the TCRT5000 stops and backs away from the edge in every drive mode
13. [ ] Come-to-me: after a reminder is ignored for 2 min, the robot drives toward the user (face position), stops at 30 cm
14. [ ] Tests T1-T10 + new ones, diagrams, slides, video (Tue 12/22)

## Wiring: the SOLDERED perfboard is the source of truth (user decision 2026-12-20)
All firmware, config and tests must follow it, not the sensor pins we used on the breadboard.
UNRESOLVED, ask the user before touching firmware pins:
- The car rebuild guide has rear driver RL 18/19/23 and RR 4/16/17, OLED on 21/22, battery sense 34, spare 13.
  Other notes say the rear driver was soldered on 21/22 with servos on 15/5. Which one is soldered?
- Which board is soldered: the current 30-pin body has a BROKEN GPIO27 (the FL motor needs it).
- Pins that conflict with today's sensors: HC-SR04 TRIG 23, ECHO 34, I2C 21/22 (OLED + SCD41).
  Move the sensors to free pins (13, 36, 39 and 35 are input-capable and free in the guide) once the real map is known.
- Pan-tilt servos: GPIO 15/5 (older guide) vs head S3 GPIO 41/42 (my guess). Use whatever is soldered.
Once the user confirms: update esp32/body/main.py pins, this file, the tests and the slides in one commit.
