# Skills Auditor & Hooks Gap Analyzer

Skills due diligence for the post-hackathon repo — quality auditor + hooks
gap analyzer, grounded in the official Agent Skills docs and the Claude Code
Agent SDK hooks reference.

## What the CAIO asked for, mapped to what this toolkit does

| CAIO ask                            | What this toolkit produces                                                                                          |
|-------------------------------------|---------------------------------------------------------------------------------------------------------------------|
| Skills due diligence on 150+ skills | `skill_auditor.py` scans every `SKILL.md` under a root directory and produces a JSON + Markdown audit.              |
| Check quality across X variables    | 10 variables, each scored 0–10 with weights summing to 100. Derived directly from the agentskills.io documentation. |
| Skills documentation auditor        | The auditor itself — graded A/B/C/D/F per skill, with concrete issues and recommendations.                          |
| Skills hooks gap identifier         | `hook_identifier.py` consumes the audit JSON and, for skills above a quality threshold, identifies which Claude Code hook events the skill is a natural candidate for. |
| Sources                             | `https://agentskills.io` (specification, best practices, optimizing descriptions) + `https://code.claude.com/docs/en/agent-sdk/hooks`. |

## The 10 quality variables

Each is scored 0–10. Weights are in parentheses (total = 100).

1. **Name validity (8)** — spec compliance: length, pattern, matches directory name.
2. **Description validity (6)** — required field, length within the 1024-char spec cap, not trivially short.
3. **Description triggering quality (15)** — imperative phrasing, explicit "use when", "even if user doesn't say X" generalisation, no generic LLM fluff.
4. **Progressive disclosure (10)** — SKILL.md stays under the recommended 500 lines / 5000 tokens; large skills push detail into `references/`.
5. **Specificity & concrete content (10)** — penalises generic "follow best practices" phrasing; rewards code blocks, file paths, exact commands.
6. **Best-practice structure (12)** — looks for Gotchas, Templates, Checklists, Validation loops, Examples from the best-practices guide.
7. **Script bundling discipline (8)** — `scripts/` exists AND SKILL.md tells the agent when to run things in it.
8. **Compatibility metadata (4)** — `compatibility` field present and within spec if used.
9. **License metadata (3)** — license declared (recommended for a shared repo).
10. **Calibration (defaults vs menus) (12)** — penalises "you can use X, Y, or Z" anti-pattern; rewards numbered procedures.

## The hooks gap analysis logic

The hook identifier reads each skill that scored at or above the minimum
quality threshold (default 6.0) and matches its content against signals for
each hook event documented in the Claude Code agent SDK hooks page:

* `PreToolUse`, `PostToolUse`, `PostToolUseFailure`
* `UserPromptSubmit`, `Stop`
* `SubagentStart`, `SubagentStop`
* `PreCompact`, `PermissionRequest`, `Notification`
* `SessionStart`, `SessionEnd` (TypeScript only)

For each skill we produce: a ranked list of candidate hook events, a matcher
hint (e.g. `Bash|Write|Edit`), a rationale showing the matched signals, and a
starter Python snippet using `claude_agent_sdk` for the top candidate. We
also produce a repo-level tally so you can see which hook events the
hackathon collectively wants — i.e. where to invest in shared hook infra.

## Runbook for the 150-skill repo

Assuming the hackathon dropped everything into `~/hackathon/skills/`:

```bash
# 1. Audit
python auditor/skill_auditor.py ~/hackathon/skills \
    --out-json output/audit_report.json \
    --out-md output/audit_report.md

# 2. Hooks gap analysis (default threshold = 6.0/10 quality)
python hook_identifier/hook_identifier.py output/audit_report.json \
    --out-md output/hook_candidates.md \
    --out-json output/hook_candidates.json
```

Open `output/audit_report.md` — it's sorted by quality, so the top of the
file is your "promote to canonical skills" shortlist and the bottom is your
"rework or retire" shortlist. Open `output/hook_candidates.md` — the
repo-wide ranking at the top tells you which shared hook infrastructure
would pay off across the most skills.

## Why a two-stage pipeline?

The CAIO asked for hook candidates **post quality auditing**, and that
ordering matters. A low-quality skill that mentions "block dangerous
commands" should not be elevated into a hook — its description is unreliable,
so the hook policy derived from it would be unreliable too. Hooks gate
real agent behaviour; the skills they're derived from should pass a quality
bar first. That's why `hook_identifier.py` has a `--min-quality` flag and
explicitly skips skills below the threshold with a note.

## File layout

```
skills-auditor-hooks-gap-analyzer/
├── auditor/
│   └── skill_auditor.py        # Stage 1: quality due diligence
├── hook_identifier/
│   └── hook_identifier.py      # Stage 2: hooks gap analysis
├── examples/                   # Four example skills for testing
│   ├── pdf-form-filling/       # Grade A — well-structured
│   ├── tool-call-audit-logger/ # Grade B — natural PostToolUse candidate
│   ├── prod-database-migrator/ # Grade B — natural PreToolUse candidate
│   └── helper-skill/           # Grade D — generic, fails quality bar
├── output/                     # Generated reports
└── README.md                   # This file
```

## Limitations and honest caveats

* The auditor is **rule-based**, not an LLM. It's fast and deterministic
  but it won't catch subtle semantic problems (e.g. a Gotchas section that's
  factually wrong). For the top-quartile skills, follow up with an LLM
  reviewer using the audit report as a checklist.
* The hook signal matching is **keyword-based**. It will surface candidates
  but won't tell you the candidate is correct — a human reviewer should
  read the SKILL.md and the matched signals before implementing the hook.
  Think of the starter snippet as a scaffold, not a finished implementation.
* The token estimate is rough (~4 chars/token). For a precise check, use
  the agentskills `skills-ref` validator.
