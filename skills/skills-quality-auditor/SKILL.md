---
name: skills-quality-auditor
description: Use this skill whenever the user wants to audit, score, grade, or review the quality of Agent Skills in a folder or repository. Trigger when the user mentions skill due diligence, skills review, SKILL.md quality, skill validation, evaluating a skills hackathon, ranking skills, or checking skill descriptions against the agentskills.io specification — even if they don't explicitly say "audit". Also trigger when the user pastes one or more SKILL.md files and asks "how good is this" or "is this following the spec".
license: MIT
metadata:
  version: "1.0"
  source: https://agentskills.io
---

# Skills Quality Auditor

Audits a directory of Agent Skills against the official agentskills.io
documentation. Produces a graded report with concrete issues and
recommendations per skill.

## When to use

Trigger this skill when the user wants any of:

- Due diligence on a batch of skills (e.g. post-hackathon, pre-merge to a shared repo)
- Quality scoring or ranking of skills against the official spec
- Spotting weak skill descriptions, oversized SKILL.md files, generic LLM-fluff content
- Validation that SKILL.md frontmatter follows the spec rules (name pattern, description length, etc.)
- A second pass on someone else's SKILL.md before publishing it

## What it produces

Two artifacts for each run:

- `audit_report.md` — human-readable, ranked by quality with per-skill detail
- `audit_report.json` — same data, structured for downstream tooling

Each skill gets an A/B/C/D/F grade and a 0–10 weighted score.

## Procedure

1. Confirm the target directory with the user. The auditor scans recursively for any folder containing a `SKILL.md`.
2. Run the audit:

   ```bash
   python scripts/skill_auditor.py <target-dir> \
       --out-json <out>.json \
       --out-md <out>.md
   ```

3. Read the top-of-report summary back to the user (grade distribution, top 5, bottom 5).
4. Surface the lowest-graded skill's top 3 issues so the user can decide where to start fixing.
5. If the user is preparing for the second-stage hooks gap analysis, mention that `audit_report.json` is the input that stage consumes.

## Example output

```
Audited 5 skills. Top 5:
  A  9.2  pdf-form-filling
  B  8.3  tool-call-audit-logger
  B  7.6  secrets-redactor
  B  7.2  prod-database-migrator
  D  5.0  helper-skill
```

## The 10 quality variables (for transparency)

The auditor scores each skill across 10 variables drawn from the agentskills.io
spec, best-practices guide, and description-optimization guide:

1. Name validity (spec)
2. Description validity (spec, 1024-char cap)
3. Description triggering quality (imperative phrasing, explicit when-to-use)
4. Progressive disclosure (500-line / 5000-token recommendation)
5. Specificity & concrete content (penalises "follow best practices" fluff)
6. Best-practice structure (Gotchas, Templates, Checklists, Validation loops)
7. Script bundling discipline
8. Compatibility metadata
9. License metadata
10. Calibration (defaults vs menus, procedures over declarations)

Weights total 100 so the weighted score is on a 0–10 scale.

## Gotchas

- The auditor is **rule-based**, not an LLM. It catches structural and pattern issues fast and deterministically, but won't detect a Gotchas section whose content is factually wrong. Flag this to the user when relevant.
- Token estimates use a rough ~4 chars/token rule. For exact validation, point the user at the agentskills `skills-ref` CLI.
- The auditor doesn't fix anything — it surfaces issues. Use the recommendations field to guide the user toward fixes.
- If the target directory has no `SKILL.md` files, the script errors out with a clear message; don't retry, ask the user to confirm the path.

## Output handoff

After the audit:

- Top-quartile skills (grade A) → ready to publish, no action.
- Mid skills (B/C) → walk the user through the per-skill issues; small edits usually move them up a grade.
- Bottom skills (D/F) → recommend a rewrite from scratch using the description-optimization guide.
- The JSON output is the input for `hooks-gap-analyzer` — mention this if hooks are on the user's mind.

## Sources

- Specification: https://agentskills.io/specification
- Best practices: https://agentskills.io/skill-creation/best-practices
- Optimizing descriptions: https://agentskills.io/skill-creation/optimizing-descriptions
