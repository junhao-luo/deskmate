# Mic wiring test for the head board (INMP441 SCK=14 WS=40 SD=47). Doesn't change anything on the board.
# Run: mpremote connect COM6 run esp32/head/mic_test.py   (then reset the board to start main.py again)
import array
import time

from machine import I2S, Pin

SCK, WS, SD = 14, 40, 47

# 1. Clocks stopped: the mic lets go of SD, so every line should follow the ESP32's weak pull-up.
time.sleep_ms(100)
for name, n in (("SCK", SCK), ("WS", WS), ("SD", SD)):
    levels = []
    for pull in (Pin.PULL_UP, Pin.PULL_DOWN):
        p = Pin(n, Pin.IN, pull)
        time.sleep_ms(5)
        levels.append(p.value())
    up, down = levels
    print(name, "GPIO", n, "pull-up reads", up, "pull-down reads", down,
          "-> HELD AT GND" if not up else ("-> board's own pull-up, normal for 40" if n == 40 else "-> HELD AT 3.3V") if down else "-> not shorted")


# 2. Clocks running: read left and right separately, with SD pulled up and then down.
def listen(pull):
    mic = I2S(0, sck=Pin(SCK), ws=Pin(WS), sd=Pin(SD), mode=I2S.RX, bits=32, format=I2S.STEREO,
              rate=16000, ibuf=16000)
    Pin(SD, Pin.IN, pull)
    buf = array.array("i", bytes(8 * 1024))
    for _ in range(10):  # the mic needs a moment to wake up
        mic.readinto(buf)
    out = []
    for ch in (0, 1):
        s = [buf[i] >> 8 for i in range(ch, len(buf), 2)]
        out.append((min(s), max(s), len(set(s))))
    mic.deinit()
    return out


up, down = listen(Pin.PULL_UP), listen(Pin.PULL_DOWN)
for ch, name in ((0, "left"), (1, "right")):
    print(name, "min/max/different values: pull-up", up[ch], "pull-down", down[ch])
live = [n for ch, n in ((0, "left"), (1, "right")) if up[ch][2] > 20 and down[ch][2] > 20]
if "left" in live:
    print("RESULT: mic works on the left channel, as main.py expects")
elif live:
    print("RESULT: mic works but on the RIGHT channel: L/R is not at GND")
elif up == down:
    print("RESULT: SD never changes: held at a fixed level (short), or the mic drives silence")
else:
    print("RESULT: SD only follows the ESP32's pull: SD wire open, or mic without power, SCK or WS")
