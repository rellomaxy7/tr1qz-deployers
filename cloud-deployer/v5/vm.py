"""VM manager. Runs unprivileged (groups: kvm). The bot talks to it over a Unix socket."""
import asyncio
import json
import os
import re
import shutil
import signal

import config

NAME = re.compile(r"^[a-z][a-z0-9]{0,11}-[0-9a-f]{8}$")
PASSWORD = re.compile(r"^[A-Za-z0-9_@-]{14,64}$")
VMS = os.path.join(config.DATA, "vms")
IMAGES = os.path.join(config.DATA, "images")
KEY = os.path.join(config.DATA, "vms", "manage_key")
SNAPSHOTS = 2
STOP_WAIT = 30  # x 2 seconds before a guest that ignores shutdown is killed
locks: dict[str, asyncio.Lock] = {}


async def run(*args, stdin=None, timeout=300):
    proc = await asyncio.create_subprocess_exec(
        *args, stdin=asyncio.subprocess.PIPE if stdin is not None else asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(stdin), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise RuntimeError(f"{args[0]} timed out")
    if proc.returncode:
        raise RuntimeError(f"{args[0]}: {err.decode(errors='replace')[-400:]}")
    return out.decode()


def path(name, *parts):
    return os.path.join(VMS, name, *parts)


def load(name):
    with open(path(name, "meta.json")) as f:
        return json.load(f)


def save(name, meta):
    with open(path(name, "meta.tmp"), "w") as f:
        json.dump(meta, f)
    os.replace(path(name, "meta.tmp"), path(name, "meta.json"))


def all_names():
    return [n for n in os.listdir(VMS) if NAME.fullmatch(n) and os.path.exists(path(n, "meta.json"))]


def pid_of(name):
    try:
        with open(path(name, "pid")) as f:
            pid = int(f.read())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return pid if path(name).encode() in f.read() else None
    except (OSError, ValueError):
        return None


def write_routes():
    pipes = []
    for n in all_names():
        if not pid_of(n):
            continue
        to = {"host": f"127.0.0.1:{load(n)['port']}", "ignore_hostkey": True}  # loopback to our own QEMU
        pipes.append({"from": [{"username": n}], "to": {**to, "username": "root"}})
        pipes.append({"from": [{"username": rf"^{n}\.(u[0-9]+)$", "username_regex_match": True}],
                      "to": {**to, "username": "$1"}})
    with open(config.ROUTES + ".tmp", "w") as f:
        json.dump({"version": "1.0", "pipes": pipes}, f)  # JSON is valid YAML
    os.chmod(config.ROUTES + ".tmp", 0o644)
    os.replace(config.ROUTES + ".tmp", config.ROUTES)


def qemu_args(name, meta, accel="kvm"):
    ip = config.private_ip(meta["port"])
    subnet = ip.rsplit(".", 1)[0]
    return ["qemu-system-x86_64", "-accel", accel, "-cpu", "host" if accel == "kvm" else "max",
            "-smp", str(meta["cpu"]), "-m", str(meta["ram"]),
            "-drive", f"file={path(name, 'disk.qcow2')},if=virtio",
            "-drive", f"file={path(name, 'seed.iso')},if=virtio,format=raw,readonly=on",
            "-netdev", f"user,id=n,net={subnet}.0/24,dhcpstart={ip},hostfwd=tcp:127.0.0.1:{meta['port']}-:22",
            "-device", "virtio-net-pci,netdev=n", "-device", "virtio-rng-pci", "-display", "none",
            "-serial", "none", "-monitor", "none",
            "-qmp", f"unix:{path(name, 'qmp')},server=on,wait=off",
            "-pidfile", path(name, "pid"), "-daemonize"]


async def start(name):
    if not pid_of(name):
        await run(*qemu_args(name, load(name)))
    write_routes()


async def stop(name):
    pid = pid_of(name)
    if pid:
        try:  # ask the guest to shut down cleanly
            reader, writer = await asyncio.open_unix_connection(path(name, "qmp"))
            await reader.readline()
            for command in ("qmp_capabilities", "system_powerdown"):
                writer.write(json.dumps({"execute": command}).encode() + b"\n")
                await reader.readline()
            writer.close()
        except OSError:
            pass
        for _ in range(STOP_WAIT):
            if not pid_of(name):
                break
            await asyncio.sleep(2)
        else:
            os.kill(pid, signal.SIGKILL)
            await asyncio.sleep(1)
    write_routes()


async def guest(name, script, *args, stdin=b"", timeout=120):
    """Run a fixed script inside the VM with the management key."""
    command = "sh -c " + quote(script) + " sh " + " ".join(quote(a) for a in args)
    return await run("ssh", "-i", KEY, "-p", str(load(name)["port"]), "-o", "StrictHostKeyChecking=no",
                     "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=5",
                     "-o", "BatchMode=yes", "root@127.0.0.1", command, stdin=stdin, timeout=timeout)


def quote(text):
    return "'" + text.replace("'", "'\\''") + "'"


async def install(name, image, password):
    """Fresh disk and cloud-init seed, then boot and wait until SSH is ready."""
    meta = load(name)
    base = os.path.join(IMAGES, image)
    for old in ("disk.qcow2", "seed.iso"):
        if os.path.exists(path(name, old)):
            os.remove(path(name, old))
    await run("qemu-img", "create", "-f", "qcow2", "-F", "qcow2", "-b", base,
              path(name, "disk.qcow2"), f"{meta['disk']}G")
    hashed = (await run("openssl", "passwd", "-6", "-stdin", stdin=password.encode())).strip()
    with open(KEY + ".pub") as f:
        public = f.read().strip()
    cloud = {"disable_root": False, "ssh_pwauth": True, "ssh_authorized_keys": [public],
             "chpasswd": {"expire": False, "users": [{"name": "root", "password": hashed, "type": "hash"}]},
             "write_files": [{"path": "/etc/ssh/sshd_config.d/00-zenero.conf",
                              "content": "PasswordAuthentication yes\nPermitRootLogin yes\n"}],
             "runcmd": [["systemctl", "restart", "ssh"]]}
    with open(path(name, "user-data"), "w") as f:
        f.write("#cloud-config\n" + json.dumps(cloud))
    with open(path(name, "meta-data"), "w") as f:
        f.write(f"instance-id: {name}-{os.urandom(4).hex()}\nlocal-hostname: {name}\n")
    await run("cloud-localds", path(name, "seed.iso"), path(name, "user-data"), path(name, "meta-data"))
    meta["image"], meta["running"] = image, True
    save(name, meta)
    await start(name)
    for _ in range(72):
        try:
            await guest(name, "cloud-init status --wait >/dev/null 2>&1; true", timeout=240)
            return
        except RuntimeError:
            if not pid_of(name):
                raise RuntimeError("VM stopped during first boot")
            await asyncio.sleep(5)
    raise RuntimeError("VM did not become ready")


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


# Browser and relay terminals, started inside the customer's VM only when they ask.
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
    if op == "create" and (req.get("plan") not in config.PLANS or not isinstance(req.get("port"), int)
                           or not config.PORT_BASE <= req["port"] < config.PORT_BASE + 10000):
        raise ValueError("bad plan or port")
    if op in ("create", "reinstall", "passwd", "share") and not PASSWORD.fullmatch(str(req.get("password", ""))):
        raise ValueError("bad password")
    if op in ("share", "unshare") and not (isinstance(req.get("user"), int) and 0 < req["user"] < 10**20):
        raise ValueError("bad user")
    if op == "snapshot" and (req.get("action") not in ("create", "restore", "delete", "list")
                             or req.get("slot", 1) not in range(1, SNAPSHOTS + 1)):
        raise ValueError("bad snapshot request")


async def snapshot(name, action, slot):
    disk, label = path(name, "disk.qcow2"), f"slot{slot}"
    listing = await run("qemu-img", "snapshot", "-l", "-U", disk)  # -U: safe to read while running
    have = [s for s in range(1, SNAPSHOTS + 1) if f" slot{s} " in listing]
    if action == "list":
        return have
    if action != "create" and slot not in have:
        raise RuntimeError("no such snapshot")
    running = bool(pid_of(name))
    await stop(name)  # qemu-img must not write to the disk of a running VM
    try:
        if action == "create" and slot in have:
            await run("qemu-img", "snapshot", "-d", label, disk)
        flag = {"create": "-c", "restore": "-a", "delete": "-d"}[action]
        await run("qemu-img", "snapshot", flag, label, disk)
    finally:
        if running:
            await start(name)


async def handle(req):
    op = req.get("op")
    if op == "info":
        with open("/proc/meminfo") as f:
            mem = {line.split(":")[0]: int(line.split()[1]) // 1024 for line in f}
        disk = shutil.disk_usage(config.DATA)
        return {"ram": mem["MemTotal"], "ram_free": mem["MemAvailable"], "load": os.getloadavg()[0],
                "cpus": os.cpu_count(), "disk_free": disk.free // 2**30, "disk": disk.total // 2**30,
                "running": [n for n in all_names() if pid_of(n)],
                "images": [k for k in config.IMAGES if os.path.exists(os.path.join(IMAGES, k))]}
    if op not in {"create", "reinstall", "start", "stop", "restart", "delete", "passwd",
                  "share", "unshare", "snapshot", "stats", "app", "resize", "exec", "transfer", "link"}:
        raise ValueError("unknown operation")
    validate(req)
    name = req["name"]
    async with locks.setdefault(name, asyncio.Lock()):
        if op == "create":
            os.makedirs(path(name), mode=0o700)
            ram, disk, cpu = config.PLANS[req["plan"]]
            save(name, {"owner": req["owner"], "ram": ram, "disk": disk, "cpu": cpu,
                        "port": req["port"], "running": False})
            return await install(name, req["image"], req["password"])
        if not os.path.exists(path(name, "meta.json")):
            if op == "delete":
                shutil.rmtree(path(name), ignore_errors=True)
                return None
            raise RuntimeError("no such VM")
        meta = load(name)
        if meta["owner"] != req["owner"]:
            raise PermissionError("owner mismatch")
        if op == "reinstall":
            await stop(name)
            return await install(name, req["image"], req["password"])
        if op in ("start", "stop", "restart"):
            if op != "start":
                await stop(name)
            meta["running"] = op != "stop"
            save(name, meta)
            if meta["running"]:
                await start(name)
        elif op == "delete":
            await stop(name)
            shutil.rmtree(path(name))
        elif op == "passwd":
            await guest(name, "chpasswd", stdin=f"root:{req['password']}\n".encode())
        elif op == "share":
            await guest(name, SHARE, f"u{req['user']}", "root" if req.get("root") is True else "limited",
                        stdin=(req["password"] + "\n").encode())
        elif op == "unshare":
            await guest(name, UNSHARE, f"u{req['user']}")
        elif op == "exec":  # runs inside the customer's own VM, never on this host
            return await guest(name, 'timeout 60 bash -c "$1" 2>&1 | head -c 3000; true', req["command"], timeout=80)
        elif op == "transfer":
            meta["owner"] = req["user"]
            save(name, meta)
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
            running = bool(pid_of(name))
            await stop(name)
            try:
                if disk > meta["disk"]:  # disks only grow; cloud-init expands them at boot
                    await run("qemu-img", "resize", path(name, "disk.qcow2"), f"{disk}G")
                    meta["disk"] = disk
                meta["ram"], meta["cpu"] = ram, cpu
                save(name, meta)
            finally:
                if running:
                    await start(name)
        elif op == "snapshot":
            return await snapshot(name, req["action"], req.get("slot", 1))


async def serve(reader, writer):
    try:
        reply = {"ok": True, "data": await handle(json.loads(await reader.readline()))}
    except Exception as e:  # details stay in this log
        print(f"error: {e!r}", flush=True)
        reply = {"ok": False}
    writer.write(json.dumps(reply).encode() + b"\n")
    await writer.drain()
    writer.close()


async def main():
    os.makedirs(VMS, exist_ok=True)
    if not os.path.exists(KEY):
        await run("ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", KEY)
    for n in all_names():  # bring VMs back after a reboot
        if load(n)["running"]:
            try:
                await start(n)
            except RuntimeError as e:
                print(f"could not start {n}: {e}", flush=True)
    write_routes()
    if os.path.exists(config.SOCKET):
        os.remove(config.SOCKET)
    server = await asyncio.start_unix_server(serve, config.SOCKET)
    os.chmod(config.SOCKET, 0o660)
    async with server:
        while True:
            write_routes()  # drops VMs that were shut down from inside
            await asyncio.sleep(20)


if __name__ == "__main__":
    asyncio.run(main())
