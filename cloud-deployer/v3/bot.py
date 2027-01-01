import asyncio
import json
import logging
import secrets
import time
from typing import Union

import discord
from discord import app_commands
from discord.ext import commands, tasks

import anim
import config
from db import DB

log = logging.getLogger("zenero")
ACCENT, GREEN, AMBER, RED = 0x8B0000, 0x760A0A, 0xA31515, 0x5C0000
DOT = {"running": "🟢", "stopped": "⚪", "suspended": "🔴", "busy": "🟡", "failed": "🔴"}
db: DB = None
queue = asyncio.Semaphore(2)


def panel(title, text="", color=ACCENT):
    return discord.Embed(title=title, description=text, color=color).set_footer(text=f"{config.BRAND}  •  V3")


async def call(op, vm=None, **data):
    if vm is not None:
        data.update(name=vm["name"], owner=vm["owner"])
    reader, writer = await asyncio.open_unix_connection(config.SOCKET)
    try:
        writer.write(json.dumps({"op": op, **data}).encode() + b"\n")
        reply = json.loads(await asyncio.wait_for(reader.readline(), 900))
    finally:
        writer.close()
    if not reply["ok"]:
        raise RuntimeError(f"{op} failed")
    return reply["data"]


def specs(plan):
    ram, disk, cpu = config.PLANS[plan]
    return f"{ram / 1024:g} GB RAM • {cpu} vCPU • {disk} GB disk"


def card(vm):
    return panel(f"{DOT[vm['status']]}  {vm['name']}",
                 f"**Status**  {vm['status']}\n**System**  {config.IMAGES[vm['image']][0]}\n"
                 f"**Plan**  {vm['plan'].title()} ({specs(vm['plan'])})\n**Type**  KVM virtual machine\n"
                 f"**Private IP**  `{config.private_ip(vm['port'])}`\n**Expires**  <t:{vm['expires']}:R>")


def login(vm, password=None, user=None):
    who = f"{vm['name']}.u{user}" if user else vm["name"]
    secret = f"Password (shown once)```{password}```" if password else "Forgot it? Use New password.\n"
    return panel(f"Access  •  {vm['name']}",
                 f"```ssh -p {config.PUBLIC_PORT} {who}@{config.PUBLIC_HOST}```{secret}", GREEN)


def new_password():
    return secrets.token_urlsafe(18)


async def deliver(user, embed):
    try:
        await user.send(embed=embed)
        return True
    except discord.HTTPException:
        return False


async def provision(user, image, plan):
    """Create a VM owned by `user`; the password goes to their DM only."""
    if db.setting("maintenance") == "on" and user.id not in config.ADMIN_IDS:
        raise ValueError("Maintenance mode: new deployments are paused.")
    vm = db.reserve(user.id, image, plan)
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
    vm = db.get(vm["name"])
    return vm, password, await deliver(user, login(vm, password))


async def operate(interaction, vm, op, **data):
    """Lock an instance, run one manager operation, restore its status."""
    vm = db.get(vm["name"], vm["owner"])
    if vm and op in ("start", "restart", "reinstall") and vm["expires"] < time.time():
        await interaction.followup.send("Expired. Renew first.", ephemeral=True)
        return False, None
    if not vm or vm["status"] not in ("running", "stopped"):
        await interaction.followup.send("Not available right now (busy, suspended or deleted).", ephemeral=True)
        return False, None
    db.update(vm["name"], status="busy")
    status = vm["status"]
    try:
        result = await call(op, vm, **data)
        if op != "stats":
            db.log(vm["name"], op)
        status = {"start": "running", "restart": "running", "reinstall": "running", "stop": "stopped"}.get(op, status)
        return True, result
    except Exception:
        log.exception("%s %s failed", op, vm["name"])
        await interaction.followup.send("That did not work. Try again.", ephemeral=True)
        return False, None
    finally:
        db.update(vm["name"], status=status)


# ---------- views ----------
class Choose(discord.ui.View):
    """One or two dropdowns followed by a confirm button."""

    def __init__(self, action, *menus, label="Confirm", style=discord.ButtonStyle.danger):
        super().__init__(timeout=300)
        self.values = [None] * len(menus)
        for i, (placeholder, options) in enumerate(menus):
            select = discord.ui.Select(placeholder=placeholder, options=options)
            select.callback = self.picker(i, select)
            self.add_item(select)
        button = discord.ui.Button(label=label, style=style)

        async def go(interaction):
            if self.is_finished():
                return
            if None in self.values:
                return await interaction.response.send_message("Pick from the menu first.", ephemeral=True)
            self.stop()
            await interaction.response.edit_message(view=None)
            await action(interaction, *self.values)

        button.callback = go
        self.add_item(button)

    def picker(self, index, select):
        async def pick(interaction):
            self.values[index] = select.values[0]
            await interaction.response.defer()
        return pick


def image_menu(keys):
    return "Operating system", [discord.SelectOption(label=config.IMAGES[k][0], value=k) for k in keys]


def bar(used, total):
    filled = round(10 * min(used / max(total, 1), 1))
    return "▰" * filled + "▱" * (10 - filled)


class Extras(discord.ui.View):
    """Second control row: live usage, one-click apps and history."""

    @discord.ui.button(label="Live usage", style=discord.ButtonStyle.danger, row=3)
    async def usage(self, i, b):
        await i.response.defer(ephemeral=True, thinking=True)
        ok, s = await operate(i, db.get(self.name), "stats")
        if ok:
            await i.followup.send(embed=panel(
                f"Usage  •  {self.name}",
                f"**CPU**  {bar(s['load'], s['cpu'])}  load {s['load']:.2f} / {s['cpu']}\n"
                f"**RAM**  {bar(s['ram_used'], s['ram'])}  {s['ram_used']} / {s['ram']} MB\n"
                f"**Disk**  {bar(s['disk_used'], s['disk'])}  {s['disk_used']} / {s['disk']} MB\n"
                f"**Uptime**  {s['uptime']}"), ephemeral=True)

    @discord.ui.button(label="Install apps", style=discord.ButtonStyle.danger, row=3)
    async def apps(self, i, b):
        async def run(i2, app):
            await i2.followup.send("Installing. This can take a few minutes.", ephemeral=True)
            ok, _ = await operate(i2, db.get(self.name), "app", app=app)
            if ok:
                await i2.followup.send(f"{config.APPS[app][0]} is installed.", ephemeral=True)

        options = [discord.SelectOption(label=label, value=k) for k, (label, _) in config.APPS.items()]
        await i.response.send_message(view=Choose(run, ("Choose an app", options), label="Install"), ephemeral=True)

    @discord.ui.button(label="History", row=3)
    async def history(self, i, b):
        lines = "\n".join(f"<t:{e['at']}:R>  {e['text']}" for e in db.history(self.name))
        await i.response.send_message(embed=panel(f"History  •  {self.name}", lines or "Nothing yet."), ephemeral=True)


class Manage(Extras):
    def __init__(self, vm):
        super().__init__(timeout=600)
        self.name, self.owner = vm["name"], vm["owner"]

    async def interaction_check(self, interaction):
        if interaction.user.id != self.owner or not db.get(self.name, self.owner):
            await interaction.response.send_message("This panel is no longer yours.", ephemeral=True)
            return False
        return True

    async def power(self, interaction, op):
        await interaction.response.defer()
        ok, _ = await operate(interaction, db.get(self.name), op)
        if ok:
            await interaction.edit_original_response(embed=card(db.get(self.name)), view=self)

    @discord.ui.button(label="Start", style=discord.ButtonStyle.danger)
    async def start(self, i, b):
        await self.power(i, "start")

    @discord.ui.button(label="Stop")
    async def stop_vm(self, i, b):
        await self.power(i, "stop")

    @discord.ui.button(label="Reboot")
    async def reboot(self, i, b):
        await self.power(i, "restart")

    @discord.ui.button(label="Refresh")
    async def refresh(self, i, b):
        await i.response.edit_message(embed=card(db.get(self.name)), view=self)

    @discord.ui.button(label="Access", style=discord.ButtonStyle.danger, row=1)
    async def access(self, i, b):
        await i.response.send_message(embed=login(db.get(self.name)), ephemeral=True)

    @discord.ui.button(label="New password", row=1)
    async def password(self, i, b):
        await i.response.defer(ephemeral=True, thinking=True)
        secret = new_password()
        ok, _ = await operate(i, db.get(self.name), "passwd", password=secret)
        if ok:
            await i.followup.send(embed=login(db.get(self.name), secret), ephemeral=True)

    @discord.ui.button(label="Snapshots", row=1)
    async def snapshots(self, i, b):
        actions = [discord.SelectOption(label=f"{a.title()} slot {s}", value=f"{a}:{s}")
                   for a in ("create", "restore", "delete") for s in (1, 2)]

        async def run(i2, choice):
            action, slot = choice.split(":")
            await i2.followup.send("Working. The VM restarts if it was running.", ephemeral=True)
            ok, _ = await operate(i2, db.get(self.name), "snapshot", action=action, slot=int(slot))
            if ok:
                await i2.followup.send(f"Snapshot {action} on slot {slot} done.", ephemeral=True)

        await i.response.send_message(
            embed=panel("Snapshots", "Two slots. Restore overwrites the current disk.\n"
                        "Snapshots live on the same server, so keep your own backups too.", AMBER),
            view=Choose(run, ("Choose an action", actions)), ephemeral=True)

    @discord.ui.button(label="Reinstall OS", style=discord.ButtonStyle.danger, row=2)
    async def reinstall(self, i, b):
        info = await call("info")

        async def run(i2, image):
            await i2.followup.send("Reinstalling. This takes a few minutes.", ephemeral=True)
            secret = new_password()
            ok, _ = await operate(i2, db.get(self.name), "reinstall", image=image, password=secret)
            if ok:
                db.update(self.name, image=image)
                embed = login(db.get(self.name), secret)
                if not await deliver(i2.user, embed):
                    await i2.followup.send(embed=embed, ephemeral=True)

        await i.response.send_message(
            embed=panel("Reinstall", "**All data and snapshots are erased.** Plan and expiry stay the same.", RED),
            view=Choose(run, image_menu(info["images"]), label="Erase and reinstall",
                        style=discord.ButtonStyle.danger), ephemeral=True)

    @discord.ui.button(label="Delete", style=discord.ButtonStyle.danger, row=2)
    async def delete(self, i, b):
        async def run(i2):
            ok, _ = await operate(i2, db.get(self.name), "delete")
            if ok:
                db.delete(self.name)
                await i2.followup.send("Deleted.", ephemeral=True)

        await i.response.send_message(embed=panel("Delete", f"**{self.name}** and its data will be gone.", RED),
                                      view=Choose(run, label="Delete forever", style=discord.ButtonStyle.danger),
                                      ephemeral=True)


# ---------- customer commands ----------
class Bot(commands.Bot):
    async def on_ready(self):
        if config.RENAME_TO and self.user.name != config.BRAND:  # Discord allows only a few renames per hour
            try:
                await self.user.edit(username=config.BRAND)
            except discord.HTTPException as e:
                logging.getLogger("zenero").warning("could not rename the bot: %s", e)

    async def setup_hook(self):
        await anim.load(self)
        global db
        db = db or DB(f"{config.DATA}/bot/zenero.db")
        try:
            running = (await call("info"))["running"]
        except Exception:
            running = []
        for vm in db.all():  # operations interrupted by a restart
            if vm["status"] == "busy":
                db.update(vm["name"], status="running" if vm["name"] in running else "stopped")
        if config.GUILD_ID:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        expiry.start()


intents = discord.Intents.default()
intents.members = True
bot = Bot(command_prefix=commands.when_mentioned, intents=intents)


async def mine(interaction, current):
    return [app_commands.Choice(name=f"{v['name']} ({v['status']})", value=v["name"])
            for v in db.all(interaction.user.id) if current in v["name"]][:25]


@bot.tree.command(description="Deploy your own VPS")
async def deploy(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        images = (await call("info"))["images"]
    except Exception:
        return await interaction.followup.send("Provisioning is offline.", ephemeral=True)
    plans = [discord.SelectOption(label=f"{p.title()}  ({db.left(p)} left)", value=p, description=specs(p))
             for p in config.PLANS if db.left(p)]
    if not plans:
        return await interaction.followup.send(embed=panel("Out of stock", "The node is full.", RED), ephemeral=True)

    async def run(i, image, plan):
        await i.followup.send(embed=panel("Deploying", "Creating your VM and booting it. 2–5 minutes.", AMBER),
                              ephemeral=True)
        try:
            vm, password, sent = await provision(i.user, image, plan)
        except ValueError as e:
            return await i.followup.send(embed=panel("Not deployed", str(e), RED), ephemeral=True)
        await i.followup.send("Ready. Login details are in your DMs." if sent else None,
                              embed=card(vm) if sent else login(vm, password), ephemeral=True)

    await interaction.followup.send(embed=panel("Deploy a VPS", "Choose a system and a plan."),
                                    view=Choose(run, image_menu(images), ("Plan", plans), label="Deploy"), ephemeral=True)


@bot.tree.command(name="panel", description="Control your VPS")
@app_commands.autocomplete(instance=mine)
async def manage(interaction: discord.Interaction, instance: str = ""):
    vms = db.all(interaction.user.id)
    vm = db.get(instance, interaction.user.id) if instance else (vms[0] if vms else None)
    if not vm:
        return await interaction.response.send_message("No instance found. Use /deploy.", ephemeral=True)
    await interaction.response.send_message(embed=card(vm), view=Manage(vm), ephemeral=True)


@bot.tree.command(description="What can be deployed right now")
async def stock(interaction: discord.Interaction):
    used, cap = db.used(), config.CAPACITY
    lines = [f"**{p.title()}**  {specs(p)}\n{f'🟢 {db.left(p)} available' if db.left(p) else '🔴 Out of stock'}"
             for p in config.PLANS]
    lines.append(f"Node: RAM {used['ram'] / 1024:g}/{cap['ram'] / 1024:g} GB • vCPU {used['cpu']}/{cap['cpu']}"
                 f" • disk {used['disk']}/{cap['disk']} GB")
    await interaction.response.send_message(embed=panel("Stock", "\n\n".join(lines)))


@bot.tree.command(description="Redeem a renewal code")
@app_commands.autocomplete(instance=mine)
@app_commands.checks.cooldown(3, 600)
async def renew(interaction: discord.Interaction, instance: str, code: str):
    try:
        expires = db.redeem(instance, interaction.user.id, code)
    except ValueError as e:
        return await interaction.response.send_message(str(e), ephemeral=True)
    if db.get(instance)["status"] == "suspended" and db.setting("banned:" + instance) != "yes":
        db.update(instance, status="stopped")
    await interaction.response.send_message(f"Renewed until <t:{expires}:F>.", ephemeral=True)


@bot.tree.command(description="Give a friend their own login")
@app_commands.autocomplete(instance=mine)
@app_commands.choices(access=[app_commands.Choice(name="Limited (no sudo)", value="limited"),
                              app_commands.Choice(name="Root (full control)", value="root")])
async def share(interaction: discord.Interaction, instance: str, friend: discord.User,
                access: app_commands.Choice[str]):
    await interaction.response.defer(ephemeral=True)
    vm = db.get(instance, interaction.user.id)
    if not vm or vm["status"] != "running" or friend.bot or friend.id == interaction.user.id:
        return await interaction.followup.send("Pick your running instance and another person.", ephemeral=True)
    secret = new_password()
    ok, _ = await operate(interaction, vm, "share", user=friend.id, password=secret, root=access.value == "root")
    if ok:
        embed = login(vm, secret, friend.id)
        sent = await deliver(friend, embed)
        await interaction.followup.send("Sent by DM." if sent else "Their DMs are closed. Pass this on privately.",
                                        **({} if sent else {"embed": embed}), ephemeral=True)


@bot.tree.command(description="Remove a friend's login")
@app_commands.autocomplete(instance=mine)
async def unshare(interaction: discord.Interaction, instance: str, friend: discord.User):
    await interaction.response.defer(ephemeral=True)
    vm = db.get(instance, interaction.user.id)
    if not vm:
        return await interaction.followup.send("Instance not found.", ephemeral=True)
    ok, _ = await operate(interaction, vm, "unshare", user=friend.id)
    if ok:
        await interaction.followup.send("Removed.", ephemeral=True)


# ---------- admin ----------
async def is_admin(interaction):
    return interaction.user.id in config.ADMIN_IDS


admin = app_commands.Group(name="admin", description="Administration",
                           default_permissions=discord.Permissions(administrator=True))


async def any_vm(interaction, current):
    if interaction.user.id not in config.ADMIN_IDS:
        return []
    return [app_commands.Choice(name=f"{v['name']} ({v['status']})", value=v["name"])
            for v in db.all() if current in v["name"]][:25]


@admin.command(description="Node and customer overview")
@app_commands.check(is_admin)
async def dashboard(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    info, vms = await call("info"), db.all()
    head = (f"**RAM**  {(info['ram'] - info['ram_free']) / 1024:.1f}/{info['ram'] / 1024:.1f} GB used\n"
            f"**Load**  {info['load']:.2f} on {info['cpus']} CPUs\n"
            f"**Disk**  {info['disk_free']}/{info['disk']} GB free\n"
            f"**VMs**  {len(vms)} total, {len(info['running'])} running\n"
            f"**Customers**  {len({v['owner'] for v in vms})}\n"
            f"**Maintenance**  {db.setting('maintenance') or 'off'}\n\n")
    rows = "\n".join(f"{DOT[v['status']]} `{v['name']}` <@{v['owner']}> {v['plan']} <t:{v['expires']}:R>"
                     for v in vms[:30])
    await interaction.followup.send(embed=panel("Dashboard", head + rows), ephemeral=True)


@admin.command(description="Deploy a VPS for a user or everyone with a role")
@app_commands.check(is_admin)
@app_commands.choices(image=[app_commands.Choice(name=v[0], value=k) for k, v in config.IMAGES.items()],
                      plan=[app_commands.Choice(name=p.title(), value=p) for p in config.PLANS])
async def give(interaction: discord.Interaction, target: Union[discord.Member, discord.Role],
               image: app_commands.Choice[str], plan: app_commands.Choice[str]):
    await interaction.response.defer(ephemeral=True)
    if isinstance(target, discord.Role):
        people = [] if target.is_default() else [
            m async for m in interaction.guild.fetch_members(limit=None) if target in m.roles and not m.bot]
    else:
        people = [] if target.bot else [target]
    if not people or len(people) > db.left(plan.value):
        return await interaction.followup.send(f"{len(people)} people, {db.left(plan.value)} in stock. Nothing done.", ephemeral=True)
    await interaction.followup.send(f"Deploying {len(people)}.", ephemeral=True)
    for person in people:
        try:
            vm, _, sent = await provision(person, image.value, plan.value)
            result = f"{vm['name']} " + ("sent by DM" if sent else "DMs closed: they use /panel → New password")
        except ValueError as e:
            result = str(e)
        try:
            await interaction.followup.send(f"{person.mention}: {result}", ephemeral=True)
        except discord.HTTPException:
            log.info("give %s: %s", person.id, result)


@admin.command(description="Suspend or unsuspend an instance")
@app_commands.check(is_admin)
@app_commands.autocomplete(instance=any_vm)
async def suspend(interaction: discord.Interaction, instance: str, on: bool):
    await interaction.response.defer(ephemeral=True)
    vm = db.get(instance)
    if not vm or vm["status"] == "busy":
        return await interaction.followup.send("Not found or busy.", ephemeral=True)
    if on:
        await call("stop", vm)
    db.setting("banned:" + instance, "yes" if on else "no")
    db.update(instance, status="suspended" if on else "stopped")
    await interaction.followup.send("Done.", ephemeral=True)


@admin.command(name="delete", description="Delete any instance")
@app_commands.check(is_admin)
@app_commands.autocomplete(instance=any_vm)
async def admin_delete(interaction: discord.Interaction, instance: str):
    vm = db.get(instance)
    if not vm or vm["status"] == "busy":
        return await interaction.response.send_message("Not found or busy.", ephemeral=True)

    async def run(i):
        await call("delete", vm)
        db.delete(instance)
        await i.followup.send("Deleted.", ephemeral=True)

    await interaction.response.send_message(
        f"Delete {instance} of <@{vm['owner']}>?", ephemeral=True,
        view=Choose(run, label="Delete forever", style=discord.ButtonStyle.danger))


@admin.command(description="Create renewal codes")
@app_commands.check(is_admin)
async def code(interaction: discord.Interaction, days: app_commands.Range[int, 1, 365],
               count: app_commands.Range[int, 1, 20] = 1):
    await interaction.response.send_message("```\n" + "\n".join(db.new_codes(count, days)) + "\n```Shown once.",
                                            ephemeral=True)


@admin.command(description="Pause or resume new deployments")
@app_commands.check(is_admin)
async def maintenance(interaction: discord.Interaction, on: bool):
    db.setting("maintenance", "on" if on else "off")
    await interaction.response.send_message(f"Maintenance {'on' if on else 'off'}.", ephemeral=True)


@admin.command(description="Change an instance's plan")
@app_commands.check(is_admin)
@app_commands.autocomplete(instance=any_vm)
@app_commands.choices(plan=[app_commands.Choice(name=p.title(), value=p) for p in config.PLANS])
async def resize(interaction: discord.Interaction, instance: str, plan: app_commands.Choice[str]):
    await interaction.response.defer(ephemeral=True)
    vm = db.get(instance)
    if not vm:
        return await interaction.followup.send("Not found.", ephemeral=True)
    used, old, new = db.used(), config.PLANS[vm["plan"]], config.PLANS[plan.value]
    if any(used[k] - old[i] + new[i] > config.CAPACITY[k] for i, k in enumerate(("ram", "disk", "cpu"))):
        return await interaction.followup.send("Not enough capacity on this node.", ephemeral=True)
    if new[1] < old[1]:
        return await interaction.followup.send("A disk cannot shrink. Pick a plan with an equal or larger disk.",
                                               ephemeral=True)
    ok, _ = await operate(interaction, vm, "resize", plan=plan.value)
    if ok:
        db.update(instance, plan=plan.value)
        await interaction.followup.send(f"{instance} is now {plan.name}.", ephemeral=True)


@admin.command(description="Send a notice to every customer")
@app_commands.check(is_admin)
async def announce(interaction: discord.Interaction, message: str):
    await interaction.response.defer(ephemeral=True)
    owners, sent = {v["owner"] for v in db.all()}, 0
    for owner in owners:
        try:
            sent += await deliver(await bot.fetch_user(owner), panel("Announcement", message, AMBER))
        except discord.HTTPException:
            pass
    await interaction.followup.send(f"Delivered to {sent} of {len(owners)} customers.", ephemeral=True)


@admin.command(description="Answer a support ticket")
@app_commands.check(is_admin)
async def reply(interaction: discord.Interaction, customer: discord.User, message: str):
    sent = await deliver(customer, panel("Support reply", message, GREEN))
    await interaction.response.send_message("Sent." if sent else "Their DMs are closed.", ephemeral=True)


bot.tree.add_command(admin)


@bot.tree.command(description="Ask the team for help")
@app_commands.checks.cooldown(2, 600)
async def support(interaction: discord.Interaction, message: app_commands.Range[str, 10, 1000]):
    await interaction.response.defer(ephemeral=True)
    ticket = "T-" + secrets.token_hex(3).upper()
    text = f"From <@{interaction.user.id}> (`{interaction.user.id}`)\n\n{message}"
    sent = 0
    for admin_id in config.ADMIN_IDS:
        try:
            sent += await deliver(await bot.fetch_user(admin_id), panel(f"Ticket {ticket}", text, AMBER))
        except discord.HTTPException:
            pass
    await interaction.followup.send(f"Ticket {ticket} sent." if sent else "Support is unreachable right now.",
                                    ephemeral=True)


@bot.tree.command(name="help", description="How to use this service")
async def help_(interaction: discord.Interaction):
    await interaction.response.send_message(embed=panel(
        f"{config.BRAND}  •  Help",
        "`/stock`  see what is available\n`/deploy`  create your VPS\n`/panel`  power, access, password, "
        "reinstall, snapshots, usage, apps, history\n`/share` `/unshare`  give a friend a login\n"
        "`/renew`  redeem a code\n`/support`  contact the team"), ephemeral=True)


@bot.tree.error
async def on_error(interaction, error):
    if isinstance(error, app_commands.CommandOnCooldown):
        message = "Too many attempts. Try later."
    elif isinstance(error, app_commands.CheckFailure):
        message = "You are not authorised."
    else:
        log.error("command failed", exc_info=error)
        message = "Something went wrong."
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(message, ephemeral=True)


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
                text = f"{vm['name']} expired and is suspended. Renew with /renew."
            else:
                text = f"{vm['name']} expires <t:{vm['expires']}:R>."
            db.update(vm["name"], warned=level)
            await deliver(await bot.fetch_user(vm["owner"]), panel("Subscription", text, AMBER))
        except Exception:
            log.exception("expiry check failed for %s", vm["name"])


expiry.before_loop(bot.wait_until_ready)

if __name__ == "__main__":
    bot.run(config.TOKEN, root_logger=True)
