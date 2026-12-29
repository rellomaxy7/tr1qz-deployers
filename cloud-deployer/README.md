# Cloud Deployer
Sell or share VPS instances from a Discord server. One installer, two editions.

| | V1 | V2 |
|---|---|---|
| Instances | Linux containers (Incus) | KVM virtual machines (QEMU) |
| Server OS | Ubuntu 24.04, Debian 12/13 | Ubuntu 22.04/24.04, Debian 12/13 |
| Needs | any x86_64 VPS | /dev/kvm |

Minimum: 2 GB RAM, 15 GB free disk, root access. Use a fresh VPS.

## Install
Run as root, replacing YOUR_USERNAME:

    apt-get update -qq && apt-get install -yqq git && rm -rf /opt/cloud-deployer-src && git clone -q --depth 1 https://github.com/YOUR_USERNAME/cloud-deployer /opt/cloud-deployer-src && bash /opt/cloud-deployer-src/install.sh

The installer asks for the edition, bot name, bot token, server ID and admin user ID,
checks each one with Discord, then installs everything. Run it again to update.

## Before you start
Create a bot at https://discord.com/developers/applications and turn on
**Server Members Intent**. Give every server its own bot.

## Networking
- Normal VPS with a public IP: open TCP 22000 (V1) or 2200 (V2) in the provider firewall.
- boxd: the installer creates the port forward itself.

## Know the limits
- Snapshots and data live on one disk. Keep separate backups.
- V1 on `dir` storage does not enforce disk limits.
- The host owner can access every instance. Tell your users.
- Check your provider's terms before giving or selling instances to others.

Logs: `/var/log/cloud-deployer-install.log` and `journalctl -u <service>`.
