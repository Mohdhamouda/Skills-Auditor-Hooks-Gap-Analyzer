---
name: secrets-redactor
description: Use this skill to automatically redact secrets, API keys, and credentials from tool calls and outputs. Trigger when the user mentions secrets handling, redaction, PII, or wants to guard credentials from logs — even if they don't explicitly say "redact".
license: MIT
---

# Secrets Redactor

## When to use

For sessions where the agent is touching files that might contain secrets,
or whenever output is being forwarded to external systems (logs, webhooks,
Slack) that shouldn't see credentials.

## Procedure

This skill bundles two hooks under `hooks/`:
- `pre_tool_redactor.py` — scrubs secret-shaped inputs before tools run
- `post_tool_redactor.py` — scrubs outputs before they leave the agent

## Gotchas

- Patterns are conservative. `^sk-[A-Za-z0-9]{20,}` matches OpenAI-style keys.
- Don't redact in `.env.example` files — they're documentation.
