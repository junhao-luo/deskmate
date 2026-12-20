# Copy this file to wifi_config.py, fill in your own values, and upload it to both boards.
# wifi_config.py is in .gitignore, so your passwords never go to GitHub.
WIFI_SSID = "your-wifi-name"        # must be a 2.4 GHz network
WIFI_PASSWORD = "your-wifi-password"

# The boards talk to Mosquitto on the PC (ipconfig -> Wi-Fi IPv4 address).
BROKER_HOST = "192.168.x.x"
BROKER_PORT = 1883                  # 8883 switches the boards to TLS
BROKER_USER = None
BROKER_PASSWORD = None

# Course broker login. Only node-red/deploy.js reads it: Node-RED copies every
# DeskMate message to mqtt.clearsky.idv.tw, which accepts one client ID per student.
COURSE_BROKER_USER = "your-course-user"
COURSE_BROKER_PASSWORD = "your-course-password"

# Own Wi-Fi of the body board, used when WIFI_SSID can't be reached (no PC hotspot): the head joins it too
AP_SSID = "DeskMate"
AP_PASSWORD = "choose-8-or-more-chars"

