# MQTT topic plan

Topic root: `D1478289/aita/esp32/deskmate/`. All topics below start with it.

| Topic | Direction | Example payload | QoS | Retain | Description |
|---|---|---|---|---|---|
| `body/sensors` | Body → broker | `{"co2": 812, "temp": 24.6, "hum": 61.0, "dist_cm": 42.5, "light": 2075}` | 0 | No | All readings, every second. A sensor that failed is sent as `null`. |
| `body/status` | Body → broker | `online` / `offline` | 1 | Yes | Last will (LWT) |
| `body/cmd` | Python, dashboard → body | `{"say": "Stuffy!\nOpen a\nwindow~", "face": "worried"}` | 1 | No | Shows a message for 3 s, then a face |
| `head/status` | Head → broker | `online` / `offline` | 1 | Yes | Last will (LWT) |
| `head/ip` | Head → broker | `192.168.x.x` | 1 | Yes | Address of the camera stream |
| `head/sound` | Head → broker | `{"mic": 180}` | 0 | No | Sound level. The microphone gives no signal yet. |
| `head/cmd` | Python → head | `{"buzzer": "alert", "say": "...", "face": "worried"}` | 1 | No | Buzzer, message and face. The buzzer does not work yet. |
| `pc/alert` | Python → dashboard | `{"type": "co2_high", "value": 1650, "msg": "CO₂ 1650 ppm: open a window now"}` | 1 | No | Pop-up on the dashboard |

`body/sensors` also carries `ir`, `edge` and `ir_cal` for the table-edge sensor, which does not work yet.

## Why these settings

- **Readings use QoS 0 without retain.** A new reading comes every second, so a lost one is replaced at once. An old value must not look like a new one.
- **Status uses QoS 1 with retain and a last will.** The broker announces `offline` when a board disappears, and a dashboard that opens later sees the last state at once.
- **Commands use QoS 1 without retain.** A command has to arrive, but a retained one would run again after every reconnect.

## Two brokers

The boards and the Python program use Mosquitto on the PC (TCP 1883). Node-RED subscribes to
`D1478289/aita/esp32/deskmate/#` and copies every message to the course broker
(`mqtt.clearsky.idv.tw`, TLS 8883), because that broker accepts one client ID per student.

## When something fails

| Problem | What DeskMate does |
|---|---|
| Wi-Fi is missing | The body tries for 20 s, then opens its own `DeskMate` Wi-Fi, and the head joins it. |
| Broker unreachable (boards) | They keep running and try the broker again every 30 s. |
| Broker unreachable (PC) | `connect_with_backoff()` retries with a doubling delay, then the menu runs offline. |
| A sensor returns `None` | It is sent as `null`, and the reminder rules skip it. |
| SCD41 silent for 8 s | The body restarts the measurement and stops sending the old value. |
| Broken JSON | The message is skipped. |
