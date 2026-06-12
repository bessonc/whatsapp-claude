Name:           whatsapp-claude
Version:        1.0
Release:        1%{?dist}
Summary:        WhatsApp bridge and Claude AI integration tools
License:        MIT
URL:            https://github.com/rmetrich/whatsapp-mcp

# Build the source tarball with: bash packaging/make-tarball.sh
# The tarball includes vendored Go modules (no Go network access needed).
# NOTE: GOTOOLCHAIN=auto may download Go 1.25 if system Go < 1.25.
#       Fedora 41 ships Go 1.24; ensure network is available during %%build
#       or install Go 1.25 manually before building.
Source0:        %{name}-%{version}.tar.gz

# ── bridge subpackage ─────────────────────────────────────────────────────────
# Contains the Go binary and Python scripts (wa_bridge.py, wa_monitor.py).
# No MCP or Claude CLI dependency — fully autonomous.

%package bridge
Summary:        WhatsApp bridge binary and Python daemon scripts
BuildRequires:  golang
BuildRequires:  git

%description bridge
Provides:
  - whatsapp-bridge: Go binary that connects to WhatsApp Web and
    exposes a SQLite messages DB and a REST API on localhost:8080.
  - wa_bridge.py: autonomous daemon that watches the 'Claude' WhatsApp
    group and dispatches prompts to 'claude --print' (no MCP needed).
  - wa_monitor.py: daemon used by the /whatsapp Claude skill to write
    pending messages to a file for the cron-based Claude poller.

Install with:  dnf install whatsapp-claude-bridge
Set up with:   whatsapp-claude-setup

# ── main package ──────────────────────────────────────────────────────────────
# Adds the MCP server and Claude skill files.

%description
Full WhatsApp-Claude integration:
  - whatsapp-claude-bridge (Go bridge + Python daemons)
  - WhatsApp MCP server for Claude Code (/whatsapp skill)
  - /bridge and /whatsapp Claude slash-command skills

Requires:       %{name}-bridge = %{version}-%{release}
Requires:       uv
Requires:       python3 >= 3.11

# ── prep ──────────────────────────────────────────────────────────────────────

%prep
%autosetup

# ── build ─────────────────────────────────────────────────────────────────────

%build
cd whatsapp-mcp/whatsapp-bridge
# Use vendored modules; GOTOOLCHAIN=auto handles go 1.25 requirement
export GOTOOLCHAIN=auto
export GOSUMDB=sum.golang.org
export GOFLAGS=-mod=vendor
go build -o whatsapp-bridge main.go

# ── install ───────────────────────────────────────────────────────────────────

%install
rm -rf %{buildroot}

OPT=%{buildroot}/opt/whatsapp-claude

# bridge subpackage files
install -Dm755 whatsapp-mcp/whatsapp-bridge/whatsapp-bridge  $OPT/bin/whatsapp-bridge
install -Dm644 wa_bridge.py                                   $OPT/wa_bridge.py
install -Dm644 wa_monitor.py                                  $OPT/wa_monitor.py

# start-bridge helper
install -Dm755 /dev/stdin $OPT/bin/start-bridge << 'STARTEOF'
#!/usr/bin/env bash
INSTALL_DIR="${WHATSAPP_CLAUDE_DIR:-$HOME/whatsapp-claude}"
cd "$INSTALL_DIR"
exec "$INSTALL_DIR/bin/whatsapp-bridge" "$@"
STARTEOF

# setup-mcp helper
install -Dm755 /dev/stdin $OPT/bin/setup-mcp << 'MCPEOF'
#!/usr/bin/env bash
INSTALL_DIR="${WHATSAPP_CLAUDE_DIR:-$HOME/whatsapp-claude}"
claude mcp add --scope user whatsapp \
  -e "WHATSAPP_DB_PATH=$INSTALL_DIR/store/messages.db" \
  -- uv --directory "$INSTALL_DIR/mcp-server" run main.py
echo "MCP configured."
MCPEOF

# systemd user service template
install -Dm644 /dev/stdin \
    %{buildroot}%{_datadir}/whatsapp-claude/whatsapp-bridge.service << 'SVCEOF'
[Unit]
Description=WhatsApp Bridge for Claude
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=%h/whatsapp-claude
ExecStart=%h/whatsapp-claude/bin/whatsapp-bridge
Restart=on-failure
RestartSec=5s
Environment=WHATSAPP_CLAUDE_DIR=%h/whatsapp-claude

[Install]
WantedBy=default.target
SVCEOF

# main package: MCP server (patch whatsapp.py for WHATSAPP_DB_PATH)
install -dm755 $OPT/mcp-server
for f in main.py audio.py pyproject.toml; do
    install -Dm644 whatsapp-mcp/whatsapp-mcp-server/$f $OPT/mcp-server/$f
done
sed 's|MESSAGES_DB_PATH = os\.path\.join.*|MESSAGES_DB_PATH = os.environ.get("WHATSAPP_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "store", "messages.db"))|' \
    whatsapp-mcp/whatsapp-mcp-server/whatsapp.py \
    > $OPT/mcp-server/whatsapp.py
chmod 644 $OPT/mcp-server/whatsapp.py

# Claude skills (generic path — setup script patches the actual path)
install -dm755 %{buildroot}%{_datadir}/whatsapp-claude/skills
install -Dm644 packaging/skills/whatsapp.md \
    %{buildroot}%{_datadir}/whatsapp-claude/skills/whatsapp.md
install -Dm644 packaging/skills/bridge.md \
    %{buildroot}%{_datadir}/whatsapp-claude/skills/bridge.md

# whatsapp-claude-setup command
install -Dm755 /dev/stdin %{buildroot}%{_bindir}/whatsapp-claude-setup << 'SETUPEOF'
#!/usr/bin/env bash
# Sets up ~/whatsapp-claude/ for the current user from /opt/whatsapp-claude/
set -euo pipefail

SRC=/opt/whatsapp-claude
INSTALL_DIR="${WHATSAPP_CLAUDE_DIR:-$HOME/whatsapp-claude}"
DATA=/usr/share/whatsapp-claude

green()  { printf '\033[32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[33m%s\033[0m\n' "$*"; }
ask()    { printf '\033[36m%s\033[0m ' "$*"; read -r REPLY; echo "$REPLY"; }

echo ""
green "=== whatsapp-claude user setup ==="
echo "  Installing to: $INSTALL_DIR"
echo ""

mkdir -p "$INSTALL_DIR/bin" "$INSTALL_DIR/store" "$INSTALL_DIR/mcp-server"

# symlink binaries
for f in whatsapp-bridge start-bridge setup-mcp; do
    ln -sf "$SRC/bin/$f" "$INSTALL_DIR/bin/$f"
done

# copy Python scripts (resolved path embedded in them)
cp "$SRC/wa_bridge.py"  "$INSTALL_DIR/wa_bridge.py"
cp "$SRC/wa_monitor.py" "$INSTALL_DIR/wa_monitor.py"
chmod +x "$INSTALL_DIR/wa_bridge.py" "$INSTALL_DIR/wa_monitor.py"

# symlink mcp-server
ln -sfn "$SRC/mcp-server" "$INSTALL_DIR/mcp-server"

# systemd user service
mkdir -p "$HOME/.config/systemd/user"
cp "$DATA/whatsapp-bridge.service" "$HOME/.config/systemd/user/"

# startup choice
echo ""
yellow "=== Bridge startup method ==="
echo "  1) systemd user service  (auto-starts on login)"
echo "  2) Manual only           (run ~/whatsapp-claude/bin/start-bridge yourself)"
CHOICE=$(ask "Choice [1/2]:")
if [[ "${CHOICE}" == "1" ]]; then
    systemctl --user daemon-reload
    systemctl --user enable whatsapp-bridge
    yellow "  Service enabled. First-time QR: run $INSTALL_DIR/bin/start-bridge once, scan, Ctrl+C."
else
    echo "  OK. Start manually: $INSTALL_DIR/bin/start-bridge"
fi

# MCP setup
echo ""
yellow "=== Claude MCP setup ==="
if command -v claude &>/dev/null && command -v uv &>/dev/null; then
    SETUP_MCP=$(ask "Set up Claude MCP now? [y/N]:")
    if [[ "${SETUP_MCP,,}" == "y" ]]; then
        claude mcp add --scope user whatsapp \
          -e "WHATSAPP_DB_PATH=$INSTALL_DIR/store/messages.db" \
          -- uv --directory "$INSTALL_DIR/mcp-server" run main.py
        green "  MCP configured."
    fi
else
    yellow "  claude or uv not found — run $INSTALL_DIR/bin/setup-mcp later."
fi

# Skills
echo ""
yellow "=== Claude skills ==="
SETUP_SKILLS=$(ask "Install /whatsapp and /bridge skills to ~/.claude/commands/? [Y/n]:")
if [[ "${SETUP_SKILLS,,}" != "n" ]]; then
    mkdir -p "$HOME/.claude/commands"
    sed "s|~/whatsapp-claude|$INSTALL_DIR|g" \
        "$DATA/skills/whatsapp.md" > "$HOME/.claude/commands/whatsapp.md"
    sed "s|~/whatsapp-claude|$INSTALL_DIR|g" \
        "$DATA/skills/bridge.md"   > "$HOME/.claude/commands/bridge.md"
    green "  Skills installed."
fi

echo ""
green "=== Setup complete! ==="
echo "  Bridge binary : $INSTALL_DIR/bin/whatsapp-bridge"
echo "  MCP server    : $INSTALL_DIR/mcp-server/"
echo "  Skills        : ~/.claude/commands/whatsapp.md bridge.md"
SETUPEOF

# doc
install -Dm644 README.md %{buildroot}%{_docdir}/whatsapp-claude/README.md 2>/dev/null || true

# ── files sections ────────────────────────────────────────────────────────────

%files bridge
/opt/whatsapp-claude/bin/whatsapp-bridge
/opt/whatsapp-claude/bin/start-bridge
/opt/whatsapp-claude/bin/setup-mcp
/opt/whatsapp-claude/wa_bridge.py
/opt/whatsapp-claude/wa_monitor.py
%{_datadir}/whatsapp-claude/whatsapp-bridge.service
%{_bindir}/whatsapp-claude-setup

%files
/opt/whatsapp-claude/mcp-server/
%{_datadir}/whatsapp-claude/skills/
%{_docdir}/whatsapp-claude/

# ── changelog ─────────────────────────────────────────────────────────────────

%changelog
* Thu Jun 12 2025 whatsapp-claude <whatsapp-claude@whatsapp-claude> - 1.0-1
- Initial packaging
