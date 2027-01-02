"""Container manager (Incus). Same job as vm.py, same JSON protocol, no /dev/kvm needed.

Runs unprivileged (group: incus-admin). The bot talks to it over a Unix socket and
never touches Incus directly. Every op here mirrors vm.py's op set exactly, so bot.py
does not need to know or care which backend is running underneath it.
"""
import asyncio
import base64
import json
import os
import re
import shutil

import config

NAME = re.compile(r"^[a-z][a-z0-9]{0,11}-[0-9a-f]{8}$")
PASSWORD = re.compile(r"^[A-Za-z0-9_@-]{14,64}$")
DATA = config.DATA
META = os.path.join(DATA, "vms")
SNAPSHOTS = 2
HOSTKEY = re.compile(r"^(ssh-ed25519|ssh-rsa|ecdsa-sha2-nistp256) [A-Za-z0-9+/]+={0,3}")
locks: dict[str, asyncio.Lock] = {}

SSH_SETUP = r"""set -eu
export DEBIAN_FRONTEND=noninteractive
IFS= read -r CREDENTIAL
i=0
until apt-get update -q -o APT::Update::Error-Mode=any; do i=$((i+1)); [ "$i" -lt 15 ] || exit 1; sleep 3; done
apt-get install -yq openssh-server sudo </dev/null
printf '%s\n' "$CREDENTIAL" | chpasswd
printf 'PasswordAuthentication yes\nPermitRootLogin yes\n' > /etc/ssh/sshd_config.d/00-zenero.conf
mkdir -p /run/sshd
systemctl enable ssh
systemctl restart ssh"""
SHARE = """set -e
IFS= read -r secret
pkill -KILL -u "$1" 2>/dev/null || true
id "$1" >/dev/null 2>&1 || useradd -m -s /bin/bash "$1"
printf '%s:%s\\n' "$1" "$secret" | chpasswd
if [ "$2" = root ]; then echo "$1 ALL=(ALL:ALL) NOPASSWD:ALL" > "/etc/sudoers.d/zn-$1"; chmod 440 "/etc/sudoers.d/zn-$1"
else rm -f "/etc/sudoers.d/zn-$1"; fi"""
UNSHARE = """rm -f "/etc/sudoers.d/zn-$1"
id "$1" >/dev/null 2>&1 || exit 0
usermod -L "$1"; pkill -KILL -u "$1" 2>/dev/null; sleep 1; userdel -rf "$1" """
STATS = """cut -d' ' -f1 /proc/loadavg
nproc
free -m | awk '/Mem:/{print $3; print $2}'
df -BM --output=used,size / | tail -1 | tr -d M
uptime -p"""
APP = """export DEBIAN_FRONTEND=noninteractive
apt-get -o DPkg::Lock::Timeout=300 update -q && apt-get -o DPkg::Lock::Timeout=300 install -y -q "$@" """
SSHX = """set -e
export HOME=/root
command -v curl >/dev/null || { apt-get -o DPkg::Lock::Timeout=120 update -q && apt-get -o DPkg::Lock::Timeout=120 install -y -q curl; } >/dev/null
command -v sshx >/dev/null || curl -sSf https://sshx.io/get | sh >/dev/null
systemctl stop cd-sshx 2>/dev/null || true
: > /run/cd-sshx.url
systemd-run --quiet --collect --unit=cd-sshx -p StandardOutput=truncate:/run/cd-sshx.url -E HOME=/root -E SHELL=/bin/bash "$(command -v sshx)" --quiet
i=0; while [ $i -lt 30 ]; do grep -m1 '^https://' /run/cd-sshx.url && exit 0; i=$((i+1)); sleep 1; done
exit 1"""
UPTERM = """set -e
command -v curl >/dev/null || { apt-get -o DPkg::Lock::Timeout=120 update -q && apt-get -o DPkg::Lock::Timeout=120 install -y -q curl; } >/dev/null
if ! command -v upterm >/dev/null; then
  curl -fsSL https://github.com/owenthereal/upterm/releases/latest/download/upterm_linux_amd64.tar.gz | tar -xz -C /usr/local/bin upterm
fi
[ -f /root/.ssh/id_ed25519 ] || ssh-keygen -q -t ed25519 -N '' -f /root/.ssh/id_ed25519
cat > /etc/systemd/system/cd-upterm.service <<'UNIT'
[Service]
Type=oneshot
RemainAfterExit=yes
Environment=HOME=/root XDG_RUNTIME_DIR=/run/cd-upterm SHELL=/bin/bash TERM=xterm-256color
RuntimeDirectory=cd-upterm
ExecStart=/bin/sh -c 'exec /usr/local/bin/upterm host --detach --accept --skip-host-key-check --name cd -o json -- bash -c "while :; do bash -l; sleep 1; done" > /run/cd-upterm.json'
TimeoutStartSec=60
UNIT
systemctl daemon-reload
systemctl restart cd-upterm
cat /run/cd-upterm.json"""
CLOSE = "systemctl stop cd-sshx cd-upterm 2>/dev/null; true"


PROJECT = config.INCUS_PROJECT


async def incus(*args, stdin=None, timeout=600):
    """Every call is scoped to this edition's own Incus project, so it never
    sees or touches instances that belong to V1 or to any other edition."""
    proc = await asyncio.create_subprocess_exec(
        "incus", "--project", PROJECT, *args,
        stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"incus {args[0]} timed out")
    if proc.returncode:
        raise RuntimeError(f"incus {args[0]}: {err.decode(errors='replace').strip()[-400:]}")
    return out.decode()


async def guest(name, script, *args, stdin=b"", timeout=120):
    return await incus("exec", name, "--", "sh", "-c", script, "sh", *args, stdin=stdin, timeout=timeout)


def mpath(name, *parts):
    return os.path.join(META, name, *parts)


def load(name):
    with open(mpath(name, "meta.json")) as f:
        return json.load(f)


def save(name, meta):
    with open(mpath(name, "meta.tmp"), "w") as f:
        json.dump(meta, f)
    os.replace(mpath(name, "meta.tmp"), mpath(name, "meta.json"))


def all_names():
    return [n for n in os.listdir(META) if NAME.fullmatch(n) and os.path.exists(mpath(n, "meta.json"))]


async def live_names():
    try:
        rows = json.loads(await incus("list", "--format", "json"))
    except RuntimeError:
        return set()
    return {r["name"] for r in rows if r.get("status") == "Running"}


async def write_routes():
    """Map SSH user names to containers, pinning each container's host keys (like v1's agent)."""
    routes = []
    try:
        rows = json.loads(await incus("list", "--format", "json", timeout=60))
    except RuntimeError:
        rows = []
    for row in rows:
        name = row["name"]
        if not NAME.fullmatch(name):
            continue
        net = ((row.get("state") or {}).get("network") or {}).get("eth0") or {}
        ip = next((a["address"] for a in net.get("addresses", [])
                   if a["family"] == "inet" and a["scope"] == "global"), None)
        if not ip:
            continue
        try:
            keys = await incus("exec", name, "--", "sh", "-c", "cat /etc/ssh/ssh_host_*_key.pub", timeout=15)
        except RuntimeError:
            continue
        known = "".join(f"{ip} {m.group(0)}\n" for m in map(HOSTKEY.match, keys.splitlines()) if m)
        if not known:
            continue
        to = {"host": f"{ip}:22", "known_hosts_data": base64.b64encode(known.encode()).decode()}
        routes.append({"from": [{"username": name}], "to": {**to, "username": "root"}})
        routes.append({"from": [{"username": rf"^{name}\.(u[0-9]+)$", "username_regex_match": True}],
                       "to": {**to, "username": "$1"}})
    with open(config.ROUTES + ".tmp", "w") as f:
        json.dump({"version": "1.0", "pipes": routes}, f)
    os.chmod(config.ROUTES + ".tmp", 0o644)
    os.replace(config.ROUTES + ".tmp", config.ROUTES)


def validate(req):
    if not NAME.fullmatch(str(req.get("name", ""))) or not isinstance(req.get("owner"), int):
        raise ValueError("bad name or owner")
    op = req["op"]
    if op == "exec" and not (isinstance(req.get("command"), str) and 0 < len(req["command"]) <= 1000
                             and "\0" not in req["command"]):
        raise ValueError("bad command")
    if op == "transfer" and not (isinstance(req.get("user"), int) and 0 < req["user"] < 10**20):
        raise ValueError("bad user")
    if op == "link" and req.get("kind") not in ("sshx", "upterm", "close"):
        raise ValueError("unknown link type")
    if op == "app" and req.get("app") not in config.APPS:
        raise ValueError("unknown app")
    if op == "resize" and req.get("plan") not in config.PLANS:
        raise ValueError("unknown plan")
    if op in ("create", "reinstall") and req.get("image") not in config.IMAGES:
        raise ValueError("unknown image")
    if op == "create" and (req.get("plan") not in config.PLANS or not isinstance(req.get("port"), int)):
        raise ValueError("bad plan or port")
    if op in ("create", "reinstall", "passwd", "share") and not PASSWORD.fullmatch(str(req.get("password", ""))):
        raise ValueError("bad password")
    if op in ("share", "unshare") and not (isinstance(req.get("user"), int) and 0 < req["user"] < 10**20):
        raise ValueError("bad user")
    if op == "snapshot" and (req.get("action") not in ("create", "restore", "delete", "list")
                             or req.get("slot", 1) not in range(1, SNAPSHOTS + 1)):
        raise ValueError("bad snapshot request")


async def boot_and_secure(name, password):
    """Launch already done by caller; wait for network, install+configure sshd."""
    for _ in range(60):
        rows = json.loads(await incus("list", f"^{name}$", "--format", "json"))
        net = ((rows[0].get("state") or {}).get("network") or {}).get("eth0") or {}
        if any(a["family"] == "inet" and a["scope"] == "global" for a in net.get("addresses", [])):
            break
        await asyncio.sleep(2)
    else:
        raise RuntimeError("container never got a network address")
    await incus("exec", name, "--", "sh", "-c", SSH_SETUP, stdin=f"root:{password}\n".encode(), timeout=240)


async def install(name, image, password):
    meta = load(name)
    await incus("launch", config.IMAGES[image][1], name, 
               "-c", f"limits.memory={meta['ram']}MiB", "-c", f"limits.cpu={meta['cpu']}",
               "-c", "limits.processes=1000", "-c", f"user.zenero.owner={meta['owner']}",
               "-d", f"root,size={meta['disk']}GiB", "-d", "eth0,security.port_isolation=true", timeout=180)
    meta["image"], meta["running"] = image, True
    save(name, meta)
    await boot_and_secure(name, password)
    await write_routes()


async def snapshot(name, action, slot):
    label = f"slot{slot}"
    listing = await incus("snapshot", "list", name, "--format", "csv", timeout=30)
    names = {line.split(",")[0] for line in listing.splitlines()}
    have = [s for s in range(1, SNAPSHOTS + 1) if f"slot{s}" in names]
    if action == "list":
        return have
    if action != "create" and slot not in have:
        raise RuntimeError("no such snapshot")
    if action == "create":
        if slot in have:
            await incus("snapshot", "delete", name, label, timeout=60)
        await incus("snapshot", "create", name, label, timeout=120)
    elif action == "restore":
        await incus("snapshot", "restore", name, label, timeout=180)
        await write_routes()
    else:
        await incus("snapshot", "delete", name, label, timeout=60)


async def remove(name):
    """Delete the container; one that is already gone is fine."""
    rows = json.loads(await incus("list", f"^{name}$", "--format", "json", timeout=60))
    if rows:
        await incus("delete", name, "--force", timeout=120)


async def handle(req):
    op = req.get("op")
    if op == "info":
        with open("/proc/meminfo") as f:
            mem = {line.split(":")[0]: int(line.split()[1]) // 1024 for line in f}
        disk = shutil.disk_usage(DATA)
        return {"ram": mem["MemTotal"], "ram_free": mem["MemAvailable"], "load": os.getloadavg()[0],
                "cpus": os.cpu_count(), "disk_free": disk.free // 2**30, "disk": disk.total // 2**30,
                "running": list(await live_names()),
                "images": list(config.IMAGES)}
    if op not in {"create", "reinstall", "start", "stop", "restart", "delete", "passwd",
                  "share", "unshare", "snapshot", "stats", "app", "resize", "exec", "transfer", "link"}:
        raise ValueError("unknown operation")
    validate(req)
    name = req["name"]
    async with locks.setdefault(name, asyncio.Lock()):
        if op == "create":
            os.makedirs(mpath(name), mode=0o700)
            ram, disk, cpu = config.PLANS[req["plan"]]
            save(name, {"owner": req["owner"], "ram": ram, "disk": disk, "cpu": cpu,
                        "port": req["port"], "running": False})
            return await install(name, req["image"], req["password"])
        if not os.path.exists(mpath(name, "meta.json")):
            if op == "delete":
                return None
            raise RuntimeError("no such instance")
        meta = load(name)
        if meta["owner"] != req["owner"]:
            raise PermissionError("owner mismatch")
        if op == "reinstall":
            await remove(name)
            return await install(name, req["image"], req["password"])
        if op in ("start", "stop", "restart"):
            await incus(op, name, timeout=120)
            meta["running"] = op != "stop"
            save(name, meta)
            await write_routes()
        elif op == "delete":
            await remove(name)
            shutil.rmtree(mpath(name), ignore_errors=True)
            await write_routes()
        elif op == "passwd":
            await incus("exec", name, "--", "chpasswd", stdin=f"root:{req['password']}\n".encode())
        elif op == "share":
            await guest(name, SHARE, f"u{req['user']}", "root" if req.get("root") is True else "limited",
                       stdin=(req["password"] + "\n").encode())
        elif op == "unshare":
            await guest(name, UNSHARE, f"u{req['user']}")
        elif op == "exec":  # runs inside the customer's own container, never on this host
            return await guest(name, 'timeout 60 bash -c "$1" 2>&1 | head -c 3000; true', req["command"], timeout=80)
        elif op == "transfer":
            meta["owner"] = req["user"]
            save(name, meta)
            await incus("config", "set", name, f"user.zenero.owner={req['user']}")
        elif op == "link":
            if req["kind"] == "close":
                await guest(name, CLOSE, timeout=40)
                return "closed"
            out = await guest(name, SSHX if req["kind"] == "sshx" else UPTERM, timeout=240)
            link = out.strip().splitlines()[-1] if req["kind"] == "sshx" else json.loads(out)["sshCommand"]
            if not link.startswith(("https://", "ssh ")):
                raise RuntimeError("no link returned")
            return link
        elif op == "stats":
            v = (await guest(name, STATS, timeout=30)).split("\n")
            used_disk, disk = v[4].split()
            return {"load": float(v[0]), "cpu": int(v[1]), "ram_used": int(v[2]), "ram": int(v[3]),
                    "disk_used": int(used_disk), "disk": int(disk), "uptime": v[5]}
        elif op == "app":
            await guest(name, APP, *config.APPS[req["app"]][1], timeout=800)
        elif op == "resize":
            ram, disk, cpu = config.PLANS[req["plan"]]
            await incus("config", "set", name, f"limits.memory={ram}MiB", f"limits.cpu={cpu}")
            if disk > meta["disk"]:
                try:
                    await incus("config", "device", "set", name, "root", f"size={disk}GiB")
                    meta["disk"] = disk
                except RuntimeError:
                    pass  # some storage backends (dir) cannot resize; plan's RAM/CPU still applied
            meta["ram"], meta["cpu"] = ram, cpu
            save(name, meta)
        elif op == "snapshot":
            return await snapshot(name, req["action"], req.get("slot", 1))


async def serve(reader, writer):
    try:
        reply = {"ok": True, "data": await handle(json.loads(await reader.readline()))}
    except Exception as e:
        print(f"error: {e!r}", flush=True)
        reply = {"ok": False}
    writer.write(json.dumps(reply).encode() + b"\n")
    await writer.drain()
    writer.close()


async def router_loop():
    while True:
        try:
            await write_routes()
        except Exception as e:
            print(f"router error: {e!r}", flush=True)
        await asyncio.sleep(20)


async def main():
    os.makedirs(META, exist_ok=True)
    if os.path.exists(config.SOCKET):
        os.remove(config.SOCKET)
    server = await asyncio.start_unix_server(serve, config.SOCKET)
    os.chmod(config.SOCKET, 0o660)
    asyncio.create_task(router_loop())
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())
