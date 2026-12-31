"""Animated banners, drawn at runtime so they always carry the chosen bot name."""
import colorsys
import io
import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFont

W, H, FRAMES = 640, 220, 20
LOOKS = {  # kind: (subtitle, glow colours)
    "home": ("Your cloud. Your rules.", [(0, 220, 255), (150, 80, 255), (255, 60, 170)]),
    "deploy": ("Launching your server...", [(255, 170, 0), (255, 60, 120), (120, 80, 255)]),
    "success": ("Server is LIVE!", [(0, 255, 160), (0, 190, 255), (140, 255, 80)]),
}


def rainbow(shift):
    strip = Image.new("RGB", (W, 1))
    strip.putdata([tuple(int(c * 255) for c in colorsys.hsv_to_rgb((x / W * .8 + shift) % 1, .55, 1))
                   for x in range(W)])
    return strip.resize((W, H))


def glows(t, colours):
    small = Image.new("RGB", (80, 28), (8, 9, 24))
    px = small.load()
    centres = [((t * (n + 1) * 80 + n * 27) % 120 - 20, 6 + 14 * ((n % 2) ^ (t > .5)), c)
               for n, c in enumerate(colours)]
    for x in range(80):
        for y in range(28):
            r, g, b = px[x, y]
            for cx, cy, c in centres:
                a = max(0, 1 - ((x - cx) ** 2 + (y - cy) ** 2 * 3) ** .5 / 34) ** 2 * .6
                r, g, b = r + (c[0] - r) * a, g + (c[1] - g) * a, b + (c[2] - b) * a
            px[x, y] = (int(r), int(g), int(b))
    return small.resize((W, H), Image.BICUBIC)


def fit(draw, text, size):
    while size > 16:
        font = ImageFont.load_default(size)
        if draw.textlength(text, font=font) <= W - 60:
            return font
        size -= 2
    return ImageFont.load_default(size)


@lru_cache(maxsize=8)
def banner(brand, kind):
    subtitle, colours = LOOKS[kind]
    rng = random.Random(4)
    dots = [(rng.randrange(W), rng.randrange(H), rng.choice([1, 2, 3]), rng.choice(colours)) for _ in range(44)]
    frames = []
    for i in range(FRAMES):
        t = i / FRAMES
        frame = glows(t, colours)
        draw = ImageDraw.Draw(frame)
        for x, y, r, c in dots:
            up = (y - t * H * (1 if r < 3 else 2)) % H
            draw.ellipse((x - r, up - r, x + r, up + r), fill=c)
        mask = Image.new("L", (W, H))
        ink = ImageDraw.Draw(mask)
        font = fit(ink, brand, 52)
        for dx in (0, 1):  # drawn twice for a bolder face
            ink.text((W / 2 + dx, 88), brand, font=font, fill=255, anchor="mm")
        shadow = ImageChops.offset(mask, 3, 4)
        frame.paste((4, 4, 14), mask=shadow)
        frame.paste(rainbow(t), mask=mask)
        draw.text((W / 2, 140), subtitle, font=ImageFont.load_default(24), fill=(245, 247, 255), anchor="mm")
        if kind == "deploy":
            draw.rounded_rectangle((120, 172, 520, 188), 8, fill=(20, 22, 48))
            x = 120 + (t * 480) - 80
            draw.rounded_rectangle((max(120, x), 172, max(128, min(520, x + 90)), 188), 8, fill=colours[0])
        else:
            draw.rounded_rectangle((170, 174, 470, 180), 3, fill=colours[i // 4 % len(colours)])
        if kind == "success":
            for n in range(40):
                x, y = (n * 97) % W, ((n * 53) + t * H * 2) % H
                draw.rectangle((x, y, x + 6, y + 10), fill=colours[n % 3] if n % 4 else (255, 215, 60))
        frames.append(frame.quantize(96, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=85, loop=0, optimize=True)
    return out.getvalue()
