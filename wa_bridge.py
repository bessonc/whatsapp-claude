#!/usr/bin/env python3
"""
WhatsApp Bridge daemon - ephemeral Claude sessions.

Watches the 'Claude' WhatsApp group for 'X SESSION_ID <prompt>' messages,
invokes 'claude --print' for each one, and sends the response back via the
bridge REST API (no MCP permissions needed for Claude subprocess).

Tracks last processed rowid so it never rescans full DB history.
Multiple sessions can run in parallel.

Usage: python3 wa_bridge.py SESSION_ID [--poll INTERVAL] [--timeout DURATION]
                                        [--db DB_PATH] [--model MODEL]
                                        [--api URL]

Capabilities in ephemeral sessions (claude --print inherits global settings):
  - WebSearch: available by default
  - Bash / SSH: add to ~/.claude/settings.json permissions.allow:
      ["WebSearch(*)", "Bash(**)"]

Defaults: --poll 10min  --timeout 2h  --api http://localhost:8080/api

  Current models with 1M context ([1m] suffix):
  claude-fable-5[1m]
  claude-opus-4-8[1m]
  claude-opus-4-7[1m]
  claude-opus-4-6[1m]
  claude-sonnet-4-6[1m]

  Without 1M variant (200K context):
  claude-haiku-4-5

  Without [1m] suffix (base IDs, standard context):
  claude-fable-5
  claude-opus-4-8
  claude-opus-4-7
  claude-opus-4-6
  claude-sonnet-4-6

"""

import argparse
import json
import os
import re
import socket
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import requests

_DEFAULT_HOME = Path(os.environ.get("WHATSAPP_CLAUDE_DIR", str(Path.home() / "whatsapp-claude")))
DEFAULT_DB    = _DEFAULT_HOME / "store" / "messages.db"
DEFAULT_API   = "http://localhost:8080/api"


def is_bridge_up(api_base: str) -> bool:
    """Return True if the WhatsApp bridge REST API is reachable."""
    p = urlparse(api_base)
    try:
        with socket.create_connection((p.hostname or "localhost", p.port or 8080), timeout=2):
            return True
    except OSError:
        return False


def maybe_autostart(api_base: str, install_dir: Path, log_fn) -> None:
    """Start the bridge binary if autostart is enabled and bridge is not running."""
    if is_bridge_up(api_base):
        return
    bridge_bin = install_dir / "bin" / "whatsapp-bridge"
    if not bridge_bin.exists():
        log_fn(f"Bridge not running and binary not found at {bridge_bin} — continuing anyway")
        return
    log_fn(f"Bridge not running — starting {bridge_bin}")
    subprocess.Popen([str(bridge_bin)], cwd=str(install_dir),
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(10):
        time.sleep(1)
        if is_bridge_up(api_base):
            log_fn("Bridge is up")
            return
    log_fn("Bridge started but not yet responding — continuing")


def load_config() -> dict:
    """Read whatsapp.json from the install dir; return empty dict if absent/invalid."""
    path = _DEFAULT_HOME / "whatsapp.json"
    try:
        return json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return {}


def parse_duration(s: str) -> int:
    s = s.strip().lower()
    if s.endswith("min"): return int(s[:-3]) * 60
    if s.endswith("h"):   return int(s[:-1]) * 3600
    if s.endswith("s"):   return int(s[:-1])
    return int(s)


def parse_args() -> argparse.Namespace:
    cfg = load_config()
    p = argparse.ArgumentParser(
        description="WhatsApp bridge daemon — dispatches prompts to claude --print",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("session_id")
    p.add_argument("--poll",    default=cfg.get("poll",    "10min"),  help="Poll interval")
    p.add_argument("--timeout", default=cfg.get("timeout", "2h"),     help="Idle timeout before stopping")
    p.add_argument("--group",   default=cfg.get("group",   "Claude"), help="WhatsApp group name to monitor")
    p.add_argument("--db",      default=str(DEFAULT_DB),              help="Path to messages.db")
    p.add_argument("--model",   default="",                           help="Claude model override")
    p.add_argument("--api",     default=DEFAULT_API,                  help="WhatsApp bridge REST API base URL")
    p.add_argument("--tools",     default=cfg.get("tools",     "WebSearch,Bash,Read"), help="Comma-separated allowed tools for claude --print")
    p.add_argument("--autostart", default=cfg.get("autostart", True),
                   action=argparse.BooleanOptionalAction,
                   help="Auto-start the bridge binary if not running")
    return p.parse_args()


# ── DB helpers ────────────────────────────────────────────────────────────────

def load_state(state_file: Path) -> int:
    try:
        return json.loads(state_file.read_text()).get("last_rowid", 0)
    except (OSError, json.JSONDecodeError):
        return 0


def save_state(state_file: Path, last_rowid: int) -> None:
    state_file.write_text(json.dumps({"last_rowid": last_rowid}))


def init_rowid(db_path: Path) -> int:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT MAX(rowid) FROM messages").fetchone()
        return row[0] or 0
    finally:
        conn.close()


def get_group_jid(db_path: Path, group_name: str) -> str:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute(
            "SELECT jid FROM chats WHERE LOWER(name) = ? LIMIT 1",
            (group_name.lower(),)
        ).fetchone()
        if not row:
            raise RuntimeError(f"WhatsApp group '{group_name}' not found in DB")
        return row[0]
    finally:
        conn.close()


def _ts_str(dt: datetime) -> str:
    """Format datetime to match DB storage format: 2026-06-12 10:30:00+02:00"""
    s = dt.astimezone().strftime('%Y-%m-%d %H:%M:%S%z')
    return s[:-2] + ':' + s[-2:]


def fetch_messages(db_path: Path, group_name: str, prefix: str, last_rowid: int,
                   since_ts: str) -> tuple[list[dict], int]:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = conn.execute("""
            SELECT m.rowid, m.id, m.content, m.timestamp
            FROM messages m
            JOIN chats c ON m.chat_jid = c.jid
            WHERE LOWER(c.name) = ?
              AND m.is_from_me = 0
              AND LOWER(m.content) LIKE ?
              AND m.rowid > ?
              AND m.timestamp >= ?
            ORDER BY m.rowid ASC
        """, (group_name.lower(), f"{prefix}%", last_rowid, since_ts)).fetchall()
    finally:
        conn.close()

    messages = [
        {"id": row[1], "prompt": row[2][len(prefix):].strip(), "timestamp": row[3]}
        for row in rows
    ]
    new_rowid = rows[-1][0] if rows else last_rowid
    return messages, new_rowid


# ── Claude + WA helpers ───────────────────────────────────────────────────────

ANSI_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def ask_claude(prompt: str, model: str, allowed_tools: list[str]) -> str:
    """Run claude --print and return the response text."""
    cmd = ["claude", "--print"]
    if model:
        cmd += ["--model", model]
    if allowed_tools:
        cmd += ["--allowedTools", ",".join(allowed_tools)]

    result = subprocess.run(
        cmd,
        input=prompt,
        capture_output=True, text=True, timeout=180,
        cwd=str(Path.home()),
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[:300] or "claude --print failed")
    return strip_ansi(result.stdout).strip()


def send_whatsapp(api_base: str, group_jid: str, message: str) -> None:
    resp = requests.post(
        f"{api_base}/send",
        json={"recipient": group_jid, "message": message},
        timeout=10,
    )
    resp.raise_for_status()


# ── Main loop ─────────────────────────────────────────────────────────────────

def log(sid: str, msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[wa_bridge/{sid} {ts}] {msg}", flush=True)


def main() -> None:
    args       = parse_args()
    sid        = args.session_id.lower()
    poll       = parse_duration(args.poll)
    timeout    = parse_duration(args.timeout)
    db_path    = Path(args.db)
    model      = args.model
    api_base   = args.api
    group_name = args.group
    allowed_tools = [t.strip() for t in args.tools.split(",") if t.strip()]
    prefix     = f"x {sid} "
    state_file = Path(f"/tmp/wa_bridge_{sid}.state")

    log(sid, f"poll={poll}s timeout={timeout}s model={model or 'default'} group='{group_name}' autostart={args.autostart}")

    if args.autostart:
        maybe_autostart(api_base, _DEFAULT_HOME, lambda m: log(sid, m))

    group_jid = get_group_jid(db_path, group_name)
    log(sid, f"Group JID: {group_jid}")

    # Record start time — used to ignore messages the bridge re-syncs from history
    daemon_start_ts = _ts_str(datetime.now())

    last_rowid = load_state(state_file)
    current_max = init_rowid(db_path)
    last_rowid = max(last_rowid, current_max)  # skip anything already in DB at startup
    save_state(state_file, last_rowid)
    log(sid, f"Monitoring from rowid={last_rowid} ts={daemon_start_ts}")

    last_activity = datetime.now(timezone.utc)

    while True:
        try:
            messages, last_rowid = fetch_messages(db_path, group_name, prefix, last_rowid, daemon_start_ts)
            save_state(state_file, last_rowid)

            for msg in messages:
                last_activity = datetime.now(timezone.utc)
                log(sid, f"Processing: {msg['prompt'][:60]}")
                try:
                    full_prompt = (
                        f"[WhatsApp bridge — session '{sid}']\n"
                        f"{msg['prompt']}\n\n"
                        f"Instructions:\n"
                        f"- For any real-time or current information (weather, news, prices, "
                        f"live data, recent events), use the WebSearch tool — do not answer from memory.\n"
                        f"- For local commands or file operations, use the Bash tool.\n"
                        f"- Answer concisely. Your response will be sent directly to WhatsApp."
                    )
                    response = ask_claude(full_prompt, model, allowed_tools)
                    wa_message = f"{sid}: {response}"
                    send_whatsapp(api_base, group_jid, wa_message)
                    print(wa_message)  # also echo to terminal
                    log(sid, "Sent.")
                except Exception as e:
                    log(sid, f"Failed to process message: {e}")
                    try:
                        send_whatsapp(api_base, group_jid, f"{sid}: ⚠ Error: {e}")
                    except Exception:
                        pass

            if not messages:
                idle = (datetime.now(timezone.utc) - last_activity).total_seconds()
                log(sid, f"idle {int(idle//60)}m/{timeout//60}m")
                if idle >= timeout:
                    log(sid, "Idle timeout — stopping.")
                    send_whatsapp(api_base, group_jid,
                                  f"{sid}: ⏹ No activity for {timeout//60}m — bridge stopped. "
                                  f"Use /bridge to restart.")
                    break

        except Exception as e:
            log(sid, f"Loop error: {e}")

        time.sleep(poll)


if __name__ == "__main__":
    main()
