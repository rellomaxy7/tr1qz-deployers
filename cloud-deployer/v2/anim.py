"""Turns every unicode emoji the bot shows into an animated application emoji.

The GIFs are made from the Noto Color Emoji font and uploaded in the background.
Until an upload succeeds (or if it fails), the normal emoji is shown.
"""
import asyncio
import io
import logging
import math
import re
from pathlib import Path

import discord
from PIL import Image, ImageDraw, ImageFont

try:
    import emojis  # V5 has its own hand-drawn pack, which takes priority
except ImportError:
    emojis = None

log = logging.getLogger("deployer.anim")
FONT = "/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf"
PREFIX = "a1_"  # bump when the motion changes, so new files are uploaded
FRAMES = 16
ONE = "(?:[\U0001F300-\U0001FAFF\u2300-\u23FF\u25B6\u25C0\u2600-\u27BF\u2B00-\u2BFF]\uFE0F?)"
EMOJI = re.compile(f"{ONE}(?:\u200D{ONE})*")
CODE = re.compile(r"(```.*?```|`[^`\n]*`)", re.S)  # Discord shows no custom emoji inside code
SPIN = "🔁🔄♻⚙⏳🌐🎲"
SHAKE = "🔨🗑🆘📣📢🚧💥⚠❌"
BOUNCE = "⬆📥📦🚀🚪◀▶🤝🎁"
made: dict = {}  # emoji without U+FE0F -> discord.Emoji
task = None


def key(char):
    return char.replace("\uFE0F", "")


def found():
    """Every emoji written in this edition's source files."""
    chars = {}
    for path in Path(__file__).parent.glob("*.py"):
        if path.name not in ("anim.py", "emojis.py") and not path.name.startswith("test"):
            for match in EMOJI.findall(path.read_text(encoding="utf-8")):
                chars.setdefault(key(match), match)
    return chars


def render(char):
    """One animated, transparent 128x128 GIF of an emoji."""
    font = ImageFont.truetype(FONT, 109)  # the only size this font has
    canvas = Image.new("RGBA", (300, 200))
    ImageDraw.Draw(canvas).text((10, 10), char, font=font, embedded_color=True)
    glyph = canvas.crop(canvas.getbbox())
    glyph.thumbnail((104, 104), Image.LANCZOS)
    first, frames = key(char)[0], []
    for n in range(FRAMES):
        t = n / FRAMES
        wave = math.sin(2 * math.pi * t)
        art, x, y = glyph, 0, 0
        if first in SPIN:
            art = glyph.rotate(-360 * t, Image.BICUBIC, expand=False)
        elif first in SHAKE:
            art = glyph.rotate(14 * math.sin(4 * math.pi * t), Image.BICUBIC, expand=True)
        elif first in BOUNCE:
            y = round(-11 * abs(wave))
        else:  # pulse
            size = 1 + .13 * wave
            art = glyph.resize((round(glyph.width * size), round(glyph.height * size)), Image.LANCZOS)
        img = Image.new("RGBA", (128, 128))
        img.paste(art, ((128 - art.width) // 2 + x, (128 - art.height) // 2 + y), art)
        flat = img.convert("RGB").quantize(255, dither=Image.Dither.NONE)
        flat.paste(255, mask=img.getchannel("A").point(lambda a: 255 if a < 128 else 0))
        frames.append(flat)
    out = io.BytesIO()
    frames[0].save(out, "GIF", save_all=True, append_images=frames[1:], duration=70, loop=0,
                   transparency=255, disposal=2)
    return out.getvalue()


def lookup(char):
    wanted = key(char)
    if emojis:
        for name, normal in emojis.FALLBACK.items():
            if key(normal) == wanted and name in emojis.loaded:
                return emojis.loaded[name]
    return made.get(wanted)


def swap(text):
    parts = CODE.split(text)
    parts[::2] = [EMOJI.sub(lambda m: str(lookup(m[0]) or m[0]), p) for p in parts[::2]]
    return "".join(parts)


def _embed(data):
    data = dict(data)
    text = swap(data.get("description") or "")
    title = data.get("title") or ""
    if swap(title) != title:  # titles cannot show custom emoji, so the title becomes a heading
        text = f"### {swap(title)}\n{text}"
        del data["title"]
    if len(text) > 4096:
        return None
    if text:
        data["description"] = text
    if data.get("fields"):
        data["fields"] = [{**f, "value": v if len(v := swap(f["value"])) <= 1024 else f["value"]}
                          for f in data["fields"]]
    return data


def _component(data):
    emoji = data.get("emoji")
    if emoji and not emoji.get("id"):
        new = lookup(emoji["name"])
        if new:
            data = {**data, "emoji": {"id": new.id, "name": new.name, "animated": new.animated}}
    return data


def _patch(cls, method, change):
    original = getattr(cls, method)

    def patched(self):
        data = original(self)
        return change(data) or data

    setattr(cls, method, patched)


_patch(discord.Embed, "to_dict", _embed)
_patch(discord.ui.Button, "to_component_dict", _component)
_patch(discord.SelectOption, "to_dict", _component)


async def _upload(bot):
    try:
        have = {x.name: x for x in await bot.fetch_application_emojis()}
    except Exception:
        log.warning("could not list application emojis; using normal emojis", exc_info=True)
        return
    for wanted, char in found().items():
        if emojis and any(key(v) == wanted for v in emojis.FALLBACK.values()):
            continue
        name = PREFIX + "_".join(f"{ord(c):x}" for c in wanted)
        try:
            made[wanted] = have.get(name) or await bot.create_application_emoji(
                name=name[:32], image=await asyncio.to_thread(render, char))
        except Exception:
            log.warning("could not animate %s", char, exc_info=True)


async def load(bot):
    """Start uploading without delaying the bot."""
    global task
    task = asyncio.create_task(_upload(bot))
