# Kusho Deployer - TR1QZz
Sell or share VPS instances from a Discord server. One installer, five editions.

| | V1 | V2 | V3 |
|---|---|---|---|
| Instances | containers (Incus) | KVM VMs | KVM VMs |
| Server OS | Ubuntu 24.04, Debian 12/13 | Ubuntu 22.04/24.04, Debian 12/13 | same as V2 |
| Needs | any x86_64 VPS | /dev/kvm | /dev/kvm |

V3 adds live usage, one-click apps, history, support tickets, plan resize and announcements.

**V4** (needs /dev/kvm, same systems as V2) needs no Discord server setup. Message the bot and use buttons:
deploy, power, terminal, usage, apps, snapshots, sharing, transfer. The admin panel changes the SSH domain or IP,
server name prefix, duration and limits, and handles approvals, codes, bans, broadcasts and auto-recover.
Under the SSH details, buttons start an sshx browser terminal or an upterm session
on request (third-party services; anyone holding such a link gets root). By default an admin must approve each new user. V4 uses TCP port 2400. Keep "User Install" enabled for the bot
under Developer Portal -> Installation. The Server Members Intent is not needed.

V4 themes: the installer asks for a theme colour. An admin can change it later with `/theme` (banners, embed lines,
buttons, optionally the profile picture); anyone else gets a personal theme. Discord only has red, green, blue and grey
buttons: red, green and blue themes colour the buttons, other themes use grey. `/status` shows ping and your servers.

**V5** is V4 plus 46 glossy animated emojis (uploaded by the bot as its own emojis in the background, no Nitro needed), an animated
online DM, quick actions, health report, optional daily backup (snapshot slot 2), daily coin rewards (off until an
admin turns it on), profile, plan upgrades and coin grants. The installer asks for a mode:
`kvm` (virtual machines) or `container` (Incus, no /dev/kvm; Ubuntu 24.04 or Debian 12/13). Containers share
the host kernel, so they isolate customers less than KVM. To switch mode, uninstall V5 first. V5 uses TCP
port 2500. Container mode has only been tested against a simulated Incus: try it on a spare VPS first.
V2, V3 and V4 still need /dev/kvm.

Minimum: 2 GB RAM, 15 GB free disk, root access. Use a fresh VPS.

## Install
Run as root, replacing YOUR_USERNAME:

    apt-get update -qq && apt-get install -yqq git && rm -rf /opt/cloud-deployer-src && git clone -q --depth 1 https://github.com/YOUR_USERNAME/cloud-deployer /opt/cloud-deployer-src && bash /opt/cloud-deployer-src/install.sh

The installer asks for the edition, bot name, bot token, server ID and admin user ID,
checks each one with Discord, then installs everything. Run it again to update.

## Uninstall
Run the same install command and choose `6) Uninstall`. Pick V1-V5 or all, then type `DELETE`.
It removes the bot, database, settings and every server of that edition. This cannot be undone.
System packages (QEMU, Incus, Python) stay.

## Before you start
Create a bot at https://discord.com/developers/applications and turn on
**Server Members Intent**. Give every server its own bot.

## Networking
- Normal VPS with a public IP: open TCP 22000 (V1), 2200 (V2), 2300 (V3), 2400 (V4) or 2500 (V5) in the provider firewall.
- boxd: the installer creates the port forward itself.

## Hiding the server IP
The installer can send instance traffic through Cloudflare WARP (WireGuard needed).
Instances still have private addresses only. They do not get their own public IPs,
and several may share one WARP address. Run the installer again to turn it on or off.

## Protect who can install
By default anyone with the install command can run it. To restrict that, open `install.sh`,
set `LICENSE_HASH` near the top to the output of `printf '%s' 'YOUR-KEY' | sha256sum`, and only
share the key with people who paid or are approved. Five wrong tries lock the attempt out.
This does not hide the source, only who can successfully run it.

**To actually keep the source private**, make the GitHub repository Private and invite
collaborators, or give out a fine-grained Personal Access Token scoped to this repo only, and
have people clone with `git clone https://TOKEN@github.com/YOUR_USERNAME/cloud-deployer` instead
of the public one-liner. A public repo with a public install link can always be read by anyone
who has the link; there is no way around that for a script that runs on someone else's server.

## Security overview
Defence in depth, not a single wall. What is actually in place, end to end:
1. Installer only runs as root, and only on a real systemd VPS
2. OS, architecture, RAM and disk are checked before anything is touched
3. Discord token is verified live against Discord's own API, never assumed valid
4. Required bot intent is checked and the installer waits until it is on
5. Server ID and admin ID are confirmed to exist before continuing
6. Optional license key gate, with a 5-try lockout
7. Separate low-privilege system users for the bot, the VM/container manager and the SSH router
8. Each service runs with `NoNewPrivileges`, its own runtime directory and nothing more
9. The bot never touches Incus/QEMU directly; it only talks to a narrow Unix-socket API
10. Every provisioning request is matched against a strict allowlist (names, images, ports, passwords)
11. Every action checks that the caller actually owns that server before doing anything
12. A kernel firewall blocks instances from reaching the host or each other's private network
13. Each server gets its own private IP, isolated from every other server
14. Capacity and port reservations are atomic database transactions, so two deploys can't collide
15. Settings and tokens live in a file only root and the bot's group can read
16. Renewal codes are stored as hashes, never in plain text, and each one works once
17. Repeated redeem/support attempts are rate-limited
18. Optional Cloudflare WARP hides the host's own outgoing IP from instance traffic
19. New users need admin approval before they can deploy (V4), with a ban switch that suspends everything they own
20. Every sensitive action is written to a history log the owner can read later

None of this makes the system unbreakable, and it does not replace keeping the server patched,
the Discord token secret, and the license key private.

## Know the limits
- Snapshots and data live on one disk. Keep separate backups.
- V1 on `dir` storage does not enforce disk limits.
- The host owner can access every instance. Tell your users.
- Check your provider's terms before giving or selling instances to others.

Logs: `/var/log/cloud-deployer-install.log` and `journalctl -u <service>`.
