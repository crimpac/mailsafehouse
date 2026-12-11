#!/usr/bin/env bash
# Mail Safehouse installer for Ubuntu 26.04 LTS (24.04 also works) and for
# Red Hat Enterprise Linux, Rocky Linux, AlmaLinux and Oracle Linux 9 or 10.
#
#   curl -fsSL https://mailsafehouse.com/install.sh | bash
#
# Options go after "bash -s --", for example:
#
#   curl -fsSL .../install.sh | bash -s -- --port 9443 --hostname backup.example.com
#
#   --dir DIR        Where to install (default /opt/mailsafehouse)
#   --port PORT      HTTPS port for the web UI (default 8443)
#   --hostname NAME  Name people use to reach the server (default: this host's DNS name, else its IP)
#   --ref REF        Branch or tag to install (default main)
#   --yes            Do not ask; accept the plan as shown (for automation)
#   --dry-run        Check this server and show the plan, change nothing
#
# Nothing is installed before the plan is shown and you agree to it. Run it
# again later to upgrade: your settings, secrets and backups are kept.
#
# Copyright 2026 Crimson Pacific Networks. Apache License 2.0.

# Everything is inside main(), called on the last line, so a download cut
# short runs nothing.
main() {
set -euo pipefail

REPO="crimpac/mailsafehouse"
DIR="/opt/mailsafehouse"
PORT="8443"
HOST=""
REF="main"
ASSUME_YES=0
DRY_RUN=0
MIN_ENGINE="24.0"
MIN_COMPOSE="2.20"
DOCS="https://mailsafehouse.com/"

while [ $# -gt 0 ]; do
    case "$1" in
        --dir) DIR="${2:?--dir needs a value}"; shift 2 ;;
        --port) PORT="${2:?--port needs a value}"; shift 2 ;;
        --hostname) HOST="${2:?--hostname needs a value}"; shift 2 ;;
        --ref) REF="${2:?--ref needs a value}"; shift 2 ;;
        --yes|-y) ASSUME_YES=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) sed -n '2,20p' "$0" 2>/dev/null || echo "See $DOCS"; return 0 ;;
        *) die "unknown option: $1 (see $DOCS)" ;;
    esac
done
case "$PORT" in ''|*[!0-9]*) die "--port must be a number" ;; esac
[ "$PORT" -ge 1 ] && [ "$PORT" -le 65535 ] || die "--port must be between 1 and 65535"
case "$DIR" in /*) ;; *) die "--dir must be an absolute path" ;; esac

# Run privileged commands through sudo unless already root.
SUDO=""
if [ "$(id -u)" -ne 0 ]; then
    command -v sudo >/dev/null || die "run this as root, or install sudo"
    SUDO="sudo"
fi

say ""
say "${BOLD}Mail Safehouse installer${RESET}"
say ""

check_os
check_existing
check_docker
check_port
check_host
check_resources
show_plan

if [ "$DRY_RUN" = 1 ]; then
    say "Dry run: nothing was changed."
    return 0
fi
confirm "Go ahead?" || { say "Nothing was changed."; return 1; }

install_prerequisites
install_docker
fetch_source
configure
start_stack
finish
}

# ---------------------------------------------------------------- output ---

if [ -t 1 ]; then
    BOLD=$'\033[1m'; DIM=$'\033[2m'; RED=$'\033[31m'; YELLOW=$'\033[33m'; GREEN=$'\033[32m'; RESET=$'\033[0m'
else
    BOLD=""; DIM=""; RED=""; YELLOW=""; GREEN=""; RESET=""
fi

say() { printf '%s\n' "$*"; }
ok() { printf '  %s✓%s %s\n' "$GREEN" "$RESET" "$*"; }
note() { printf '  %s!%s %s\n' "$YELLOW" "$RESET" "$*"; }
die() { printf '\n%sError:%s %s\n' "$RED" "$RESET" "$*" >&2; exit 1; }

has_tty() { { : < /dev/tty; } 2>/dev/null; }

# The script itself arrives on stdin (curl | bash), so answers are read from
# the terminal.
ask() {  # ask "Question" default -> REPLY
    if [ "$ASSUME_YES" = 1 ]; then REPLY="$2"; return; fi
    has_tty || die "no terminal to ask on; run with --yes (and --port/--hostname) to accept the plan"
    printf '%s [%s]: ' "$1" "$2" > /dev/tty
    IFS= read -r REPLY < /dev/tty || REPLY=""
    REPLY="${REPLY:-$2}"
}

confirm() {  # confirm "Question" -> 0 for yes
    if [ "$ASSUME_YES" = 1 ]; then return 0; fi
    has_tty || die "no terminal to ask on; run with --yes to accept the plan"
    printf '%s [y/N]: ' "$1" > /dev/tty
    local answer=""
    IFS= read -r answer < /dev/tty || true
    case "$answer" in [yY]|[yY][eE][sS]) return 0 ;; *) return 1 ;; esac
}

# version_ge 29.1.3 24.0 -> true
version_ge() { [ "$(printf '%s\n%s\n' "$2" "$1" | sort -V | head -n1)" = "$2" ]; }

pkg_installed() {
    if [ "$FAMILY" = el ]; then rpm -q "$1" >/dev/null 2>&1
    else dpkg-query -W -f='${Status}' "$1" 2>/dev/null | grep -q "install ok installed"; fi
}

# Listening on the host, or published by a container (which may not show
# in ss when Docker's userland proxy is off).
port_in_use() {
    ss -Hltn "( sport = :$1 )" 2>/dev/null | grep -q . && return 0
    command -v docker >/dev/null || return 1
    $SUDO docker ps --format '{{.Ports}}' 2>/dev/null | grep -Eq "(^|[ ,:])$1->"
}

# ---------------------------------------------------------------- checks ---

check_os() {
    [ -r /etc/os-release ] || die "cannot tell which Linux this is (no /etc/os-release)"
    # shellcheck disable=SC1091
    . /etc/os-release
    CODENAME="${VERSION_CODENAME:-}"
    MAJOR="${VERSION_ID%%.*}"
    local name="${PRETTY_NAME:-${ID:-?} ${VERSION_ID:-?}}"
    case "${ID:-}" in
        ubuntu)
            FAMILY=debian
            case "${VERSION_ID:-}" in
                26.04) ok "Ubuntu ${VERSION_ID}" ;;
                24.04) ok "Ubuntu ${VERSION_ID} (supported; 26.04 is recommended)" ;;
                *) die "Ubuntu ${VERSION_ID:-?} is not supported; use 26.04 LTS (or 24.04 LTS)" ;;
            esac
            ;;
        rhel|rocky|almalinux|ol)
            FAMILY=el
            case "$MAJOR" in
                9|10) ok "$name" ;;
                *) die "$name is not supported; use version 9 or 10 (Docker's packages for 8 conflict with its own container tools)" ;;
            esac
            ;;
        *)
            die "this installer is for Ubuntu 26.04 LTS and for RHEL, Rocky Linux, AlmaLinux or Oracle Linux 9 or 10, not $name. For other systems, follow the manual install: $DOCS"
            ;;
    esac
    case "$(uname -m)" in
        x86_64) ARCH=amd64 ;;
        aarch64) ARCH=arm64 ;;
        *) die "architecture $(uname -m) is not supported (x86_64 or aarch64 only)" ;;
    esac
    ok "Architecture $(uname -m)"
    if ! command -v ss >/dev/null; then
        if [ "$FAMILY" = el ]; then die "the 'ss' command is missing; install it with: sudo dnf install -y iproute"; fi
        die "the 'ss' command is missing; install it with: sudo apt-get install -y iproute2"
    fi
}

# A setting from the existing .env: MAILSAFEHOUSE_<NAME>, or the S365B_<NAME>
# that installs from before the rename have.
env_setting() {
    local value=""
    value="$($SUDO sed -n "s/^MAILSAFEHOUSE_$1=//p" "$DIR/deploy/.env" 2>/dev/null | tail -n1)" || true
    [ -n "$value" ] || value="$($SUDO sed -n "s/^S365B_$1=//p" "$DIR/deploy/.env" 2>/dev/null | tail -n1)" || true
    printf '%s' "$value"
}

check_existing() {
    UPGRADE=0
    if $SUDO test -f "$DIR/deploy/.env"; then
        UPGRADE=1
        local port host
        port="$(env_setting HTTPS_PORT)"
        [ -n "$port" ] && PORT="$port"
        host="$(env_setting HOSTNAME)"
        [ -n "$host" ] && HOST="$host"
        ok "Existing install in $DIR: this run upgrades it (settings, secrets and backups are kept)"
    elif [ -e "$DIR" ] && [ -n "$(ls -A "$DIR" 2>/dev/null)" ]; then
        die "$DIR exists and is not a Mail Safehouse install; choose another place with --dir"
    fi
}

# Sets DOCKER_ACTION to one of: none, start, install-docker, install-ubuntu,
# add-compose-docker, add-compose-ubuntu, upgrade-docker.
check_docker() {
    DOCKER_ACTION="none"
    DOCKER_DESC=""
    if ! command -v docker >/dev/null; then
        if [ "$FAMILY" = el ]; then
            check_el_repos
            DOCKER_ACTION="install-docker"
            DOCKER_DESC="Docker Engine and the Compose plugin, from Docker's own dnf repository (download.docker.com, added as /etc/yum.repos.d/docker-ce.repo; dnf imports Docker's signing key): docker-ce, docker-ce-cli, containerd.io, docker-buildx-plugin, docker-compose-plugin"
            note "Docker is not installed"
            return
        fi
        if curl -fsI "https://download.docker.com/linux/ubuntu/dists/${CODENAME}/Release" >/dev/null 2>&1; then
            DOCKER_ACTION="install-docker"
            DOCKER_DESC="Docker Engine and the Compose plugin, from Docker's own apt repository (download.docker.com): docker-ce, docker-ce-cli, containerd.io, docker-buildx-plugin, docker-compose-plugin"
        else
            DOCKER_ACTION="install-ubuntu"
            DOCKER_DESC="Docker Engine and Compose from Ubuntu's own packages: docker.io, docker-compose-v2 (Docker's repository has no packages for Ubuntu ${CODENAME} yet)"
        fi
        note "Docker is not installed"
        return
    fi

    if command -v snap >/dev/null && snap list docker >/dev/null 2>&1; then
        die "Docker is installed as a snap, which cannot use $DIR reliably. Remove it (sudo snap remove docker) and run this again; the installer then offers Docker from apt."
    fi

    local client
    client="$(docker --version 2>/dev/null || true)"
    case "$client" in
        *[Pp]odman*)
            if [ "$FAMILY" = el ]; then
                die "'docker' here is Podman (the podman-docker package). Mail Safehouse needs Docker, whose packages conflict with podman-docker. Remove it (sudo dnf remove podman-docker; Podman itself can stay) and run this again; the installer then offers Docker."
            fi
            die "'docker' here is Podman. Mail Safehouse supports Docker only: $DOCS" ;;
    esac

    if ! $SUDO docker version >/dev/null 2>&1; then
        if systemctl list-unit-files docker.service >/dev/null 2>&1; then
            DOCKER_ACTION="start"
            DOCKER_DESC="nothing new: start the Docker service, which is installed but not running (systemctl enable --now docker)"
            note "Docker is installed but not running"
            return
        fi
        die "Docker is installed but its engine does not answer ('docker version' fails). Fix that first, then run this again."
    fi

    local engine platform context
    engine="$($SUDO docker version --format '{{.Server.Version}}' 2>/dev/null || true)"
    platform="$($SUDO docker version --format '{{.Server.Platform.Name}}' 2>/dev/null || true)"
    context="$($SUDO docker context show 2>/dev/null || echo default)"
    [ -n "$platform" ] || platform="Docker Engine"

    # A commercial or vendor-managed engine is used as it is, never changed.
    COMMERCIAL=0
    case "$platform" in
        *Mirantis*|*Enterprise*|*Desktop*) COMMERCIAL=1 ;;
    esac
    case "$context" in
        desktop-linux*) COMMERCIAL=1
            note "Docker Desktop found. It runs containers in a virtual machine and is meant for workstations; on a server, Docker Engine is recommended. Docker Desktop needs a paid subscription in larger organizations."
            confirm "Use Docker Desktop anyway?" || die "stopped; nothing was changed"
            ;;
    esac
    [ "$COMMERCIAL" = 1 ] && note "$platform $engine: a commercial edition; it is used as it is, and this installer will not change it"

    local source="other"
    if pkg_installed docker-ce; then source="docker"
    elif pkg_installed docker.io; then source="ubuntu"
    fi

    if ! version_ge "$engine" "$MIN_ENGINE"; then
        if [ "$COMMERCIAL" = 0 ] && [ "$source" = docker ]; then
            [ "$FAMILY" = el ] && check_el_repos
            DOCKER_ACTION="upgrade-docker"
            DOCKER_DESC="upgrade Docker Engine $engine (too old; $MIN_ENGINE or later needed) from Docker's $(pkg_tool) repository"
            note "Docker Engine $engine is older than $MIN_ENGINE"
            return
        fi
        die "Docker Engine $engine is too old; $MIN_ENGINE or later is needed. Upgrade it through whoever supplies it, then run this again."
    fi
    ok "$platform $engine"

    local compose
    compose="$($SUDO docker compose version --short 2>/dev/null || true)"
    compose="${compose#v}"
    if [ -z "$compose" ] || ! version_ge "$compose" "$MIN_COMPOSE"; then
        local why="missing"
        [ -n "$compose" ] && why="$compose is too old"
        if [ "$COMMERCIAL" = 0 ] && [ "$source" = docker ]; then
            [ "$FAMILY" = el ] && check_el_repos
            DOCKER_ACTION="add-compose-docker"
            DOCKER_DESC="the Docker Compose plugin ($why; $MIN_COMPOSE or later needed): docker-compose-plugin from Docker's $(pkg_tool) repository"
        elif [ "$COMMERCIAL" = 0 ] && [ "$source" = ubuntu ]; then
            DOCKER_ACTION="add-compose-ubuntu"
            DOCKER_DESC="the Docker Compose plugin ($why; $MIN_COMPOSE or later needed): docker-compose-v2 from Ubuntu"
        else
            die "the Docker Compose plugin is $why ($MIN_COMPOSE or later is needed). Install or upgrade it through whoever supplies your Docker, then run this again."
        fi
        note "Docker Compose: $why"
        return
    fi
    ok "Docker Compose $compose"
    DOCKER_DESC="nothing: Docker is ready"
}

pkg_tool() { if [ "$FAMILY" = el ]; then echo dnf; else echo apt; fi; }

# Docker's packages for this release exist, and so do the system's own
# repositories they need (container-selinux comes from AppStream: on RHEL,
# only once the server is registered).
check_el_repos() {
    local url="https://download.docker.com/linux/rhel/$MAJOR/$(uname -m)/stable/repodata/repomd.xml"
    curl -fsI "$url" >/dev/null 2>&1 \
        || die "Docker has no packages for this release at download.docker.com (checked $url). Install Docker Engine yourself, then run this again."
    if ! dnf -q repoquery container-selinux 2>/dev/null | grep -q .; then
        if [ "${ID:-}" = rhel ]; then
            die "this server's own package repositories are not available, and Docker needs container-selinux from AppStream. Register it first (sudo subscription-manager register), then run this again."
        fi
        die "Docker needs the container-selinux package from this system's AppStream repository, which dnf cannot find. Enable AppStream, then run this again."
    fi
}

check_port() {
    if [ "$UPGRADE" = 1 ]; then
        ok "Port $PORT (kept from the existing install)"
        return
    fi
    while port_in_use "$PORT"; do
        note "Port $PORT is already in use on this server:"
        $SUDO ss -Hltnp "( sport = :$PORT )" 2>/dev/null | sed 's/^/      /' || true
        local free="$PORT"
        while port_in_use "$free" || [ "$free" = "$PORT" ]; do free=$((free + 1)); done
        if [ "$ASSUME_YES" = 1 ]; then
            die "port $PORT is in use; choose another with --port (for example --port $free)"
        fi
        ask "HTTPS port for Mail Safehouse" "$free"
        case "$REPLY" in ''|*[!0-9]*) note "not a number"; continue ;; esac
        PORT="$REPLY"
    done
    ok "Port $PORT is free"
    if [ "$PORT" -lt 1024 ] && [ "$PORT" != 443 ]; then
        note "Port $PORT is a well-known port; 8443 or 443 are usual"
    fi
}

check_host() {
    if [ -z "$HOST" ]; then
        HOST="$(default_host)"
        ask "DNS name or IP address people will use to reach this server" "$HOST"
        HOST="$REPLY"
    fi
    case "$HOST" in
        ''|*[!A-Za-z0-9.-]*) die "'$HOST' is not a valid host name" ;;
    esac
    ok "Host name $HOST"
}

# This server's DNS name, else its IP address. In order:
# - its own full name, if that resolves to a real address (Ubuntu maps its
#   own name to 127.0.1.1, which nobody else can use);
# - the reverse DNS (PTR) name of its address, if that name resolves back to
#   the same address, or only to loopback (Ubuntu's /etc/hosts entry for its
#   own name hides what DNS says);
# - the address itself.
default_host() {
    local fqdn ip ptr addrs
    fqdn="$(hostname -f 2>/dev/null || hostname 2>/dev/null || cat /proc/sys/kernel/hostname)"
    ip="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i = 1; i < NF; i++) if ($i == "src") {print $(i + 1); exit}}')"
    if [[ "$fqdn" == *.* ]] && getent ahostsv4 "$fqdn" 2>/dev/null | awk '{print $1}' | grep -qv '^127\.'; then
        echo "$fqdn"
        return
    fi
    if [ -n "$ip" ]; then
        ptr="$(getent hosts "$ip" 2>/dev/null | awk '{print $2; exit}')"
        ptr="${ptr%.}"
        if [[ "$ptr" == *.* ]]; then
            addrs="$(getent ahostsv4 "$ptr" 2>/dev/null | awk '{print $1}' | sort -u)"
            if grep -qxF "$ip" <<<"$addrs" || { [ -n "$addrs" ] && ! grep -qv '^127\.' <<<"$addrs"; }; then
                echo "$ptr"
                return
            fi
        fi
    fi
    echo "${ip:-$fqdn}"
}

check_resources() {
    local mem_kb disk_kb parent
    mem_kb="$(awk '/MemTotal/ {print $2}' /proc/meminfo)"
    if [ "${mem_kb:-0}" -lt 3500000 ]; then
        note "$((mem_kb / 1024)) MB of memory; 4 GB or more is recommended"
    fi
    parent="$DIR"
    while [ ! -d "$parent" ]; do parent="$(dirname "$parent")"; done
    disk_kb="$(df -Pk "$parent" | awk 'NR==2 {print $4}')"
    if [ "${disk_kb:-0}" -lt 20000000 ]; then
        note "$((disk_kb / 1024 / 1024)) GB free on $(df -P "$parent" | awk 'NR==2 {print $6}'); backups need room for every mailbox and drive you protect"
    fi
    OTHERS=0
    if [ "$DOCKER_ACTION" = none ]; then
        OTHERS="$($SUDO docker ps -q 2>/dev/null | wc -l | tr -d ' ')"
        if [ "$UPGRADE" = 1 ]; then
            OTHERS=$((OTHERS - $($SUDO docker ps -q --filter label=com.docker.compose.project=mailsafehouse 2>/dev/null | wc -l)))
        fi
    fi
    if [ "$OTHERS" -gt 0 ]; then
        note "This server already runs $OTHERS other container(s). Mail Safehouse can run alongside them, but a dedicated server is recommended: it holds a copy of your whole tenant."
    fi
}

show_plan() {
    local url="https://$HOST"
    [ "$PORT" = 443 ] || url="$url:$PORT"
    URL="$url"
    say ""
    say "${BOLD}The plan${RESET}"
    say "  1. Docker: $DOCKER_DESC"
    if [ "$UPGRADE" = 1 ]; then
        say "  2. Download Mail Safehouse ($REF) from github.com/$REPO and replace the"
        say "     program files in $DIR; the old ones move to $DIR.previous."
        say "     Kept: deploy/.env, deploy/secrets/, deploy/compose.override.yaml, all data."
        say "  3. Rebuild the Mail Safehouse image and restart; database updates run on start."
    else
        say "  2. Download Mail Safehouse ($REF) from github.com/$REPO into $DIR"
        say "  3. Create its settings: $DIR/deploy/.env and a new encryption key,"
        say "     $DIR/deploy/secrets/master_key (back it up after installing)"
        say "  4. Build the Mail Safehouse image (several minutes) and start five containers:"
        say "     PostgreSQL 17, Caddy 2 (HTTPS), and the app's migrate, api and worker"
        say "  5. Web UI at $url, with a certificate from Caddy's own local CA"
    fi
    say ""
    say "  ${DIM}Nothing else on this server is changed. No firewall rules are added:${RESET}"
    say "  ${DIM}keep the server on your LAN or VPN, never on the internet.${RESET}"
    if systemctl is-active --quiet firewalld 2>/dev/null; then
        say "  ${DIM}firewalld is running. Docker opens published ports itself; if other${RESET}"
        say "  ${DIM}computers cannot reach port $PORT, see the install guide.${RESET}"
    fi
    say ""
}

# --------------------------------------------------------------- install ---

install_prerequisites() {
    local missing=()
    if [ "$FAMILY" = el ]; then
        # By command: EL ships curl as curl-minimal, which "dnf install curl" fights.
        command -v tar >/dev/null || missing+=(tar)
        pkg_installed ca-certificates || missing+=(ca-certificates)
        if [ "${#missing[@]}" -gt 0 ]; then
            say "Installing ${missing[*]}…"
            $SUDO dnf -y -q install "${missing[@]}"
        fi
        return
    fi
    for p in ca-certificates curl tar; do pkg_installed "$p" || missing+=("$p"); done
    if [ "${#missing[@]}" -gt 0 ]; then
        say "Installing ${missing[*]}…"
        $SUDO apt-get update -qq
        $SUDO apt-get install -y -qq "${missing[@]}"
    fi
}

docker_repo() {
    if [ "$FAMILY" = el ]; then
        # The major version, not $releasever: RHEL locked to a minor release
        # expands that to e.g. 9.4, which Docker's server does not have.
        curl -fsSL https://download.docker.com/linux/rhel/docker-ce.repo \
            | sed "s/\$releasever/$MAJOR/g" \
            | $SUDO tee /etc/yum.repos.d/docker-ce.repo >/dev/null
        return
    fi
    $SUDO install -m 0755 -d /etc/apt/keyrings
    $SUDO curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
    $SUDO chmod a+r /etc/apt/keyrings/docker.asc
    printf 'Types: deb\nURIs: https://download.docker.com/linux/ubuntu\nSuites: %s\nComponents: stable\nArchitectures: %s\nSigned-By: /etc/apt/keyrings/docker.asc\n' \
        "$CODENAME" "$ARCH" | $SUDO tee /etc/apt/sources.list.d/docker.sources >/dev/null
    $SUDO apt-get update -qq
}

install_docker() {
    case "$DOCKER_ACTION" in
        none) return ;;
        start) ;;
        install-docker)
            say "Installing Docker Engine from Docker's repository…"
            docker_repo
            if [ "$FAMILY" = el ]; then
                $SUDO dnf -y -q install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            else
                $SUDO apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            fi
            ;;
        upgrade-docker)
            say "Upgrading Docker Engine…"
            docker_repo
            if [ "$FAMILY" = el ]; then
                $SUDO dnf -y -q upgrade docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            else
                $SUDO apt-get install -y -qq --only-upgrade docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
            fi
            ;;
        add-compose-docker)
            say "Installing the Docker Compose plugin…"
            docker_repo
            if [ "$FAMILY" = el ]; then
                $SUDO dnf -y -q install docker-compose-plugin
            else
                $SUDO apt-get install -y -qq docker-compose-plugin
            fi
            ;;
        install-ubuntu|add-compose-ubuntu)
            say "Installing Docker from Ubuntu's packages…"
            $SUDO apt-get update -qq
            if [ "$DOCKER_ACTION" = install-ubuntu ]; then
                $SUDO apt-get install -y -qq docker.io docker-compose-v2
            else
                $SUDO apt-get install -y -qq docker-compose-v2
            fi
            ;;
    esac
    $SUDO systemctl enable --now docker >/dev/null
    $SUDO docker compose version >/dev/null || die "Docker Compose does not work after installing it"
    ok "Docker is ready"
}

fetch_source() {
    say "Downloading Mail Safehouse ($REF)…"
    local tmp="$DIR.new"
    $SUDO rm -rf "$tmp"
    $SUDO mkdir -p "$tmp"
    curl -fsSL "https://github.com/$REPO/archive/$REF.tar.gz" \
        | $SUDO tar -xz -C "$tmp" --strip-components=1 \
        || die "could not download https://github.com/$REPO/archive/$REF.tar.gz"
    [ -f "$tmp/deploy/compose.yaml" ] || die "the download does not look like Mail Safehouse"

    if [ "$UPGRADE" = 1 ]; then
        local keep
        for keep in .env secrets compose.override.yaml; do
            if [ -e "$DIR/deploy/$keep" ]; then
                $SUDO cp -a "$DIR/deploy/$keep" "$tmp/deploy/"
            fi
        done
        for keep in compose.yaml Caddyfile; do
            if ! $SUDO cmp -s "$DIR/deploy/$keep" "$tmp/deploy/$keep"; then
                note "deploy/$keep is new in this version; any change you made to it is in $DIR.previous/deploy/$keep"
            fi
        done
        $SUDO rm -rf "$DIR.previous"
        $SUDO mv "$DIR" "$DIR.previous"
    fi
    $SUDO mv "$tmp" "$DIR"
    ok "Program files in $DIR"
}

configure() {
    if [ "$UPGRADE" = 1 ]; then return; fi
    $SUDO sh "$DIR/deploy/init.sh" "$HOST" "$PORT" | sed 's/^/  /'
}

compose() { (cd "$DIR/deploy" && $SUDO docker compose "$@"); }

start_stack() {
    say "Building and starting Mail Safehouse (the first build takes several minutes)…"
    compose up -d --build --remove-orphans
    if [ "$UPGRADE" = 1 ]; then
        # The proxy's Caddyfile is mounted on its own: a running proxy keeps
        # the copy that moved to $DIR.previous until it is recreated.
        compose up -d --force-recreate proxy
    fi
    say "Waiting for it to answer…"
    local i
    for i in $(seq 1 60); do
        if curl -ksf --resolve "$HOST:$PORT:127.0.0.1" "https://$HOST:$PORT/healthz" >/dev/null 2>&1; then
            ok "Mail Safehouse is running"
            return
        fi
        sleep 5
    done
    note "It has not answered yet. Check with: cd $DIR/deploy && sudo docker compose ps; sudo docker compose logs api"
}

finish() {
    say ""
    say "${BOLD}Done.${RESET}"
    if [ "$UPGRADE" = 1 ]; then
        say "  Mail Safehouse is upgraded: $URL"
        say "  The previous program files are in $DIR.previous (delete them when you are happy)."
    else
        local token=""
        token="$(compose exec -T api mailsafehouse setup-token 2>/dev/null | tail -n1)" || true
        say "  Open $URL"
        say "  Your browser warns about the certificate until you trust Caddy's local CA"
        say "  (see the install guide)."
        if [ -n "$token" ]; then
            say ""
            say "  Setup token (enter it to create the first administrator):"
            say "    ${BOLD}$token${RESET}"
        else
            say "  Get the setup token with: cd $DIR/deploy && sudo docker compose exec api mailsafehouse setup-token"
        fi
        say ""
        say "  ${BOLD}Back up $DIR/deploy/secrets/master_key now${RESET}, somewhere off this server."
        say "  Without it, the credentials Mail Safehouse stores cannot be decrypted."
    fi
    say ""
    say "  Manage it from $DIR/deploy with sudo docker compose (ps, logs, restart)."
    say "  Guide: $DOCS"
    say ""
}

main "$@"
