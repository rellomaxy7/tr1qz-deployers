import asyncio
import json
import logging
import secrets
import time
from typing import Union

import discord
from discord import app_commands
from discord.ext import commands, tasks

import config
from agent import KEY
from database import Database

log = logging.getLogger("zenero")
ACCENT, GREEN, RED, AMBER = 0xE50914, 0xC1121F, 0x8B0000, 0xFF4D4D
db = Database(config.DATABASE_PATH)
queue = asyncio.Semaphore(config.MAX_CONCURRENT)
busy: set[str] = set()


def panel(title, text="", color=ACCENT):
    e = discord.Embed(title=title, description=text, color=color)
    e.set_footer(text=f"{config.BRAND}  •  V1")
    return e


async def agent(op, **data):
    reader, writer = await asyncio.open_unix_connection(config.AGENT_SOCKET, limit=2**20)
    try:
        writer.write(json.dumps({"op": op, **data}).encode() + b"\n")
        await writer.drain()
        reply = json.loads(await asyncio.wait_for(reader.readline(), 1300))
    finally:
        writer.close()
    if not reply["ok"]:
        raise RuntimeError(f"agent operation failed: {op}")
    return reply["data"]


def access_panel(i, password=None):
    port = config.PUBLIC_PORTS.get(str(i["port"]), i["port"])
    secret = (f"Password (shown only now)```{password}```" if password
              else "Forgot the password? Use /vps newpass.\n")
    return panel(f"Access  •  {i['name']}",
                 f"```ssh -p {config.ROUTER_PORT} {i['name']}@{config.PUBLIC_HOST}```{secret}Expires <t:{i['expires']}:F>", GREEN)


# ---------- deployment ----------
async def deploy(interaction, image, plan):
    owner = interaction.user.id
    try:
        name, port = await db.reserve(owner, image, plan)
    except ValueError as e:
        return await interaction.edit_original_response(embed=panel("Unavailable", str(e), AMBER), view=None)
    password = secrets.token_urlsafe(18)
    stages = [("Create instance", "create", {"image": image, "plan": plan}),
              ("Install and secure SSH", "ssh", {"password": password}),
              ("Connect SSH route", "route", {})]

    async def show(done, note="", color=ACCENT):
        lines = [f"{'✓' if n < done else '·'}  0{n + 1}  {s[0]}" for n, s in enumerate(stages)]
        try:
            await interaction.edit_original_response(
                embed=panel(f"Deploying {name}", "\n".join(lines) + f"\n\n{note}", color), view=None)
        except discord.HTTPException:
            pass  # the interaction token expires after 15 minutes

    done, result = 0, None
    try:
        await show(0, "Queued" if queue.locked() else "Working")
        async with queue:
            for _, op, extra in stages:
                out = await agent(op, name=name, owner=owner, **extra)
                if op == "ssh":
                    result = out
                done += 1
                await show(done, "Working")
        async with db.tx() as c:
            await c.execute("UPDATE instances SET status='running', fingerprint=? WHERE name=?", (result, name))
    except Exception:
        log.exception("deployment %s failed", name)
        await show(done, f"Failed at stage 0{done + 1}. Support reference: `{name}`", RED)
        await discard(name, owner)
        return
    await db.log(owner, "deploy", name)
    info = access_panel(await db.get(owner, name), password)
    await show(done, "Deployment complete.", GREEN)
    try:
        await interaction.user.send(embed=info)
    except discord.HTTPException:
        try:
            await interaction.followup.send("Your DMs are closed.", embed=info, ephemeral=True)
        except discord.HTTPException:
            pass  # still available through /vps access


async def discard(name, owner):
    """Release a reservation only once the container is confirmed gone."""
    try:
        await agent("delete", name=name, owner=owner)
        await db.set_status(name, "deleted")
    except Exception:
        log.exception("cleanup of %s failed; reservation kept", name)
        await db.set_status(name, "failed")


class Confirm(discord.ui.View):
    def __init__(self, action, style=discord.ButtonStyle.danger):
        super().__init__(timeout=300)
        self.action = action
        self.ok.style = style

    @discord.ui.button(label="Confirm")
    async def ok(self, interaction, button):
        if self.is_finished():
            return
        self.stop()
        await interaction.response.edit_message(view=None)
        await self.action(interaction)


class Wizard(discord.ui.View):
    def __init__(self, available):
        super().__init__(timeout=300)
        self.image = self.plan = None
        self.os.options = [discord.SelectOption(label=k, value=v) for k, v in config.IMAGES.items() if v in available]
        self.size.options = [discord.SelectOption(label=k.title(), value=k, description=f"{r} MB / {d} GB / {c} vCPU")
                             for k, (r, d, c) in config.PLANS.items()]

    @discord.ui.select(placeholder="Operating system")
    async def os(self, interaction, select):
        self.image = select.values[0]
        await interaction.response.defer()

    @discord.ui.select(placeholder="Resource plan")
    async def size(self, interaction, select):
        self.plan = select.values[0]
        await interaction.response.defer()

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.danger)
    async def go(self, interaction, button):
        if not (self.image and self.plan):
            return await interaction.response.send_message("Choose a system and a plan first.", ephemeral=True)
        image, plan = self.image, self.plan
        ram, disk, cpu = config.PLANS[plan]
        await interaction.response.send_message(
            embed=panel("Review deployment", f"**System**  {image}\n**RAM**  {ram} MB\n**Disk**  {disk} GB\n"
                        f"**CPU**  {cpu} vCPU\n**Access**  root with password"),
            view=Confirm(lambda i: deploy(i, image, plan)), ephemeral=True)


# ---------- commands ----------
class Bot(commands.Bot):
    async def on_ready(self):
        if config.RENAME_TO and self.user.name != config.BRAND:  # Discord allows only a few renames per hour
            try:
                await self.user.edit(username=config.BRAND)
            except discord.HTTPException as e:
                logging.getLogger("zenero").warning("could not rename the bot: %s", e)

    async def setup_hook(self):
        await db.open()
        # Recover deployments interrupted by a restart.
        for r in await db.rows("SELECT name, owner FROM instances WHERE status='deploying'"):
            await discard(r["name"], r["owner"])
        if config.GUILD_ID:
            guild = discord.Object(id=config.GUILD_ID)
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
        else:
            await self.tree.sync()
        expiry.start()


intents = discord.Intents.default()
intents.members = True  # needed to list a role's members
bot = Bot(command_prefix=commands.when_mentioned, intents=intents)
vps = app_commands.Group(name="vps", description="Manage your instances")
admin = app_commands.Group(name="admin", description="Administration",
                           default_permissions=discord.Permissions(administrator=True))


async def own_instances(interaction, current):
    return [app_commands.Choice(name=f"{r['name']} ({r['status']})", value=r["name"])
            for r in await db.mine(interaction.user.id) if current in r["name"]][:25]


async def lookup(interaction, name):
    inst = await db.get(interaction.user.id, name)
    if not inst:
        await interaction.response.send_message("Instance not found.", ephemeral=True)
    return inst


@bot.tree.command(name="deploy", description="Deploy a new instance")
async def deploy_cmd(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        available = await agent("images")
        if not available:
            raise RuntimeError("no images")
    except Exception:
        log.exception("deploy unavailable")
        return await interaction.followup.send(embed=panel("Unavailable", "Provisioning is offline.", RED))
    await interaction.followup.send(embed=panel("Deploy an instance", "Choose a system and a plan."),
                                    view=Wizard(available))


@bot.tree.command(description="See how many servers are available")
async def stock(interaction: discord.Interaction):
    used = await db.usage()
    live = await db.rows("SELECT 1 FROM instances WHERE status!='deleted'")
    ports = max(0, config.PORT_END - config.PORT_START + 1 - len(live))
    lines = []
    for name, (ram, disk, cpu) in config.PLANS.items():
        need = {"ram": ram, "disk": disk, "cpu": cpu}
        left = max(0, min((config.CAPACITY[k] - used[k]) // need[k] for k in need))
        state = f"{left} available" if left else "Out of stock"
        lines.append(f"**{name.title()}**  {ram / 1024:g} GB RAM, {disk} GB disk, {cpu} vCPU\n{state}")
    c = config.CAPACITY
    lines.append(f"Node used: RAM {used['ram'] / 1024:g}/{c['ram'] / 1024:g} GB, "
                 f"vCPU {used['cpu']}/{c['cpu']}, disk {used['disk']}/{c['disk']} GB")
    await interaction.response.send_message(embed=panel("Stock", "\n\n".join(lines)))


@bot.tree.command(description="List your instances")
async def myvps(interaction: discord.Interaction):
    rows = await db.mine(interaction.user.id)
    text = "\n\n".join(f"**{r['name']}**  `{r['status']}`\n{r['image']}  •  {r['ram']} MB  •  {r['disk']} GB  •  "
                       f"{r['cpu']} vCPU\nExpires <t:{r['expires']}:R>" for r in rows)
    await interaction.response.send_message(embed=panel("Your instances", text or "None yet."), ephemeral=True)


async def power(interaction, name, op, status):
    inst = await lookup(interaction, name)
    if not inst:
        return
    if inst["status"] not in ("running", "stopped") or (op != "stop" and inst["expires"] < time.time()):
        return await interaction.response.send_message("Not available: expired, suspended or not ready.",
                                                       ephemeral=True)
    if name in busy:
        return await interaction.response.send_message("Another operation is in progress.", ephemeral=True)
    busy.add(name)
    try:
        await interaction.response.defer(ephemeral=True)
        await agent(op, name=name, owner=interaction.user.id)
        await db.set_status(name, status)
        await db.log(interaction.user.id, op, name)
        await interaction.followup.send(embed=panel(name, f"Instance is now {status}.", GREEN), ephemeral=True)
    except Exception:
        log.exception("%s %s failed", op, name)
        await interaction.followup.send(embed=panel(name, f"Could not {op} the instance.", RED), ephemeral=True)
    finally:
        busy.discard(name)


@vps.command(description="Start an instance")
@app_commands.autocomplete(instance=own_instances)
async def start(interaction: discord.Interaction, instance: str):
    await power(interaction, instance, "start", "running")


@vps.command(description="Stop an instance")
@app_commands.autocomplete(instance=own_instances)
async def stop(interaction: discord.Interaction, instance: str):
    await power(interaction, instance, "stop", "stopped")


@vps.command(description="Restart an instance")
@app_commands.autocomplete(instance=own_instances)
async def reboot(interaction: discord.Interaction, instance: str):
    await power(interaction, instance, "restart", "running")


@vps.command(description="Show SSH address")
@app_commands.autocomplete(instance=own_instances)
async def access(interaction: discord.Interaction, instance: str):
    if inst := await lookup(interaction, instance):
        await interaction.response.send_message(embed=access_panel(inst), ephemeral=True)


@vps.command(description="Create a new root password")
@app_commands.autocomplete(instance=own_instances)
async def newpass(interaction: discord.Interaction, instance: str):
    inst = await lookup(interaction, instance)
    if not inst:
        return
    if inst["status"] != "running" or inst["expires"] < time.time():
        return await interaction.response.send_message("Start the instance first.", ephemeral=True)
    if instance in busy:
        return await interaction.response.send_message("Another operation is in progress.", ephemeral=True)
    busy.add(instance)
    try:
        await interaction.response.defer(ephemeral=True)
        password = secrets.token_urlsafe(18)
        await agent("passwd", name=instance, owner=interaction.user.id, password=password)
        await db.log(interaction.user.id, "newpass", instance)
        await interaction.followup.send(embed=access_panel(inst, password), ephemeral=True)
    except Exception:
        log.exception("password reset for %s failed", instance)
        await interaction.followup.send("Could not change the password.", ephemeral=True)
    finally:
        busy.discard(instance)


async def guest_change(interaction, instance, friend, op, **extra):
    """Ownership, state and lock checks shared by share and unshare."""
    inst = await lookup(interaction, instance)
    if not inst:
        return None
    problem = None
    if friend.bot or friend.id == interaction.user.id:
        problem = "Choose another person."
    elif inst["status"] != "running" or inst["expires"] < time.time():
        problem = "Start the instance first."
    elif instance in busy:
        problem = "Another operation is in progress."
    if problem:
        await interaction.response.send_message(problem, ephemeral=True)
        return None
    busy.add(instance)
    try:
        await interaction.response.defer(ephemeral=True)
        await agent(op, name=instance, owner=interaction.user.id, user=friend.id, **extra)
        await db.log(interaction.user.id, op, f"{instance}:{friend.id}")
        return inst
    except Exception:
        log.exception("%s on %s failed", op, instance)
        await interaction.followup.send("That did not work. Try again.", ephemeral=True)
        return None
    finally:
        busy.discard(instance)


@vps.command(description="Give a friend their own login")
@app_commands.autocomplete(instance=own_instances)
@app_commands.choices(access=[app_commands.Choice(name="Limited (no sudo)", value="limited"),
                              app_commands.Choice(name="Root (full control)", value="root")])
async def share(interaction: discord.Interaction, instance: str, friend: discord.User,
                access: app_commands.Choice[str]):
    password = secrets.token_urlsafe(18)
    inst = await guest_change(interaction, instance, friend, "share",
                              password=password, root=access.value == "root")
    if not inst:
        return
    port = config.PUBLIC_PORTS.get(str(inst["port"]), inst["port"])
    how = "Run `sudo -i` for root." if access.value == "root" else "Limited account: no sudo."
    info = panel(f"Shared access  •  {instance}",
                 f"```ssh -p {config.ROUTER_PORT} {instance}.u{friend.id}@{config.PUBLIC_HOST}```Password```{password}```{how}", GREEN)
    try:
        await friend.send(embed=info)
        await interaction.followup.send(f"Sent to {friend.mention} by DM ({access.value}).", ephemeral=True)
    except discord.HTTPException:
        await interaction.followup.send("Their DMs are closed. Pass this to them privately.",
                                        embed=info, ephemeral=True)


@vps.command(description="Remove a friend's login")
@app_commands.autocomplete(instance=own_instances)
async def unshare(interaction: discord.Interaction, instance: str, friend: discord.User):
    if await guest_change(interaction, instance, friend, "unshare"):
        await interaction.followup.send(f"Removed the login for {friend.mention}.", ephemeral=True)


@vps.command(description="Permanently delete an instance")
@app_commands.autocomplete(instance=own_instances)
async def delete(interaction: discord.Interaction, instance: str):
    inst = await lookup(interaction, instance)
    if not inst:
        return
    if inst["status"] == "deploying" or instance in busy:
        return await interaction.response.send_message("Wait for the current operation.", ephemeral=True)

    async def run(i):
        if instance in busy:
            return await i.followup.send("Another operation is in progress.", ephemeral=True)
        busy.add(instance)
        try:
            await discard(instance, i.user.id)
        finally:
            busy.discard(instance)
        await db.log(i.user.id, "delete", instance)
        gone = await db.get(i.user.id, instance) is None
        await i.followup.send("Deleted." if gone else "Deletion failed. Contact support.", ephemeral=True)

    await interaction.response.send_message(
        embed=panel("Delete instance", f"All data on **{instance}** will be lost.", RED),
        view=Confirm(run, discord.ButtonStyle.danger), ephemeral=True)


@vps.command(description="Redeem a renewal code")
@app_commands.autocomplete(instance=own_instances)
@app_commands.checks.cooldown(3, 600)
async def renew(interaction: discord.Interaction, instance: str, code: str):
    try:
        expires = await db.redeem(interaction.user.id, instance, code)
    except ValueError as e:
        return await interaction.response.send_message(str(e), ephemeral=True)
    await db.log(interaction.user.id, "renew", instance)
    await interaction.response.send_message(embed=panel("Renewed", f"Now expires <t:{expires}:F>.", GREEN),
                                            ephemeral=True)


async def is_admin(interaction):
    return interaction.user.id in config.ADMIN_IDS


@admin.command(name="generate-code", description="Create renewal codes")
@app_commands.check(is_admin)
async def generate_code(interaction: discord.Interaction, days: app_commands.Range[int, 1, 365],
                        count: app_commands.Range[int, 1, 20] = 1, customer: discord.User | None = None):
    codes = await db.generate_codes(count, days, customer.id if customer else None)
    await db.log(interaction.user.id, "generate-code", f"{count}x{days}d")
    await interaction.response.send_message("```\n" + "\n".join(codes) + "\n```Shown only once.", ephemeral=True)


async def provision(user, image, plan):
    """Deploy for someone else. The password goes only to that person's DM."""
    name, port = await db.reserve(user.id, image, plan)
    password = secrets.token_urlsafe(18)
    try:
        async with queue:
            await agent("create", name=name, owner=user.id, image=image, plan=plan)
            fingerprint = await agent("ssh", name=name, owner=user.id, password=password)
            await agent("route", name=name, owner=user.id)
        async with db.tx() as c:
            await c.execute("UPDATE instances SET status='running', fingerprint=? WHERE name=?", (fingerprint, name))
    except Exception:
        log.exception("deployment %s failed", name)
        await discard(name, user.id)
        raise ValueError(f"deployment failed, reference {name}")
    try:
        await user.send(embed=access_panel(await db.get(user.id, name), password))
        return f"{name}: sent by DM"
    except discord.HTTPException:
        return f"{name}: DMs closed. They should open DMs and run /vps newpass"


@admin.command(name="give", description="Deploy an instance for a user or a role")
@app_commands.check(is_admin)
@app_commands.choices(image=[app_commands.Choice(name=k, value=v) for k, v in config.IMAGES.items()],
                      plan=[app_commands.Choice(name=k.title(), value=k) for k in config.PLANS])
async def give(interaction: discord.Interaction, target: Union[discord.Member, discord.Role],
               image: app_commands.Choice[str], plan: app_commands.Choice[str]):
    await interaction.response.defer(ephemeral=True)
    if isinstance(target, discord.Role):
        if target.is_default():
            return await interaction.followup.send("@everyone is not allowed.", ephemeral=True)
        people = [m async for m in interaction.guild.fetch_members(limit=None)
                  if target in m.roles and not m.bot]
    else:
        people = [] if target.bot else [target]
    live = await db.rows("SELECT 1 FROM instances WHERE status!='deleted'")
    free = config.PORT_END - config.PORT_START + 1 - len(live)
    if not people or len(people) > free:
        return await interaction.followup.send(
            f"{len(people)} people selected, {free} free slots. Nothing was deployed.", ephemeral=True)
    await interaction.followup.send(f"Deploying {len(people)}. This takes a few minutes.", ephemeral=True)
    lines = []
    for person in people:
        try:
            result = await provision(person, image.value, plan.value)
        except ValueError as e:
            result = str(e)
        await db.log(interaction.user.id, "give", f"{person.id}:{result}")
        lines.append(f"{person.mention}  {result}")
    try:
        await interaction.followup.send(embed=panel("Given", "\n".join(lines), GREEN), ephemeral=True)
    except discord.HTTPException:
        log.warning("could not report give results: %s", lines)


@admin.command(description="Allocated capacity")
@app_commands.check(is_admin)
async def capacity(interaction: discord.Interaction):
    used = await db.usage()
    text = "\n".join(f"**{k.upper()}**  {used[k]} / {v}" for k, v in config.CAPACITY.items())
    await interaction.response.send_message(embed=panel("Capacity", text), ephemeral=True)


@admin.command(name="system-check", description="Inspect the host")
@app_commands.check(is_admin)
async def system_check(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    try:
        info = await agent("host")
        text, color = "\n".join(f"**{k}**  {v}" for k, v in info.items()), ACCENT
    except Exception:
        log.exception("system check failed")
        text, color = "Agent unreachable. Check its logs.", RED
    await interaction.followup.send(embed=panel("System check", text, color))


@bot.tree.error
async def on_error(interaction, error):
    if isinstance(error, app_commands.CommandOnCooldown):
        message = "Too many attempts. Try again later."
    elif isinstance(error, app_commands.CheckFailure):
        message = "You are not authorised."
    else:
        log.error("command failed", exc_info=error)
        message = "Something went wrong."
    send = interaction.followup.send if interaction.response.is_done() else interaction.response.send_message
    await send(message, ephemeral=True)


async def notify(owner, text):
    try:
        await (await bot.fetch_user(owner)).send(embed=panel("Subscription", text, AMBER))
    except discord.HTTPException:
        pass


@tasks.loop(minutes=5)
async def expiry():
    """Warn, then stop expired instances. Never deletes anything."""
    now = int(time.time())
    for r in await db.rows("SELECT * FROM instances WHERE status IN ('running','stopped')"):
        try:
            left = r["expires"] - now
            if left <= 0:
                if r["status"] == "running":
                    await agent("stop", name=r["name"], owner=r["owner"])
                await db.set_status(r["name"], "suspended")
                await notify(r["owner"], f"{r['name']} expired and is suspended. Your data is kept.")
                continue
            level = 2 if left <= 86400 else 1 if left <= 3 * 86400 else 0
            if level > r["warned"]:
                await notify(r["owner"], f"{r['name']} expires <t:{r['expires']}:R>.")
                async with db.tx() as c:
                    await c.execute("UPDATE instances SET warned=? WHERE name=?", (level, r["name"]))
        except Exception:
            log.exception("expiry check failed for %s", r["name"])


expiry.before_loop(bot.wait_until_ready)
bot.tree.add_command(vps)
bot.tree.add_command(admin)

if __name__ == "__main__":
    if not (config.TOKEN and config.PUBLIC_HOST and len(config.CODE_PEPPER) >= 32):
        raise SystemExit("Set DISCORD_TOKEN, PUBLIC_HOST and a CODE_PEPPER of 32+ characters in .env")
    bot.run(config.TOKEN, root_logger=True)
