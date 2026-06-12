#!/usr/bin/env bash
# whatsapp-claude installer
# Installs the WhatsApp bridge + Claude skills to ~/whatsapp-claude (or $WHATSAPP_CLAUDE_DIR)
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SOURCE_DIR="$(dirname "$SCRIPT_DIR")"
INSTALL_DIR="${WHATSAPP_CLAUDE_DIR:-$HOME/whatsapp-claude}"
BRIDGE_SRC="$SOURCE_DIR/whatsapp-mcp/whatsapp-bridge"
MCP_SRC="$SOURCE_DIR/whatsapp-mcp/whatsapp-mcp-server"
VERSION="1.0"

# ── helpers ───────────────────────────────────────────────────────────────────

green()  { printf '\033[32m%s\033[0m\n' "$*"; }
yellow() { printf '\033[33m%s\033[0m\n' "$*"; }
red()    { printf '\033[31m%s\033[0m\n' "$*"; }
ask()    { printf '\033[36m%s\033[0m ' "$*"; read -r REPLY; echo "$REPLY"; }

die() { red "ERROR: $*"; exit 1; }

require() {
    command -v "$1" &>/dev/null || die "$1 is required but not found. Install it first."
}

# ── pre-flight ────────────────────────────────────────────────────────────────

echo ""
green "=== whatsapp-claude $VERSION installer ==="
echo "  Install dir : $INSTALL_DIR"
echo "  Source dir  : $SOURCE_DIR"
echo ""

[[ -d "$BRIDGE_SRC" ]] || die "whatsapp-mcp source not found at $SOURCE_DIR/whatsapp-mcp. Run from ~/devel/whatsapp/."
[[ -d "$MCP_SRC"    ]] || die "whatsapp-mcp-server not found at $MCP_SRC."

require git

# ── create directory structure ────────────────────────────────────────────────

yellow "Creating directory structure..."
mkdir -p "$INSTALL_DIR/bin"
mkdir -p "$INSTALL_DIR/store"
mkdir -p "$INSTALL_DIR/mcp-server"

# ── build the Go bridge ───────────────────────────────────────────────────────

yellow "Building whatsapp-bridge (Go binary)..."

if ! command -v go &>/dev/null; then
    die "go is not installed. Install it: sudo dnf install golang"
fi

GO_VER=$(go version | grep -oP 'go\K[0-9]+\.[0-9]+')
echo "  Found Go $GO_VER"

cd "$BRIDGE_SRC"
GOTOOLCHAIN=auto GOSUMDB=sum.golang.org go build -o "$INSTALL_DIR/bin/whatsapp-bridge" main.go
green "  Built: $INSTALL_DIR/bin/whatsapp-bridge"

# ── install Python scripts ────────────────────────────────────────────────────

yellow "Installing Python scripts..."
cp "$SOURCE_DIR/wa_bridge.py"  "$INSTALL_DIR/wa_bridge.py"
cp "$SOURCE_DIR/wa_monitor.py" "$INSTALL_DIR/wa_monitor.py"
chmod +x "$INSTALL_DIR/wa_bridge.py" "$INSTALL_DIR/wa_monitor.py"
if [[ ! -f "$INSTALL_DIR/whatsapp.json" ]]; then
    cp "$SOURCE_DIR/whatsapp.json" "$INSTALL_DIR/whatsapp.json"
    green "  wa_bridge.py, wa_monitor.py, whatsapp.json installed"
else
    yellow "  whatsapp.json already exists — keeping your config (not overwritten)"
    green "  wa_bridge.py, wa_monitor.py installed"
fi

# ── install and patch MCP server ──────────────────────────────────────────────

yellow "Installing MCP server..."
cp "$MCP_SRC/main.py"         "$INSTALL_DIR/mcp-server/"
cp "$MCP_SRC/audio.py"        "$INSTALL_DIR/mcp-server/"
cp "$MCP_SRC/pyproject.toml"  "$INSTALL_DIR/mcp-server/"

# whatsapp.py: patch MESSAGES_DB_PATH to honour WHATSAPP_DB_PATH env var
sed \
  's|MESSAGES_DB_PATH = os\.path\.join.*|MESSAGES_DB_PATH = os.environ.get("WHATSAPP_DB_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "store", "messages.db"))|' \
  "$MCP_SRC/whatsapp.py" > "$INSTALL_DIR/mcp-server/whatsapp.py"
green "  MCP server installed (WHATSAPP_DB_PATH support patched)"

# ── create start-bridge script ────────────────────────────────────────────────

cat > "$INSTALL_DIR/bin/start-bridge" << STARTEOF
#!/usr/bin/env bash
# Start the WhatsApp bridge (must run from INSTALL_DIR so store/ is created there)
INSTALL_DIR="\${WHATSAPP_CLAUDE_DIR:-\$HOME/whatsapp-claude}"
cd "\$INSTALL_DIR"
exec "\$INSTALL_DIR/bin/whatsapp-bridge" "\$@"
STARTEOF
chmod +x "$INSTALL_DIR/bin/start-bridge"

# ── create systemd user service ───────────────────────────────────────────────

mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/whatsapp-bridge.service" << SVCEOF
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

# ── ask: bridge startup method ────────────────────────────────────────────────

echo ""
yellow "=== WhatsApp bridge startup ==="
echo "The bridge process must run continuously to receive messages."
echo "How would you like to start it?"
echo ""
echo "  1) systemd user service  (recommended — auto-starts on login)"
echo "  2) Manual only           (you run ~/whatsapp-claude/bin/start-bridge yourself)"
echo ""
STARTUP_CHOICE=$(ask "Choice [1/2]:")

case "$STARTUP_CHOICE" in
  1)
    systemctl --user daemon-reload
    systemctl --user enable whatsapp-bridge
    yellow "  Systemd service enabled (will start at next login)."
    yellow "  First-time QR scan: run it once manually now:"
    echo "    $INSTALL_DIR/bin/start-bridge"
    echo "  After scanning, stop with Ctrl+C and let systemd manage it."
    ;;
  *)
    echo "  OK. Start the bridge manually when needed:"
    echo "    $INSTALL_DIR/bin/start-bridge"
    echo "  (first run will display a QR code to authenticate)"
    ;;
esac

# ── ask: Claude MCP setup ─────────────────────────────────────────────────────

echo ""
yellow "=== Claude MCP configuration ==="
echo "The /whatsapp skill requires the WhatsApp MCP server in Claude."

if command -v claude &>/dev/null && command -v uv &>/dev/null; then
    SETUP_MCP=$(ask "Set up Claude MCP now? [y/N]:")
    if [[ "${SETUP_MCP,,}" =~ ^y ]]; then
        claude mcp remove whatsapp --scope user 2>/dev/null || true
        claude mcp add --scope user whatsapp \
          -e "WHATSAPP_DB_PATH=$INSTALL_DIR/store/messages.db" \
          -- uv --directory "$INSTALL_DIR/mcp-server" run main.py
        green "  Claude MCP configured."
    else
        echo "  Run later: $INSTALL_DIR/bin/setup-mcp"
    fi
else
    yellow "  claude or uv not found — skipping MCP setup."
    echo "  Install uv: sudo dnf install uv && uv python install 3.11"
    echo "  Then run:   $INSTALL_DIR/bin/setup-mcp"
fi

# create setup-mcp helper for later use
cat > "$INSTALL_DIR/bin/setup-mcp" << MCPEOF
#!/usr/bin/env bash
INSTALL_DIR="\${WHATSAPP_CLAUDE_DIR:-\$HOME/whatsapp-claude}"
claude mcp add --scope user whatsapp \\
  -e "WHATSAPP_DB_PATH=\$INSTALL_DIR/store/messages.db" \\
  -- uv --directory "\$INSTALL_DIR/mcp-server" run main.py
echo "MCP configured."
MCPEOF
chmod +x "$INSTALL_DIR/bin/setup-mcp"

# ── ask: Claude skills setup ──────────────────────────────────────────────────

echo ""
yellow "=== Claude skills ==="
echo "Install /whatsapp and /bridge slash commands for Claude Code?"
SETUP_SKILLS=$(ask "Install skills to ~/.claude/commands/? [Y/n]:")

if [[ ! "${SETUP_SKILLS,,}" =~ ^n ]]; then
    mkdir -p "$HOME/.claude/commands"

    # whatsapp.md — update daemon path
    sed "s|/home/[^/]*/devel/whatsapp/wa_monitor\.py|$INSTALL_DIR/wa_monitor.py|g" \
        "$SOURCE_DIR/packaging/skills/whatsapp.md" > "$HOME/.claude/commands/whatsapp.md"

    # bridge.md — update daemon path
    sed "s|/home/[^/]*/devel/whatsapp/wa_bridge\.py|$INSTALL_DIR/wa_bridge.py|g" \
        "$SOURCE_DIR/packaging/skills/bridge.md" > "$HOME/.claude/commands/bridge.md"

    green "  Skills installed to ~/.claude/commands/"
fi

# ── done ─────────────────────────────────────────────────────────────────────

echo ""
green "=== Installation complete! ==="
echo ""
echo "  Install dir  : $INSTALL_DIR"
echo "  Bridge binary: $INSTALL_DIR/bin/whatsapp-bridge"
echo "  MCP server   : $INSTALL_DIR/mcp-server/"
echo "  wa_bridge.py : $INSTALL_DIR/wa_bridge.py"
echo "  wa_monitor.py: $INSTALL_DIR/wa_monitor.py"
echo ""
echo "Quick reference:"
echo "  Start bridge manually : $INSTALL_DIR/bin/start-bridge"
echo "  Configure MCP later   : $INSTALL_DIR/bin/setup-mcp"
echo "  Claude skills         : /whatsapp and /bridge"
echo ""
