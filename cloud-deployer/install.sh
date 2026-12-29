#!/usr/bin/env bash
# Cloud Deployer installer. Run as root:  bash install.sh
# V1: Linux containers (Incus).  V2: KVM virtual machines (QEMU). Safe to run again.
set -Eeuo pipefail
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
LOG=/var/log/cloud-deployer-install.log
export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=a
SSHPIPER=https://github.com/tg123/sshpiper/releases/download/v1.6.4/sshpiperd_with_plugins_linux_x86_64.tar.gz

B=$'\e[1m'; D=$'\e[2m'; C=$'\e[36m'; G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; N=$'\e[0m'
say()  { printf '%s\n' "$*"; }
ok()   { printf '  %s✔%s %s\n' "$G" "$N" "$*"; }
warn() { printf '  %s!%s %s\n' "$Y" "$N" "$*"; }
die()  { printf '\n  %s✘ %s%s\n' "$R" "$1" "$N"; [ -n "${2:-}" ] && printf '    Fix: %s\n' "$2"; exit 1; }
head_() { printf '\n%s%s── %s %s%s\n' "$B" "$C" "$1" "────────────────────────────" "$N"; }
banner() {
  clear 2>/dev/null || true
  printf '%s%s\n' "$C" "$B"
  say "  ╔════════════════════════════════════════════════╗"
  say "  ║            CLOUD DEPLOYER INSTALLER            ║"
  say "  ║        Discord-powered VPS provisioning        ║"
  say "  ╚════════════════════════════════════════════════╝"
  printf '%s' "$N"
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
preflight() {
  head_ "System check"
  [ "$(id -u)" = 0 ] || die "Root is required." "Run: sudo -i  and paste the command again."
  [ -d /run/systemd/system ] || die "systemd is not running." "Use a normal Ubuntu or Debian VPS, not a Docker container."
  [ "$(uname -m)" = x86_64 ] || die "Only x86_64 servers are supported." "Choose an Intel/AMD VPS."
  . /etc/os-release
  OS="$ID-$VERSION_ID"
  case "$OS" in ubuntu-22.04|ubuntu-24.04|debian-12|debian-13) ;; *) die "Unsupported system: $PRETTY_NAME" "Use Ubuntu 22.04/24.04 or Debian 12/13." ;; esac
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

choose() {
  head_ "Choose a deployer"
  say "  ${B}1)${N} Deployer V1  ${D}lightweight Linux containers, runs on most VPS${N}"
  say "  ${B}2)${N} Deployer V2  ${D}real KVM virtual machines, needs /dev/kvm${N}"
  say "  ${B}0)${N} Exit"
  while true; do
    case "$(ask 'Select 1, 2 or 0')" in
      1) VERSION=1; break ;;
      2) if [ -e /dev/kvm ]; then VERSION=2; break; fi
         warn "This VPS has no /dev/kvm, so V2 cannot run here. Choose 1, or use a KVM-capable server." ;;
      0) exit 0 ;;
      *) warn "Type 1, 2 or 0." ;;
    esac
  done
  if [ "$VERSION" = 1 ]; then
    case "$OS" in ubuntu-24.04|debian-12|debian-13) ;; *) die "V1 needs Ubuntu 24.04 or Debian 12/13." "Reinstall the VPS with one of those." ;; esac
    APP=/opt/zenero; SVC="zenero-agent zenero-bot zenero-router zenero-firewall"; PORT=22000
  else
    APP=/opt/zenero2; SVC="zenero2-fw zenero2-vm zenero2-router zenero2-bot"; PORT=2200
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
    BRAND=$(ask 'Deployer bot name')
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
  printf '%s %s\n' "$PUBLIC_HOST" "$PUBLIC_PORT" > /tmp/deployer-network
}

write_env() {
  [ "${KEEP:-0}" = 1 ] && return 0
  read -r PUBLIC_HOST PUBLIC_PORT < /tmp/deployer-network
  local reserve=$(( RAM_MB / 10 )); [ $reserve -lt 1024 ] && reserve=1024
  local cap_ram=$(( RAM_MB - reserve )) cap_disk=$(( DISK_GB - 12 )) cap_cpu=$(( CPUS * 3 ))
  [ $cap_disk -lt 5 ] && cap_disk=5
  (umask 027
  {
    printf 'BRAND="%s"\nDISCORD_TOKEN=%s\nGUILD_ID=%s\nADMIN_IDS=%s\nPUBLIC_HOST=%s\n' "$BRAND" "$TOKEN" "$GUILD" "$ADMIN" "$PUBLIC_HOST"
    printf 'CAPACITY_RAM_MB=%s\nCAPACITY_DISK_GB=%s\nCAPACITY_VCPU=%s\nMAX_INSTANCES_PER_CUSTOMER=1\nMAX_PER_CUSTOMER=1\nDEFAULT_INSTANCE_DURATION_DAYS=30\n' "$cap_ram" "$cap_disk" "$cap_cpu"
    if [ "$VERSION" = 1 ]; then
      printf 'ROUTER_PUBLIC_PORT=%s\nCODE_PEPPER=%s\nSSH_PORT_START=22000\nSSH_PORT_END=22999\n' "$PUBLIC_PORT" "$(openssl rand -hex 32)"
      printf 'DATABASE_PATH=/var/lib/zenero/zenero_cloud.db\nAGENT_SOCKET=/run/zenero/agent.sock\n'
      [ -f /tmp/deployer-dir-storage ] && echo ALLOW_DIR_STORAGE=1
    else
      printf 'PUBLIC_PORT=%s\n' "$PUBLIC_PORT"
    fi
  } > "$APP/.env")
}

# ---------------------------------------------------------------- V1
v1_packages() {
  apt_ update -qq
  local extra=""; [ "$OS" = debian-12 ] && { echo 'deb http://deb.debian.org/debian bookworm-backports main' > /etc/apt/sources.list.d/bookworm-backports.list; apt_ update -qq; extra="-t bookworm-backports"; }
  apt_ install -yq $extra incus
  apt_ install -yq python3-venv openssl openssh-client nftables btrfs-progs iptables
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

# ---------------------------------------------------------------- V2
v2_packages() {
  apt_ update -qq
  apt_ install -yq qemu-system-x86 qemu-utils cloud-image-utils openssl openssh-client python3-venv nftables
}
v2_app() {
  users zenero-bot zenero-vm zenero-piper
  usermod -aG "$(stat -c %G /dev/kvm)" zenero-vm
  local d=/var/lib/zenero2
  mkdir -p "$APP" $d/images $d/vms $d/bot /var/lib/zenero2-route
  cp "$SRC"/v2/*.py "$APP"/
  chmod 755 $d $d/images /var/lib/zenero2-route
  chown zenero-vm $d/vms /var/lib/zenero2-route; chmod 700 $d/vms
  chown zenero-bot $d/bot; chmod 700 $d/bot
  venv; router_bin; host_key /var/lib/zenero2-piper zenero-piper
}
v2_images() {
  local got=0 key url
  while read -r key url; do
    local dest=/var/lib/zenero2/images/$key
    if [ -s "$dest" ] || { retry curl -fsSL -o "$dest.part" "$url" && mv "$dest.part" "$dest" && chmod 644 "$dest"; }; then got=$((got + 1)); fi
  done <<'L'
ubuntu2404 https://cloud-images.ubuntu.com/noble/current/noble-server-cloudimg-amd64.img
ubuntu2204 https://cloud-images.ubuntu.com/jammy/current/jammy-server-cloudimg-amd64.img
debian12 https://cloud.debian.org/images/cloud/bookworm/latest/debian-12-genericcloud-amd64.qcow2
debian13 https://cloud.debian.org/images/cloud/trixie/latest/debian-13-genericcloud-amd64.qcow2
L
  [ $got -gt 0 ]
}
v2_services() {
  cat > /etc/zenero2.nft <<'NFT'
table inet zenero2
delete table inet zenero2
table inet zenero2 {
  chain output {
    type filter hook output priority 0; policy accept;
    meta skuid "zenero-vm" ct state established,related accept
    meta skuid "zenero-vm" ip daddr 127.0.0.1 tcp dport 20000-29999 accept
    meta skuid "zenero-vm" udp dport 53 accept
    meta skuid "zenero-vm" tcp dport 53 accept
    meta skuid "zenero-vm" ip daddr { 127.0.0.0/8, 10.0.0.0/8, 172.16.0.0/12, 192.168.0.0/16, 169.254.0.0/16, 100.64.0.0/10 } drop
    meta skuid "zenero-vm" ip6 daddr { ::1, fc00::/7, fe80::/10 } drop
  }
}
NFT
  nft -c -f /etc/zenero2.nft
  unit zenero2-fw <<'U'
[Unit]
Description=VM firewall
[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/sbin/nft -f /etc/zenero2.nft
[Install]
WantedBy=multi-user.target
U
  unit zenero2-vm <<'U'
[Unit]
Description=VM manager
After=network-online.target zenero2-fw.service
Requires=zenero2-fw.service
[Service]
User=zenero-vm
Group=zenero-bot
RuntimeDirectory=zenero2
RuntimeDirectoryMode=0750
Environment=HOME=/run/zenero2
WorkingDirectory=/opt/zenero2
ExecStart=/opt/zenero2/.venv/bin/python vm.py
Restart=always
RestartSec=5
KillMode=process
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  unit zenero2-bot <<'U'
[Unit]
Description=Discord bot
After=zenero2-vm.service network-online.target
[Service]
User=zenero-bot
WorkingDirectory=/opt/zenero2
ExecStart=/opt/zenero2/.venv/bin/python bot.py
Restart=always
RestartSec=5
NoNewPrivileges=true
[Install]
WantedBy=multi-user.target
U
  router_unit zenero2-router zenero-piper 2200 /var/lib/zenero2-piper /var/lib/zenero2-route/routes.yaml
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

main() {
  : >"$LOG" 2>/dev/null || die "Root is required." "Run: sudo -i  and paste the command again."
  chmod 600 "$LOG"; KEEP=0
  banner; preflight; choose; questions
  head_ "Installing"
  if [ "$VERSION" = 1 ]; then
    step "Installing system packages" v1_packages
    step "Preparing container engine" v1_incus
    step "Installing the deployer" v1_app
  else
    step "Installing system packages" v2_packages
    step "Installing the deployer" v2_app
    step "Downloading operating system images" v2_images
  fi
  step "Configuring public access" network
  step "Writing settings" write_env
  step "Creating services" "v${VERSION}_services"
  step "Starting and verifying" start_services
  head_ "Installation complete"
  # shellcheck disable=SC1090
  . <(grep -E '^(PUBLIC_HOST|PUBLIC_PORT|ROUTER_PUBLIC_PORT)=' "$APP/.env")
  ok "Deployer V$VERSION is running"
  say "  SSH gateway : ${PUBLIC_HOST}:${PUBLIC_PORT:-$ROUTER_PUBLIC_PORT}"
  say "  Discord     : type /deploy and /stock in your server"
  say "  Settings    : $APP/.env"
  say "  Logs        : journalctl $(printf -- '-u %s ' $SVC)-f"
  command -v boxd >/dev/null || warn "If your provider has a firewall panel, allow TCP port $PORT."
  rm -f /tmp/deployer-network /tmp/deployer-dir-storage
}
main "$@"
