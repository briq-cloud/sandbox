#!/usr/bin/env bash
# Builds the t3os image on top of Ubuntu 26.04. Dockerfile.t3os runs it as root.
set -euo pipefail
src=$(cd "$(dirname "$0")" && pwd)
. "$src/versions.env"
export DEBIAN_FRONTEND=noninteractive
apt=(apt-get install -y --no-install-recommends)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

# get URL SHA256 FILE
get() {
  curl -fsSL --retry 3 -o "$3" "$1"
  echo "$2  $3" | sha256sum -c --quiet -
}

apt-get update
"${apt[@]}" ca-certificates curl gnupg

# Docker and GitHub CLI from their own repositories.
install -d -m 755 /etc/apt/keyrings
curl -fsSL -o /etc/apt/keyrings/docker.asc https://download.docker.com/linux/ubuntu/gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu resolute stable" \
  >/etc/apt/sources.list.d/docker.list
curl -fsSL -o /etc/apt/keyrings/githubcli.gpg https://cli.github.com/packages/githubcli-archive-keyring.gpg
echo "deb [arch=amd64 signed-by=/etc/apt/keyrings/githubcli.gpg] https://cli.github.com/packages stable main" \
  >/etc/apt/sources.list.d/github-cli.list
apt-get update

# The tools t3os puts on a box (stick/root/usr/local/lib/t3os/packages.sh), its agent screen, and
# the libraries Chrome needs, so that the first boot only unpacks Chrome.
"${apt[@]}" \
  git gh git-lfs wget jq ripgrep fd-find tmux btop sudo openssh-client less vim nano file bc \
  build-essential pkg-config python3 python3-venv python3-pip python-is-python3 python3-pil \
  python3-aiohttp unzip zip xz-utils sqlite3 golang-go dnsutils iproute2 iptables procps lsof \
  time hyperfine imagemagick ffmpeg xvfb xauth \
  tigervnc-standalone-server tigervnc-tools tigervnc-viewer openbox tint2 feh xterm xdotool \
  x11-utils x11-xserver-utils dbus-x11 at-spi2-core python3-pyatspi libglib2.0-bin \
  fonts-noto-core fonts-noto-mono fonts-noto-color-emoji fonts-liberation fonts-liberation2 \
  fonts-dejavu-core fonts-dejavu-mono fonts-unifont xfonts-cyrillic xfonts-scalable \
  fonts-ipafont-gothic fonts-wqy-zenhei fonts-tlwg-loma-otf fonts-freefont-ttf mesa-utils \
  libcurl4t64 libgtk-3-0t64 libvulkan1 xdg-utils libasound2t64 libatk-bridge2.0-0t64 \
  libatk1.0-0t64 libatspi2.0-0t64 libcairo2 libcups2t64 libdbus-1-3 libdrm2 libgbm1 \
  libglib2.0-0t64 libnspr4 libnss3 libpango-1.0-0 libx11-6 libxcb1 libxcomposite1 libxdamage1 \
  libxext6 libxfixes3 libxkbcommon0 libxrandr2 \
  docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
ln -sf /usr/bin/fdfind /usr/local/bin/fd

# Node.js.
get "https://nodejs.org/dist/v$NODE_VERSION/node-v$NODE_VERSION-linux-x64.tar.xz" "$NODE_SHA256" "$tmp/node.tar.xz"
tar -xJf "$tmp/node.tar.xz" -C /usr/local --strip-components=1 --no-same-owner

# Codex (Apache-2.0) and T3 Code (MIT), from their releases.
get "https://github.com/openai/codex/releases/download/rust-v$CODEX_VERSION/codex-x86_64-unknown-linux-musl.tar.gz" \
  "$CODEX_SHA256" "$tmp/codex.tar.gz"
tar -xzf "$tmp/codex.tar.gz" -C "$tmp"
install -m 755 "$tmp/codex-x86_64-unknown-linux-musl" /usr/local/bin/codex
get "https://github.com/pingdotgg/t3code/releases/download/v$T3CODE_VERSION/t3-$T3CODE_VERSION-linux-x64.tar.gz" \
  "$T3CODE_SHA256" "$tmp/t3.tar.gz"
mkdir -p /opt/t3
tar -xzf "$tmp/t3.tar.gz" -C /opt/t3 --strip-components=1 --no-same-owner
ln -sf /opt/t3/t3 /usr/local/bin/t3

# Their releases carry no license files.
install -d /usr/share/doc/codex /usr/share/doc/t3code
raw=https://raw.githubusercontent.com
get "$raw/openai/codex/rust-v$CODEX_VERSION/LICENSE" "$CODEX_LICENSE_SHA256" /usr/share/doc/codex/LICENSE
get "$raw/openai/codex/rust-v$CODEX_VERSION/NOTICE" "$CODEX_NOTICE_SHA256" /usr/share/doc/codex/NOTICE
get "$raw/pingdotgg/t3code/v$T3CODE_VERSION/LICENSE" "$T3CODE_LICENSE_SHA256" /usr/share/doc/t3code/LICENSE

# noVNC (MPL-2.0), the screens in the browser.
get "https://github.com/novnc/noVNC/archive/refs/tags/v$NOVNC_VERSION.tar.gz" "$NOVNC_SHA256" "$tmp/novnc.tar.gz"
mkdir -p /opt/t3os-briq/novnc
tar -xzf "$tmp/novnc.tar.gz" -C /opt/t3os-briq/novnc --strip-components=1 --no-same-owner \
  "noVNC-$NOVNC_VERSION/core" "noVNC-$NOVNC_VERSION/vendor" "noVNC-$NOVNC_VERSION/LICENSE.txt"

# The files of t3os that work in a virtual machine: the agent screens, the desktop tools for
# agents, the look of a screen. Not its installer, disk, firewall, network or update parts, and
# not its install ping.
git init -q "$tmp/t3os"
git -C "$tmp/t3os" fetch -q --depth 1 https://github.com/pingdotgg/t3os "$T3OS_COMMIT"
git -C "$tmp/t3os" -c advice.detachedHead=false checkout -q "$T3OS_COMMIT"
(
  cd "$tmp/t3os/stick/root"
  cp --parents -r \
    usr/local/bin/t3os-space usr/local/bin/google-chrome \
    usr/local/lib/t3os/desktop_mcp.py usr/local/lib/t3os/wait_button.py \
    usr/local/lib/t3os/agent-shell.sh usr/local/lib/t3os/panel usr/local/lib/t3os/release \
    usr/local/share/t3os/desktop.png usr/local/share/fonts/t3os usr/local/share/themes/t3os \
    usr/local/share/applications etc/xdg/t3os etc/gtk-3.0/settings.ini etc/gtk-4.0/settings.ini \
    usr/share/glib-2.0/schemas/90_t3os.gschema.override /
)
install -D -m 644 "$tmp/t3os/LICENSE" /usr/share/doc/t3os/LICENSE
chmod 755 /usr/local/bin/t3os-space /usr/local/bin/google-chrome /usr/local/lib/t3os/panel \
  /usr/local/lib/t3os/release
python3 "$src/patch.py"
glib-compile-schemas /usr/share/glib-2.0/schemas
fc-cache -f
# The window manager settings, made as t3os-desktop-setup makes them.
sed -e 's|<name>Clearlooks</name>|<name>t3os</name>|' -e 's|<titleLayout>.*</titleLayout>|<titleLayout>LIMC</titleLayout>|' \
  -e 's|<name>sans</name>|<name>IBM Plex Sans Condensed Medium</name>|' -e 's|<size>[89]</size>|<size>11</size>|' \
  -e 's|<weight>bold</weight>|<weight>normal</weight>|' -e 's|<animateIconify>yes|<animateIconify>no|' \
  -e 's|<number>4</number>|<number>1</number>|' \
  -e 's|<file>menu.xml</file>|<file>/etc/xdg/t3os/openbox-menu.xml</file>|' \
  -e 's|</keyboard>|<keybind key="W-a"><action name="ShowMenu"><menu>root-menu</menu><position><x>0</x><y>-28</y></position></action></keybind></keyboard>|' \
  /etc/xdg/openbox/rc.xml >/etc/xdg/t3os/openbox-rc.xml

# What runs the briq.
install -m 755 "$src/start.py" /usr/local/bin/t3os-briq-start
install -m 755 "$src/cli.py" /usr/local/bin/t3os-briq
install -m 755 "$src/screens.py" /opt/t3os-briq/screens.py
cp -r "$src/web" /opt/t3os-briq/web
install -D -m 755 "$src/systemd.py" /opt/t3os-briq/shim/systemd-run
ln -sf systemd-run /opt/t3os-briq/shim/systemctl
cp "$src/versions.env" /opt/t3os-briq/versions.env

# Both agents learn about their screen: Claude Code from managed settings, Codex from its managed
# config, as on a t3os box.
install -D -m 644 "$src/AGENTS.md" /etc/t3os/AGENTS.md
install -d /etc/claude-code /etc/codex
ln -sfn /etc/t3os/AGENTS.md /etc/claude-code/CLAUDE.md
install -m 644 "$src/claude-settings.json" /etc/claude-code/managed-settings.json
python3 - <<'PY'
import json
manifest = open("/etc/t3os/AGENTS.md").read()
open("/etc/codex/managed_config.toml", "w").write(
    "# Written by the image build from /etc/t3os/AGENTS.md.\n"
    f"developer_instructions = {json.dumps(manifest)}\n\n"
    "[features]\nshell_snapshot = false\n\n"
    "[shell_environment_policy.set]\n"
    'BASH_ENV = "/usr/local/lib/t3os/agent-shell.sh"\nT3OS_AGENT = "codex"\n')
PY

# The checkout's modes can be private (umask 077), and the servers run as the agent.
chmod -R u=rwX,go=rX /opt/t3os-briq /etc/t3os /etc/codex /usr/share/doc/t3os /usr/share/doc/codex /usr/share/doc/t3code

# The user the agents run as. As on t3os, sudo asks for no password.
userdel -r ubuntu 2>/dev/null || true
id agent >/dev/null 2>&1 || useradd --create-home --uid 1000 --user-group --shell /bin/bash agent
usermod -aG docker agent
echo 'agent ALL=(ALL) NOPASSWD: ALL' >/etc/sudoers.d/agent
chmod 440 /etc/sudoers.d/agent
echo 'export PATH="$HOME/.local/bin:$HOME/go/bin:$PATH"' >/etc/profile.d/t3os.sh

apt-get clean
rm -rf /var/lib/apt/lists/*
