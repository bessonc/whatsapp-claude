#!/usr/bin/env python3
"""
WhatsApp monitor for Claude sessions.

Watches the 'Claude' WhatsApp group for 'X SESSION_ID <prompt>' messages and
writes them to /tmp/wa_claude_SESSION_ID.json for Claude to pick up.

Tracks the last processed rowid so it never rescans the full DB history.
Multiple sessions can run in parallel — each is fully isolated by SESSION_ID.

Usage: python3 wa_monitor.py SESSION_ID [--poll INTERVAL] [--timeout DURATION] [--db DB_PATH]

INTERVAL / DURATION: plain seconds (600), minutes (10min, 15min), hours (1h, 2h).
Defaults: --poll 10min  --timeout 2h
"""

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

_DEFAULT_HOME = Path(os.environ.get("WHATSAPP_CLAUDE_DIR", str(Path.home() / "whatsapp-claude")))
DEFAULT_DB    = _DEFAULT_HOME / "store" / "messages.db"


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
        description="WhatsApp monitor daemon — writes pending messages for the /whatsapp Claude skill",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("session_id")
    p.add_argument("--poll",    default=cfg.get("poll",    "10min"),  help="Poll interval")
    p.add_argument("--timeout", default=cfg.get("timeout", "2h"),     help="Idle timeout before stopping")
    p.add_argument("--group",   default=cfg.get("group",   "Claude"), help="WhatsApp group name to monitor")
    p.add_argument("--db",        default=str(DEFAULT_DB),                       help="Path to messages.db")
    p.add_argument("--api",       default=cfg.get("api", "http://localhost:8080/api"), help="WhatsApp bridge REST API base URL")
    p.add_argument("--autostart", default=cfg.get("autostart", True),
                   action=argparse.BooleanOptionalAction,
                   help="Auto-start the bridge binary if not running")
    return p.parse_args()


def load_state(state_file: Path) -> int:
    try:
        return json.loads(state_file.read_text()).get("last_rowid", 0)
    except (OSError, json.JSONDecodeError):
        return 0


def save_state(state_file: Path, last_rowid: int) -> None:
    state_file.write_text(json.dumps({"last_rowid": last_rowid}))


def init_rowid(db_path: Path) -> int:
    """Return current max rowid so we only process future messages."""
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        row = conn.execute("SELECT MAX(rowid) FROM messages").fetchone()
        return row[0] or 0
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


def write_pending(output_file: Path, messages: list[dict]) -> None:
    existing = []
    if output_file.exists():
        try:
            existing = json.loads(output_file.read_text())
        except (json.JSONDecodeError, OSError):
            pass
    seen_ids = {m["id"] for m in existing}
    merged = existing + [m for m in messages if m["id"] not in seen_ids]
    tmp = output_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, indent=2))
    tmp.rename(output_file)


def log(prefix: str, msg: str) -> None:
    ts = datetime.now().strftime("%H:%M:%S")
    print(f"[{prefix} {ts}] {msg}", flush=True)


def main() -> None:
    args      = parse_args()
    sid        = args.session_id.lower()
    poll       = parse_duration(args.poll)
    timeout    = parse_duration(args.timeout)
    db_path    = Path(args.db)
    group_name = args.group
    out_file   = Path(f"/tmp/wa_claude_{sid}.json")
    state_file = Path(f"/tmp/wa_monitor_{sid}.state")
    prefix     = f"x {sid} "

    api_base   = args.api
    log("wa_monitor", f"session='{sid}' poll={poll}s timeout={timeout}s group='{group_name}' autostart={args.autostart}")

    if args.autostart:
        maybe_autostart(api_base, _DEFAULT_HOME, lambda m: log("wa_monitor", m))

    # Record start time — used to ignore messages the bridge re-syncs from history
    daemon_start_ts = _ts_str(datetime.now())

    last_rowid = load_state(state_file)
    current_max = init_rowid(db_path)
    last_rowid = max(last_rowid, current_max)  # skip anything already in DB at startup
    save_state(state_file, last_rowid)
    log("wa_monitor", f"Monitoring from rowid={last_rowid} ts={daemon_start_ts}")

    last_activity = datetime.now(timezone.utc)

    while True:
        try:
            messages, last_rowid = fetch_messages(db_path, group_name, prefix, last_rowid, daemon_start_ts)
            save_state(state_file, last_rowid)

            if messages:
                last_activity = datetime.now(timezone.utc)
                write_pending(out_file, messages)
                log("wa_monitor", f"{len(messages)} message(s) → {out_file}")
            else:
                idle = (datetime.now(timezone.utc) - last_activity).total_seconds()
                log("wa_monitor", f"idle {int(idle//60)}m/{timeout//60}m")
                if idle >= timeout:
                    log("wa_monitor", "Idle timeout — stopping.")
                    break

        except Exception as e:
            log("wa_monitor", f"Error: {e}")

        time.sleep(poll)


if __name__ == "__main__":
    main()
