# DeskMate faces on the SSD1306 OLED (128x64), drawn by the head board.
# init(oled) once, then draw_face("sleepy", "text") or draw_say("Drink\nsome\nwater~").
import framebuf

oled = None
face_name = "happy"
last = ("sleepy", "starting")  # redrawn when the screen comes back


def init(display):
    global oled
    oled = display


# Each face = (eyes, brows, mouth). Eye centres are x 40 and 88, y 22; the mouth sits around y 44.
# ellipse quadrant masks: 0b0011 = top half, 0b1100 = bottom half.
FACES = {
    "happy":     ("round", None, "smile"),
    "sleepy":    ("closed", None, "flat"),
    "sad":       ("round", "sad", "frown"),
    "worried":   ("tall", "sad", "wavy"),
    "angry":     ("round", "angry", "frown"),
    "curious":   ("curious", "raised", "o"),
    "silly":     ("wink", None, "tongue"),
    "disgusted": ("squint", "angry", "wavy"),
    "scared":    ("pupils", "sad", "big_o"),
    "nervous":   ("round", "sad", "teeth"),
    "relaxed":   ("arcs", None, "smile"),
    "shy":       ("away", None, "small_smile"),
    "straining": ("squeeze", "angry", "teeth"),
    "panic":     ("pupils", "sad", "big_o"),
    "grossed_out": ("pupils", "angry", "wavy"),
    "broke":     ("dollar", "sad", "frown"),
    "in_love":   ("hearts", None, "smile"),
    "stinky":    ("squint", "angry", "wavy"),
}


def _big_char(o, ch, x, y, s):
    """Draw one 8x8 font character scaled up s times, top-left at (x, y)."""
    fb = framebuf.FrameBuffer(bytearray(8), 8, 8, framebuf.MONO_HLSB)
    fb.text(ch, 0, 0, 1)
    for yy in range(8):
        for xx in range(8):
            if fb.pixel(xx, yy):
                o.fill_rect(x + xx * s, y + yy * s, s, s, 1)


def _sweat(o, x, y):
    o.ellipse(x, y, 3, 5, 1, True)


def _blush(o):
    for x in (26, 74):
        for dx in (0, 6, 12):
            o.line(x + dx, 40, x + dx + 4, 35, 1)


def _eyes(o, kind):
    for x in (40, 88):
        if kind == "closed":
            o.fill_rect(x - 10, 22, 20, 3, 1)
        elif kind == "tall":
            o.ellipse(x, 22, 9, 13, 1, True)
        elif kind == "squint":  # eyes half shut
            o.ellipse(x, 24, 10, 5, 1, True, 0b1100)
        elif kind == "pupils":  # wide open, small pupils
            o.ellipse(x, 22, 11, 12, 1)
            o.fill_rect(x - 2, 20, 4, 4, 1)
        elif kind == "arcs":  # content, eyes closed upward ^ ^
            o.ellipse(x, 26, 10, 7, 1, False, 0b0011)
        elif kind == "wink" and x == 88:
            o.line(78, 22, 98, 22, 1)
            o.line(78, 22, 90, 16, 1)
        elif kind == "squeeze":  # squeezed shut: > <
            d = 8 if x == 40 else -8
            o.line(x - d, 14, x + d, 22, 1)
            o.line(x + d, 22, x - d, 30, 1)
        elif kind == "dollar":
            _big_char(o, "$", x - 8, 12, 2)
        elif kind == "hearts":
            o.ellipse(x - 5, 18, 5, 5, 1, True)
            o.ellipse(x + 5, 18, 5, 5, 1, True)
            for i in range(10):
                o.hline(x - 10 + i, 20 + i, 21 - 2 * i, 1)
        elif kind == "away":  # small eyes glancing down and to the side
            o.ellipse(x - 5, 25, 6, 7, 1, True)
        elif kind == "curious" and x == 88:
            o.ellipse(x, 22, 6, 7, 1, True)  # one eye smaller
        else:
            o.ellipse(x, 22, 9, 11, 1, True)


def _brows(o, kind):
    if kind == "sad":  # inner ends up
        o.line(28, 8, 48, 4, 1)
        o.line(80, 4, 100, 8, 1)
    elif kind == "angry":  # inner ends down
        o.line(28, 3, 48, 9, 1)
        o.line(80, 9, 100, 3, 1)
    elif kind == "raised":  # one brow up
        o.line(30, 7, 50, 7, 1)
        o.line(78, 2, 98, 5, 1)


def _mouth(o, kind):
    if kind == "smile":
        o.ellipse(64, 40, 16, 8, 1, True, 0b1100)
    elif kind == "frown":
        o.ellipse(64, 50, 16, 8, 1, True, 0b0011)
    elif kind == "small_smile":
        o.ellipse(64, 42, 8, 4, 1, True, 0b1100)
    elif kind == "o":
        o.ellipse(64, 46, 4, 4, 1)
    elif kind == "big_o":
        o.ellipse(64, 46, 7, 8, 1, True)
    elif kind == "tongue":
        o.ellipse(64, 40, 16, 8, 1, True, 0b1100)
        o.ellipse(70, 49, 5, 5, 1, False, 0b1100)
    elif kind == "teeth":  # clenched grin
        o.rect(48, 40, 32, 10, 1)
        o.hline(48, 45, 32, 1)
        for x in range(54, 80, 6):
            o.vline(x, 40, 10, 1)
    elif kind == "wavy":
        for i in range(8):
            x = 48 + i * 4
            o.line(x, 44 + (i % 2) * 4, x + 4, 44 + ((i + 1) % 2) * 4, 1)
    else:
        o.fill_rect(54, 42, 20, 3, 1)


def draw_face(name, line=""):
    """Draw a face from FACES (unknown names fall back to happy) plus an optional text line."""
    global face_name, last
    if name not in FACES:
        name = "happy"
    face_name = name
    last = (name, line)
    if not oled:
        return
    o = oled
    o.fill(0)
    eyes, brows, mouth = FACES[name]
    _eyes(o, eyes)
    _brows(o, brows)
    _mouth(o, mouth)
    if name in ("shy", "in_love", "straining"):  # blush marks (a red face, in one colour)
        _blush(o)
    if name in ("nervous", "straining", "panic"):  # sweat drop
        _sweat(o, 112, 14)
    if name in ("straining", "panic"):
        _sweat(o, 16, 14)
        _sweat(o, 118, 32)
    if name == "broke":  # tears
        for x in (36, 44, 84, 92):
            o.vline(x, 32, 8, 1)
    if name == "grossed_out":  # shock marks
        _big_char(o, "!", 108, 4, 2)
    if name == "stinky":  # wrinkled nose and stink lines
        o.line(60, 30, 64, 27, 1)
        o.line(64, 27, 68, 30, 1)
        for x in (108, 116):
            for i in range(5):
                o.line(x + (i % 2) * 3, 34 - i * 6, x + ((i + 1) % 2) * 3, 28 - i * 6, 1)
    o.text(line[:16], 0, 56)
    try:
        o.show()
    except OSError as e:
        print("OLED write failed:", e)
        init(None)  # screen gone (loose wire, slow power-up): oled_task finds it again


def draw_say(text):
    """Show a short message in double-size letters, up to 3 lines of 8 characters ("\\n" splits lines), centred."""
    if not oled:
        return
    lines = text.split("\n")[:3]
    oled.fill(0)
    oled.rect(0, 0, 128, 64, 1)
    y = (64 - 18 * len(lines)) // 2 + 1
    for line in lines:
        line = line[:8]
        x = (128 - 16 * len(line)) // 2
        for ch in line:
            _big_char(oled, ch, x, y, 2)
            x += 16
        y += 18
    try:
        oled.show()
    except OSError as e:
        print("OLED write failed:", e)
        init(None)  # screen gone (loose wire, slow power-up): oled_task finds it again
