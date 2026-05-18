---
name: hooks-gap-analyzer
description: Use this skill whenever the user wants to analyze hook coverage across a folder of Agent Skills, identify which skills should add hooks, evaluate the quality of hooks that already exist, or find hook candidates from an audit. Trigger when the user mentions hooks identification, hook gaps, hook quality, agent SDK hooks, PreToolUse / PostToolUse candidates, or wants to find skills that should become hooks — even if they don't explicitly say "gap analysis". Also trigger when the user has just run a skills audit and asks "now what about hooks".
license: MIT
metadata:
  version: "1.0"
  source: https://code.claude.com/docs/en/agent-sdk/hooks
---

# Hooks Gap Analyzer

Analyzes a folder of Agent Skills to answer three questions at once:

1. Which skills already have hooks, and how good are those hooks?
2. Which skills should add hooks but don't have any?
3. Which skills are fine without hooks?

Grounded in the Claude Code Agent SDK hooks documentation.

## When to use

Trigger this skill when the user wants any of:

- A repo-wide view of hook coverage across many skills
- Quality grading of existing hooks against the SDK contract
- Candidate identification for skills that have no hooks yet
- A prioritized "where should we invest in shared hook infrastructure" view
- Validation that hooks bundled in skills use valid event names and proper return shapes

This skill normally runs after the `skills-quality-auditor` — it consumes
the JSON output from that audit. If the user hasn't audited yet, recommend
running the auditor first.

## Procedure

1. Confirm the audit JSON path (default location: `output/audit_report.json`). If the user hasn't run the auditor, recommend doing that first since hooks should only be derived from skills that pass quality due diligence.
2. Run the gap analyzer:

   ```bash
   python scripts/hook_identifier.py <audit_report.json> \
       --out-md <out>.md \
       --out-json <out>.json \
       --min-quality 6.0
   ```

3. Read the three-bucket counts back to the user (e.g. "5 skills analyzed: 1 with hooks already, 3 need hooks, 1 fine without").
4. Surface the lowest-graded existing hook (if any) — these are the ones currently at risk of breaking the agent.
5. Surface the top hook event by repo-wide demand — this is the highest-leverage shared infrastructure investment.

## What it produces

Two artifacts, both with three sections:

- `hook_candidates.md` — human-readable three-bucket report
- `hook_candidates.json` — same data, structured for downstream tooling

### Section 1: Skills with existing hooks — quality graded

Each hook file is graded across 5 variables drawn from the agent SDK docs:

1. **Event correctness** — uses one of the documented hook event names
2. **Return shape correctness** — returns `{}` or proper `hookSpecificOutput`
3. **Matcher discipline** — uses `HookMatcher` with a scoping pattern
4. **Error handling** — wraps external calls in try/except (SDK explicitly warns that unhandled exceptions interrupt the agent)
5. **Async-output correctness** — async flag is not combined with deny/updatedInput

Each scored 0–10, weighted. Overall A/B/C/D/F grade per skill.

### Section 2: Skills that should add hooks — gap analysis

For each skill above the quality threshold, a ranked list of candidate hook
events with rationale (matched signals from the SKILL.md content), a matcher
hint (e.g. `Bash|Write|Edit`), and a starter Python snippet for the top
candidate.

A repo-wide tally tells the user which hook events are most demanded —
exactly where to invest in shared hook infrastructure.

### Section 3: Skills fine without hooks

Just a list. No noise.

## Example output

```
Total skills analysed: 5
Skills with hooks already: 1
Skills that should add hooks: 3
Skills fine without hooks: 1
```

## Gotchas

- The `--min-quality` threshold defaults to **6.0/10**. Skills below that are *intentionally* excluded from gap analysis — their descriptions are too unreliable to drive hook policy. Don't lower this without good reason.
- Hook signal matching is **keyword-based**. Treat the starter snippet as a scaffold, not finished code. A human reviewer should read the SKILL.md plus the matched signals before implementing.
- The existing-hooks detector casts a wide net: any `hooks/` dir, any `*_hooks.py` / `hooks.ts` / `hook_*.py`, any file containing `claude_agent_sdk` imports. False positives are rare but possible — verify the file paths in the report.
- The hooks grader catches structural issues (invented event names, missing try/except, missing return) but not semantic ones (does the logic actually achieve what the skill describes?). For top-graded hooks, follow up with a human read.
- Async-output misuse is a specific trap: combining `async: True` with `deny` / `updatedInput` / `permissionDecision` is silently broken because the agent has already moved on. The grader catches this.

## Documented hook events

These are the canonical event names from the SDK. Anything outside this set
is flagged as an invalid event name during grading:

`PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`,
`Stop`, `SubagentStart`, `SubagentStop`, `PreCompact`, `PermissionRequest`,
`Notification`, `SessionStart`, `SessionEnd`, `Setup`, `TeammateIdle`,
`TaskCompleted`, `ConfigChange`, `WorktreeCreate`, `WorktreeRemove`.

## Output handoff

After the analysis:

- **Existing hooks graded F or D** → urgent. These can break agent runs in production. Fix before anything else.
- **Existing hooks graded C** → fixable in minutes (usually missing try/except or matcher). Walk the user through.
- **Top hook event by repo-wide demand** → high-leverage investment. Suggest extracting it into a shared module.
- **Gap-analysis candidates with score ≥ 8** → low-hanging fruit. The starter snippet is usually 80% of the work.

## Source

- Agent SDK hooks reference: https://code.claude.com/docs/en/agent-sdk/hooks
