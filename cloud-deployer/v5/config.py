import os
from dotenv import load_dotenv

load_dotenv()
env = os.environ.get
BRAND = env("BRAND") or "Kusho Deployer - TR1QZz"
RENAME_TO = env("BRAND")  # the bot renames itself only when a name was chosen
TOKEN = env("DISCORD_TOKEN", "")
GUILD_ID = int(env("GUILD_ID") or 0)
ADMIN_IDS = {int(x) for x in env("ADMIN_IDS", "").split(",") if x.strip()}
PUBLIC_HOST = env("PUBLIC_HOST", "")
PUBLIC_PORT = env("PUBLIC_PORT", "")
DATA = env("DATA", "/var/lib/zenero5")
ROUTES = env("ROUTES", "/var/lib/zenero5-route/routes.yaml")
SOCKET = env("SOCKET", "/run/zenero5/vm.sock")
DAYS = int(env("DURATION_DAYS", "30"))
PER_USER = int(env("MAX_PER_CUSTOMER", "1"))
CAPACITY = {"ram": int(env("CAPACITY_RAM_MB", "24576")), "disk": int(env("CAPACITY_DISK_GB", "70")),
            "cpu": int(env("CAPACITY_VCPU", "24"))}

# V5 can run either real KVM virtual machines or lightweight Incus containers.
# The installer writes BACKEND into .env depending on what was chosen at install time.
BACKEND = env("BACKEND") or "kvm"  # "kvm" or "container"
PORT_BASE = 50000
# Container backend only: its own Incus project and network, independent of any V1 install
# on the same host, so the two never share state and either can be removed on its own.
INCUS_PROJECT = "zenero5"


def private_ip(port):
    """Every instance gets its own private subnet (KVM backend). Containers report their real bridge IP instead."""
    i = port - PORT_BASE
    return f"10.{150 + i // 256}.{i % 256}.15"


THEMES = {
    "Dark Red": "8B0000", "Red": "E50914", "Orange": "FF7A00", "Yellow": "FFD000", "Green": "20D65B", "Cyan": "00FFFF",
    "Blue": "2F6BFF", "Purple": "8B45FF", "Pink": "FF3CAA", "White": "FFFFFF", "Black": "000000",
}


def parse_colour(text):
    """A theme name or a hex code -> "RRGGBB", or None."""
    text = (text or "").strip()
    for name, value in THEMES.items():
        if text.lower() == name.lower():
            return value
    text = text.removeprefix("#")
    ok = len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text)
    return text.upper() if ok else None


THEME = parse_colour(env("THEME")) or THEMES["Dark Red"]
PREFIX = env("PREFIX") or "zn"
ACCESS_MODE = env("ACCESS_MODE") or "approval"  # approval: admin approves new users; open: anyone


PLANS = {"nano": (1024, 5, 1), "small": (2048, 10, 1), "medium": (4096, 20, 2), "large": (8192, 30, 4)}
APPS = {  # key: (label, apt packages). Only these can be installed.
    "web": ("Nginx web server", ["nginx"]),
    "docker": ("Docker", ["docker.io"]),
    "node": ("Node.js and npm", ["nodejs", "npm"]),
    "python": ("Python tools", ["python3-venv", "python3-pip"]),
    "tools": ("Git, htop, curl, tmux", ["git", "htop", "curl", "tmux"]),
}

# KVM backend: downloaded cloud images, booted with QEMU.
IMAGES_KVM = {
    "ubuntu2404": ("Ubuntu 24.04", "https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img"),
    "ubuntu2204": ("Ubuntu 22.04", "https://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img"),
    "debian12": ("Debian 12", "https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2"),
    "debian13": ("Debian 13", "https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2"),
}
# Container backend: Incus image aliases, no /dev/kvm needed.
IMAGES_CONTAINER = {
    "ubuntu2404": ("Ubuntu 24.04", "images:ubuntu/24.04"),
    "ubuntu2204": ("Ubuntu 22.04", "images:ubuntu/22.04"),
    "debian12": ("Debian 12", "images:debian/12"),
    "debian13": ("Debian 13", "images:debian/13"),
}
IMAGES = IMAGES_CONTAINER if BACKEND == "container" else IMAGES_KVM
