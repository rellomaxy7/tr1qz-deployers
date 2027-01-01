"""Animated emoji pack, drawn here and uploaded as the bot's own application emojis.

Application emojis belong to the bot, work in DMs and need no Nitro. If Discord refuses
an upload, that emoji simply falls back to a normal one.
"""
import asyncio
import io
import logging
import math

from PIL import Image, ImageChops, ImageDraw, ImageFilter

log = logging.getLogger("deployer.emojis")
background = None  # kept so the upload task is not garbage collected
SIZE, FRAMES = 128, 16
SCALE = 4  # drawn large, then shrunk, for smooth edges
PREFIX = "z2_"  # bump when the artwork changes, so old uploads are replaced
RED, GOLD, GREEN, BLUE, WHITE = (229, 9, 20), (255, 196, 46), (32, 214, 91), (64, 140, 255), (245, 245, 250)
DARK = (38, 40, 52)
ORANGE, ICE, BROWN, PINK = (255, 130, 30), (140, 225, 255), (140, 90, 50), (255, 110, 150)
FALLBACK = {
    "loading": "⏳", "online": "🟢", "offline": "🔴", "rocket": "🚀", "spark": "✨", "coin": "🪙",
    "shield": "🛡️", "check": "✅", "warn": "⚠️", "server": "🖥️", "fire": "🔥", "crown": "👑",
    "gift": "🎁", "heart": "❤️", "bolt": "⚡", "backup": "💾",
}
CORE = tuple(FALLBACK)  # the menus use these, so they upload first
FALLBACK.update({
    "star": "⭐", "diamond": "💎", "bell": "🔔", "cloud": "☁️", "lock": "🔒", "key": "🔑", "globe": "🌍",
    "signal": "📶", "clock": "🕒", "trophy": "🏆", "sun": "☀️", "moon": "🌙", "snow": "❄️", "drop": "💧",
    "leaf": "🍃", "tree": "🎄", "music": "🎵", "mail": "✉️", "gear": "⚙️", "pin": "📍", "flag": "🚩",
    "ban": "⛔", "question": "❓", "alert": "❗", "play": "▶️", "pause": "⏸️", "trash": "🗑️", "eye": "👁️",
    "plus": "➕", "bulb": "💡",
})
loaded: dict = {}  # name -> discord.Emoji

NAMES = list(FALLBACK)


def e(name):
    """Text form of an emoji, for message bodies."""
    return str(loaded.get(name, FALLBACK[name]))


def button(name):
    """Form usable as a button emoji."""
    return loaded.get(name, FALLBACK[name])


def _wave(t):
    return (1 + math.sin(2 * math.pi * t)) / 2


def _star(d, cx, cy, r, colour, points=4, inner=.35, turn=0.0):
    xy = []
    for k in range(points * 2):
        a = turn + math.pi * k / points - math.pi / 2
        rr = r if k % 2 == 0 else r * inner
        xy.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    d.polygon(xy, fill=colour)


def _draw(name, d, t):
    w = _wave(t)
    if name == "loading":
        for k in range(8):
            a = 2 * math.pi * k / 8
            age = (t * 8 - k) % 8
            r = 13 - age
            x, y = 64 + 44 * math.cos(a), 64 + 44 * math.sin(a)
            d.ellipse((x - r, y - r, x + r, y + r), fill=WHITE)
    elif name in ("online", "offline"):
        colour = GREEN if name == "online" else RED
        ring = 30 + 30 * t
        d.ellipse((64 - ring, 64 - ring, 64 + ring, 64 + ring), outline=colour, width=max(1, int(8 * (1 - t))))
        d.ellipse((34, 34, 94, 94), fill=colour)
    elif name == "rocket":
        y = int(8 * math.sin(2 * math.pi * t))
        flame = 18 + 14 * _wave(t * 3)
        d.polygon([(50, 88 + y), (78, 88 + y), (64, 92 + y + flame)], fill=GOLD)
        d.polygon([(44, 70 + y), (24, 96 + y), (50, 88 + y)], fill=RED)
        d.polygon([(84, 70 + y), (104, 96 + y), (78, 88 + y)], fill=RED)
        d.ellipse((44, 10 + y, 84, 96 + y), fill=WHITE)
        d.ellipse((53, 34 + y, 75, 56 + y), fill=BLUE)
    elif name == "spark":
        _star(d, 56, 70, 30 + 22 * w, GOLD)
        _star(d, 100, 30, 10 + 16 * (1 - w), WHITE)
    elif name == "coin":
        half = max(5, abs(math.cos(math.pi * t)) * 50)
        d.ellipse((64 - half, 14, 64 + half, 114), fill=GOLD)
        d.ellipse((64 - half * .62, 33, 64 + half * .62, 95), outline=(176, 124, 0), width=7)
    elif name == "shield":
        grow = int(6 * w)
        d.polygon([(64, 10 - grow), (110 + grow, 30), (100, 88), (64, 118 + grow), (28, 88), (18 - grow, 30)], fill=BLUE)
        d.line([(42, 64), (58, 80), (88, 46)], fill=WHITE, width=12, joint="curve")
    elif name == "check":
        d.ellipse((12, 12, 116, 116), fill=GREEN)
        p = min(1, t * 1.8)
        path = [(36, 66)]
        if p < .4:
            path.append((36 + 20 * p / .4, 66 + 20 * p / .4))
        else:
            q = (p - .4) / .6
            path += [(56, 86), (56 + 40 * q, 86 - 42 * q)]
        d.line(path, fill=WHITE, width=13, joint="curve")
    elif name == "warn":
        colour = GOLD if t < .5 else (255, 140, 0)
        d.polygon([(64, 10), (120, 112), (8, 112)], fill=colour)
        d.rectangle((58, 44, 70, 80), fill=DARK)
        d.ellipse((57, 88, 71, 102), fill=DARK)
    elif name == "server":
        for row, top in enumerate((14, 50, 86)):
            d.rounded_rectangle((14, top, 114, top + 30), 8, fill=DARK, outline=WHITE, width=3)
            for k in range(3):
                on = (int(t * 8) + row + k * 2) % 4 < 2
                d.ellipse((26 + k * 18, top + 10, 36 + k * 18, top + 20), fill=GREEN if on else (80, 84, 100))
    elif name == "fire":
        s = math.sin(2 * math.pi * t) * 9
        d.polygon([(64 + s, 6), (98, 56), (104, 88), (64, 120), (24, 88), (32, 50), (48, 62)], fill=RED)
        d.polygon([(64 - s, 52), (86, 90), (64, 116), (42, 90)], fill=GOLD)
    elif name == "crown":
        d.polygon([(14, 38), (42, 66), (64, 22), (86, 66), (114, 38), (102, 100), (26, 100)], fill=GOLD)
        d.rectangle((26, 104, 102, 116), fill=GOLD)
        _star(d, 20 + 88 * t, 30, 8 + 10 * w, WHITE)
    elif name == "gift":
        lift = int(12 * w)
        d.rectangle((24, 62, 104, 116), fill=RED)
        d.rectangle((18, 46 - lift, 110, 64 - lift), fill=RED)
        d.rectangle((58, 46 - lift, 70, 116), fill=GOLD)
        d.ellipse((36, 24 - lift, 64, 48 - lift), outline=GOLD, width=8)
        d.ellipse((64, 24 - lift, 92, 48 - lift), outline=GOLD, width=8)
    elif name == "heart":
        s = 1 + .14 * _wave(t * 2)
        pts = [(64 + s * 3.4 * 16 * math.sin(a) ** 3,
                62 - s * 3.4 * (13 * math.cos(a) - 5 * math.cos(2 * a) - 2 * math.cos(3 * a) - math.cos(4 * a)))
               for a in (2 * math.pi * k / 60 for k in range(60))]
        d.polygon(pts, fill=RED)
    elif name == "bolt":
        colour = GOLD if int(t * 8) % 4 else WHITE
        d.polygon([(74, 6), (26, 72), (58, 72), (48, 122), (104, 50), (70, 50)], fill=colour)
    elif name == "backup":
        d.rounded_rectangle((16, 16, 112, 112), 12, fill=BLUE)
        d.rectangle((38, 16, 90, 48), fill=WHITE)
        y = 58 + 20 * t
        d.rectangle((56, y, 72, y + 18), fill=WHITE)
        d.polygon([(44, y + 18), (84, y + 18), (64, y + 38)], fill=WHITE)
    elif name == "star":
        _star(d, 64, 66, 48 + 12 * w, GOLD, points=5, inner=.45)
    elif name == "diamond":
        d.polygon([(34, 22), (94, 22), (118, 52), (64, 116), (10, 52)], fill=ICE)
        d.line([(10, 52), (118, 52)], fill=WHITE, width=5)
        _star(d, 30 + 68 * t, 38, 6 + 12 * w, WHITE)
    elif name == "bell":
        s = int(12 * math.sin(2 * math.pi * t))
        d.pieslice((30, 20, 98, 100), 180, 360, fill=GOLD)
        d.polygon([(30, 60), (98, 60), (110 + s // 3, 96), (18 + s // 3, 96)], fill=GOLD)
        d.ellipse((52 + s, 96, 76 + s, 118), fill=GOLD)
        d.ellipse((55, 10, 73, 28), fill=GOLD)
    elif name == "cloud":
        x = int(7 * math.sin(2 * math.pi * t))
        for box in ((14, 52, 66, 100), (38, 26, 94, 86), (68, 52, 114, 100)):
            d.ellipse((box[0] + x, box[1], box[2] + x, box[3]), fill=WHITE)
        d.rectangle((40 + x, 72, 92 + x, 100), fill=WHITE)
    elif name == "lock":
        lift = int(10 * w)
        d.arc((38, 14 - lift, 90, 74 - lift), 180, 360, fill=WHITE, width=11)
        d.line([(43, 44 - lift), (43, 60)], fill=WHITE, width=11)
        d.line([(85, 44 - lift), (85, 60)], fill=WHITE, width=11)
        d.rounded_rectangle((26, 56, 102, 116), 12, fill=GOLD)
        d.ellipse((56, 74, 72, 90), fill=DARK)
        d.rectangle((60, 84, 68, 102), fill=DARK)
    elif name == "key":
        s = int(8 * math.sin(2 * math.pi * t))
        d.ellipse((12, 40 + s, 62, 90 + s), outline=GOLD, width=13)
        d.line([(58, 65 + s), (116, 65 - s)], fill=GOLD, width=13)
        d.line([(98, 65 - s // 2), (98, 88 - s // 2)], fill=GOLD, width=11)
        d.line([(114, 65 - s), (114, 82 - s)], fill=GOLD, width=11)
    elif name == "globe":
        d.ellipse((12, 12, 116, 116), fill=BLUE)
        for k in range(3):
            half = abs(math.cos(math.pi * (t + k / 3))) * 52
            d.ellipse((64 - half, 12, 64 + half, 116), outline=WHITE, width=4)
        d.line([(12, 64), (116, 64)], fill=WHITE, width=4)
    elif name == "signal":
        for k in range(4):
            h = 24 + 80 * _wave(t - k / 6)
            d.rounded_rectangle((16 + k * 26, 112 - h, 34 + k * 26, 112), 6, fill=GREEN)
    elif name == "clock":
        d.ellipse((10, 10, 118, 118), fill=BLUE)
        d.ellipse((22, 22, 106, 106), fill=WHITE)
        a = 2 * math.pi * t - math.pi / 2
        d.line([(64, 64), (64 + 36 * math.cos(a), 64 + 36 * math.sin(a))], fill=DARK, width=8)
        d.line([(64, 64), (88, 64)], fill=RED, width=8)
    elif name == "trophy":
        d.pieslice((30, -34, 98, 78), 0, 180, fill=GOLD)
        d.arc((10, 22, 46, 60), 60, 280, fill=GOLD, width=9)
        d.arc((82, 22, 118, 60), 260, 120, fill=GOLD, width=9)
        d.rectangle((58, 76, 70, 100), fill=GOLD)
        d.rectangle((38, 100, 90, 116), fill=GOLD)
        _star(d, 50 + 30 * t, 34, 5 + 13 * w, WHITE)
    elif name == "sun":
        for k in range(8):
            a = 2 * math.pi * (k + t) / 8
            d.line([(64 + 40 * math.cos(a), 64 + 40 * math.sin(a)), (64 + 58 * math.cos(a), 64 + 58 * math.sin(a))], fill=ORANGE, width=11)
        d.ellipse((32, 32, 96, 96), fill=GOLD)
    elif name == "moon":
        d.ellipse((18, 18, 110, 110), fill=GOLD)
        d.ellipse((46, 2, 126, 86), fill=(0, 0, 0, 0))
        _star(d, 92, 34, 6 + 14 * w, WHITE)
    elif name == "snow":
        for k in range(6):
            a = math.pi * k / 3 + t * math.pi / 3
            tip = (64 + 54 * math.cos(a), 64 + 54 * math.sin(a))
            d.line([(64, 64), tip], fill=ICE, width=10)
            d.ellipse((tip[0] - 8, tip[1] - 8, tip[0] + 8, tip[1] + 8), fill=ICE)
        d.ellipse((50, 50, 78, 78), fill=WHITE)
    elif name == "drop":
        y = int(8 * w)
        d.polygon([(64, 6 + y), (96, 68 + y), (32, 68 + y)], fill=BLUE)
        d.ellipse((29, 46 + y, 99, 116 + y), fill=BLUE)
    elif name == "leaf":
        s_ = int(9 * math.sin(2 * math.pi * t))
        d.polygon([(20, 108), (22, 54), (60 + s_, 20), (112 + s_, 14), (106, 70), (72, 104)], fill=GREEN)
        d.line([(16, 114), (90 + s_, 36)], fill=(20, 120, 60), width=7)
    elif name == "tree":
        d.rectangle((54, 100, 74, 120), fill=BROWN)
        for top, half in ((18, 28), (40, 40), (64, 52)):
            d.polygon([(64, top), (64 + half, top + 40), (64 - half, top + 40)], fill=(25, 150, 75))
        for k, (x, y) in enumerate(((56, 50), (80, 72), (44, 90), (72, 96))):
            if (int(t * 8) + k) % 3:
                d.ellipse((x - 6, y - 6, x + 6, y + 6), fill=(RED, GOLD, BLUE, WHITE)[k])
        _star(d, 64, 16, 11 + 6 * w, GOLD, points=5, inner=.45)
    elif name == "music":
        y = int(8 * math.sin(2 * math.pi * t))
        d.line([(50, 92 + y), (50, 26 + y), (104, 16 - y), (104, 82 - y)], fill=PINK, width=11)
        d.ellipse((22, 78 + y, 56, 106 + y), fill=PINK)
        d.ellipse((76, 68 - y, 110, 96 - y), fill=PINK)
    elif name == "mail":
        y = int(7 * math.sin(2 * math.pi * t))
        d.rounded_rectangle((12, 32 + y, 116, 104 + y), 10, fill=WHITE)
        d.line([(16, 38 + y), (64, 74 + y), (112, 38 + y)], fill=BLUE, width=9, joint="curve")
        d.ellipse((88, 16, 88 + 16 + 14 * w, 32 + 14 * w), fill=RED)
    elif name == "gear":
        for k in range(8):
            a = 2 * math.pi * k / 8 + t * math.pi / 4
            d.line([(64, 64), (64 + 55 * math.cos(a), 64 + 55 * math.sin(a))], fill=(165, 172, 190), width=20)
        d.ellipse((24, 24, 104, 104), fill=(165, 172, 190))
        d.ellipse((47, 47, 81, 81), fill=DARK)
    elif name == "pin":
        y = int(-12 * w)
        d.polygon([(34, 58 + y), (94, 58 + y), (64, 112 + y)], fill=RED)
        d.ellipse((28, 10 + y, 100, 82 + y), fill=RED)
        d.ellipse((50, 32 + y, 78, 60 + y), fill=WHITE)
        d.ellipse((42 - y, 112, 86 + y, 122), fill=DARK)
    elif name == "flag":
        wave = [10 * math.sin(2 * math.pi * (k / 4 - t)) for k in range(5)]
        d.polygon([(30 + k * 20, 20 + wave[k]) for k in range(5)] + [(30 + k * 20, 70 + wave[k]) for k in (4, 3, 2, 1, 0)], fill=RED)
        d.line([(28, 14), (28, 118)], fill=WHITE, width=9)
    elif name == "ban":
        g = int(6 * w)
        d.ellipse((14 - g, 14 - g, 114 + g, 114 + g), fill=RED)
        d.rounded_rectangle((32, 54, 96, 74), 5, fill=WHITE)
    elif name in ("question", "alert"):
        g = int(6 * w)
        d.ellipse((14 - g, 14 - g, 114 + g, 114 + g), fill=BLUE if name == "question" else RED)
        if name == "question":
            d.arc((44, 30, 84, 68), 180, 90, fill=WHITE, width=12)
            d.line([(64, 62), (64, 78)], fill=WHITE, width=12)
        else:
            d.rounded_rectangle((57, 30, 71, 78), 6, fill=WHITE)
        d.ellipse((56, 86, 72, 102), fill=WHITE)
    elif name in ("play", "pause"):
        g = int(6 * w)
        d.rounded_rectangle((14 - g, 14 - g, 114 + g, 114 + g), 26, fill=BLUE)
        if name == "play":
            d.polygon([(46, 34), (100, 64), (46, 94)], fill=WHITE)
        else:
            d.rounded_rectangle((40, 36, 56, 92), 5, fill=WHITE)
            d.rounded_rectangle((72, 36, 88, 92), 5, fill=WHITE)
    elif name == "trash":
        lift = int(14 * w)
        d.polygon([(30, 46), (98, 46), (90, 118), (38, 118)], fill=(165, 172, 190))
        d.rounded_rectangle((20, 28 - lift, 108, 42 - lift), 5, fill=(200, 205, 220))
        d.rectangle((50, 16 - lift, 78, 30 - lift), fill=(200, 205, 220))
        for x in (48, 64, 80):
            d.line([(x, 58), (x, 104)], fill=DARK, width=6)
    elif name == "eye":
        open_ = 6 if t > .85 else 38
        d.ellipse((8, 64 - open_, 120, 64 + open_), fill=WHITE)
        if open_ > 20:
            x = 14 * math.sin(2 * math.pi * t)
            d.ellipse((40 + x, 40, 88 + x, 88), fill=BLUE)
            d.ellipse((54 + x, 54, 74 + x, 74), fill=DARK)
    elif name == "plus":
        g = int(8 * w)
        d.rounded_rectangle((50, 14 - g, 78, 114 + g), 10, fill=GREEN)
        d.rounded_rectangle((14 - g, 50, 114 + g, 78), 10, fill=GREEN)
    elif name == "bulb":
        d.ellipse((30, 12, 98, 80), fill=GOLD if t < .75 else WHITE)
        d.polygon([(44, 68), (84, 68), (78, 92), (50, 92)], fill=GOLD if t < .75 else WHITE)
        d.rounded_rectangle((48, 94, 80, 118), 6, fill=(165, 172, 190))


class _Big:
    """ImageDraw that scales every coordinate, so designs stay written on a 128 grid."""

    def __init__(self, draw):
        self.draw = draw

    def __getattr__(self, shape):
        def paint(xy, *args, **kw):
            if isinstance(xy[0], (tuple, list)):
                xy = [(x * SCALE, y * SCALE) for x, y in xy]
            else:
                xy = [v * SCALE for v in xy]
            if shape == "rounded_rectangle":
                args = (args[0] * SCALE,)
            if "width" in kw:
                kw["width"] = int(kw["width"] * SCALE)
            getattr(self.draw, shape)(xy, *args, **kw)
        return paint


def _gloss(img):
    """Top light, bottom shade, a soft shine and a dark rim."""
    alpha = img.getchannel("A")
    ramp = Image.linear_gradient("L").resize(img.size)  # black at the top, white at the bottom
    rgb = img.convert("RGB")
    rgb = Image.composite(ImageChops.multiply(rgb, Image.new("RGB", img.size, (175, 165, 190))), rgb,
                          ramp.point(lambda v: max(0, v - 90) * 3 // 2))
    shine = Image.new("L", img.size, 0)
    ImageDraw.Draw(shine).ellipse((18 * SCALE, -30 * SCALE, 110 * SCALE, 56 * SCALE), fill=120)
    shine = ImageChops.multiply(shine.filter(ImageFilter.GaussianBlur(5 * SCALE)), alpha)
    rgb = Image.composite(Image.new("RGB", img.size, (255, 255, 255)), rgb, shine)
    rim = alpha.filter(ImageFilter.MaxFilter(2 * SCALE * 2 + 1))
    out = Image.new("RGBA", img.size, (28, 22, 36, 0))
    out.putalpha(rim)
    rgb.putalpha(alpha)
    out.alpha_composite(rgb)
    return out


def render(name):
    """One animated, transparent 128x128 GIF."""
    frames = []
    for n in range(FRAMES):
        img = Image.new("RGBA", (SIZE * SCALE, SIZE * SCALE), (0, 0, 0, 0))
        _draw(name, _Big(ImageDraw.Draw(img)), n / FRAMES)
        img = _gloss(img).resize((SIZE, SIZE), Image.LANCZOS)
        flat = img.convert("RGB").quantize(255, dither=Image.Dither.NONE)
        clear = img.getchannel("A").point(lambda a: 255 if a < 128 else 0)
        flat.paste(255, mask=clear)  # palette slot 255 is the transparent one
        frames.append(flat)
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=70, loop=0,
                   transparency=255, disposal=2)
    return out.getvalue()


async def _upload(bot, have, name):
    key = PREFIX + name
    try:
        loaded[name] = have.get(key) or await bot.create_application_emoji(
            name=key, image=await asyncio.to_thread(render, name))
    except Exception:
        log.warning("could not upload emoji %s", key, exc_info=True)


async def load(bot):
    """Upload what the menus need now; the rest of the pack follows in the background."""
    global background
    try:
        have = {x.name: x for x in await bot.fetch_application_emojis()}
    except Exception:
        log.warning("could not list application emojis; using normal emojis", exc_info=True)
        return
    for name in CORE:
        await _upload(bot, have, name)

    async def rest():
        for key, old in have.items():  # remove this bot's earlier "cd_" artwork
            if key.startswith("cd_"):
                try:
                    await old.delete()
                except Exception:
                    log.warning("could not delete old emoji %s", key, exc_info=True)
        for name in NAMES[len(CORE):]:  # discord.py waits out rate limits by itself
            await _upload(bot, have, name)
        log.info("emoji pack ready: %s/%s", len(loaded), len(NAMES))

    background = asyncio.create_task(rest())
