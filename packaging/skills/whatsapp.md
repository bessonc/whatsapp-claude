# WhatsApp Session

**Raw arguments: $ARGUMENTS** → `SESSION_ID [POLL_INTERVAL [IDLE_TIMEOUT]]`

Parse now: SESSION_ID = first word (lowercased), POLL = second (default `10min`),
TIMEOUT = third (default `2h`). Compute CRON_EXPR = `*/N * * * *` (N = poll minutes;
e.g. `10min` → `*/10 * * * *`; `1h` → `0 * * * *`).

## Setup (once)

1. `list_chats(query="Claude")` → store GROUP_JID.
2. Start daemon (`run_in_background: true`):
   `python3 ~/whatsapp-claude/wa_monitor.py SESSION_ID --poll POLL --timeout TIMEOUT`
3. `CronCreate(cron=CRON_EXPR, recurring=true, durable=false, prompt=<template below with SESSION_ID and GROUP_JID substituted>)`

## Monitoring cron prompt template

```
Read /tmp/wa_claude_[SESSION_ID].json.
If missing or empty: end silently.
Otherwise for each item {prompt, id}:
  a. Process the prompt, produce a response.
  b. Output response as text (terminal).
  c. send_message(recipient="[GROUP_JID]", message="[SESSION_ID]: <response>")
Then delete /tmp/wa_claude_[SESSION_ID].json.
```

---

## Question protocol

### Phase 1 — terminal (2 min grace)

Print in terminal:
```
❓ [SESSION_ID] <question>   Options: yes/no  OR  1. A  2. B  3. C
↳ Answer here in 2 min, or check WhatsApp.
```
Then `Bash(sleep 120, run_in_background=true)` and stop (return turn to user).
On notification: if user replied → use it. Else → Phase 2.

### Phase 2 — WhatsApp fallback (3 attempts, POLL apart)

For each attempt (max 3):
1. `date -u +"%Y-%m-%dT%H:%M:%SZ"` → T
2. `send_message(recipient=GROUP_JID, message="SESSION_ID: <question> (yes/no or 1/2/3)")`
3. `Bash(sleep <POLL_SECONDS>, run_in_background=true)` → stop (return turn).
4. On notification: `list_messages(chat_jid=GROUP_JID, after=T, limit=10, include_context=false)`
   Any message returned is from the user's phone (bridge-sent messages don't appear).
   **Copy-paste reply format:** user copies the question line and appends their answer.
   If answer found → act on it. Else re-send (up to 3 total).

### Answer interpretation

| Says | Meaning |
|---|---|
| `yes` / `oui` / `ok` / `y` | Affirmative |
| `no` / `non` / `n` | Abort |
| `1` `2` `3` … | Select option |
| other | Send clarification, keep polling |

Confirm after acting: `send_message(recipient=GROUP_JID, message="SESSION_ID: ✓ <summary>")`

After 3 failed attempts: `send_message(…, "SESSION_ID: ⏱ No response — aborting.")` and stop.

---

## Multiple sessions

Each session is isolated by SESSION_ID. Inbound: `X SESSION_ID <prompt>` (daemon filters by prefix). Outbound questions: prefixed `SESSION_ID:` for copy-paste correlation.
Restart monitoring: re-invoke `/whatsapp SESSION_ID` or ask Claude to restart the daemon.
