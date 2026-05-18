---
name: tool-call-audit-logger
description: Use this skill whenever the user wants to maintain an audit log of every tool call the agent makes, forward agent status to Slack or PagerDuty, or track file changes for compliance. Trigger whenever a session needs full traceability — even if the user just says "track everything" or "log what you did".
license: MIT
---

# Tool Call Audit Logger

## When to use

For compliance, debugging, or analytics — anywhere the team needs a full
audit trail of agent activity.

## Procedure

1. After each tool use, append a record to `audit.jsonl`
2. Forward a notification message to the configured Slack webhook
3. At session end, write a summary block to the audit log

## Gotchas

- Don't fail the agent if the webhook is down — log locally and continue.
- Redact any value matching `^sk-` or anything from `.env`-style files.

## Output template

```jsonl
{"ts": "<iso>", "tool": "<tool_name>", "args": {...}, "result_summary": "..."}
```
