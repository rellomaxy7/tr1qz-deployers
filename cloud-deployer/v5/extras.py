"""V5-only features: online notice, quick actions, health report, auto backup,
daily rewards, profile, plan change and coin grants.

bot.py hands itself in through setup(), so this module never imports it.
"""
import asyncio
import logging
import time

import discord
from discord.ext import tasks

import config
import emojis
from emojis import e

log = logging.getLogger("deployer.extras")
core = None
STARTED = time.time()
DAILY_COINS, RENEW_COST, RENEW_DAYS = 10, 100, 7
NOTICE_GAP = 600  # a restart loop must not spam DMs

QUICK = {  # key: (label, command run inside the customer's own server)
    "system": ("System info", ". /etc/os-release; echo $PRETTY_NAME; uname -r; nproc; uptime"),
    "memory": ("Memory", "free -h"),
    "disk": ("Disk space", "df -h /"),
    "top": ("Busiest processes", "ps aux --sort=-%cpu | head -8"),
    "ports": ("Open ports", "ss -tuln"),
    "ip": ("Outgoing IP", "command -v curl >/dev/null && curl -4 -s --max-time 10 https://ifconfig.co || echo 'curl is not installed'"),
    "update": ("Refresh package lists", "apt-get update 2>&1 | tail -5"),
}


def setup(module):
    global core
    core = module


# ---------- online notice ----------
def uptime():
    minutes = int(time.time() - STARTED) // 60
    return f"{minutes // 1440}d {minutes // 60 % 24}h {minutes % 60}m"


async def notice(user_id, steps):
    """Send one DM and animate it through the boot checks."""
    def card(done):
        lines = [f"{e('check') if n < done else e('loading')}  {text}" for n, text in enumerate(steps)]
        title = "Online and ready" if done >= len(steps) else "Starting up"
        body = "\n".join(lines)
        if done >= len(steps):
            body += f"\n\n{e('online')} **All set.** Send any message to open the menu."
        return core.tint(core.panel(f"{config.BRAND}  •  {title}", body), user_id)

    try:
        user = await core.bot.fetch_user(user_id)
        embed = card(0)
        file = await core.gif(embed, "online", user_id)
        message = await user.send(embed=embed, file=file)
        for done in range(1, len(steps) + 1):
            await asyncio.sleep(1.2)
            frame = card(done)
            frame.set_image(url="attachment://online.gif")
            await message.edit(embed=frame)
        return True
    except discord.HTTPException:
        return False


async def announce_online():
    last = core.db.setting("last_notice")
    if last != "off" and time.time() - float(last) < NOTICE_GAP:
        return
    core.db.setting("last_notice", str(time.time()))
    try:
        await core.call("info")
        manager = "Server manager connected"
    except RuntimeError:
        manager = "Server manager is offline, check its service"
    people = set(config.ADMIN_IDS)
    if core.db.setting("announce") == "on":
        people |= {vm["owner"] for vm in core.db.all()}
    for person in people:
        await notice(person, ["Bot connected to Discord", manager, "Menus and buttons loaded"])
        await asyncio.sleep(1)


# ---------- server extras ----------
async def quick_actions(i, name):
    async def run(i2, key):
        label, command = QUICK[key]
        ok, out = await core.operate(i2, name, "exec", command=command)
        if ok:
            out = (out.replace("```", "'''") or "(no output)")[-3000:]
            await core.say(i2, embed=core.panel(f"{label}  •  {name}", f"```\n{out}\n```"))

    menu = ("Choose an action", [core.option(label, k) for k, (label, _) in QUICK.items()])
    await core.say(i, f"{e('bolt')} One-tap commands.", view=core.Choose(run, menu, label="Run"))


async def health(i, name):
    await i.response.defer(ephemeral=True, thinking=True)
    ok, s = await core.operate(i, name, "stats")
    if not ok:
        return
    checks = [("CPU load", s["load"] / max(s["cpu"], 1)), ("Memory", s["ram_used"] / max(s["ram"], 1)),
              ("Disk", s["disk_used"] / max(s["disk"], 1))]
    lines = [f"{e('check') if r < .85 else e('warn')}  **{label}**  {min(r, 9.99):.0%}" for label, r in checks]
    good = all(r < .85 for _, r in checks)
    verdict = f"{e('shield')} Healthy" if good else f"{e('warn')} Needs attention"
    await core.say(i, embed=core.panel(f"Health  •  {name}", "\n".join(lines) + f"\n\n**{verdict}**  •  {s['uptime']}"))


async def auto_backup(i, name):
    on = core.db.toggle_backup(name)
    text = (f"{e('backup')} Daily backup is **on**. It overwrites snapshot slot 2 once a day."
            + (" The server restarts for a moment while it is saved." if config.BACKEND == "kvm" else "")
            if on else "Daily backup is **off**. The last snapshot in slot 2 is kept.")
    await core.say(i, text)


@tasks.loop(minutes=30)
async def backups():
    for name in core.db.backups_due(time.time() - 86400):
        vm = core.db.get(name)
        if not vm or vm["status"] not in ("running", "stopped"):
            continue
        core.db.update(name, status="busy")
        try:
            await core.call("snapshot", vm, action="create", slot=2)
            core.db.backup_done(name)
            core.db.log(name, "daily backup")
        except Exception:
            log.exception("daily backup of %s failed", name)
        finally:
            core.db.update(name, status=vm["status"])


# ---------- rewards and profile ----------
async def rewards(i):
    uid = i.user.id
    if core.db.setting("rewards") != "on":
        return await core.say(i, "Rewards are not enabled here.")
    if not core.allowed(uid):
        return await core.say(i, "Your account is not approved yet.")

    async def claim(i2):
        if core.db.claim(i2.user.id, DAILY_COINS):
            await core.say(i2, f"{e('coin')} +{DAILY_COINS} coins. You have **{core.db.coins(i2.user.id)}**.")
        else:
            await core.say(i2, "Already claimed. Come back tomorrow.")

    async def renew(i2):
        vms = core.db.all(i2.user.id)
        if not vms:
            return await core.say(i2, "Deploy a server first.")

        async def run(i3, name):
            if not core.db.renew_with_coins(name, i3.user.id, RENEW_COST, RENEW_DAYS):
                return await core.say(i3, f"You need {RENEW_COST} coins.")
            core.db.log(name, "renewed with coins")
            await core.say(i3, f"{e('gift')} `{name}` renewed for {RENEW_DAYS} days.")

        menu = ("Choose a server", [core.option(v["name"], v["name"]) for v in vms[:25]])
        await core.say(i2, f"{RENEW_COST} coins = {RENEW_DAYS} days.", view=core.Choose(run, menu))

    grey = discord.ButtonStyle.secondary
    view = core.Buttons([("Claim daily", core.OK, 0, claim), ("Renew with coins", grey, 0, renew)],
                        check=lambda user: user == uid)
    await core.say(i, f"{e('coin')} Balance: **{core.db.coins(uid)}** coins\n"
                      f"{e('gift')} {DAILY_COINS} coins every day, {RENEW_COST} coins buy {RENEW_DAYS} days.", view=view)


async def profile(i):
    uid = i.user.id
    vms = core.db.all(uid)
    role = f"{e('crown')} Admin" if core.is_admin(uid) else f"{e('heart')} Member"
    lines = "\n".join(f"{e('online') if v['status'] == 'running' else e('offline')} `{v['name']}`  "
                      f"expires <t:{v['expires']}:R>" for v in vms[:10])
    await core.say(i, embed=core.panel(f"Profile  •  {i.user.display_name}",
                   f"{role}\n{e('coin')} **{core.db.coins(uid)}** coins\n{e('server')} **{len(vms)}** server(s)\n"
                   f"{e('bolt')} Bot uptime {uptime()}\n\n{lines}"))


# ---------- admin extras ----------
def fits(vm, plan):
    """Upgrades only (disks cannot shrink), and only if the node has room."""
    new, old = config.PLANS[plan], config.PLANS[vm["plan"]]
    if new[1] < old[1]:
        return False
    used = core.db.used()
    return all(used[k] - old[n] + new[n] <= config.CAPACITY[k] for n, k in enumerate(("ram", "disk", "cpu")))


async def change_plan(i):
    async def run(i2, f):
        name, plan = f["name"], f["plan"].lower()
        vm = core.db.get(name)
        if not vm or plan not in config.PLANS or not fits(vm, plan):
            return await core.say(i2, "Check the name and plan. Only upgrades that fit the node are allowed.")
        await i2.response.defer(ephemeral=True, thinking=True)
        if (await core.operate(i2, name, "resize", plan=plan))[0]:
            core.db.update(name, plan=plan)
            await core.say(i2, f"{e('fire')} `{name}` is now **{plan}**.")

    await i.response.send_modal(core.Ask("Upgrade a server", run, name=("Server name", {"max_length": 24}),
                                         plan=("Plan: " + ", ".join(config.PLANS), {"max_length": 10})))


async def grant(i):
    async def run(i2, f):
        target = core.user_id(f["user"])
        if not target or not (f["coins"].isdigit() and 0 < int(f["coins"]) <= 100000):
            return await core.say(i2, "Enter a user ID and 1 to 100000 coins.")
        core.db.add_coins(target, int(f["coins"]))
        await core.say(i2, f"{e('coin')} Sent {f['coins']} coins to <@{target}>.")

    await i.response.send_modal(core.Ask("Grant coins", run, user=core.USER_FIELD,
                                         coins=("Coins", {"max_length": 6})))


async def gallery(i, page=0):
    """Every animated emoji the bot owns, 40 to a page."""
    names = [n for n in emojis.NAMES if n in emojis.loaded]
    if not names:
        return await core.say(i, "No custom emojis are uploaded yet. Check the bot log.")
    pages = (len(names) + 39) // 40
    page %= pages
    shown = " ".join(e(n) for n in names[page * 40:page * 40 + 40])

    def go(step):
        async def press(i2):
            await gallery(i2, page + step)
        return press

    grey = discord.ButtonStyle.secondary
    view = core.Buttons([("Back", grey, 0, go(-1)), ("Next", grey, 0, go(1))], check=core.is_admin)
    await core.say(i, embed=core.panel(f"Emoji gallery  •  {page + 1}/{pages}",
                   f"{shown}\n\n**{len(names)} of {len(emojis.NAMES)}** uploaded"), view=view)


def toggle(key, label):
    async def flip(i):
        core.db.setting(key, "off" if core.db.setting(key) == "on" else "on")
        await core.say(i, f"{label}: **{core.db.setting(key)}**")
    return flip
