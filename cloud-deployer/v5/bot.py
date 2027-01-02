"""Deployer V5: everything happens in the bot's DMs, with buttons. Runs on KVM virtual machines or Incus containers, picked at install time."""
import asyncio
import colorsys
import io
import json
import logging
import re
import secrets
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

import sys

import art
import config
import emojis
import extras
from db import DB

log = logging.getLogger("deployer")
ACCENT, GREEN, AMBER, RED = 0x8B0000, 0x760A0A, 0xA31515, 0x5C0000
DOT = {"running": "🟢", "stopped": "⚪", "suspended": "🔴", "busy": "🟡", "failed": "🔴"}
PRIMARY, OK, DANGER = discord.ButtonStyle.danger, discord.ButtonStyle.danger, discord.ButtonStyle.danger
db: DB = None
queue = asyncio.Semaphore(2)
extras.setup(sys.modules[__name__])


def panel(title, text="", color=ACCENT):
    return discord.Embed(title=title, description=text, color=color).set_footer(text=f"{config.BRAND}  •  V5")


def deployer_theme():
    saved = db.setting("theme")
    return config.THEME if saved == "off" else saved


def theme_of(user):
    """This person's own colour, otherwise the deployer theme."""
    saved = db.setting(f"colour:{user}")
    return deployer_theme() if saved in ("off", "default") else saved


def tint(embed, user):
    """Colour the line beside the embed."""
    embed.colour = int(theme_of(user), 16) or 1  # Discord shows 0 as "no colour"
    return embed


def square(user):
    """The square emoji closest to this person's theme, for the loading bar."""
    r, g, b = (int(theme_of(user)[k:k + 2], 16) / 255 for k in (0, 2, 4))
    hue, light, sat = colorsys.rgb_to_hls(r, g, b)
    if sat < .2 or light < .08:
        return "⬜"
    hue *= 360
    return next((icon for limit, icon in ((15, "🟥"), (42, "🟧"), (70, "🟨"), (170, "🟩"), (250, "🟦"), (345, "🟪"))
                 if hue < limit), "🟥")


def button_style(colour):
    """Discord has only red, green, blue and grey buttons. A theme with no match gets grey, never red."""
    r, g, b = (int(colour[k:k + 2], 16) / 255 for k in (0, 2, 4))
    if max(r, g, b) - min(r, g, b) > .25:
        hue = colorsys.rgb_to_hls(r, g, b)[0] * 360
        if hue < 15 or hue >= 345:
            return discord.ButtonStyle.danger
        if 75 <= hue < 170:
            return discord.ButtonStyle.success
        if 170 <= hue < 290:
            return discord.ButtonStyle.primary
    return discord.ButtonStyle.secondary


def paint(view, user):
    """Give every coloured button this person's theme. Call it just before sending a view."""
    style = button_style(theme_of(user))
    for item in view.children if view else ():
        button = getattr(item, "item", item)  # dynamic items wrap their button
        if isinstance(button, discord.ui.Button) and button.style is not discord.ButtonStyle.secondary:
            button.style = style
    return view


async def say(i, text="", embed=None, view=None, color=ACCENT, file=None):
    """Private reply that works before and after the interaction was acknowledged."""
    kwargs = {"embed": embed or panel(config.BRAND, text, color), "ephemeral": True}
    tint(kwargs["embed"], i.user.id)
    if view:
        kwargs["view"] = paint(view, i.user.id)
    if file:
        kwargs["file"] = file
    send = i.followup.send if i.response.is_done() else i.response.send_message
    await send(**kwargs)


async def call(op, vm=None, **data):
    """Talk to the backend manager (vm.py or container.py) over its Unix socket.

    Raises RuntimeError with a message safe to show the customer; the real
    exception (including any backend traceback) is always logged first.
    """
    if vm is not None:
        data.update(name=vm["name"], owner=vm["owner"])
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_unix_connection(config.SOCKET, limit=2**20), 10)
    except (OSError, asyncio.TimeoutError) as e:
        log.error("manager unreachable for %s: %s", op, e)
        raise RuntimeError("The server manager is offline. Try again shortly.") from e
    try:
        writer.write(json.dumps({"op": op, **data}).encode() + b"\n")
        await writer.drain()
        try:
            line = await asyncio.wait_for(reader.readline(), 900)
        except asyncio.TimeoutError as e:
            log.error("%s timed out waiting on the manager", op)
            raise RuntimeError("That took too long and was stopped. Try again.") from e
        if not line:
            raise RuntimeError("The server manager closed the connection unexpectedly.")
        try:
            reply = json.loads(line)
        except json.JSONDecodeError as e:
            log.error("%s got a malformed reply: %r", op, line[:200])
            raise RuntimeError("The server manager sent a reply I could not understand.") from e
    finally:
        writer.close()
    if not reply.get("ok"):
        log.error("%s reported failure", op)
        raise RuntimeError("That did not work. Try again in a moment.")
    return reply.get("data")


EMOJI = {
    "Start": "▶️", "Stop": "⏹️", "Reboot": "🔁", "Refresh": "🔄", "Terminal": "💻", "Usage": "📊", "Apps": "📦",
    "Snapshots": "📸", "Access": "🔑", "New password": "🎲", "Rename": "✏️", "Share": "🤝", "Reinstall OS": "♻️",
    "Transfer": "🎁", "History": "🕘", "Delete": "🗑️", "Delete forever": "💥", "Run another": "⚡",
    "Add friend": "➕", "Remove friend": "➖", "Dashboard": "📈", "Settings": "⚙️", "Codes": "🎟️",
    "Give server": "🎁", "Manage server": "🛠️", "Broadcast": "📣", "Open / approval": "🚪",
    "Maintenance": "🚧", "Auto-recover": "❤️‍🩹", "Ban / unban": "🔨", "Deploy": "🚀", "My servers": "🖥️",
    "Stock": "📦", "Redeem": "🎟️", "Support": "🆘", "Help": "❔", "Admin panel": "👑", "Confirm": "✅",
    "Quick actions": "⚡", "Health": "🩺", "Auto-backup": "💾", "Rewards": "🪙", "Profile": "👤",
    "Claim daily": "🪙", "Renew with coins": "🎁", "Run": "⚡", "Change plan": "⬆️", "Grant coins": "🪙",
    "Online notice": "📢", "Emoji gallery": "✨", "Back": "◀️", "Next": "▶️", "Rewards on/off": "🎁",
    "Theme": "🎨", "Open": "📂", "Install": "📥", "Erase and reinstall": "♻️",
}
TIPS = ["Tip: Terminal runs commands right from this DM.", "Tip: take a snapshot before risky changes.",
        "Tip: Apps installs Docker or Nginx in one click.", "Tip: give friends a limited login with Share.",
        "Tip: Usage shows live CPU, RAM and disk."]
SHADE = {"running": GREEN, "stopped": 0x8A93B2, "suspended": RED, "busy": AMBER, "failed": RED}


async def gif(embed, kind, user):
    """Attach an animated banner, drawn in this person's theme."""
    data = await asyncio.to_thread(art.banner, config.BRAND, kind, theme_of(user))
    embed.set_image(url=f"attachment://{kind}.gif")
    return discord.File(io.BytesIO(data), filename=f"{kind}.gif")


BANNER_FOR = {"running": "success", "stopped": "stopped", "suspended": "suspended", "busy": "deploy",
              "failed": "failed"}


async def server_card(vm, user):
    embed = tint(card(vm), user)
    return embed, await gif(embed, BANNER_FOR[vm["status"]], user)


async def show_server(i, name):
    embed, file = await server_card(db.get(name), i.user.id)
    await say(i, embed=embed, file=file, view=manage(name, i.user.id))


async def animate(i, title, work, kind=None):
    """Show a moving loader while `work` runs. It reports elapsed time, not made-up percentages."""
    task = asyncio.ensure_future(work)
    spinner, block = "◐◓◑◒", square(i.user.id)
    began, n, message = time.time(), 0, None

    def view():
        bar = "".join(block if (k - n) % 12 < 4 else "⬛" for k in range(12))
        return panel(f"{spinner[n % 4]}  {title}", f"{emojis.e('loading')} {emojis.e('rocket')} {emojis.e('spark')}\n"
                     f"{bar}\n\n⏱️ {int(time.time() - began)}s elapsed\n"
                     f"-# {TIPS[n // 4 % len(TIPS)]}")

    try:
        first = tint(view(), i.user.id)
        extra = {"file": await gif(first, kind, i.user.id)} if kind else {}
        message = await i.followup.send(embed=first, ephemeral=True, wait=True, **extra)
    except discord.HTTPException:
        pass
    while True:
        done, _ = await asyncio.wait({task}, timeout=3)
        if done:
            break
        n += 1
        if message:
            try:
                frame = tint(view(), i.user.id)
                if kind:
                    frame.set_image(url=f"attachment://{kind}.gif")
                await message.edit(embed=frame)
            except discord.HTTPException:
                message = None
    if message:
        try:
            ok = task.exception() is None
            if ok and isinstance(task.result(), tuple) and task.result()[0] is False:
                ok = False  # operate() reports failure this way
            done_card = panel(f"{'✅' if ok else '❌'}  {title}",
                              f"{emojis.e('check' if ok else 'warn')} Finished in {int(time.time() - began)}s.", GREEN if ok else RED)
            await message.edit(embed=tint(done_card, i.user.id), attachments=[])
        except discord.HTTPException:
            pass
    return task.result()


def is_admin(user_id):
    return user_id in config.ADMIN_IDS


def allowed(user_id):
    if is_admin(user_id):
        return True
    state = db.state(user_id)
    return state != "banned" and (db.setting("access") == "open" or state == "approved")


def specs(plan):
    ram, disk, cpu = config.PLANS[plan]
    return f"{ram / 1024:g} GB RAM • {cpu} vCPU • {disk} GB disk"


def card(vm):
    title = f"{DOT[vm['status']]}  🖥️ {vm['label'] or vm['name']}"
    return panel(title, f"{emojis.e('online' if vm['status'] == 'running' else 'offline')} {emojis.e('server')}\n🏷️ **Server**  `{vm['name']}`\n⚡ **Status**  {vm['status'].upper()}\n"
                        f"🐧 **System**  {config.IMAGES[vm['image']][0]}\n💎 **Plan**  {vm['plan'].title()} ({specs(vm['plan'])})\n"
                        + (f"🌐 **Private IP**  `{config.private_ip(vm['port'])}`\n" if config.BACKEND == "kvm" else "")
                        + f"⏳ **Expires**  <t:{vm['expires']}:R>",
                 SHADE[vm["status"]])


def login(vm, password=None, user=None):
    who = f"{vm['name']}.u{user}" if user else vm["name"]
    secret = f"Password (shown once)```{password}```" if password else "Forgot it? Use New password.\n"
    return panel(f"SSH access  •  {vm['name']}",
                 f"```ssh -p {config.PUBLIC_PORT} {who}@{db.setting('address')}```{secret}", GREEN)


def new_password():
    """Easy to type: 10 digits, a letter, "@" and two letters, like 3453453353b@sa."""
    letters = "abcdefghjkmnpqrstuvwxyz"  # no i, l or o: they look like 1 and 0
    return ("".join(secrets.choice("0123456789") for _ in range(10)) + secrets.choice(letters) + "@"
            + secrets.choice(letters) + secrets.choice(letters))


class Link(discord.ui.DynamicItem[discord.ui.Button], template=r"link:(?P<kind>sshx|upterm|close):(?P<name>[a-z0-9-]+)"):
    """Web and relay terminal buttons under the SSH details; they work after restarts."""

    def __init__(self, kind, name):
        label, style = {"sshx": ("sshx (browser)", PRIMARY), "upterm": ("upterm", PRIMARY),
                        "close": ("Close links", DANGER)}[kind]
        emoji = {"sshx": "🌍", "upterm": "📡", "close": "🔒"}[kind]
        super().__init__(discord.ui.Button(label=label, style=style, emoji=emoji, custom_id=f"link:{kind}:{name}"))
        self.kind, self.name = kind, name

    @classmethod
    async def from_custom_id(cls, i, item, match):
        return cls(match["kind"], match["name"])

    async def callback(self, i):
        vm = db.get(self.name)
        if not vm or (vm["owner"] != i.user.id and not is_admin(i.user.id)):
            return await say(i, "This server is not yours.", color=RED)
        await i.response.defer(ephemeral=True, thinking=True)
        ok, link = await animate(i, f"Preparing {self.kind}", operate(i, self.name, "link", kind=self.kind))
        if not ok:
            return
        if self.kind == "close":
            return await say(i, "sshx and upterm links are closed.", color=GREEN)
        hint = ("Open it in a browser." if self.kind == "sshx"
                else "Run it in a terminal. Your computer needs an SSH key (`ssh-keygen`).")
        await say(i, embed=panel(f"{self.kind}  •  {self.name}", f"```{link}```{hint}\n"
                  "**Anyone with this link gets root on your server.** Keep it private.", GREEN))


def links(name):
    view = discord.ui.View(timeout=None)
    for kind in ("sshx", "upterm", "close"):
        view.add_item(Link(kind, name))
    return view


async def deliver(user_id, embed, view=None, kind=None):
    try:
        user = await bot.fetch_user(user_id)
        extra = {"view": paint(view, user_id)} if view else {}
        tint(embed, user_id)
        if kind:
            extra["file"] = await gif(embed, kind, user_id)
        await user.send(embed=embed, **extra)
        return True
    except discord.HTTPException:
        return False


async def tell_admins(embed, view=None):
    return sum([await deliver(a, embed, view) for a in config.ADMIN_IDS])


async def provision(owner, image, plan):
    """Create a server for `owner`. The caller decides who sees the password."""
    if db.setting("maintenance") == "on" and not is_admin(owner):
        raise ValueError("Maintenance mode: new deployments are paused.")
    vm = db.reserve(owner, image, plan)
    password = new_password()
    try:
        async with queue:
            await call("create", vm, image=image, plan=plan, port=vm["port"], password=password)
    except Exception:
        log.exception("create %s failed", vm["name"])
        try:
            await call("delete", vm)
            db.delete(vm["name"])
        except Exception:
            db.update(vm["name"], status="failed")
        raise ValueError(f"Deployment failed. Reference: {vm['name']}")
    db.update(vm["name"], status="running")
    db.log(vm["name"], "deployed")
    return db.get(vm["name"]), password


async def operate(i, name, op, **data):
    """Lock a server, run one manager operation, restore its status."""
    vm = db.get(name)
    problem = None
    if not vm or vm["status"] not in ("running", "stopped", "failed") or (vm["status"] == "failed" and op != "delete"):
        problem = "Not available right now (busy, suspended or deleted)."
    elif op in ("start", "restart", "reinstall") and vm["expires"] < time.time():
        problem = "Expired. Redeem a code first."
    elif op in ("exec", "app", "passwd", "share", "unshare", "stats", "link") and vm["status"] != "running":
        problem = "Start the server first."
    if problem:
        await say(i, problem, color=AMBER)
        return False, None
    db.update(name, status="busy")
    status = vm["status"]
    try:
        result = await call(op, vm, **data)
        status = {"start": "running", "restart": "running", "reinstall": "running", "stop": "stopped"}.get(op, status)
        if op not in ("stats", "exec"):
            db.log(name, op)
        return True, result
    except RuntimeError as e:
        # call() already logged the real cause and picked a message safe to show.
        await say(i, str(e), color=RED)
        return False, None
    except Exception:
        log.exception("%s %s failed unexpectedly", op, name)
        await say(i, "That did not work. Try again in a moment.", color=RED)
        return False, None
    finally:
        db.update(name, status=status)


async def report(i, error):
    """Last safety net: log the cause and always answer, so no button just "fails"."""
    log.error("unhandled error", exc_info=error)
    original = getattr(error, "original", error)
    text = str(original) if isinstance(original, RuntimeError) else "Something went wrong. Try again in a moment."
    try:
        await say(i, text, color=RED)
    except discord.HTTPException:
        pass


# ---------- reusable controls ----------
class Ask(discord.ui.Modal):
    async def on_error(self, i, error):
        await report(i, error)

    def __init__(self, title, action, **fields):
        super().__init__(title=title)
        self.action, self.inputs = action, {}
        for key, (label, options) in fields.items():
            self.inputs[key] = discord.ui.TextInput(label=label, **options)
            self.add_item(self.inputs[key])

    async def on_submit(self, i):
        await self.action(i, {k: str(v.value).strip() for k, v in self.inputs.items()})


class Buttons(discord.ui.View):
    """A view built from (label, style, row, coroutine) tuples."""

    async def on_error(self, i, error, item):
        await report(i, error)

    def __init__(self, items, timeout=900, check=None):
        super().__init__(timeout=timeout)
        self.check = check
        for label, style, row, action in items:
            button = discord.ui.Button(label=label, style=style, row=row, emoji=EMOJI.get(label))
            button.callback = action
            self.add_item(button)

    async def interaction_check(self, i):
        if self.check and not self.check(i.user.id):
            await say(i, "This panel is not yours any more.", color=AMBER)
            return False
        return True


class Choose(discord.ui.View):
    async def on_error(self, i, error, item):
        await report(i, error)

    def __init__(self, action, *menus, label="Confirm", style=None):
        super().__init__(timeout=300)
        self.values = [None] * len(menus)
        for n, (placeholder, options) in enumerate(menus):
            select = discord.ui.Select(placeholder=placeholder, options=options)
            select.callback = self.picker(n, select)
            self.add_item(select)
        button = discord.ui.Button(label=label, style=style or PRIMARY, emoji=EMOJI.get(label))

        async def go(i):
            if self.is_finished():
                return
            if None in self.values:
                return await say(i, "Pick from the menu first.", color=AMBER)
            self.stop()
            await i.response.defer(ephemeral=True)
            await action(i, *self.values)

        button.callback = go
        self.add_item(button)

    def picker(self, n, select):
        async def pick(i):
            self.values[n] = select.values[0]
            await i.response.defer()
        return pick


def option(label, value, description=None):
    return discord.SelectOption(label=label[:100], value=value, description=description)


def image_menu(keys):
    return "Operating system", [option(config.IMAGES[k][0], k) for k in keys]


def user_id(text):
    match = re.fullmatch(r"<?@?!?(\d{17,20})>?", text)
    return int(match.group(1)) if match else None


USER_FIELD = ("Discord user ID", {"max_length": 24, "placeholder": "Right-click the user → Copy User ID"})


# ---------- server panel ----------
def manage(name, viewer):
    def mine(uid):
        vm = db.get(name)
        return bool(vm) and (vm["owner"] == uid or is_admin(uid))

    async def power(i, op):
        await i.response.defer()
        title, kind = {"start": ("Starting", "start"), "stop": ("Stopping", "stopping"),
                       "restart": ("Rebooting", "reboot")}[op]
        if (await animate(i, title, operate(i, name, op), kind))[0]:
            embed, file = await server_card(db.get(name), i.user.id)
            await i.edit_original_response(embed=embed, attachments=[file], view=paint(manage(name, viewer), i.user.id))

    async def start(i): await power(i, "start")
    async def stop(i): await power(i, "stop")
    async def reboot(i): await power(i, "restart")
    async def refresh(i):
        await i.response.defer()
        embed, file = await server_card(db.get(name), i.user.id)
        await i.edit_original_response(embed=embed, attachments=[file], view=paint(manage(name, viewer), i.user.id))
    async def access(i): await say(i, embed=login(db.get(name)), view=links(name))

    async def terminal(i):
        async def run(i2, f):
            await i2.response.defer(ephemeral=True, thinking=True)
            ok, out = await operate(i2, name, "exec", command=f["cmd"])
            if ok:
                out = (out.replace("```", "'''") or "(no output)")[-3000:]
                await say(i2, embed=panel(f"Terminal  •  {name}", f"```\n$ {f['cmd'][:200]}\n{out}\n```"),
                          view=Buttons([("Run another", PRIMARY, 0, terminal)], check=mine))

        await i.response.send_modal(Ask("Terminal (runs as root)", run, cmd=(
            "Command", {"style": discord.TextStyle.paragraph, "max_length": 1000, "placeholder": "apt update"})))

    async def usage(i):
        await i.response.defer(ephemeral=True, thinking=True)
        ok, s = await operate(i, name, "stats")
        if ok:
            def bar(used, total):
                ratio = min(used / max(total, 1), 1)
                filled = round(10 * ratio)
                return square(i.user.id) * filled + "⬛" * (10 - filled) + (" ⚠️" if ratio >= .85 else "")

            await say(i, embed=panel(f"Usage  •  {name}",
                      f"**CPU**  {bar(s['load'], s['cpu'])}  load {s['load']:.2f} / {s['cpu']}\n"
                      f"**RAM**  {bar(s['ram_used'], s['ram'])}  {s['ram_used']} / {s['ram']} MB\n"
                      f"**Disk**  {bar(s['disk_used'], s['disk'])}  {s['disk_used']} / {s['disk']} MB\n"
                      f"**Uptime**  {s['uptime']}"))

    async def apps(i):
        async def run(i2, app):
            if (await animate(i2, f"Installing {config.APPS[app][0]}", operate(i2, name, "app", app=app), "install"))[0]:
                await say(i2, f"{config.APPS[app][0]} is installed.", color=GREEN)

        menu = ("Choose an app", [option(label, k) for k, (label, _) in config.APPS.items()])
        await say(i, "One-click install.", view=Choose(run, menu, label="Install"))

    async def snapshots(i):
        async def run(i2, choice):
            action, slot = choice.split(":")
            if (await animate(i2, f"Snapshot {action}", operate(i2, name, "snapshot", action=action, slot=int(slot)), "snapshot"))[0]:
                await say(i2, f"Snapshot {action} on slot {slot} done.", color=GREEN)

        menu = ("Choose an action", [option(f"{a.title()} slot {n}", f"{a}:{n}")
                                     for a in ("create", "restore", "delete") for n in (1, 2)])
        await say(i, "Two slots on this server's disk. Restore overwrites the current data.", view=Choose(run, menu))

    async def password(i):
        await i.response.defer(ephemeral=True, thinking=True)
        secret = new_password()
        if (await operate(i, name, "passwd", password=secret))[0]:
            await say(i, embed=login(db.get(name), secret), view=links(name))

    async def rename(i):
        async def run(i2, f):
            db.update(name, label=discord.utils.escape_markdown(f["label"]))
            await say(i2, "Renamed.", color=GREEN)

        await i.response.send_modal(Ask("Rename server", run, label=("Display name", {"max_length": 32})))

    async def share(i):
        async def add(i2):
            async def run(i3, f):
                friend, level = user_id(f["user"]), f["level"].lower()
                if not friend or level not in ("root", "limited") or friend == db.get(name)["owner"]:
                    return await say(i3, "Enter another person's ID, and root or limited.", color=AMBER)
                await i3.response.defer(ephemeral=True)
                secret = new_password()
                if (await operate(i3, name, "share", user=friend, password=secret, root=level == "root"))[0]:
                    embed = login(db.get(name), secret, friend)
                    if await deliver(friend, embed):
                        await say(i3, "Login sent to their DM.", color=GREEN)
                    else:
                        await say(i3, embed=embed)

            await i2.response.send_modal(Ask("Share access", run, user=USER_FIELD,
                                             level=("Access: root or limited", {"default": "limited", "max_length": 7})))

        async def remove(i2):
            async def run(i3, f):
                friend = user_id(f["user"])
                if not friend:
                    return await say(i3, "That is not a user ID.", color=AMBER)
                await i3.response.defer(ephemeral=True)
                if (await operate(i3, name, "unshare", user=friend))[0]:
                    await say(i3, "Their login was removed.", color=GREEN)

            await i2.response.send_modal(Ask("Remove access", run, user=USER_FIELD))

        await say(i, "Friends get their own username and password.",
                  view=Buttons([("Add friend", OK, 0, add), ("Remove friend", DANGER, 0, remove)], check=mine))

    async def reinstall(i):
        info = await call("info")

        async def run(i2, image):
            secret = new_password()
            if (await animate(i2, "Reinstalling", operate(i2, name, "reinstall", image=image, password=secret), "deploy"))[0]:
                db.update(name, image=image)
                vm = db.get(name)
                if not await deliver(vm["owner"], login(vm, secret), links(name)):
                    await say(i2, embed=login(vm, secret), view=links(name))

        await say(i, "**All data and snapshots are erased.** Plan and expiry stay the same.", color=RED,
                  view=Choose(run, image_menu(info["images"]), label="Erase and reinstall", style=DANGER))

    async def transfer(i):
        async def run(i2, f):
            new = user_id(f["user"])
            vm = db.get(name)
            if not new or new == vm["owner"]:
                return await say(i2, "Enter another person's user ID.", color=AMBER)
            await i2.response.defer(ephemeral=True)
            if not allowed(new) or len(db.all(new)) >= int(db.setting("per_user")):
                return await say(i2, "That user is not approved or is at their server limit.", color=AMBER)
            if not await deliver(new, panel("Server transfer", f"You are receiving `{name}`.")):
                return await say(i2, "I cannot DM that user, so nothing changed.", color=AMBER)
            secret = new_password()
            if not (await operate(i2, name, "passwd", password=secret))[0]:
                return
            if (await operate(i2, name, "transfer", user=new))[0]:
                db.update(name, owner=new)
                await deliver(new, login(db.get(name), secret), links(name), kind="transfer")
                await say(i2, "Transferred. You no longer own this server.", color=GREEN)

        await i.response.send_modal(Ask("Transfer ownership (cannot be undone)", run, user=USER_FIELD))

    async def history(i):
        lines = "\n".join(f"<t:{e['at']}:R>  {e['text']}" for e in db.history(name))
        await say(i, embed=panel(f"History  •  {name}", lines or "Nothing yet."))

    async def delete(i):
        async def confirm(i2):
            await i2.response.defer(ephemeral=True)
            if (await animate(i2, "Deleting", operate(i2, name, "delete"), "deleted"))[0]:
                db.delete(name)
                done = panel("🗑️  Server deleted", f"`{name}` is gone.")
                await say(i2, embed=done, file=await gif(done, "deleted", i2.user.id))

        await say(i, f"**{name}** and all its data will be gone.", color=RED,
                  view=Buttons([("Delete forever", DANGER, 0, confirm)], timeout=60, check=mine))

    async def quick(i): await extras.quick_actions(i, name)
    async def health(i): await extras.health(i, name)
    async def backup(i): await extras.auto_backup(i, name)

    grey = discord.ButtonStyle.secondary
    return Buttons([
        ("Start", OK, 0, start), ("Stop", grey, 0, stop), ("Reboot", grey, 0, reboot), ("Refresh", grey, 0, refresh),
        ("Terminal", PRIMARY, 1, terminal), ("Usage", PRIMARY, 1, usage), ("Apps", PRIMARY, 1, apps),
        ("Snapshots", PRIMARY, 1, snapshots),
        ("Access", grey, 2, access), ("New password", grey, 2, password), ("Rename", grey, 2, rename),
        ("Share", grey, 2, share),
        ("Reinstall OS", DANGER, 3, reinstall), ("Transfer", DANGER, 3, transfer), ("History", grey, 3, history),
        ("Delete", DANGER, 3, delete),
        ("Quick actions", PRIMARY, 4, quick), ("Health", grey, 4, health), ("Auto-backup", grey, 4, backup)],
        check=mine)


# ---------- customer actions ----------
async def act_deploy(i):
    await i.response.defer(ephemeral=True)
    uid = i.user.id
    if not allowed(uid):
        if db.state(uid) == "banned":
            return await say(i, "Your account cannot deploy.", color=RED)
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="Request access", style=OK, custom_id="access:request"))
        return await say(i, "This service is by approval. Ask the team for access.", view=view, color=AMBER)
    try:
        images = (await call("info"))["images"]
    except Exception:
        return await say(i, "Provisioning is offline. Try again shortly.", color=RED)
    plans = [option(f"{p.title()}  ({db.left(p)} left)", p, specs(p)) for p in config.PLANS if db.left(p)]
    if not plans or not images:
        return await say(i, "Out of stock right now.", color=RED)

    async def run(i2, image, plan):
        try:
            vm, secret = await animate(i2, "Deploying your server", provision(i2.user.id, image, plan), "deploy")
        except ValueError as e:
            return await say(i2, str(e), color=RED)
        if not await deliver(vm["owner"], login(vm, secret), links(vm["name"])):
            await say(i2, embed=login(vm, secret), view=links(vm["name"]))
        await show_server(i2, vm["name"])

    await say(i, "Choose a system and a plan.", view=Choose(run, image_menu(images), ("Plan", plans), label="Deploy"))


async def act_servers(i):
    vms = db.all(i.user.id)
    if not vms:
        return await say(i, "You have no servers yet. Press **Deploy**.")
    if len(vms) == 1:
        return await show_server(i, vms[0]["name"])

    async def run(i2, name):
        await show_server(i2, name)

    menu = ("Choose a server", [option(v["label"] or v["name"], v["name"], v["status"]) for v in vms[:25]])
    await say(i, "Your servers.", view=Choose(run, menu, label="Open"))


async def act_stock(i):
    used, cap = db.used(), config.CAPACITY
    gems = {"nano": "🥉", "small": "🥈", "medium": "🥇", "large": "💎"}
    lines = [f"{gems.get(p, '⭐')} **{p.title()}**  {specs(p)}\n"
             f"{square(i.user.id) * min(db.left(p), 10) + f'  {db.left(p)} available' if db.left(p) else '🟥  Out of stock'}"
             for p in config.PLANS]
    lines.append(f"Node: RAM {used['ram'] / 1024:g}/{cap['ram'] / 1024:g} GB • vCPU {used['cpu']}/{cap['cpu']}"
                 f" • disk {used['disk']}/{cap['disk']} GB")
    await say(i, embed=panel("📦  Live stock", "\n\n".join(lines), 0x800000))


async def act_redeem(i):
    vms = db.all(i.user.id)
    if not vms:
        return await say(i, "Deploy a server first.", color=AMBER)

    async def run(i2, f):
        if time.time() - redeem_tries.get(i2.user.id, 0) < 10:
            return await say(i2, "Wait a few seconds and try again.", color=AMBER)
        redeem_tries[i2.user.id] = time.time()
        try:
            expires = db.redeem(f["server"], i2.user.id, f["code"])
        except ValueError as e:
            return await say(i2, str(e), color=RED)
        db.log(f["server"], "renewed")
        await i2.response.defer(ephemeral=True, thinking=True)
        done = tint(panel("✅  Renewed", f"Renewed until <t:{expires}:F>.", GREEN), i2.user.id)
        await say(i2, embed=done, file=await gif(done, "renewed", i2.user.id))

    await i.response.send_modal(Ask("Redeem a code", run, code=("Code", {"max_length": 24}),
                                    server=("Server name", {"default": vms[0]["name"], "max_length": 24})))


redeem_tries: dict[int, float] = {}


async def act_support(i):
    async def run(i2, f):
        await i2.response.defer(ephemeral=True)
        ticket = "T-" + secrets.token_hex(3).upper()
        view = discord.ui.View(timeout=None)
        view.add_item(Decision("reply", i2.user.id))
        sent = await tell_admins(panel(f"Ticket {ticket}", f"From <@{i2.user.id}>\n\n{f['text']}", AMBER), view)
        await say(i2, f"Ticket {ticket} sent." if sent else "Support is unreachable right now.")

    await i.response.send_modal(Ask("Contact support", run, text=(
        "How can we help?", {"style": discord.TextStyle.paragraph, "min_length": 10, "max_length": 1000})))


async def act_help(i):
    await say(i, embed=panel(f"{config.BRAND}  •  Help",
              "**Deploy**  create your server\n**My servers**  power, terminal, usage, apps, snapshots, sharing\n"
              "**Theme**  pick your banner and message colour (or `/theme`)\n"
              "**Stock**  what is available\n**Redeem**  extend your server\n**Support**  contact the team\n\n"
              "Send me any message to open the menu again."))


async def save_colour(i, value):
    db.setting(f"colour:{i.user.id}", value)
    text = "You now use the deployer theme." if value == "default" else f"Your theme is now **#{value}**."
    done = panel("🎨  Theme saved", text)
    tint(done, i.user.id)
    await say(i, embed=done, file=await gif(done, "home", i.user.id))


async def act_colour(i):
    select = discord.ui.Select(placeholder="Choose your theme", options=[
        *[option(name, value, f"#{value}") for name, value in config.THEMES.items()],
        option("Custom", "custom", "Type any hex code"), option("Default", "default", "Use the deployer theme")])

    async def picked(i2):
        if select.values[0] != "custom":
            await i2.response.defer(ephemeral=True, thinking=True)
            return await save_colour(i2, select.values[0])

        async def run(i3, f):
            match = re.fullmatch(r"#?([0-9a-fA-F]{6})", f["code"])
            if not match:
                return await say(i3, "That is not a hex code. Example: #00FFFF", color=AMBER)
            await i3.response.defer(ephemeral=True, thinking=True)
            await save_colour(i3, match.group(1).upper())

        await i2.response.send_modal(Ask("Your theme", run, code=(
            "Hex colour code", {"max_length": 7, "placeholder": "#00FFFF"})))

    select.callback = picked
    view = discord.ui.View(timeout=300)
    view.add_item(select)
    await say(i, "Pick a theme for your banners and messages.", view=view)


# ---------- admin panel ----------
def admin_view():
    async def dashboard(i):
        await i.response.defer(ephemeral=True)
        info, vms = await call("info"), db.all()
        head = (f"**RAM**  {(info['ram'] - info['ram_free']) / 1024:.1f}/{info['ram'] / 1024:.1f} GB used\n"
                f"**Load**  {info['load']:.2f} on {info['cpus']} CPUs\n**Disk**  {info['disk_free']}/{info['disk']} GB free\n"
                f"**Servers**  {len(vms)} total, {len(info['running'])} running\n"
                f"**Customers**  {len({v['owner'] for v in vms})}\n**Access**  {db.setting('access')}   "
                f"**Maintenance**  {db.setting('maintenance')}   **Auto-recover**  {db.setting('recover')}\n"
                f"**Address**  `{db.setting('address')}`\n\n")
        rows = "\n".join(f"{DOT[v['status']]} `{v['name']}` <@{v['owner']}> {v['plan']}" for v in vms[:40])
        await say(i, embed=panel("Dashboard", head + rows))

    async def settings(i):
        async def run(i2, f):
            address, prefix = f["address"].lower(), f["prefix"].lower()
            if not re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", address) \
                    or not re.fullmatch(r"[a-z][a-z0-9]{0,11}", prefix) \
                    or not (f["days"].isdigit() and f["limit"].isdigit() and 0 < int(f["days"]) <= 3650):
                return await say(i2, "Check the values: domain or IP, a short prefix, and numbers.", color=AMBER)
            for key, value in (("address", address), ("prefix", prefix), ("days", f["days"]), ("per_user", f["limit"])):
                db.setting(key, value)
            await say(i2, "Saved. The new prefix applies to new servers.", color=GREEN)

        await i.response.send_modal(Ask("Settings", run,
            address=("Domain or IP shown in SSH commands", {"default": db.setting("address"), "max_length": 253}),
            prefix=("Server name prefix", {"default": db.setting("prefix"), "max_length": 12}),
            days=("Days per new server", {"default": db.setting("days"), "max_length": 4}),
            limit=("Servers per customer", {"default": db.setting("per_user"), "max_length": 3})))

    async def codes(i):
        async def run(i2, f):
            if not (f["days"].isdigit() and f["count"].isdigit() and 0 < int(f["days"]) <= 365
                    and 0 < int(f["count"]) <= 20):
                return await say(i2, "Days 1–365, count 1–20.", color=AMBER)
            made = db.new_codes(int(f["count"]), int(f["days"]))
            await say(i2, "```\n" + "\n".join(made) + "\n```Shown once.")

        await i.response.send_modal(Ask("Renewal codes", run, days=("Days", {"default": "30", "max_length": 3}),
                                        count=("How many", {"default": "1", "max_length": 2})))

    def toggle(key, values, label):
        async def flip(i):
            db.setting(key, values[1] if db.setting(key) == values[0] else values[0])
            await say(i, f"{label}: **{db.setting(key)}**", color=GREEN)
        return flip

    async def broadcast(i):
        async def run(i2, f):
            await i2.response.defer(ephemeral=True)
            owners = {v["owner"] for v in db.all()}
            sent = sum([await deliver(o, panel("Announcement", f["text"], AMBER)) for o in owners])
            await say(i2, f"Delivered to {sent} of {len(owners)} customers.", color=GREEN)

        await i.response.send_modal(Ask("Announcement", run, text=(
            "Message", {"style": discord.TextStyle.paragraph, "max_length": 1500})))

    async def give(i):
        async def run(i2, f):
            target = user_id(f["user"])
            if not target:
                return await say(i2, "That is not a user ID.", color=AMBER)
            await i2.response.defer(ephemeral=True)
            if not await deliver(target, panel("A server for you", "Your server is being prepared.")):
                return await say(i2, "I cannot DM that user. They must add the bot first.", color=AMBER)
            info = await call("info")

            async def deploy(i3, image, plan):
                await say(i3, "Deploying.", color=AMBER)
                if db.state(target) != "banned":
                    db.state(target, "approved")
                try:
                    vm, secret = await provision(target, image, plan)
                except ValueError as e:
                    return await say(i3, str(e), color=RED)
                sent = await deliver(target, login(vm, secret), links(vm["name"]))
                await say(i3, f"{vm['name']} " + ("sent to their DM." if sent else "created; DM failed."), color=GREEN)

            plans = [option(p.title(), p, specs(p)) for p in config.PLANS if db.left(p)]
            if not plans:
                return await say(i2, "Out of stock.", color=RED)
            await say(i2, "Pick the server.", view=Choose(deploy, image_menu(info["images"]), ("Plan", plans)))

        await i.response.send_modal(Ask("Give a server", run, user=USER_FIELD))

    async def open_any(i):
        vms = db.all()
        if not vms:
            return await say(i, "No servers yet.")

        async def run(i2, f):
            vm = db.get(f["name"])
            if not vm:
                return await say(i2, "Not found. Names are listed in the Dashboard.", color=AMBER)
            await show_server(i2, vm["name"])

        await i.response.send_modal(Ask("Manage any server", run, name=("Server name", {"max_length": 24})))

    async def ban(i):
        async def run(i2, f):
            target = user_id(f["user"])
            if not target or is_admin(target):
                return await say(i2, "Enter a customer's user ID.", color=AMBER)
            await i2.response.defer(ephemeral=True)
            banning = db.state(target) != "banned"
            db.state(target, "banned" if banning else "approved")
            for vm in db.all(target):
                if banning:
                    await call("stop", vm)
                db.update(vm["name"], status="suspended" if banning else "stopped")
            await say(i2, "Banned and servers suspended." if banning else "Unbanned.", color=GREEN)

        await i.response.send_modal(Ask("Ban or unban", run, user=USER_FIELD))

    grey = discord.ButtonStyle.secondary
    return Buttons([
        ("Dashboard", PRIMARY, 0, dashboard), ("Settings", PRIMARY, 0, settings), ("Codes", PRIMARY, 0, codes),
        ("Give server", OK, 1, give), ("Manage server", grey, 1, open_any), ("Broadcast", grey, 1, broadcast),
        ("Open / approval", grey, 2, toggle("access", ("approval", "open"), "Access mode")),
        ("Maintenance", grey, 2, toggle("maintenance", ("off", "on"), "Maintenance")),
        ("Auto-recover", grey, 2, toggle("recover", ("off", "on"), "Auto-recover")),
        ("Ban / unban", DANGER, 2, ban),
        ("Change plan", PRIMARY, 3, extras.change_plan), ("Grant coins", grey, 3, extras.grant),
        ("Rewards on/off", grey, 3, extras.toggle("rewards", "Daily rewards")),
        ("Online notice", grey, 3, extras.toggle("announce", "Online notice to customers")),
        ("Emoji gallery", grey, 3, extras.gallery)], check=is_admin)


# ---------- home menu (buttons keep working after restarts) ----------
class Home(discord.ui.View):
    async def on_error(self, i, error, item):
        await report(i, error)

    def __init__(self, admin=False):
        super().__init__(timeout=None)
        for item in self.children:
            item.emoji = EMOJI.get(item.label)
            if item.custom_id in ("home:deploy", "home:servers", "home:admin"):
                item.style = PRIMARY  # follows the theme
        if not admin:
            self.remove_item(self.admin_button)

    @discord.ui.button(label="Deploy", style=OK, custom_id="home:deploy")
    async def deploy_button(self, i, b): await act_deploy(i)

    @discord.ui.button(label="My servers", style=PRIMARY, custom_id="home:servers")
    async def servers_button(self, i, b): await act_servers(i)

    @discord.ui.button(label="Stock", custom_id="home:stock")
    async def stock_button(self, i, b): await act_stock(i)

    @discord.ui.button(label="Redeem", custom_id="home:redeem", row=1)
    async def redeem_button(self, i, b): await act_redeem(i)

    @discord.ui.button(label="Support", custom_id="home:support", row=1)
    async def support_button(self, i, b): await act_support(i)

    @discord.ui.button(label="Help", custom_id="home:help", row=1)
    async def help_button(self, i, b): await act_help(i)

    @discord.ui.button(label="Theme", custom_id="home:colour", row=1)
    async def colour_button(self, i, b): await act_colour(i)

    @discord.ui.button(label="Rewards", custom_id="home:rewards", row=2)
    async def rewards_button(self, i, b): await extras.rewards(i)

    @discord.ui.button(label="Profile", custom_id="home:profile", row=2)
    async def profile_button(self, i, b): await extras.profile(i)

    @discord.ui.button(label="Admin panel", style=DANGER, custom_id="home:admin", row=2)
    async def admin_button(self, i, b):
        if not is_admin(i.user.id):
            return await say(i, "You are not authorised.", color=RED)
        await say(i, "Control everything from here.", view=admin_view())


async def home(user):
    count = len(db.all(user))
    embed = panel(f"👑  {config.BRAND}", f"{emojis.e('spark')} Your cloud servers, managed right here.\n\n{emojis.e('server')} You have **{count}** server(s).\n"
                  "Pick an option below.", 0x800000)
    tint(embed, user)
    return embed, await gif(embed, "home", user), paint(Home(admin=is_admin(user)), user)


class Decision(discord.ui.DynamicItem[discord.ui.Button], template=r"act:(?P<kind>approve|deny|reply):(?P<uid>\d+)"):
    """Admin buttons that still work after a restart."""

    def __init__(self, kind, uid):
        style = {"approve": OK, "deny": DANGER, "reply": PRIMARY}[kind]
        super().__init__(discord.ui.Button(label=kind.title(), style=style, custom_id=f"act:{kind}:{uid}"))
        self.kind, self.uid = kind, uid

    @classmethod
    async def from_custom_id(cls, i, item, match):
        return cls(match["kind"], int(match["uid"]))

    async def callback(self, i):
        if not is_admin(i.user.id):
            return await say(i, "You are not authorised.", color=RED)
        if self.kind == "reply":
            async def run(i2, f):
                sent = await deliver(self.uid, panel("Support reply", f["text"], GREEN))
                await say(i2, "Sent." if sent else "Their DMs are closed.")

            return await i.response.send_modal(Ask("Reply", run, text=(
                "Message", {"style": discord.TextStyle.paragraph, "max_length": 1500})))
        await i.response.defer(ephemeral=True)
        approved = self.kind == "approve"
        db.state(self.uid, "approved" if approved else "denied")
        await deliver(self.uid, panel("Access", "Approved. Send me a message to start." if approved
                                      else "Your request was declined.", GREEN if approved else RED))
        await say(i, f"<@{self.uid}> {'approved' if approved else 'declined'}.", color=GREEN)


# ---------- bot ----------
class Bot(commands.Bot):
    async def setup_hook(self):
        global db
        db = db or DB(f"{config.DATA}/bot/deployer.db")
        await emojis.load(self)
        for label, key in (("Deploy", "rocket"), ("My servers", "server"), ("Rewards", "coin"), ("Admin panel", "crown"),
                           ("Redeem", "gift"), ("Quick actions", "bolt"), ("Health", "shield"), ("Auto-backup", "backup"),
                           ("Claim daily", "coin"), ("Renew with coins", "gift"), ("Grant coins", "coin")):
            EMOJI[label] = emojis.button(key)
        for kind in art.LOOKS:  # draw the banners once, off the event loop
            await asyncio.to_thread(art.banner, config.BRAND, kind, deployer_theme())
        self.add_view(Home(admin=True))
        self.add_dynamic_items(Decision, Link)
        try:
            running = (await call("info"))["running"]
        except Exception:
            running = []
        for vm in db.all():  # operations interrupted by a restart
            if vm["status"] == "busy":
                db.update(vm["name"], status="running" if vm["name"] in running else "stopped")
        await self.tree.sync()
        expiry.start()
        monitor.start()
        extras.backups.start()

    async def on_ready(self):
        if not getattr(self, "announced", False):  # on_ready repeats after reconnects
            self.announced = True
            asyncio.create_task(extras.announce_online())
        if config.RENAME_TO and self.user.name != config.BRAND:
            try:
                await self.user.edit(username=config.BRAND)
            except discord.HTTPException as e:
                log.warning("could not rename the bot: %s", e)

    async def on_message(self, message):
        if message.guild is None and not message.author.bot:
            embed, file, view = await home(message.author.id)
            await message.channel.send(embed=embed, file=file, view=view)

    async def on_interaction(self, i):
        if i.type is discord.InteractionType.component and i.data.get("custom_id") == "access:request":
            if db.state(i.user.id) in ("banned", "pending"):
                return await say(i, "Your request is already with the team.", color=AMBER)
            await i.response.defer(ephemeral=True)
            db.state(i.user.id, "pending")
            view = discord.ui.View(timeout=None)
            view.add_item(Decision("approve", i.user.id))
            view.add_item(Decision("deny", i.user.id))
            sent = await tell_admins(panel("Access request", f"<@{i.user.id}> wants to deploy.", AMBER), view)
            await say(i, "Request sent." if sent else "The team cannot be reached right now.")


bot = Bot(command_prefix=commands.when_mentioned, intents=discord.Intents.default(),
          allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=False),
          allowed_installs=app_commands.AppInstallationType(guild=True, user=True))


@bot.tree.error
async def on_command_error(i, error):
    await report(i, error)


@bot.tree.command(description="Open the menu")
async def start(i: discord.Interaction):
    await i.response.defer(ephemeral=True, thinking=True)
    embed, file, view = await home(i.user.id)
    await i.followup.send(embed=embed, file=file, view=view, ephemeral=True)


@bot.tree.command(description="Deploy a new server")
async def deploy(i: discord.Interaction):
    await act_deploy(i)


@bot.tree.command(name="panel", description="Manage your servers")
async def servers(i: discord.Interaction):
    await act_servers(i)


@bot.tree.command(description="Admin panel")
async def admin(i: discord.Interaction):
    if not is_admin(i.user.id):
        return await say(i, "You are not authorised.", color=RED)
    await say(i, "Control everything from here.", view=admin_view())


@bot.tree.command(description="Choose Deployer theme (colour)")
@app_commands.describe(colour="A theme name or a hex code like #00FFFF",
                       avatar="Admin only: also change the bot's profile picture")
async def theme(i: discord.Interaction, colour: str, avatar: bool = False):
    value = config.parse_colour(colour)
    if not value:
        return await say(i, "Pick a theme from the list, or type a hex code like #00FFFF.", color=AMBER)
    await i.response.defer(ephemeral=True, thinking=True)
    if not is_admin(i.user.id):
        return await save_colour(i, value)
    db.setting("theme", value)  # an admin changes the whole deployer
    db.setting(f"colour:{i.user.id}", "default")
    note = "Banners, embed lines and buttons now use it. People who picked their own theme keep theirs."
    if avatar:
        try:
            await bot.user.edit(avatar=await asyncio.to_thread(art.avatar, config.BRAND, value))
            note += "\nProfile picture updated."
        except discord.HTTPException:
            note += "\nDiscord refused the new picture (too many changes). Try again later."
    done = tint(panel(f"🎨  Deployer theme: #{value}", note), i.user.id)
    await say(i, embed=done, file=await gif(done, "home", i.user.id))


@theme.autocomplete("colour")
async def theme_choices(i: discord.Interaction, current: str):
    return [app_commands.Choice(name=n, value=n) for n in config.THEMES if current.lower() in n.lower()][:25]


@bot.tree.command(description="Bot and server status")
async def status(i: discord.Interaction):
    vms = db.all(i.user.id)
    lines = "\n".join(f"{DOT[v['status']]} `{v['name']}`  {v['status']}  •  expires <t:{v['expires']}:R>"
                      for v in vms[:15])
    try:
        await call("info")
        manager = "🟢 online"
    except Exception:
        manager = "🔴 offline"
    await say(i, embed=panel("📡  Status", f"**Bot ping**  {bot.latency * 1000:.0f} ms\n**Provisioning**  {manager}\n\n"
                             + (lines or "You have no servers yet.")))


@tasks.loop(minutes=5)
async def expiry():
    """Warn, then suspend. Data is never deleted automatically."""
    now = time.time()
    for vm in db.all():
        if vm["status"] not in ("running", "stopped"):
            continue
        left = vm["expires"] - now
        level = 3 if left <= 0 else 2 if left <= 86400 else 1 if left <= 3 * 86400 else 0
        if level <= vm["warned"]:
            continue
        try:
            if level == 3:
                await call("stop", vm)
                db.update(vm["name"], status="suspended")
                text = f"{vm['name']} expired and is suspended. Redeem a code to renew."
            else:
                text = f"{vm['name']} expires <t:{vm['expires']}:R>."
            db.update(vm["name"], warned=level)
            await deliver(vm["owner"], panel("Subscription", text, AMBER),
                          kind="suspended" if level == 3 else "expiring")
        except Exception:
            log.exception("expiry check failed for %s", vm["name"])


@tasks.loop(minutes=3)
async def monitor():
    """Notice servers that went down; restart them only when auto-recover is on."""
    try:
        running = (await call("info"))["running"]
        for vm in db.all():
            if vm["status"] != "running" or vm["name"] in running:
                continue
            if db.setting("recover") == "on":
                await call("start", vm)
                kind = "success"
                text = f"{vm['name']} stopped unexpectedly and was restarted."
            else:
                db.update(vm["name"], status="stopped")
                kind = "stopped"
                text = f"{vm['name']} is powered off. Start it from My servers."
            db.log(vm["name"], "detected power off")
            await deliver(vm["owner"], panel("Server monitor", text, AMBER), kind=kind)
    except Exception:
        log.exception("monitor failed")


expiry.before_loop(bot.wait_until_ready)
monitor.before_loop(bot.wait_until_ready)
extras.backups.before_loop(bot.wait_until_ready)

if __name__ == "__main__":
    bot.run(config.TOKEN, root_logger=True)
