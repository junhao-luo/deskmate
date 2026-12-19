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
# Keys are grammar phrases: words from the model's vocabulary, space-separated. Long phrases match on
# their key part, so 「大便大不出來」 only needs 「大不出來」 to be heard.
WORDS = {  # simplified phrase: (traditional text to show, face name on the body)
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
    "大 不 出来": ("大便大不出來", "straining"),
    "迟到": ("上課快遲到", "panic"),
    "狗屎": ("踩到狗屎", "grossed_out"),
    "五万": ("亂花五萬塊", "broke"),
    "喜欢 的 人": ("看到喜歡的人", "in_love"),
    "臭味": ("聞到臭味", "stinky"),
}
# Other words from the phrases. They trigger nothing, but give the recogniser somewhere to put
# sounds like 「看到」 or 「聞到」, which it otherwise forced into 「遲到」.
DECOYS = ["我", "觉得", "老师", "了", "到", "看到", "闻到", "走", "在", "路上", "上课", "快", "大便", "小心", "百货公司", "乱", "花", "块"]
MIN_CONF = 0.6  # ignore weak matches, so background talk doesn't flip the face


def match(result):
    """Return the WORDS key heard most confidently in a Vosk result (JSON string), or None.

    A key's words must come in a row, each at least MIN_CONF sure. When several keys are heard,
    the surest wins (「我覺得討厭」 can also produce a shaky 「好奇」 from 「覺得」).
    """
    heard = [(w["word"], w.get("conf", 1.0)) for w in json.loads(result).get("result", [])]
    best, best_conf = None, MIN_CONF
    for key in WORDS:
        toks = key.split()
        for i in range(len(heard) - len(toks) + 1):
            if [w for w, _ in heard[i:i + len(toks)]] == toks:
                conf = min(c for _, c in heard[i:i + len(toks)])
                if conf >= best_conf:
                    best, best_conf = key, conf
    return best


def main():
    SetLogLevel(-1)
    model = Model(MODEL_DIR)
    grammar = json.dumps(list(WORDS) + DECOYS + ["[unk]"], ensure_ascii=False)  # ensure_ascii=False: Vosk needs raw UTF-8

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
                        res = rec.Result()
                        if json.loads(res).get("text", "").replace("[unk]", "").strip():
                            print("text:", json.loads(res)["text"], flush=True)  # what it heard, for debugging
                        word = match(res)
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
