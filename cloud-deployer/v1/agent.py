"""Provisioning agent: the only process allowed to talk to Incus.

Listens on a Unix socket and accepts a fixed set of validated operations.
Commands are argument lists, never a shell string built from input.
"""
import asyncio
import base64
import json
import os
import platform
import re

import config

NAME = re.compile(r"^zn-[0-9a-f]{8}$")
KEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp(256|384|521)) [A-Za-z0-9+/]+={0,3}( [ -~]{0,100})?$")

SSH_SETUP = r"""
set -eu
export DEBIAN_FRONTEND=noninteractive
IFS= read -r CREDENTIAL
i=0
until apt-get update -q -o APT::Update::Error-Mode=any; do
  i=$((i+1)); [ "$i" -lt 15 ] || exit 1; sleep 3
done
apt-get install -yq openssh-server sudo
printf '%s\n' "$CREDENTIAL" | chpasswd
printf 'PasswordAuthentication yes\nPermitRootLogin yes\n' > /etc/ssh/sshd_config.d/00-zenero.conf
mkdir -p /run/sshd
sshd -t
systemctl enable ssh
systemctl restart ssh
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
"""


SHARE_SETUP = r"""
set -eu
U=$1
IFS= read -r CREDENTIAL
pkill -KILL -u "$U" 2>/dev/null || true
id "$U" >/dev/null 2>&1 || useradd -m -s /bin/bash "$U"
printf '%s:%s\n' "$U" "$CREDENTIAL" | chpasswd
if [ "$2" = root ]; then
  echo "$U ALL=(ALL:ALL) NOPASSWD:ALL" > "/etc/sudoers.d/zn-$U"
  chmod 440 "/etc/sudoers.d/zn-$U"
else
  rm -f "/etc/sudoers.d/zn-$U"
fi
"""

UNSHARE = r"""
set -eu
U=$1
rm -f "/etc/sudoers.d/zn-$U"
id "$U" >/dev/null 2>&1 || exit 0
usermod -L "$U"
pkill -KILL -u "$U" 2>/dev/null || true
sleep 1
userdel -rf "$U"
"""


ROUTES = "/var/lib/zenero-route/routes.yaml"
HOSTKEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/]+={0,3}")


async def write_routes():
    """Map SSH user names to containers, pinning each container's host keys."""
    routes = []
    for i in json.loads(await incus("list", "--format", "json", timeout=60)):
        name = i["name"]
        net = ((i.get("state") or {}).get("network") or {}).get("eth0") or {}
        ip = next((a["address"] for a in net.get("addresses", [])
                   if a["family"] == "inet" and a["scope"] == "global"), None)
        if not ip or not NAME.fullmatch(name):
            continue
        try:
            keys = await incus("exec", name, "--", "sh", "-c", "cat /etc/ssh/ssh_host_*_key.pub", timeout=20)
        except RuntimeError:
            continue
        known = "".join(f"{ip} {m.group(0)}\n" for m in map(HOSTKEY.match, keys.splitlines()) if m)
        if not known:
            continue
        to = {"host": f"{ip}:22", "known_hosts_data": base64.b64encode(known.encode()).decode()}
        routes.append({"from": [{"username": name}], "to": {**to, "username": "root"}})
        routes.append({"from": [{"username": rf"^{name}\.(u[0-9]+)$", "username_regex_match": True}],
                       "to": {**to, "username": "$1"}})
    with open(ROUTES + ".tmp", "w") as f:
        json.dump({"version": "1.0", "pipes": routes}, f)  # JSON is valid YAML
    os.chmod(ROUTES + ".tmp", 0o644)
    os.replace(ROUTES + ".tmp", ROUTES)
    return [r["from"][0]["username"] for r in routes[::2]]


async def router_loop():
    while True:
        try:
            await write_routes()
        except Exception as e:
            print(f"router error: {e!r}", flush=True)
        await asyncio.sleep(15)


async def incus(*args, stdin=None, timeout=600):
    proc = await asyncio.create_subprocess_exec(
        "incus", *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"incus {args[0]} timed out")
    if proc.returncode:
        raise RuntimeError(err.decode(errors="replace").strip()[-600:])
    return out.decode().strip()


def validate(req):
    """Reject anything outside the configured plans, images and port range."""
    name, owner = req.get("name", ""), req.get("owner")
    if not NAME.fullmatch(str(name)) or not isinstance(owner, int):
        raise ValueError("bad instance name or owner")
    if req["op"] == "create":
        if req.get("image") not in config.IMAGES.values():
            raise ValueError("image not approved")
        if req.get("plan") not in config.PLANS:
            raise ValueError("unknown plan")
    if req["op"] in ("ssh", "passwd") and not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", str(req.get("password", ""))):
        raise ValueError("invalid password")
    if req["op"] in ("share", "unshare"):
        if not isinstance(req.get("user"), int) or not 0 < req["user"] < 10**20:
            raise ValueError("bad user id")
    if req["op"] == "share":
        if not re.fullmatch(r"[A-Za-z0-9_-]{16,64}", str(req.get("password", ""))):
            raise ValueError("invalid password")
    if req["op"] == "expose":
        port = req.get("port")
        if not isinstance(port, int) or not config.PORT_START <= port <= config.PORT_END:
            raise ValueError("port out of range")


async def host_info():
    with open("/proc/meminfo") as f:
        ram = int(f.readline().split()[1]) // 1024
    pool = await incus("profile", "device", "get", "default", "root", "pool")
    driver = json.loads(await incus("query", f"/1.0/storage-pools/{pool}"))["driver"]
    return {"kernel": platform.release(), "arch": platform.machine(), "cpus": os.cpu_count(),
            "ram_mb": ram, "incus": await incus("version"), "storage_driver": driver,
            "kvm": os.path.exists("/dev/kvm")}


async def images():
    found = []
    for alias in config.IMAGES.values():
        try:
            await incus("image", "info", f"images:{alias}", timeout=60)
            found.append(alias)
        except RuntimeError:
            pass
    return found


async def ssh_banner(port):
    for _ in range(10):
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection("127.0.0.1", port), 3)
            banner = await asyncio.wait_for(reader.readline(), 3)
            writer.close()
            if banner.startswith(b"SSH-"):
                return
        except (OSError, asyncio.TimeoutError):
            pass
        await asyncio.sleep(2)
    raise RuntimeError("SSH did not answer on the forwarded port")


async def handle(req):
    op = req.get("op")
    if op == "host":
        return await host_info()
    if op == "images":
        return await images()
    if op not in {"create", "ssh", "expose", "passwd", "share", "unshare", "route", "start", "stop", "restart", "delete"}:
        raise ValueError("unknown operation")
    validate(req)
    name, owner = req["name"], req["owner"]

    if op == "create":
        if (await host_info())["storage_driver"] == "dir" and not os.environ.get("ALLOW_DIR_STORAGE"):
            raise RuntimeError("'dir' storage cannot enforce disk limits; use zfs, btrfs or lvm")
        ram, disk, cpu = config.PLANS[req["plan"]]
        await incus("launch", f"images:{req['image']}", name,
                    "-c", f"limits.memory={ram}MiB", "-c", f"limits.cpu={cpu}",
                    "-c", "limits.processes=1000", "-c", f"user.zenero.owner={owner}",
                    "-d", f"root,size={disk}GiB", "-d", "eth0,security.port_isolation=true")
        return None

    # Every other operation must target an instance that belongs to this owner.
    existing = json.loads(await incus("list", f"^{name}$", "--format", "json"))
    if not existing:
        if op == "delete":
            return None
        raise RuntimeError("instance not found")
    if existing[0]["config"].get("user.zenero.owner") != str(owner):
        raise PermissionError("owner mismatch")

    if op == "ssh":
        out = await incus("exec", name, "--", "sh", "-c", SSH_SETUP,
                          stdin=f"root:{req['password']}\n".encode())
        return out.splitlines()[-1]  # host key fingerprint
    if op == "route":
        for _ in range(20):
            if name in await write_routes():
                return None
            await asyncio.sleep(3)
        raise RuntimeError("instance has no SSH route")
    if op == "share":
        level = "root" if req.get("root") is True else "limited"
        await incus("exec", name, "--", "sh", "-c", SHARE_SETUP, "sh", f"u{req['user']}", level,
                    stdin=(req["password"] + "\n").encode())
        return None
    if op == "unshare":
        await incus("exec", name, "--", "sh", "-c", UNSHARE, "sh", f"u{req['user']}")
        return None
    if op == "passwd":
        await incus("exec", name, "--", "chpasswd", stdin=f"root:{req['password']}\n".encode())
        return None
    if op == "expose":
        await incus("config", "device", "add", name, "ssh", "proxy",
                    f"listen=tcp:0.0.0.0:{req['port']}", "connect=tcp:127.0.0.1:22")
        await ssh_banner(req["port"])
    elif op == "delete":
        await incus("delete", name, "--force")
    else:
        await incus(op, name)


async def serve(reader, writer):
    try:
        req = json.loads(await reader.readline())
        reply = {"ok": True, "data": await handle(req)}
    except Exception as e:  # detail goes to the agent log, never to customers
        print(f"agent error: {e!r}", flush=True)
        reply = {"ok": False}
    writer.write(json.dumps(reply).encode() + b"\n")
    await writer.drain()
    writer.close()


async def main():
    if os.path.exists(config.AGENT_SOCKET):
        os.remove(config.AGENT_SOCKET)
    os.umask(0o117)  # socket mode 0660: agent user and group only
    server = await asyncio.start_unix_server(serve, config.AGENT_SOCKET)
    os.umask(0o027)
    routes = asyncio.create_task(router_loop())
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
