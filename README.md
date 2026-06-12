# whatsapp-claude

WhatsApp integration for Claude Code — lets you interact with Claude sessions from your phone.

## What's included

| Component | Purpose |
|---|---|
| `whatsapp-bridge` (Go binary) | Connects to WhatsApp Web; creates `store/messages.db` and exposes a REST API on `localhost:8080` |
| `wa_bridge.py` | Autonomous daemon: watches the *Claude* WhatsApp group for `X SESSION_ID <prompt>`, calls `claude --print`, replies via REST API. No MCP needed. |
| `wa_monitor.py` | Daemon used by the `/whatsapp` Claude skill: writes pending messages to `/tmp/wa_claude_SESSION_ID.json` for the Claude cron poller |
| MCP server | Wraps the bridge for the `/whatsapp` interactive skill |
| Claude skills | `/whatsapp` (interactive, back-and-forth) and `/bridge` (fire-and-forget, ephemeral) |

## Architecture

```
Phone → WhatsApp ─── Go bridge (port 8080) ─── messages.db
                             │
              ┌──────────────┴──────────────┐
              │                             │
         wa_bridge.py              wa_monitor.py
     (claude --print)           (writes pending file)
              │                             │
         REST API send             Claude cron reads file
              │                             │
         WhatsApp reply            Claude processes & replies
```

## Example

<img src="screenshot.png" width="200" alt="WhatsApp bridge in action">

*Asking for the output of a remote command via WhatsApp — Claude runs it over SSH and replies directly in the group.*

## Prerequisites

| Tool | Install on Fedora |
|---|---|
| Go ≥ 1.24 (1.25 fetched via GOTOOLCHAIN=auto) | `sudo dnf install golang` |
| Python ≥ 3.11 | pre-installed |
| `uv` | `sudo dnf install uv` |
| `git` | `sudo dnf install git` |
| `claude` CLI | [Claude Code](https://claude.ai/code) |
| `python3-requests` | `sudo dnf install python3-requests` |

## Installation

### Option A — Manual install (recommended for first time)

```bash
# 1. Clone this repo with its submodule
git clone --recurse-submodules https://github.com/bessonc/whatsapp-claude whatsapp-claude
cd whatsapp-claude

# 2. Run the installer
bash packaging/install.sh
```

The installer will:
- Build the Go bridge binary
- Install everything to `~/whatsapp-claude/`
- **Ask you** how to start the bridge (systemd vs manual)
- Optionally configure the Claude MCP server
- Optionally install the Claude skills

### Option B — RPM (Fedora)

```bash
# 1. Create the source tarball (vendors Go modules)
bash packaging/make-tarball.sh

# 2. Build the RPM
rpmbuild -ta packaging/whatsapp-claude-1.0.tar.gz

# 3. Install
sudo dnf install ~/rpmbuild/RPMS/x86_64/whatsapp-claude-bridge-1.0-1.fc41.x86_64.rpm
sudo dnf install ~/rpmbuild/RPMS/x86_64/whatsapp-claude-1.0-1.fc41.x86_64.rpm

# 4. Set up for your user
whatsapp-claude-setup
```

> **Note:** `make-tarball.sh` requires internet access (Go module vendor).
> `rpmbuild` may also need network if system Go < 1.25 (GOTOOLCHAIN=auto).

### Custom install directory

```bash
WHATSAPP_CLAUDE_DIR=/opt/mydir bash packaging/install.sh
```

### Updating an existing manual install

Pull the latest code and rebuild — your config (`whatsapp.json`), data (`store/`), and systemd service are untouched:

```bash
cd ~/devel/whatsapp
git pull --recurse-submodules          # update code + submodule

# Rebuild the Go binary
cd whatsapp-mcp/whatsapp-bridge
GOTOOLCHAIN=auto GOSUMDB=sum.golang.org go build -o ~/whatsapp-claude/bin/whatsapp-bridge main.go
cd ../..

# Copy updated Python scripts
cp wa_bridge.py wa_monitor.py ~/whatsapp-claude/

# Restart if using systemd
systemctl --user restart whatsapp-bridge
```

## WhatsApp group setup

Before anything works, **create a WhatsApp group on your phone** named **`Claude`** and add yourself as the only member. This is the group the daemons listen to and reply in.

If you prefer a different name, pass `--group` to `wa_bridge.py` / `wa_monitor.py`:

```bash
python3 ~/whatsapp-claude/wa_bridge.py foo --group "My AI"
```

The group name is case-insensitive.

## Starting the bridge

The Go bridge **must be running** before anything else works. On first start it displays a QR code — scan it with WhatsApp on your phone.

With `"autostart": true` in `whatsapp.json` (the default), `wa_bridge.py` and `wa_monitor.py` will **start the bridge automatically** if it is not already running, and log a message when they do. You only need to manage it manually for the first QR-code scan.

### Startup options

| Method | Command |
|---|---|
| **Auto (default)** | Daemons start it automatically via `autostart: true` |
| **Systemd (recommended)** | `systemctl --user enable --now whatsapp-bridge` |
| **Manual (foreground)** | `~/whatsapp-claude/bin/start-bridge` |
| **Manual (background)** | `nohup ~/whatsapp-claude/bin/start-bridge > ~/whatsapp-claude/bridge.log 2>&1 &` |

First-time QR scan — run in foreground, scan, then Ctrl+C:
```bash
~/whatsapp-claude/bin/start-bridge
# scan QR with WhatsApp → Ctrl+C
systemctl --user start whatsapp-bridge   # let systemd take over
```

## Claude MCP setup (for /whatsapp skill)

```bash
~/whatsapp-claude/bin/setup-mcp
# or manually:
claude mcp add --scope user whatsapp \
  -e "WHATSAPP_DB_PATH=$HOME/whatsapp-claude/store/messages.db" \
  -- uv --directory "$HOME/whatsapp-claude/mcp-server" run main.py
```

## Claude skills

Install to `~/.claude/commands/`:
```bash
cp packaging/skills/whatsapp.md ~/.claude/commands/whatsapp.md
cp packaging/skills/bridge.md   ~/.claude/commands/bridge.md
```
(The installer does this automatically.)

### `/whatsapp SESSION_ID [POLL [TIMEOUT]]`

Interactive back-and-forth with the current Claude session via WhatsApp.

```
/whatsapp foo           # poll every 10min, timeout 2h
/whatsapp foo 5min 1h   # poll every 5min, timeout 1h
```

From your phone, send: `X foo <prompt>` — Claude picks it up and replies.
For yes/no questions, Claude asks on WhatsApp if you don't answer in the terminal.

### `/bridge SESSION_ID [POLL [TIMEOUT]]`

Ephemeral, autonomous sessions — no main session context involved.

```
/bridge foo
```

From your phone: `X foo weather at Grenoble tomorrow`
Claude answers within one poll interval directly in WhatsApp.

### Running `wa_bridge.py` manually (outside Claude)

You can start the bridge daemon directly from a terminal, without opening Claude Code at all:

```bash
nohup python3 ~/whatsapp-claude/wa_bridge.py foo \
  --poll 1min \
  --timeout 2h \
  > ~/whatsapp-claude/wa_bridge_foo.log 2>&1 &
echo "Bridge PID: $!"
```

Tools (`WebSearch`, `Bash`, `Read`) and `autostart` are set in `whatsapp.json` and need not be repeated on the command line unless overriding them.

Useful options:

| Option | Default | Example |
|---|---|---|
| `--poll` | `10min` | `--poll 1min`, `--poll 5min` |
| `--timeout` | `2h` | `--timeout 1h`, `--timeout 30min` |
| `--group` | `Claude` | `--group "My AI"` |
| `--tools` | `WebSearch,Bash` | `--tools WebSearch,Bash,Read` |
| `--model` | (session default) | `--model claude-haiku-4-5` |
| `--db` | `~/whatsapp-claude/store/messages.db` | custom path |
| `--api` | `http://localhost:8080/api` | custom bridge URL |

Check logs:
```bash
tail -f ~/whatsapp-claude/wa_bridge_foo.log
```

Stop it:
```bash
pkill -f "wa_bridge.py foo"
```

Multiple sessions in parallel:
```bash
nohup python3 ~/whatsapp-claude/wa_bridge.py chris --poll 5min > ~/whatsapp-claude/wa_bridge_chris.log 2>&1 &
nohup python3 ~/whatsapp-claude/wa_bridge.py tof   --poll 5min > ~/whatsapp-claude/wa_bridge_tof.log   2>&1 &
```

## Configuration file

`~/whatsapp-claude/whatsapp.json` sets defaults for all daemons. CLI arguments override it.

```json
{
  "group":     "Claude",
  "poll":      "10min",
  "timeout":   "2h",
  "tools":     "WebSearch,Bash,Read",
  "autostart": true
}
```

| Key | Default | Purpose |
|---|---|---|
| `group` | `Claude` | WhatsApp group name to monitor |
| `poll` | `10min` | How often to check for new messages |
| `timeout` | `2h` | Stop the daemon after this much idle time |
| `tools` | `WebSearch,Bash,Read` | Tools allowed in `claude --print`. `Read` is required to load on-demand skills from `CLAUDE.md` |
| `autostart` | `true` | Auto-start the bridge binary if it is not already running |

Edit it to change defaults permanently without modifying launch commands.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `WHATSAPP_CLAUDE_DIR` | `~/whatsapp-claude` | Install / data directory |
| `WHATSAPP_DB_PATH` | `$WHATSAPP_CLAUDE_DIR/store/messages.db` | SQLite DB path (MCP server) |

## File layout after install

```
~/whatsapp-claude/
├── bin/
│   ├── whatsapp-bridge   ← Go binary (run from this dir)
│   ├── start-bridge      ← wrapper script
│   └── setup-mcp         ← MCP configuration helper
├── mcp-server/           ← Python MCP server
├── store/
│   └── messages.db       ← created on first bridge start
├── wa_bridge.py          ← autonomous bridge daemon
└── wa_monitor.py         ← monitor for /whatsapp skill
```

## Permissions (Claude Code global settings)

For `wa_bridge.py` to use WebSearch and Bash inside `claude --print`:

```json
// ~/.claude/settings.json
{
  "permissions": {
    "allow": ["WebSearch(*)", "Bash(**)"]
  }
}
```

## Building from source

```bash
cd whatsapp-mcp/whatsapp-bridge
GOTOOLCHAIN=auto GOSUMDB=sum.golang.org go mod tidy
GOTOOLCHAIN=auto GOSUMDB=sum.golang.org go build -o ~/whatsapp-claude/bin/whatsapp-bridge main.go
```

## Troubleshooting

**Bridge doesn't start**: check `journalctl --user -u whatsapp-bridge -f`

**QR code expired**: stop the bridge, delete `~/whatsapp-claude/store/` and restart

**wa_bridge.py can't find DB**: check `WHATSAPP_CLAUDE_DIR` and that the bridge is running

**claude --print no web search**: ensure `"WebSearch(*)"` is in `~/.claude/settings.json` permissions.allow
