# WhatsApp Bridge (ephemeral sessions)

**Raw arguments: $ARGUMENTS**

## What this does

Starts a standalone daemon that handles `X SESSION_ID <prompt>` messages from the
WhatsApp 'Claude' group by invoking `claude --print` (fresh context, no history)
and sending the response back via the bridge REST API.

Use `/bridge` when you want to send tasks from your phone without involving the
current session's context. Use `/whatsapp` when you need back-and-forth interaction
with this session.

## Setup

Parse `$ARGUMENTS`: `SESSION_ID [POLL_INTERVAL [IDLE_TIMEOUT]]`
- SESSION_ID = first word (lowercased)
- POLL_INTERVAL = second word, default `10min`
- IDLE_TIMEOUT = third word, default `2h`

Start the bridge daemon in the background (`run_in_background: true`):
```bash
python3 ~/whatsapp-claude/wa_bridge.py SESSION_ID \
  --poll POLL_INTERVAL --timeout IDLE_TIMEOUT
```

Confirm in terminal and send to WhatsApp:
```
SESSION_ID: ✓ Bridge started — send 'X SESSION_ID <your task>' from WhatsApp.
```

## Capabilities in ephemeral sessions

`claude --print` inherits your global `~/.claude/settings.json`. Each bridge
session gets a fully capable Claude with:

| Capability | Status |
|---|---|
| Web search | ✅ `WebSearch` (default) |
| Bash / local commands / SSH | ✅ `Bash` (default) |
| Read files / on-demand skills | ✅ `Read` (default) |
| MCP tools | ✅ all configured MCPs |

Defaults come from `~/whatsapp-claude/whatsapp.json` (`tools` key).
Override per-session with `--tools WebSearch,Bash,Read,Edit` etc.

## Usage from WhatsApp

```
X chris what's the weather in Grenoble?
X chris run: df -h on my server (ssh user@myvm)
X chris search for the latest Claude API pricing
```

Response arrives in WhatsApp within one poll interval, prefixed `SESSION_ID: `.

## Notes
- State persists across daemon restarts in `/tmp/wa_bridge_SESSION_ID.state`
- Daemon auto-stops after IDLE_TIMEOUT with no messages; sends a WA notification
- Restart: re-invoke `/bridge SESSION_ID` or ask Claude to restart it
- Multiple bridge sessions can run in parallel (different SESSION_IDs)
