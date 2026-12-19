"""Voice faces: say a feeling word near the head's mic and the body's OLED shows that face.

Listens to the head board's /audio stream (raw 16 kHz 16-bit mono PCM), recognises a short list of
Mandarin words offline with Vosk, and publishes {"face": ...} to the body over MQTT. The last word
heard also goes to pc/voice for the dashboard.

Run:   uv run python src/voice_faces.py
Needs: the Vosk small Chinese model unpacked at %USERPROFILE%/deskmate_models/vosk-model-small-cn-0.22
       (or set VOSK_MODEL), and the local Mosquitto broker on this PC.
"""
import json
import os
import time
import urllib.request

import paho.mqtt.client as mqtt
from vosk import KaldiRecognizer, Model, SetLogLevel

ROOT = "D1478289/aita/esp32/deskmate/"
BROKER = os.environ.get("DESKMATE_BROKER", "127.0.0.1")
MODEL_DIR = os.environ.get(
    "VOSK_MODEL", os.path.join(os.path.expanduser("~"), "deskmate_models", "vosk-model-small-cn-0.22"))

# The model only knows simplified characters, so match on those and show the traditional word.
WORDS = {  # simplified: (traditional, face name on the body)
    "微笑": ("微笑", "happy"),
    "难过": ("難過", "sad"),
    "担心": ("擔心", "worried"),
    "生气": ("生氣", "angry"),
    "好奇": ("好奇", "curious"),
    "搞笑": ("搞笑", "silly"),
    "讨厌": ("討厭", "disgusted"),
    "害怕": ("害怕", "scared"),
    "紧张": ("緊張", "nervous"),
    "舒服": ("舒服", "relaxed"),
    "害羞": ("害羞", "shy"),
}
MIN_CONF = 0.6  # ignore weak matches, so background talk doesn't flip the face


def match(result):
    """Return the first known word in a Vosk result (JSON string) that is confident enough, or None."""
    for w in json.loads(result).get("result", []):
        if w["word"] in WORDS and w.get("conf", 1.0) >= MIN_CONF:
            return w["word"]
    return None


def main():
    SetLogLevel(-1)
    model = Model(MODEL_DIR)
    grammar = json.dumps(list(WORDS) + ["[unk]"], ensure_ascii=False)  # ensure_ascii=False: Vosk needs raw UTF-8

    head = {"ip": None}
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="D1478289-deskmate-voice")
    client.on_message = lambda c, u, m: head.update(ip=m.payload.decode().strip() or None)
    client.on_connect = lambda c, u, f, rc, p: c.subscribe(ROOT + "head/ip")  # retained, arrives at once
    client.connect_async(BROKER, 1883)
    client.loop_start()

    while True:
        if not head["ip"]:
            time.sleep(1)
            continue
        url = "http://%s/audio" % head["ip"]
        try:
            rec = KaldiRecognizer(model, 16000, grammar)
            rec.SetWords(True)
            with urllib.request.urlopen(url, timeout=10) as stream:
                print("listening on", url, flush=True)
                while True:
                    chunk = stream.read(3200)  # 0.1 s of audio
                    if not chunk:
                        break
                    if rec.AcceptWaveform(chunk):
                        word = match(rec.Result())
                        if word:
                            trad, face = WORDS[word]
                            print("heard", trad, "->", face, flush=True)
                            client.publish(ROOT + "body/cmd", json.dumps({"face": face}))
                            client.publish(ROOT + "pc/voice", json.dumps(
                                {"word": trad, "face": face}, ensure_ascii=False), retain=True)
        except OSError as e:
            print("audio stream lost:", e, flush=True)
        time.sleep(2)


if __name__ == "__main__":
    main()
