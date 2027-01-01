#!/usr/bin/env bash
# Cloud Deployer installer. Run as root:  bash install.sh
# V1: containers.  V2-V4: KVM virtual machines.  V5: KVM or containers. Safe to run again.
# Menu option 6 uninstalls.
set -Eeuo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG=/var/log/cloud-deployer-install.log
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
WGCF=https://github.com/ViRb3/wgcf/releases/download/v2.3.1/wgcf_2.3.1_linux_amd64
SSHPIPER=https://github.com/tg123/sshpiper/releases/download/v1.6.4/sshpiperd_with_plugins_linux_x86_64.tar.gz

B=$'\e[1m'; D=$'\e[2m'; C=$'\e[38;5;124m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'
say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '\n  %s✘ %s%s\n' "$R" "$1" "$N"; [ -n "${2:-}" ] && printf '    Fix: %s\n' "$2"; exit 1; }
head_() { printf '\n%s%s── %s %s%s\n' "$B" "$C" "$1" "────────────────────────────" "$N"; }
SPLASH_SEEN=0
splash() {
  [ "$SPLASH_SEEN" = 1 ] && return 0; SPLASH_SEEN=1
  [ -t 1 ] || { banner; return 0; }
  clear 2>/dev/null || true
  local lines=(
    "  _  __           _             ____             _"
    " | |/ /_   _ ___| |__   ___   |  _ \  ___ _ __ | | ___  _   _  ___ _ __"
    " | ' /| | | / __| '_ \ / _ \  | | | |/ _ \ '_ \| |/ _ \| | | |/ _ \ '__|"
    " | . \| |_| \__ \ | | | (_) | | |_| |  __/ |_) | | (_) | |_| |  __/ |"
    " |_|\_\\__,_|___/_| |_|\___/  |____/ \___| .__/|_|\___/ \__, |\___|_|"
    "                                        |_|            |___/"
  )
  local colours=(52 52 88 88 124 124 160 160 124 124 88 88)
  local n=${#colours[@]} frame line
  for frame in $(seq 0 $((n - 1))); do
    printf '\033[H'
    for line in "${lines[@]}"; do
      printf '\033[38;5;%sm%s\033[0m\n' "${colours[$(((frame + ${#line} / 4) % n))]}" "$line"
    done
    printf '\n        \033[1;38;5;%smKUSHO DEPLOYER\033[0m \033[2m-\033[0m \033[1;38;5;%smTR1QZz\033[0m\n' \
      "${colours[$((frame % n))]}" "${colours[$(((frame + n / 2) % n))]}"
    printf '        %s\n' "$(printf '█%.0s' $(seq 1 $((frame * 40 / n))))"
    sleep 0.035
  done
  sleep 0.25
}

banner() {
  clear 2>/dev/null || true
  local M=$'\e[38;5;88m' L=$'\e[38;5;124m'
  printf '%s\n' "$B"
  say "  ${M}╔════════════════════════════════════════════════╗"
  say "  ${L}║         ${M}★  KUSHO DEPLOYER - TR1QZz  ★${L}          ║"
  say "  ${L}║        Discord-powered VPS provisioning        ║"
  say "  ${M}╚════════════════════════════════════════════════╝"
  printf '%s' "$N"
}

# Set this to require a key before anyone can install. Generate one with:
#   printf '%s' 'YOUR-KEY-HERE' | sha256sum
# and paste the hash below. Leave empty to let anyone with the link install.
LICENSE_HASH=""

license_gate() {
  [ -z "$LICENSE_HASH" ] && return 0
  head_ "License"
  say "  ${D}This installer is protected. Ask the owner for a key.${N}"
  local tries=0 key hash
  while [ $tries -lt 5 ]; do
    read -r -s -p "  License key: " key </dev/tty; echo
    hash=$(printf '%s' "$key" | sha256sum | cut -d' ' -f1)
    [ "$hash" = "$LICENSE_HASH" ] && { ok "License accepted"; return 0; }
    tries=$((tries + 1)); warn "Invalid key ($tries/5)."
  done
  die "Too many invalid attempts." "Contact the owner for a valid key."
}

STEP="starting"
failed() {
  printf '\n  %s✘ Failed while: %s%s\n' "$R" "$STEP" "$N"
  say "  Last log lines:"; tail -n 12 "$LOG" 2>/dev/null | sed 's/^/    /'
  say "  Full log: $LOG"
  say "  Fix the cause, then run this installer again. It continues safely."
}
trap failed ERR

step() {  # step "Description" function
  STEP="$1"; printf '  … %s' "$1"
  local rc=0
  trap - ERR; set +e; ( set -e; "$2" ) >>"$LOG" 2>&1; rc=$?; set -e; trap failed ERR
  if [ $rc -eq 0 ]; then printf '\r  %s✔%s %s\n' "$G" "$N" "$1"
  else printf '\r  %s✘%s %s\n' "$R" "$N" "$1"; failed; exit 1; fi
}
retry() { local i; for i in 1 2 3; do "$@" && return 0; sleep $((i * 5)); done; "$@"; }
apt_() { retry apt-get -o DPkg::Lock::Timeout=600 "$@"; }
ask() { local v; read -r -p "  $1: " v </dev/tty || die "No keyboard input available." "Run it in an interactive terminal."; printf '%s' "$v" | tr -d '\r' | sed 's/^ *//;s/ *$//'; }

# ---------------------------------------------------------------- checks
basic_check() {
  head_ "System check"
  [ "$(id -u)" = 0 ] || die "Root is required." "Run: sudo -i  and paste the command again."
  [ -d /run/systemd/system ] || die "systemd is not running." "Use a normal Ubuntu or Debian VPS, not a Docker container."
  [ "$(uname -m)" = x86_64 ] || die "Only x86_64 servers are supported." "Choose an Intel/AMD VPS."
  . /etc/os-release
  OS="$ID-$VERSION_ID"
  case "$OS" in ubuntu-22.04|ubuntu-24.04|debian-12|debian-13) ;; *) die "Unsupported system: $PRETTY_NAME" "Use Ubuntu 22.04/24.04 or Debian 12/13." ;; esac
  ok "$PRETTY_NAME"
}

resource_check() {  # only needed to install; uninstall must work on a full disk too
  RAM_MB=$(( $(awk '/MemTotal/{print $2}' /proc/meminfo) / 1024 ))
  DISK_GB=$(df --output=avail -BG /var | tail -1 | tr -dc 0-9)
  CPUS=$(nproc)
  [ "$RAM_MB" -ge 1800 ] || die "At least 2 GB RAM is required." "Upgrade the VPS."
  [ "$DISK_GB" -ge 15 ] || die "At least 15 GB free disk is required (found ${DISK_GB} GB)." "Free space or use a larger disk."
  ok "$PRETTY_NAME • ${CPUS} CPU • $((RAM_MB / 1024)) GB RAM • ${DISK_GB} GB free"
  command -v curl >/dev/null || { STEP="installing curl"; apt_ update -qq >>"$LOG" 2>&1; apt_ install -yqq curl ca-certificates >>"$LOG" 2>&1; }
  command -v python3 >/dev/null || { STEP="installing python3"; apt_ install -yqq python3 >>"$LOG" 2>&1; }
  curl -fsS -o /dev/null --max-time 15 https://github.com || die "No internet access to github.com." "Check the VPS network and DNS."
  ok "Internet connection"
}

backend_choice() {  # V5 only: KVM virtual machines or Incus containers, picked once at install
  head_ "Deployer V5 mode"
  BACKEND=""
  [ -f "$APP/.env" ] && BACKEND=$(sed -n 's/^BACKEND=//p' "$APP/.env")
  if [ -n "$BACKEND" ]; then ok "V5 mode: $BACKEND (to switch, uninstall V5 first)"; return 0; fi
  if [ "$OS" = ubuntu-22.04 ]; then  # Incus is not packaged there
    [ -e /dev/kvm ] || die "Without /dev/kvm, V5 needs Ubuntu 24.04 or Debian 12/13." "Reinstall the VPS with one of those."
    BACKEND=kvm
  elif [ -e /dev/kvm ]; then
    say "  ${D}kvm: real virtual machines. container: lighter, shares the host kernel (less isolation).${N}"
    while true; do
      case "$(ask 'Mode? [kvm/container]')" in
        kvm|KVM) BACKEND=kvm; break ;;
        container|Container) BACKEND=container; break ;;
        *) warn "Type kvm or container." ;;
      esac
    done
  else
    warn "This VPS has no /dev/kvm, so V5 will run in container mode."
    BACKEND=container
  fi
  ok "V5 mode: $BACKEND"
}

choose() {
  head_ "Choose a deployer"
  say "  ${B}1)${N} Deployer V1  ${D}lightweight Linux containers, runs on most VPS${N}"
  say "  ${B}2)${N} Deployer V2  ${D}real KVM virtual machines, needs /dev/kvm${N}"
  say "  ${B}3)${N} Deployer V3  ${D}V2 + live usage, one-click apps, support, resize ${N}"
  say "  ${B}4)${N} Deployer V4  ${D}all in DM, your domain, custom names, terminal${N}"
  say "  ${B}5)${N} Deployer V5  ${D}V4 + better banners, KVM or container mode, no /dev/kvm required (newest)${N}"
  say "  ${B}6)${N} Uninstall  ${D}remove a deployer and all its servers${N}"
  say "  ${B}0)${N} Exit"
  while true; do
    REPLY=$(ask 'Select 1, 2, 3, 4, 5, 6 or 0')
    case "$REPLY" in
      1) VERSION=1; break ;;
      2|3|4) if [ -e /dev/kvm ]; then VERSION=$REPLY; break; fi
         warn "This VPS has no /dev/kvm. Choose 1 or 5, or use a KVM-capable server." ;;
      5) VERSION=5; break ;;
      6) uninstall_menu; exit 0 ;;
      0) exit 0 ;;
      *) warn "Type 1, 2, 3, 4, 5, 6 or 0." ;;
    esac
  done
  if [ "$VERSION" = 1 ]; then
    case "$OS" in ubuntu-24.04|debian-12|debian-13) ;; *) die "V1 needs Ubuntu 24.04 or Debian 12/13." "Reinstall the VPS with one of those." ;; esac
    APP=/opt/zenero; SVC="zenero-agent zenero-bot zenero-router zenero-firewall"; PORT=22000
    VMUSER=""; BACKEND=container
  else
    ED=$VERSION
    APP=/opt/zenero$ED; SVC="zenero$ED-fw zenero$ED-vm zenero$ED-router zenero$ED-bot"
    if [ "$ED" = 2 ]; then PORT=2200; VMUSER=zenero-vm; VMPORTS=20000-29999; BACKEND=kvm
    elif [ "$ED" = 3 ]; then PORT=2300; VMUSER=zenero3-vm; VMPORTS=30000-39999; BACKEND=kvm
    elif [ "$ED" = 4 ]; then PORT=2400; VMUSER=zenero4-vm; VMPORTS=40000-49999; BACKEND=kvm
    else
      PORT=2500; VMUSER=zenero5-vm; VMPORTS=50000-59999
      backend_choice
    fi
  fi
  ok "Selected: Deployer V$VERSION"
}

# ---------------------------------------------------------------- questions
api() {  # api TOKEN PATH  -> JSON (token never appears in the process list)
  curl -sS --max-time 20 -A "DiscordBot (https://github.com, 1.0)" \
    -H @<(printf 'Authorization: Bot %s' "$1") "https://discord.com/api/v10$2"
}
field() { python3 -c 'import json,sys
try: v=json.load(sys.stdin).get(sys.argv[1],"")
except Exception: v=""
print(v)' "$1"; }

questions() {
  if [ -f "$APP/.env" ]; then
    head_ "Existing installation found"
    case "$(ask 'Keep the current settings and just update? [Y/n]')" in [Nn]*) ;; *) KEEP=1; return ;; esac
  fi
  head_ "Bot setup"
  say "  ${D}Create a bot at https://discord.com/developers/applications${N}"
  while true; do
    BRAND=$(ask 'Deployer bot name [Kusho Deployer - TR1QZz]'); BRAND=${BRAND:-Kusho Deployer - TR1QZz}
    if [[ "$BRAND" =~ ^[A-Za-z0-9][A-Za-z0-9\ ._-]{1,31}$ && ! "${BRAND,,}" =~ discord ]]; then break; fi
    warn "Use 2-32 letters, numbers, spaces, . _ - and not the word 'discord'."
  done
  while true; do
    read -r -s -p "  Discord bot token (hidden, paste then press Enter): " TOKEN </dev/tty; echo
    TOKEN=$(printf '%s' "$TOKEN" | tr -d '[:space:]')
    if [[ "$TOKEN" =~ ^[A-Za-z0-9._-]{50,100}$ ]]; then
      ME=$(api "$TOKEN" /users/@me || true); BOT_NAME=$(field username <<<"$ME"); BOT_ID=$(field id <<<"$ME")
      [ -n "$BOT_ID" ] && break
    fi
    warn "Discord rejected that token. Developer Portal → Bot → Reset Token, then copy it."
  done
  ok "Token accepted (bot: $BOT_NAME)"
  INVITE="https://discord.com/oauth2/authorize?client_id=$BOT_ID&scope=bot+applications.commands&permissions=0"
  if [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ]; then v4_questions; return; fi
  while true; do
    FLAGS=$(api "$TOKEN" /applications/@me | field flags || true)
    (( (${FLAGS:-0} & ((1<<14) | (1<<15))) != 0 )) && break
    warn "Turn on: Developer Portal → Bot → Server Members Intent → Save."
    ask 'Press Enter after saving' >/dev/null
  done
  ok "Server Members Intent is on"
  INVITE="https://discord.com/oauth2/authorize?client_id=$BOT_ID&scope=bot+applications.commands&permissions=0"
  while true; do
    GUILD=$(ask 'Server ID')
    if [[ "$GUILD" =~ ^[0-9]{17,20}$ ]]; then
      NAME=$(api "$TOKEN" "/guilds/$GUILD" | field name || true)
      [ -n "$NAME" ] && break
      warn "The bot is not in that server yet. Invite it, then enter the ID again:"
      say "    $INVITE"
    else warn "Enable Developer Mode, right-click the server → Copy Server ID."; fi
  done
  ok "Server: $NAME"
  while true; do
    ADMIN=$(ask 'Admin user ID')
    [[ "$ADMIN" =~ ^[0-9]{17,20}$ && "$ADMIN" != "$GUILD" ]] && break
    warn "Right-click your own name → Copy User ID."
  done
  head_ "Confirm"
  say "  Version : V$VERSION"; say "  Name    : $BRAND"; say "  Server  : $NAME ($GUILD)"; say "  Admin   : $ADMIN"
  case "$(ask 'Start installation? [Y/n]')" in [Nn]*) exit 0 ;; esac
}

v4_questions() {
  GUILD=""
  while true; do
    ADMIN=$(ask 'Admin user ID')
    [[ "$ADMIN" =~ ^[0-9]{17,20}$ ]] && break
    warn "Discord: enable Developer Mode, right-click your name, Copy User ID."
  done
  head_ "SSH address"
  say "  ${D}This is what customers see after the @ in their ssh command.${N}"
  while true; do
    ADDR_TYPE=$(ask 'Use a domain or an IP? (domain/ip)'); ADDR_TYPE=${ADDR_TYPE,,}
    case "$ADDR_TYPE" in domain|ip) break ;; *) warn "Type domain or ip." ;; esac
  done
  while true; do
    if [ "$ADDR_TYPE" = domain ]; then
      ADDR=$(ask 'Your domain (example: vps.yourdomain.com)'); ADDR=${ADDR,,}
      [[ "$ADDR" =~ ^([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}$ ]] && break
    else
      ADDR=$(ask 'Public IP (press Enter to detect it)')
      [[ -z "$ADDR" || "$ADDR" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] && break
    fi
    warn "That does not look right."
  done
  while true; do
    PREFIX=$(ask 'Instance letters (server names look like LETTERS-1a2b3c4d)'); PREFIX=${PREFIX,,}
    [[ "$PREFIX" =~ ^[a-z][a-z0-9]{0,11}$ ]] && break
    warn "1-12 letters or numbers, starting with a letter."
  done
  head_ "Choose Deployer theme"
  say "  ${D}Dark Red, Red, Orange, Yellow, Green, Cyan, Blue, Purple, Pink, White, Black, or a hex code${N}"
  while true; do
    THEME=$(ask 'Theme colour [Dark Red]'); THEME=${THEME:-Dark Red}
    case "${THEME,,}" in "dark red"|red|orange|yellow|green|cyan|blue|purple|pink|white|black) break ;; esac
    [[ "$THEME" =~ ^#?[0-9a-fA-F]{6}$ ]] && break
    warn "Type a colour name from the list, or a hex code like #00FFFF."
  done
  head_ "Confirm"
  say "  Version : V$VERSION"; say "  Name    : $BRAND"; say "  Admin   : $ADMIN"; say "  Theme   : $THEME"
  say "  Address : ${ADDR:-detected IP} ($ADDR_TYPE)"; say "  Servers : $PREFIX-xxxxxxxx"
  case "$(ask 'Start installation? [Y/n]')" in [Nn]*) exit 0 ;; esac
}

resolve() {  # first IPv4 of a name, asked from a public DNS
  curl -fsS --max-time 10 "https://dns.google/resolve?name=$1&type=A" | python3 -c 'import json,sys
a=[r["data"] for r in json.load(sys.stdin).get("Answer",[]) if r["type"]==1]
print(a[0] if a else "")'
}

v4_address() {  # after the port is known: apply the chosen IP or check the domain
  { [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ]; } && [ "${KEEP:-0}" = 0 ] || return 0
  local ip port name got
  read -r ip port name < /tmp/deployer-network
  if [ "$ADDR_TYPE" = ip ]; then
    [ -n "$ADDR" ] && ip=$ADDR
    printf '%s %s\n' "$ip" "$port" > /tmp/deployer-network; ok "SSH address: $ip"; return 0
  fi
  head_ "Domain setup"
  if [ -n "${name:-}" ]; then say "  Add this DNS record:  ${B}CNAME  $ADDR  ->  $name${N}"
  else say "  Add this DNS record:  ${B}A  $ADDR  ->  $ip${N}"; fi
  say "  ${D}On Cloudflare set it to 'DNS only' (grey cloud). SSH does not work through the orange cloud.${N}"
  while true; do
    case "$(ask 'Press Enter to check, or type skip')" in skip) warn "Not verified. SSH works once the record is live."; break ;; esac
    got=$(resolve "$ADDR" || true)
    if [ "$got" = "$ip" ]; then ok "$ADDR points here"; break; fi
    warn "$ADDR resolves to '${got:-nothing}', expected $ip. DNS can take a few minutes."
  done
  printf '%s %s\n' "$ADDR" "$port" > /tmp/deployer-network
}

v4_hello() {  # test DM so a problem shows up now, not later
  [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ] || return 0
  local token admin id channel
  token=$(sed -n 's/^DISCORD_TOKEN=//p' "$APP/.env"); admin=$(sed -n 's/^ADMIN_IDS=//p' "$APP/.env" | cut -d, -f1)
  id=$(api "$token" /users/@me | field id || true)
  channel=$(curl -sS --max-time 20 -A "DiscordBot (https://github.com, 1.0)" -H @<(printf 'Authorization: Bot %s' "$token") \
    -H 'Content-Type: application/json' -d "{\"recipient_id\":\"$admin\"}" https://discord.com/api/v10/users/@me/channels | field id || true)
  if [ -n "$channel" ] && curl -sS --max-time 20 -A "DiscordBot (https://github.com, 1.0)" -H @<(printf 'Authorization: Bot %s' "$token") \
    -H 'Content-Type: application/json' -d '{"content":"Your deployer is ready. Send me any message to open the menu."}' \
    "https://discord.com/api/v10/channels/$channel/messages" | grep -q '"id"'; then ok "Test message sent to your DMs"
  else
    warn "I could not DM you yet. Open this link, choose 'Add to My Apps', then message the bot:"
  fi
  say "  Bot link    : https://discord.com/oauth2/authorize?client_id=$id"
  say "  ${D}Developer Portal -> Installation: keep 'User Install' on so customers can add the bot.${N}"
}

# ---------------------------------------------------------------- shared steps
users() { local u; for u in "$@"; do id "$u" >/dev/null 2>&1 || useradd -r -M "$u"; done; }

router_bin() {
  mkdir -p /opt/sshpiper
  [ -x /opt/sshpiper/sshpiperd ] || { retry curl -fsSL -o /tmp/sshpiper.tgz "$SSHPIPER"; tar -xzf /tmp/sshpiper.tgz -C /opt/sshpiper; }
}

host_key() { mkdir -p "$1"; [ -f "$1/host_key" ] || ssh-keygen -q -t ed25519 -N '' -f "$1/host_key"; chown -R "$2" "$1"; }

venv() {
  [ -x "$APP/.venv/bin/pip" ] || python3 -m venv "$APP/.venv"
  retry "$APP/.venv/bin/pip" install -q -r "$SRC/v$VERSION/requirements.txt"
}

unit() { cat > "/etc/systemd/system/$1.service"; }

router_unit() {  # name user port keydir routes
  unit "$1" <<U
[Unit]
Description=SSH router
After=network-online.target
[Service]
User=$2
ExecStart=/opt/sshpiper/sshpiperd -p $3 -i $4/host_key /opt/sshpiper/plugins/yaml --config $5 --no-check-perm
Restart=always
RestartSec=3
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
}

network() {
  [ "${KEEP:-0}" = 1 ] && return 0
  if command -v boxd >/dev/null; then
    boxd machine expose "$PORT" || true
    local line; line=$(boxd machine expose --list | awk -v p="$PORT" '$0 ~ (" " p " +tcp") {l=$0} END {print l}')
    local host; host=$(awk '{print $1}' <<<"$line"); PUBLIC_PORT=$(awk '{print $2}' <<<"$line")
    PUBLIC_HOST=$(curl -fsS "https://dns.google/resolve?name=$host&type=A" | python3 -c 'import json,sys; print([a["data"] for a in json.load(sys.stdin)["Answer"] if a["type"]==1][0])')
    boxd machine config set auto-hibernate.timeout 0 || true
  else
    PUBLIC_PORT=$PORT
    PUBLIC_HOST=$(retry curl -4fsS --max-time 15 https://ifconfig.co)
    if command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then ufw allow "$PORT/tcp"; fi
  fi
  [ -n "$PUBLIC_HOST" ] && [ -n "$PUBLIC_PORT" ]
  printf '%s %s %s\n' "$PUBLIC_HOST" "$PUBLIC_PORT" "${host:-}" > /tmp/deployer-network
}

write_env() {
  [ "${KEEP:-0}" = 1 ] && return 0
  read -r PUBLIC_HOST PUBLIC_PORT _ < /tmp/deployer-network
  local reserve=$(( RAM_MB / 10 )); [ $reserve -lt 1024 ] && reserve=1024
  local cap_ram=$(( RAM_MB - reserve )) cap_disk=$(( DISK_GB - 12 )) cap_cpu=$(( CPUS * 3 ))
  [ $cap_disk -lt 5 ] && cap_disk=5
  (umask 027
  {
    printf 'BRAND="%s"\nDISCORD_TOKEN=%s\nGUILD_ID=%s\nADMIN_IDS=%s\nPUBLIC_HOST=%s\n' "$BRAND" "$TOKEN" "$GUILD" "$ADMIN" "$PUBLIC_HOST"
    printf 'CAPACITY_RAM_MB=%s\nCAPACITY_DISK_GB=%s\nCAPACITY_VCPU=%s\nMAX_INSTANCES_PER_CUSTOMER=1\nMAX_PER_CUSTOMER=1\nDEFAULT_INSTANCE_DURATION_DAYS=30\n' "$cap_ram" "$cap_disk" "$cap_cpu"
    if [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ]; then printf 'THEME="%s"\n' "$THEME"; fi
    if [ "$VERSION" = 1 ]; then
      printf 'ROUTER_PUBLIC_PORT=%s\nCODE_PEPPER=%s\nSSH_PORT_START=22000\nSSH_PORT_END=22999\n' "$PUBLIC_PORT" "$(openssl rand -hex 32)"
      printf 'DATABASE_PATH=/var/lib/zenero/zenero_cloud.db\nAGENT_SOCKET=/run/zenero/agent.sock\n'
      if [ -f /tmp/deployer-dir-storage ]; then echo ALLOW_DIR_STORAGE=1; fi
    else
      printf 'PUBLIC_PORT=%s\n' "$PUBLIC_PORT"
      if [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ]; then printf 'PREFIX=%s\nACCESS_MODE=approval\n' "$PREFIX"; fi
      if [ "$VERSION" = 5 ]; then printf 'BACKEND=%s\n' "$BACKEND"; fi
    fi
  } > "$APP/.env")
}

# ---------------------------------------------------------------- V1
v1_packages() {
  apt_ update -qq
  local extra=""; [ "$OS" = debian-12 ] && { echo 'deb http://deb.debian.org/debian bookworm-backports main' > /etc/apt/sources.list.d/bookworm-backports.list; apt_ update -qq; extra="-t bookworm-backports"; }
  apt_ install -yq $extra incus
  apt_ install -yq python3-venv openssl openssh-client nftables btrfs-progs iptables fonts-noto-color-emoji libfribidi0
}
v1_incus() {
  systemctl start incus.socket
  if ! incus storage list -f csv | grep -q .; then
    if modprobe btrfs 2>/dev/null; then
      local size=$(( DISK_GB * 6 / 10 )); incus admin init --auto --storage-backend btrfs --storage-create-loop "$size"
    else incus admin init --auto --storage-backend dir; fi
  fi
  rm -f /tmp/deployer-dir-storage
  incus query "/1.0/storage-pools/$(incus profile device get default root pool)" | grep -q '"driver": *"dir"' && touch /tmp/deployer-dir-storage
  # Inside another VM, lxcfs refuses to start without this, and tools show host specs.
  if [ -e /dev/fuse ]; then
    mkdir -p /etc/systemd/system/lxcfs.service.d; printf '[Unit]\nConditionVirtualization=\n' > /etc/systemd/system/lxcfs.service.d/override.conf
    systemctl daemon-reload; systemctl restart lxcfs || true; systemctl restart incus || true
  fi
}
v1_app() {
  users zenero-bot zenero-agent zenero-piper
  usermod -g zenero-bot -aG incus-admin zenero-agent
  mkdir -p "$APP" /var/lib/zenero /var/lib/zenero-route
  cp "$SRC"/v1/*.py "$APP"/
  chown zenero-bot /var/lib/zenero; chown zenero-agent /var/lib/zenero-route; chmod 755 /var/lib/zenero-route
  venv; router_bin; host_key /var/lib/zenero-piper zenero-piper
}
v1_services() {
  cat > /etc/zenero.nft <<'NFT'
table inet zenero
delete table inet zenero
table inet zenero {
  chain input {
    type filter hook input priority -10; policy accept;
    ct state established,related accept
    iifname "incusbr0" udp dport { 53, 67, 547 } accept
    iifname "incusbr0" tcp dport 53 accept
    iifname "incusbr0" meta l4proto ipv6-icmp accept
    iifname "incusbr0" drop
  }
  chain forward {
    type filter hook forward priority -10; policy accept;
    ct state established,related accept
    iifname "incusbr0" ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16 } drop
    iifname "incusbr0" ip6 daddr { fc00::/7, fe80::/10 } drop
  }
}
NFT
  cat > /usr/local/sbin/zenero-firewall <<'S'
#!/bin/sh
set -e
nft -f /etc/zenero.nft
# Docker and ufw block forwarding by default; let the container bridge through.
if iptables -nL DOCKER-USER >/dev/null 2>&1; then
  iptables -C DOCKER-USER -i incusbr0 -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -i incusbr0 -j ACCEPT
  iptables -C DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
fi
if command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then
  ufw allow in on incusbr0 >/dev/null; ufw route allow in on incusbr0 >/dev/null
fi
S
  chmod 755 /usr/local/sbin/zenero-firewall
  unit zenero-firewall <<'U'
[Unit]
Description=Container firewall
After=incus.service docker.service ufw.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/zenero-firewall
[Install]
WantedBy=multi-user.target
U
  unit zenero-agent <<'U'
[Unit]
Description=Provisioning agent
After=network-online.target incus.service zenero-firewall.service
Requires=zenero-firewall.service
[Service]
User=zenero-agent
Group=zenero-bot
RuntimeDirectory=zenero
RuntimeDirectoryMode=0750
Environment=HOME=/run/zenero
WorkingDirectory=/opt/zenero
ExecStart=/opt/zenero/.venv/bin/python agent.py
Restart=always
RestartSec=5
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  unit zenero-bot <<'U'
[Unit]
Description=Discord bot
After=zenero-agent.service network-online.target
[Service]
User=zenero-bot
WorkingDirectory=/opt/zenero
ExecStart=/opt/zenero/.venv/bin/python bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  router_unit zenero-router zenero-piper 22000 /var/lib/zenero-piper /var/lib/zenero-route/routes.yaml
  chown root:zenero-bot "$APP/.env"; chmod 640 "$APP/.env"
}

# ---------------------------------------------------------------- hide the server IP
ask_warp() {
  WARP=0
  head_ "Hide server IP"
  say "  ${D}Instances would reach the internet through Cloudflare WARP, so they do not"
  say "  show this server's address. SSH access is not affected. Choosing yes accepts"
  say "  Cloudflare's terms: https://www.cloudflare.com/application/terms/${N}"
  case "$(ask 'Enable Cloudflare WARP? [y/N]')" in [Yy]*) ;; *) return 0 ;; esac
  command -v ip >/dev/null || { warn "The ip tool is missing. Continuing without WARP."; return 0; }
  if ip link add wgprobe type wireguard 2>/dev/null; then ip link del wgprobe; WARP=1
  else warn "This kernel has no WireGuard. Continuing without WARP."; fi
}

warp_selector() {
  if [ "$VERSION" = 1 ]; then echo "iif incusbr0"
  elif [ "$BACKEND" = container ]; then echo "iif zenero5br0"
  else echo "uid $VMUSER"; fi
}

warp_off() {  # remove this edition from WARP
  rm -f "/etc/cloud-deployer/warp.d/v$VERSION" /etc/systemd/system/zenero*/warp-v$VERSION.conf
  [ -x /usr/local/sbin/cloud-deployer-warp ] && /usr/local/sbin/cloud-deployer-warp || true
}

warp_setup() {
  apt_ install -yq wireguard-tools nftables
  local d=/etc/cloud-deployer/warp
  mkdir -p $d /etc/cloud-deployer/warp.d; chmod 700 $d
  if [ ! -s $d/wg.conf ]; then
    retry curl -fsSL -o /usr/local/bin/wgcf "$WGCF"; chmod 755 /usr/local/bin/wgcf
    ( cd $d && { [ -f wgcf-account.toml ] || retry wgcf register --accept-tos; } && wgcf generate )
    local p=$d/wgcf-profile.conf
    { echo "[Interface]"; grep '^PrivateKey' $p; echo "[Peer]"; grep '^PublicKey' $p
      echo "AllowedIPs = 0.0.0.0/0"; grep '^Endpoint' $p; echo "PersistentKeepalive = 25"; } > $d/wg.conf
    grep '^Address' $p | sed 's/^Address *= *//' | tr ',' '\n' | grep -v ':' | head -1 | tr -d ' ' > $d/address
    chmod 600 $d/*
  fi
  cat > /usr/local/sbin/cloud-deployer-warp <<'S'
#!/bin/sh
# Routes only instance traffic through WARP. The server itself keeps its normal route.
set -e
D=/etc/cloud-deployer/warp
# Block first: if anything below fails, instances lose internet instead of leaking.
ip route replace unreachable default table 51820 metric 1000
for f in -4 -6; do while ip $f rule del pref 5100 2>/dev/null; do :; done; done
while ip rule del pref 5000 2>/dev/null; do :; done
while ip rule del pref 5050 2>/dev/null; do :; done
ip rule add pref 5050 oif warp0 lookup 51820
for n in 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16; do ip rule add pref 5000 to $n lookup main; done
for f in /etc/cloud-deployer/warp.d/*; do
  [ -f "$f" ] || continue
  read -r kind value < "$f"
  if [ "$kind" = uid ]; then u=$(id -u "$value"); set -- uidrange "$u-$u"; else set -- iif "$value"; fi
  ip rule add pref 5100 "$@" lookup 51820
  if [ -e /proc/net/if_inet6 ]; then ip -6 rule add pref 5100 "$@" unreachable; fi
done
ip link show warp0 >/dev/null 2>&1 || ip link add warp0 type wireguard
wg setconf warp0 $D/wg.conf
ip address replace "$(cat $D/address)" dev warp0
ip link set mtu 1280 up dev warp0
sysctl -qw net.ipv4.conf.warp0.rp_filter=2
ip route replace default dev warp0 table 51820
nft -f - <<'NFT'
table ip deployer_warp
delete table ip deployer_warp
table ip deployer_warp {
  chain nat {
    type nat hook postrouting priority srcnat;
    oifname "warp0" masquerade
  }
  chain mss {
    type filter hook forward priority mangle;
    oifname "warp0" tcp flags syn tcp option maxseg size set rt mtu
  }
}
NFT
S
  chmod 755 /usr/local/sbin/cloud-deployer-warp
  warp_selector > "/etc/cloud-deployer/warp.d/v$VERSION"
  unit cloud-deployer-warp <<'U'
[Unit]
Description=Instance traffic through Cloudflare WARP
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/cloud-deployer-warp
[Install]
WantedBy=multi-user.target
U
  local main_svc; if [ "$VERSION" = 1 ]; then main_svc=zenero-agent; else main_svc=zenero$VERSION-vm; fi
  mkdir -p /etc/systemd/system/$main_svc.service.d
  printf '[Unit]\nRequires=cloud-deployer-warp.service\nAfter=cloud-deployer-warp.service\n' > /etc/systemd/system/$main_svc.service.d/warp-v$VERSION.conf
  systemctl daemon-reload; systemctl enable -q cloud-deployer-warp; systemctl restart cloud-deployer-warp
}

warp_check() {  # does traffic really leave through WARP?
  local i
  for i in 1 2 3 4 5; do
    curl -4fsS --max-time 10 --interface warp0 https://www.cloudflare.com/cdn-cgi/trace | grep -q '^warp=' && return 0
    sleep 3
  done
  return 1
}

# ---------------------------------------------------------------- V2 and V3
v5_incus() {  # own Incus project and bridge, separate from V1
  v1_incus
  local pool; pool=$(incus profile device get default root pool)
  incus network show zenero5br0 >/dev/null 2>&1 || incus network create zenero5br0 ipv6.address=none
  incus project show zenero5 >/dev/null 2>&1 || incus project create zenero5
  incus --project zenero5 profile device get default root pool >/dev/null 2>&1 ||
    incus --project zenero5 profile device add default root disk path=/ pool="$pool"
  incus --project zenero5 profile device get default eth0 network >/dev/null 2>&1 ||
    incus --project zenero5 profile device add default eth0 nic network=zenero5br0 name=eth0
}
vm_packages() {
  if [ "$BACKEND" = container ]; then v1_packages; return; fi
  apt_ update -qq
  apt_ install -yq qemu-system-x86 qemu-utils cloud-image-utils openssl openssh-client python3-venv nftables fonts-noto-color-emoji libfribidi0
}
vm_app() {
  users zenero-bot "$VMUSER" zenero-piper
  if [ "$BACKEND" = container ]; then usermod -aG incus-admin "$VMUSER"
  else usermod -aG "$(stat -c %G /dev/kvm)" "$VMUSER"; fi
  local d=/var/lib/zenero$ED
  mkdir -p "$APP" $d/images $d/vms $d/bot /var/lib/zenero$ED-route
  cp "$SRC/v$ED"/*.py "$APP"/
  chmod 755 $d $d/images /var/lib/zenero$ED-route
  chown "$VMUSER" $d/vms /var/lib/zenero$ED-route; chmod 700 $d/vms
  chown zenero-bot $d/bot; chmod 700 $d/bot
  venv; router_bin; host_key /var/lib/zenero$ED-piper zenero-piper
}
vm_images() {
  local got=0 key url
  while read -r key url; do
    local dest=/var/lib/zenero$ED/images/$key
    # reuse an image another edition already downloaded
    local other; for other in /var/lib/zenero*/images/$key; do [ -s "$other" ] && [ ! -e "$dest" ] && cp --reflink=auto "$other" "$dest"; done
    if [ -s "$dest" ] || { retry curl -fsSL -o "$dest.part" "$url" && mv "$dest.part" "$dest" && chmod 644 "$dest"; }; then got=$((got + 1)); fi
  done <<'L'
ubuntu2404 https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
ubuntu2204 https://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img
debian12 https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2
debian13 https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2
L
  [ $got -gt 0 ]
}
v5_container_firewall() {  # containers cannot reach this host or private networks
  cat > /etc/zenero5.nft <<'NFT'
table inet zenero5
delete table inet zenero5
table inet zenero5 {
  chain input {
    type filter hook input priority -10; policy accept;
    ct state established,related accept
    iifname "zenero5br0" udp dport { 53, 67, 547 } accept
    iifname "zenero5br0" tcp dport 53 accept
    iifname "zenero5br0" drop
  }
  chain forward {
    type filter hook forward priority -10; policy accept;
    ct state established,related accept
    iifname "zenero5br0" ip daddr { 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 100.64.0.0/10, 169.254.0.0/16 } drop
    iifname "zenero5br0" ip6 daddr { fc00::/7, fe80::/10 } drop
  }
}
NFT
  cat > /usr/local/sbin/zenero5-firewall <<'S'
#!/bin/sh
set -e
nft -f /etc/zenero5.nft
if iptables -nL DOCKER-USER >/dev/null 2>&1; then
  iptables -C DOCKER-USER -i zenero5br0 -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -i zenero5br0 -j ACCEPT
  iptables -C DOCKER-USER -o zenero5br0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || iptables -I DOCKER-USER -o zenero5br0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT
fi
if command -v ufw >/dev/null && ufw status | grep -q 'Status: active'; then
  ufw allow in on zenero5br0 >/dev/null; ufw route allow in on zenero5br0 >/dev/null
fi
S
  chmod 755 /usr/local/sbin/zenero5-firewall
  unit zenero5-fw <<'U'
[Unit]
Description=Container firewall (V5)
After=incus.service docker.service ufw.service
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/zenero5-firewall
[Install]
WantedBy=multi-user.target
U
}
vm_services() {
  local manager=vm.py
  if [ "$BACKEND" = container ]; then
    manager=container.py
    v5_container_firewall
  else
  cat > /etc/zenero$ED.nft <<NFT
table inet zenero$ED
delete table inet zenero$ED
table inet zenero$ED {
  chain output {
    type filter hook output priority 0; policy accept;
    meta skuid "$VMUSER" ct state established,related accept
    meta skuid "$VMUSER" ip daddr 127.0.0.1 tcp dport $VMPORTS accept
    meta skuid "$VMUSER" udp dport 53 accept
    meta skuid "$VMUSER" tcp dport 53 accept
    meta skuid "$VMUSER" ip daddr { 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10 } drop
    meta skuid "$VMUSER" ip6 daddr { ::1, fc00::/7, fe80::/10 } drop
  }
}
NFT
  nft -c -f /etc/zenero$ED.nft
  unit zenero$ED-fw <<U
[Unit]
Description=VM firewall
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/zenero$ED.nft
[Install]
WantedBy=multi-user.target
U
  fi
  unit zenero$ED-vm <<U
[Unit]
Description=VM manager
After=network-online.target zenero$ED-fw.service
Requires=zenero$ED-fw.service
[Service]
User=$VMUSER
Group=zenero-bot
RuntimeDirectory=zenero$ED
RuntimeDirectoryMode=0750
Environment=HOME=/run/zenero$ED
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python $manager
Restart=always
RestartSec=5
KillMode=process
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  unit zenero$ED-bot <<U
[Unit]
Description=Discord bot
After=zenero$ED-vm.service network-online.target
[Service]
User=zenero-bot
WorkingDirectory=$APP
ExecStart=$APP/.venv/bin/python bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  router_unit zenero$ED-router zenero-piper $PORT /var/lib/zenero$ED-piper /var/lib/zenero$ED-route/routes.yaml
  chown root:zenero-bot "$APP/.env"; chmod 640 "$APP/.env"
}

start_services() {
  systemctl daemon-reload
  systemctl enable -q $SVC
  systemctl restart $SVC
  sleep 10
  local s bad=0
  for s in $SVC; do systemctl is-active -q "$s" || { echo "$s is not running"; journalctl -u "$s" -n 8 --no-pager -o cat; bad=1; }; done
  [ $bad = 0 ]
}

# ---------------------------------------------------------------- uninstall
app_dir() { if [ "$1" = 1 ]; then echo /opt/zenero; else echo "/opt/zenero$1"; fi; }
data_dir() { if [ "$1" = 1 ]; then echo /var/lib/zenero; else echo "/var/lib/zenero$1"; fi; }
services_of() {
  if [ "$1" = 1 ]; then echo "zenero-bot zenero-agent zenero-router zenero-firewall"
  else echo "zenero$1-bot zenero$1-router zenero$1-vm zenero$1-fw"; fi
}
installed() {  # also finds half-finished installs
  local s
  [ -e "$(app_dir "$1")" ] || [ -e "$(data_dir "$1")" ] && return 0
  for s in $(services_of "$1"); do [ -e "/etc/systemd/system/$s.service" ] && return 0; done
  return 1
}
drop_user() {
  id "$1" >/dev/null 2>&1 || return 0
  pkill -KILL -u "$1" 2>/dev/null || true
  local i; for i in 1 2 3 4 5; do userdel "$1" >>"$LOG" 2>&1 && return 0; sleep 1; done
  warn "Could not remove the system user $1."; LEFT=1
}
ufw_delete() { command -v ufw >/dev/null && ufw "$@" >>"$LOG" 2>&1 || true; }

remove_containers() {  # V1: only the containers this deployer made (zn-xxxxxxxx)
  command -v incus >/dev/null || return 0
  local list name
  if ! list=$(incus list --format csv -c n 2>>"$LOG"); then
    warn "Incus is not answering, so V1 containers could not be deleted."; return 1
  fi
  for name in $(printf '%s\n' "$list" | grep -E '^zn-[0-9a-f]{8}$' || true); do
    incus delete "$name" --force >>"$LOG" 2>&1 || { warn "Could not delete container $name."; return 1; }
    ok "Deleted container $name"
  done
}

remove_v5_containers() {
  command -v incus >/dev/null || return 0
  incus project show zenero5 >/dev/null 2>&1 || return 0
  local list name
  list=$(incus --project zenero5 list --format csv -c n 2>>"$LOG") || return 1
  for name in $list; do incus --project zenero5 delete "$name" --force >>"$LOG" 2>&1 || return 1; ok "Deleted container $name"; done
  for name in $(incus --project zenero5 image list --format csv -c f 2>>"$LOG"); do
    incus --project zenero5 image delete "$name" >>"$LOG" 2>&1 || return 1
  done
  incus --project zenero5 profile device remove default eth0 >>"$LOG" 2>&1 || true
  incus --project zenero5 profile device remove default root >>"$LOG" 2>&1 || true
  incus project delete zenero5 >>"$LOG" 2>&1 || return 1
  incus network delete zenero5br0 >>"$LOG" 2>&1 || return 1
}

remove_edition() {
  local v=$1 s port
  head_ "Removing Deployer V$v"
  for s in $(services_of "$v"); do systemctl disable --now "$s" >>"$LOG" 2>&1 || true; done
  if [ "$v" = 1 ]; then
    # keep every file if containers survive, so uninstall can be run again
    remove_containers || { warn "V1 services are stopped, files are kept. Fix Incus and run Uninstall again."; LEFT=1; return 0; }
    nft delete table inet zenero >>"$LOG" 2>&1 || true
    if command -v iptables >/dev/null; then
      iptables -D DOCKER-USER -i incusbr0 -j ACCEPT 2>/dev/null || true
      iptables -D DOCKER-USER -o incusbr0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || true
    fi
    ufw_delete delete allow in on incusbr0; ufw_delete route delete allow in on incusbr0
    rm -f /etc/zenero.nft /usr/local/sbin/zenero-firewall /etc/systemd/system/lxcfs.service.d/override.conf
    drop_user zenero-agent
    port=22000
  else
    local vmuser=zenero$v-vm; if [ "$v" = 2 ]; then vmuser=zenero-vm; fi
    if [ "$v" = 5 ]; then
      remove_v5_containers || { warn "V5 services are stopped, files are kept. Fix Incus and run Uninstall again."; LEFT=1; return 0; }
      if command -v iptables >/dev/null; then
        iptables -D DOCKER-USER -i zenero5br0 -j ACCEPT 2>/dev/null || true
        iptables -D DOCKER-USER -o zenero5br0 -m conntrack --ctstate RELATED,ESTABLISHED -j ACCEPT 2>/dev/null || true
      fi
      ufw_delete delete allow in on zenero5br0; ufw_delete route delete allow in on zenero5br0
      rm -f /usr/local/sbin/zenero5-firewall
    fi
    drop_user "$vmuser"  # this also kills the running VMs
    nft delete table inet "zenero$v" >>"$LOG" 2>&1 || true
    rm -f "/etc/zenero$v.nft"
    case "$v" in 2) port=2200 ;; 3) port=2300 ;; 4) port=2400 ;; *) port=2500 ;; esac
  fi
  VERSION=$v; warp_off >>"$LOG" 2>&1 || true
  for s in $(services_of "$v"); do
    rm -rf "/etc/systemd/system/$s.service" "/etc/systemd/system/$s.service.d" "/run/${s%-*}"
  done
  rm -rf "$(app_dir "$v")" "$(data_dir "$v")" "$(data_dir "$v")-route" "$(data_dir "$v")-piper"
  ufw_delete delete allow "$port/tcp"
  ok "Deployer V$v removed: bot, database, servers, images and settings"
}

remove_shared() {  # only when no edition is left
  local f
  systemctl disable --now cloud-deployer-warp >>"$LOG" 2>&1 || true
  if command -v ip >/dev/null; then
    for f in -4 -6; do while ip $f rule del pref 5100 2>/dev/null; do :; done; done
    while ip rule del pref 5000 2>/dev/null; do :; done
    while ip rule del pref 5050 2>/dev/null; do :; done
    ip route flush table 51820 2>/dev/null || true
    ip link del warp0 2>/dev/null || true
  fi
  nft delete table ip deployer_warp >>"$LOG" 2>&1 || true
  rm -rf /etc/cloud-deployer /etc/systemd/system/cloud-deployer-warp.service /usr/local/sbin/cloud-deployer-warp \
    /usr/local/bin/wgcf /opt/sshpiper /tmp/sshpiper.tgz
  drop_user zenero-bot; drop_user zenero-piper
  rm -rf /opt/cloud-deployer-src
}

uninstall_menu() {
  local v found="" pick targets
  for v in 1 2 3 4 5; do if installed "$v"; then found="$found $v"; fi; done
  head_ "Uninstall"
  for v in 1 2 3 4 5; do
    if [[ " $found " == *" $v "* ]]; then say "  ${B}$v)${N} Uninstall V$v  ${G}(installed)${N}"
    else say "  ${B}$v)${N} Uninstall V$v  ${D}(not installed)${N}"; fi
  done
  say "  ${B}a)${N} Uninstall all"
  say "  ${B}0)${N} Cancel"
  while true; do
    pick=$(ask 'Which one to delete')
    case "$pick" in
      0) return 0 ;;
      a|A) if [ -n "$found" ]; then targets=$found; break; fi; warn "Nothing is installed." ;;
      [1-5]) if [[ " $found " == *" $pick "* ]]; then targets=$pick; break; fi; warn "V$pick is not installed." ;;
      *) warn "Type 1-5, a, or 0." ;;
    esac
  done
  say ""
  warn "This permanently deletes every server (VPS) of:$(printf ' V%s' $targets), including customers' data."
  warn "It cannot be undone."
  [ "$(ask 'Type DELETE to confirm')" = DELETE ] || { ok "Cancelled. Nothing was changed."; return 0; }
  LEFT=0
  for v in $targets; do remove_edition "$v"; done
  found=""; for v in 1 2 3 4 5; do if installed "$v"; then found=1; fi; done
  [ -n "$found" ] || remove_shared
  systemctl daemon-reload; systemctl reset-failed >>"$LOG" 2>&1 || true
  if [ "$LEFT" = 0 ]; then head_ "Uninstall complete"
  else head_ "Uninstall finished with warnings"; say "  Details: $LOG"; fi
  say "  ${D}System packages (QEMU, Incus, Python) are kept. Reset the bot token in Discord if you stop using it.${N}"
  command -v boxd >/dev/null && say "  ${D}boxd: remove the port forward in boxd yourself.${N}" || true
}

main() {
  splash
  license_gate
  : >"$LOG" 2>/dev/null || die "Root is required." "Run: sudo -i  and paste the command again."
  chmod 600 "$LOG"; KEEP=0
  banner; basic_check; choose; resource_check; questions; ask_warp
  head_ "Installing"
  if [ "$VERSION" = 1 ]; then
    step "Installing system packages" v1_packages
    step "Preparing container engine" v1_incus
    step "Installing the deployer" v1_app
  else
    step "Installing system packages" vm_packages
    if [ "$BACKEND" = container ]; then step "Preparing container engine" v5_incus; fi
    step "Installing the deployer" vm_app
    if [ "$BACKEND" = kvm ]; then step "Downloading operating system images" vm_images; fi
  fi
  step "Configuring public access" network
  v4_address
  step "Writing settings" write_env
  if [ "$VERSION" = 1 ]; then step "Creating services" v1_services; else step "Creating services" vm_services; fi
  if [ "$WARP" = 1 ]; then
    step "Connecting Cloudflare WARP" warp_setup
    if warp_check >>"$LOG" 2>&1; then ok "Instance traffic now leaves through WARP"
    else
      warn "WARP could not connect from this server (UDP may be blocked). It has been turned off."
      warp_off >>"$LOG" 2>&1; systemctl daemon-reload; WARP=0
    fi
  else warp_off >>"$LOG" 2>&1; fi
  step "Starting and verifying" start_services
  head_ "Installation complete"
  # shellcheck disable=SC1090
  . <(grep -E '^(PUBLIC_HOST|PUBLIC_PORT|ROUTER_PUBLIC_PORT)=' "$APP/.env")
  ok "Deployer V$VERSION is running"
  say "  SSH gateway : ${PUBLIC_HOST}:${PUBLIC_PORT:-$ROUTER_PUBLIC_PORT}"
  if [ "$VERSION" = 4 ] || [ "$VERSION" = 5 ]; then v4_hello; else say "  Discord     : type /deploy and /stock in your server"; fi
  if [ "$WARP" = 1 ]; then say "  Server IP   : hidden from instances (Cloudflare WARP)"
  else say "  Server IP   : instances show this server's outgoing address"; fi
  say "  Settings    : $APP/.env"
  say "  Logs        : journalctl $(printf -- '-u %s ' $SVC)-f"
  command -v boxd >/dev/null || warn "If your provider has a firewall panel, allow TCP port $PORT."
  rm -f /tmp/deployer-network /tmp/deployer-dir-storage
}
main "$@"
