# Minimal SCD41 driver (CO2, temperature, humidity over I2C, address 0x62).
# Based on the course's SCD41 example. One new reading every 5 s; the first one
# arrives about 5 s after start(), and CO2 needs a few minutes to settle.
import time

ADDR = 0x62


def _crc8(data):
    crc = 0xFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


class SCD41:
    def __init__(self, i2c):
        self.i2c = i2c

    def _cmd(self, cmd, delay_ms=1):
        self.i2c.writeto(ADDR, bytes((cmd >> 8, cmd & 0xFF)))
        time.sleep_ms(delay_ms)

    def _words(self, n):
        buf = self.i2c.readfrom(ADDR, n * 3)
        out = []
        for i in range(n):
            chunk = buf[i * 3:i * 3 + 2]
            if _crc8(chunk) != buf[i * 3 + 2]:
                raise OSError("SCD41 CRC error")
            out.append((chunk[0] << 8) | chunk[1])
        return out

    def start(self):
        """Stop any old measurement (needed after a soft reboot), then start periodic mode."""
        self._cmd(0x3F86, 500)
        self._cmd(0x21B1)

    def read(self):
        """Return (co2_ppm, temp_c, hum_pct) when a new reading is ready, else None."""
        self._cmd(0xE4B8)
        if self._words(1)[0] & 0x07FF == 0:
            return None
        self._cmd(0xEC05)
        co2, t, rh = self._words(3)
        return co2, round(-45 + 175 * t / 65535, 1), round(100 * rh / 65535, 1)
