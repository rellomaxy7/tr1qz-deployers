"""Animated banners, drawn at runtime so they always carry the chosen bot name."""
import io
import math
import random
from functools import lru_cache

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H, FRAMES = 640, 220, 20
LOOKS = {  # kind: subtitle
    "home": "Your cloud. Your rules.",
    "online": "All systems online",
    "deploy": "Launching your server...",
    "success": "Server is LIVE!",
    "start": "Starting your server...",
    "stopping": "Stopping your server...",
    "stopped": "Server STOPPED",
    "reboot": "Rebooting...",
    "install": "Installing...",
    "snapshot": "Working on your snapshot...",
    "expiring": "Your server expires soon",
    "suspended": "Server SUSPENDED",
    "deleted": "Server deleted",
    "failed": "Something went wrong",
    "renewed": "Subscription renewed!",
    "transfer": "Transferring ownership...",
}
MOVING = {"online", "deploy", "start", "stopping", "reboot", "install", "snapshot", "transfer"}  # sliding progress bar
QUIET = {"stopped", "suspended", "deleted", "failed"}  # slow particles, dim bar


def scale(colour, factor):
    return tuple(min(255, int(v * factor)) for v in colour)


def mix(a, b, part):
    return tuple(int(x + (y - x) * part) for x, y in zip(a, b))


def palette(hex_colour):
    """Three background shades and the two ends of the name's shine."""
    base = tuple(int(hex_colour[k:k + 2], 16) for k in (0, 2, 4))
    if max(base) < 70:  # black and near-black need grey so the name stays readable
        return [(60, 60, 64), (40, 40, 44), (80, 80, 86)], (120, 120, 128), (235, 235, 240)
    glow = scale(base, min(1, 165 / max(base)))  # bright themes must not wash out the text
    return ([glow, scale(glow, .72), scale(glow, 1.15)], scale(base, 1.08),
            mix(scale(base, 1.65), (255, 255, 255), .2))


def shine(shift, low, high):
    """A light-to-dark wave that moves across the name."""
    strip = Image.new("RGB", (W, 1))
    waves = [(1 + math.cos(2 * math.pi * (x / W - shift))) / 2 for x in range(W)]
    strip.putdata([mix(low, high, v) for v in waves])
    return strip.resize((W, H))


def glows(t, colours):
    small = Image.new("RGB", (80, 28), scale(colours[0], .05))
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


@lru_cache(maxsize=1)
def vignette():
    """A soft dark frame, drawn once and reused on every banner."""
    mask = Image.new("L", (W, H), 0)
    draw = ImageDraw.Draw(mask)
    draw.rectangle((0, 0, W, H), fill=80)
    draw.rounded_rectangle((10, 10, W - 10, H - 10), 22, fill=0)
    return mask.filter(ImageFilter.GaussianBlur(14))


def badge(frame, low, high):
    """A small "V5" tag in the bottom-right corner."""
    draw = ImageDraw.Draw(frame)
    text = "V5"
    font = ImageFont.load_default(18)
    w = draw.textlength(text, font=font) + 16
    draw.rounded_rectangle((W - w - 12, H - 30, W - 12, H - 10), 8, fill=scale(low, .5))
    draw.text((W - w / 2 - 12, H - 20), text, font=font, fill=high, anchor="mm")


@lru_cache(maxsize=96)
def banner(brand, kind, colour="8B0000"):
    subtitle = LOOKS[kind]
    colours, low, high = palette(colour)
    rng = random.Random(4)
    dots = [(rng.randrange(W), rng.randrange(H), rng.choice([1, 2, 3]), rng.choice(colours)) for _ in range(44)]
    frames = []
    for i in range(FRAMES):
        t = i / FRAMES
        frame = glows(t, colours)
        draw = ImageDraw.Draw(frame)
        for x, y, r, c in dots:
            speed = 1 if r < 3 or kind in QUIET else 2
            up = (y - t * H * speed * (-1 if kind in QUIET else 1)) % H  # quiet banners sink
            draw.ellipse((x - r, up - r, x + r, up + r), fill=c)
        mask = Image.new("L", (W, H))
        ink = ImageDraw.Draw(mask)
        font = fit(ink, brand, 52)
        for dx in (0, 1):  # drawn twice for a bolder face
            ink.text((W / 2 + dx, 88), brand, font=font, fill=255, anchor="mm")
        shadow = ImageChops.offset(mask, 3, 4)
        frame.paste((0, 0, 0), mask=shadow)
        frame.paste(shine(t, low, high), mask=mask)
        draw.text((W / 2, 140), subtitle, font=ImageFont.load_default(24), fill=(235, 230, 230), anchor="mm")
        if kind in MOVING:
            draw.rounded_rectangle((120, 172, 520, 188), 8, fill=scale(colours[0], .25))
            step = 1 - t if kind == "stopping" else t
            x = 120 + (step * 480) - 80
            draw.rounded_rectangle((max(120, x), 172, max(128, min(520, x + 90)), 188), 8, fill=low)
        else:
            pulse = .45 + .2 * math.sin(2 * math.pi * t) if kind in QUIET else [1, .75, 1.15][i // 4 % 3]
            draw.rounded_rectangle((170, 174, 470, 180), 3, fill=scale(low, pulse))
        if kind in ("success", "renewed"):
            for n in range(40):
                x, y = (n * 97) % W, ((n * 53) + t * H * 2) % H
                draw.rectangle((x, y, x + 6, y + 10), fill=colours[n % 3] if n % 4 else low)
        frame.paste((0, 0, 0), mask=vignette())
        badge(frame, low, high)
        frames.append(frame.quantize(96, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE))
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=85, loop=0, optimize=True)
    return out.getvalue()


def avatar(brand, colour):
    """A square profile picture in the theme colour, with the name's first letter."""
    colours, low, high = palette(colour)
    img = Image.new("RGB", (512, 512), scale(colours[0], .15))
    draw = ImageDraw.Draw(img)
    draw.ellipse((40, 40, 472, 472), outline=low, width=22)
    draw.text((256, 256), brand[:1].upper(), font=ImageFont.load_default(260), fill=high, anchor="mm")
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()
