import os
from dotenv import load_dotenv

load_dotenv()
env = os.environ.get
BRAND = env("BRAND") or "Kusho Deployer - TR1QZz"
RENAME_TO = env("BRAND")  # the bot renames itself only when a name was chosen

TOKEN = env("DISCORD_TOKEN", "")
GUILD_ID = int(env("GUILD_ID") or 0)
ADMIN_IDS = {int(x) for x in env("ADMIN_IDS", "").split(",") if x.strip()}
CODE_PEPPER = env("CODE_PEPPER", "")
DATABASE_PATH = env("DATABASE_PATH", "zenero_cloud.db")
AGENT_SOCKET = env("AGENT_SOCKET", "/run/zenero/agent.sock")
PUBLIC_HOST = env("PUBLIC_HOST", "")
PORT_START = int(env("SSH_PORT_START", "22000"))
PORT_END = int(env("SSH_PORT_END", "22999"))
DURATION_DAYS = int(env("DEFAULT_INSTANCE_DURATION_DAYS", "30"))
MAX_PER_CUSTOMER = int(env("MAX_INSTANCES_PER_CUSTOMER", "1"))
MAX_CONCURRENT = int(env("MAX_CONCURRENT_DEPLOYMENTS", "2"))
# What customers may use in total. Keep well below the host's real size.
CAPACITY = {
    "ram": int(env("CAPACITY_RAM_MB", "2048")),
    "disk": int(env("CAPACITY_DISK_GB", "20")),
    "cpu": int(env("CAPACITY_VCPU", "2")),
}
PLANS = {  # name: (RAM MB, disk GB, vCPU)
    "nano": (512, 5, 1),
    "small": (1024, 10, 1),
    "medium": (2048, 20, 2),
}
IMAGES = {  # label: alias. The agent hides any alias that does not exist.
    "Debian 13": "debian/13",
    "Debian 12": "debian/12",
    "Ubuntu 26.04": "ubuntu/26.04",
    "Ubuntu 24.04": "ubuntu/24.04",
    "Ubuntu 22.04": "ubuntu/22.04",
}

ROUTER_PORT = env("ROUTER_PUBLIC_PORT", "")
PUBLIC_PORTS = dict(p.split(":") for p in env("PUBLIC_PORTS", "").split(",") if p)
