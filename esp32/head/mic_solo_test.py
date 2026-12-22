# Test an INMP441 mic alone on a spare ESP32 (MicroPython). Open in Thonny and press Run, or: mpremote run mic_solo_test.py
# ESP32 (WROOM): SCK=26 WS=25 SD=33.   ESP32-S3 or C3: SCK=4 WS=5 SD=6.
# Mic VDD to 3V3 (never 5V), GND to GND, L/R to GND.
import array
import os
import time

from machine import I2S, Pin

SCK, WS, SD = (4, 5, 6) if any(x in os.uname().machine for x in ("S3", "C3")) else (26, 25, 33)
print("SCK", SCK, "WS", WS, "SD", SD, "- clap or talk near the mic")
mic = I2S(0, sck=Pin(SCK), ws=Pin(WS), sd=Pin(SD), mode=I2S.RX, bits=32, format=I2S.STEREO,
          rate=16000, ibuf=16000)
buf = array.array("i", bytes(8 * 1600))  # 0.1 s of left + right
for _ in range(5):  # the mic needs a moment to wake up
    mic.readinto(buf)
best = [0, 0]
end = time.ticks_add(time.ticks_ms(), 15000)
while time.ticks_diff(end, time.ticks_ms()) > 0:
    mic.readinto(buf)
    level = []
    for ch in (0, 1):
        s = [buf[i] >> 16 for i in range(ch, len(buf), 2)]
        level.append(max(s) - min(s))
        best[ch] = max(best[ch], level[ch])
    print("left", level[0], "right", level[1], "#" * min(50, max(level) // 50))
mic.deinit()
if best[0]:
    print("RESULT: MIC WORKS")
elif best[1]:
    print("RESULT: MIC WORKS, but on the right channel: L/R is not at GND")
else:
    print("RESULT: NO SIGNAL. Check the wires; if they are right, the mic is dead")
