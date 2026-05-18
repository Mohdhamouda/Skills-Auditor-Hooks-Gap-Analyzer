"""
Hook Candidate Identifier
=========================

Reads the JSON output of skill_auditor.py and, for each skill that meets a
minimum quality bar, identifies which Claude Code hook events the skill is
a natural candidate for.

Source of truth for hook events and semantics:
    https://code.claude.com/docs/en/agent-sdk/hooks

The mapping uses signals from the skill itself (description, body content,
presence of scripts, mentions of destructive operations, etc.) to score
candidate hooks. Output includes:

    - Per-skill ranked list of candidate hook events
    - Rationale for each candidate
    - A starter Python snippet using claude_agent_sdk for the top candidate
    - Repo-level summary of where hooks would deliver most value

Usage:
    python hook_identifier.py audit_report.json [--out hook_candidates.md] \
        [--min-quality 6.0]
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Hook catalogue, derived verbatim from the agent SDK hooks documentation.
# Each entry includes: when it fires, typical use cases, and the keyword
# signals in a skill that suggest it's a candidate.
# ---------------------------------------------------------------------------

HOOK_CATALOGUE: list[dict[str, Any]] = [
    {
        "event": "PreToolUse",
        "fires_on": "A tool call is requested. Can block or modify the call.",
        "typical_uses": [
            "Block dangerous shell commands",
            "Redirect file paths into a sandbox",
            "Sanitize tool inputs",
            "Require auth before sensitive operations",
        ],
        "signals": [
            "validate", "sanitize", "approve", "block", "deny",
            "destructive", "dangerous", "rm ", "delete", "drop ",
            "production", "prod-", "credential", "secret", ".env",
            "before", "pre-check", "guardrail",
        ],
        "matcher_hint": "Bash|Write|Edit",
    },
    {
        "event": "PostToolUse",
        "fires_on": "A tool call completed. Sees the result.",
        "typical_uses": [
            "Append result to an audit log",
            "Inject extra context after a tool call",
            "Push completion events to webhooks / Slack",
            "Track file changes for compliance",
        ],
        "signals": [
            "audit", "log", "log file", "log to", "compliance",
            "after", "post-", "record", "track changes", "history",
            "notify", "webhook", "report after",
        ],
        "matcher_hint": "Write|Edit|Bash",
    },
    {
        "event": "PostToolUseFailure",
        "fires_on": "A tool call failed.",
        "typical_uses": [
            "Capture and triage failures",
            "Auto-retry with adjusted inputs",
            "Surface errors to incident channels",
        ],
        "signals": [
            "failure", "error", "retry", "rollback", "incident",
            "recovery", "fail-safe", "exception",
        ],
        "matcher_hint": "",
    },
    {
        "event": "UserPromptSubmit",
        "fires_on": "User submits a prompt.",
        "typical_uses": [
            "Inject project-specific context into every prompt",
            "PII scrub or redact incoming prompts",
            "Route prompts to different sub-agents",
        ],
        "signals": [
            "every prompt", "always inject", "system prompt", "preamble",
            "context injection", "redact", "pii", "personal information",
            "routing",
        ],
        "matcher_hint": "",
    },
    {
        "event": "Stop",
        "fires_on": "Agent execution stops.",
        "typical_uses": [
            "Persist session state",
            "Run final validation against the artifact produced",
            "Generate a 'work done' summary",
        ],
        "signals": [
            "final", "wrap up", "summary", "checkpoint", "persist",
            "session state", "save state", "end of session",
        ],
        "matcher_hint": "",
    },
    {
        "event": "SubagentStart",
        "fires_on": "A subagent is initialised.",
        "typical_uses": [
            "Track parallel task spawning",
            "Tag subagents with a workflow id for tracing",
        ],
        "signals": [
            "subagent", "parallel", "spawn", "delegate", "fan out", "orchestrate",
        ],
        "matcher_hint": "",
    },
    {
        "event": "SubagentStop",
        "fires_on": "A subagent completes.",
        "typical_uses": [
            "Aggregate results from parallel work",
            "Roll up traces for an orchestration",
        ],
        "signals": [
            "aggregate", "merge results", "join", "consolidate",
            "subagent", "parallel", "rollup",
        ],
        "matcher_hint": "",
    },
    {
        "event": "PreCompact",
        "fires_on": "Conversation compaction is requested.",
        "typical_uses": [
            "Archive the full transcript before summarising",
            "Persist evidence trail for compliance",
        ],
        "signals": [
            "archive", "transcript", "long-running", "long session",
            "context budget", "summarise",
        ],
        "matcher_hint": "",
    },
    {
        "event": "PermissionRequest",
        "fires_on": "A permission dialog would be shown.",
        "typical_uses": [
            "Custom permission policy (e.g., role-based approval)",
            "Auto-approve under specific conditions",
        ],
        "signals": [
            "permission", "approval", "role-based", "rbac", "policy",
            "auto-approve", "auto approve",
        ],
        "matcher_hint": "",
    },
    {
        "event": "Notification",
        "fires_on": "Agent emits a status notification.",
        "typical_uses": [
            "Forward agent status to Slack / PagerDuty",
            "Centralised observability",
        ],
        "signals": [
            "slack", "pagerduty", "alert", "notify", "channel",
            "ops team", "observability",
        ],
        "matcher_hint": "",
    },
    {
        "event": "SessionStart (TS only)",
        "fires_on": "Session initialises. TypeScript SDK only.",
        "typical_uses": [
            "Initialise logging, telemetry, fetch user config",
        ],
        "signals": [
            "session start", "initialise", "bootstrap", "load config",
            "telemetry",
        ],
        "matcher_hint": "",
        "ts_only": True,
    },
    {
        "event": "SessionEnd (TS only)",
        "fires_on": "Session terminates. TypeScript SDK only.",
        "typical_uses": [
            "Clean up temporary resources, flush telemetry",
        ],
        "signals": [
            "cleanup", "tear down", "flush", "session end",
        ],
        "matcher_hint": "",
        "ts_only": True,
    },
]


# ---------------------------------------------------------------------------
# Candidate scoring
# ---------------------------------------------------------------------------

@dataclass
class HookCandidate:
    event: str
    score: float
    rationale: str
    matched_signals: list[str]
    matcher_hint: str


# Import the existing-hooks detector. Use a relative import-friendly approach
# so the file still runs as `python hook_identifier/hook_identifier.py`.
import importlib.util as _ilu
_eh_path = Path(__file__).parent / "existing_hooks.py"
_spec = _ilu.spec_from_file_location("existing_hooks", _eh_path)
_eh = _ilu.module_from_spec(_spec)
sys.modules["existing_hooks"] = _eh   # required so @dataclass can resolve the module
_spec.loader.exec_module(_eh)  # type: ignore
analyse_existing_hooks = _eh.analyse_existing_hooks
ExistingHooksReport = _eh.ExistingHooksReport


@dataclass
class SkillHookReport:
    skill_name: str
    skill_path: str
    audit_score: float
    audit_grade: str
    eligible: bool                 # passed the min-quality bar
    candidates: list[HookCandidate]
    starter_snippet: str | None
    # NEW: existing hooks analysis
    existing_hooks: dict[str, Any] | None = None    # serialised ExistingHooksReport
    hook_status: str = "no_hooks"                   # has_hooks | needs_hooks | fine_without
    notes: list[str] = field(default_factory=list)


def _gather_text(audit: dict[str, Any]) -> str:
    """Collect a searchable corpus from an audit record."""
    parts: list[str] = []
    if audit.get("description"):
        parts.append(audit["description"])
    if audit.get("skill_name"):
        parts.append(audit["skill_name"])
    # We don't have body text in the audit JSON by design (it would be huge),
    # but we do have the path — so try to read SKILL.md again for matching.
    skill_md = Path(audit["skill_path"]) / "SKILL.md"
    if skill_md.exists():
        try:
            parts.append(skill_md.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            pass
    return "\n".join(parts).lower()


def score_hook_for_skill(audit: dict[str, Any], corpus: str) -> list[HookCandidate]:
    candidates: list[HookCandidate] = []
    for entry in HOOK_CATALOGUE:
        matched = [sig for sig in entry["signals"] if sig in corpus]
        if not matched:
            continue
        # Base score: signal count, weighted so common single-keyword matches
        # don't dominate; rare specific phrases (multi-word) score higher.
        base = sum(2.0 if " " in s else 1.0 for s in matched)
        # Cap and normalise to 0-10
        score = min(10.0, base * 1.5)
        # Boost: certain hook events are extra valuable for high-quality skills
        if entry["event"] == "PreToolUse" and any(
            kw in corpus for kw in ["dangerous", "production", "destructive", ".env", "secret"]
        ):
            score = min(10.0, score + 2)
        if entry["event"] == "PostToolUse" and "audit" in corpus:
            score = min(10.0, score + 1)
        rationale = (
            f"Skill content shows {len(matched)} signal(s) aligned with "
            f"'{entry['event']}' use cases. Triggers: {matched[:5]}"
        )
        candidates.append(HookCandidate(
            event=entry["event"],
            score=round(score, 2),
            rationale=rationale,
            matched_signals=matched,
            matcher_hint=entry["matcher_hint"],
        ))
    candidates.sort(key=lambda c: c.score, reverse=True)
    return candidates


def generate_starter_snippet(skill_name: str, top: HookCandidate) -> str:
    event = top.event.split(" ")[0]  # strip "(TS only)" if present
    matcher = top.matcher_hint or ""
    matcher_arg = f'matcher="{matcher}", ' if matcher else ""
    return f'''"""Starter hook for skill: {skill_name}
Top candidate: {event} (score {top.score})
Rationale: {top.rationale}
"""
from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    HookMatcher,
)


async def {skill_name.replace("-", "_")}_hook(input_data, tool_use_id, context):
    # TODO: implement the policy this skill describes.
    # Inputs you'll likely use:
    #   - input_data["tool_name"]
    #   - input_data["tool_input"]
    # Return {{}} to allow, or set hookSpecificOutput.permissionDecision
    # to "deny" / "ask" / "allow" with a reason.
    return {{}}


options = ClaudeAgentOptions(
    hooks={{
        "{event}": [HookMatcher({matcher_arg}hooks=[{skill_name.replace("-", "_")}_hook])],
    }},
)
'''


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def build_report(audits: list[dict[str, Any]], min_quality: float) -> list[SkillHookReport]:
    out: list[SkillHookReport] = []
    for a in audits:
        eligible = a.get("weighted_total", 0) >= min_quality
        corpus = _gather_text(a)
        candidates = score_hook_for_skill(a, corpus) if eligible else []
        snippet = (
            generate_starter_snippet(a.get("skill_name") or Path(a["skill_path"]).name, candidates[0])
            if eligible and candidates else None
        )

        # NEW: check whether the skill already has hooks bundled
        skill_dir = Path(a["skill_path"])
        skill_name = a.get("skill_name") or skill_dir.name
        existing = analyse_existing_hooks(skill_dir, skill_name)

        # Bucket assignment
        if existing.has_hooks:
            hook_status = "has_hooks"
        elif candidates:
            hook_status = "needs_hooks"
        else:
            hook_status = "fine_without"

        notes: list[str] = []
        if not eligible:
            notes.append(
                f"Skipped gap analysis: audit score {a.get('weighted_total')} < min quality {min_quality}. "
                f"Fix the audit issues first."
            )
        elif not candidates and not existing.has_hooks:
            notes.append("No clear hook signals found. Skill may be purely declarative; no hook candidates.")
        out.append(SkillHookReport(
            skill_name=skill_name,
            skill_path=a["skill_path"],
            audit_score=a.get("weighted_total", 0),
            audit_grade=a.get("grade", "?"),
            eligible=eligible,
            candidates=candidates,
            starter_snippet=snippet,
            existing_hooks=existing.to_dict() if existing.has_hooks else None,
            hook_status=hook_status,
            notes=notes,
        ))
    return out


def render_markdown(reports: list[SkillHookReport], min_quality: float) -> str:
    L: list[str] = []
    L.append("# Hooks Gap Analysis Report\n")
    L.append(
        f"_Generated from audit data. Skills below quality threshold "
        f"`{min_quality}` are skipped for gap analysis — they must pass quality due diligence first._\n"
    )

    has_hooks  = [r for r in reports if r.hook_status == "has_hooks"]
    needs_hooks = [r for r in reports if r.hook_status == "needs_hooks"]
    fine_without = [r for r in reports if r.hook_status == "fine_without"]

    L.append(f"**Total skills analysed:** {len(reports)}  ")
    L.append(f"**Skills with hooks already:** {len(has_hooks)}  ")
    L.append(f"**Skills that should add hooks:** {len(needs_hooks)}  ")
    L.append(f"**Skills fine without hooks:** {len(fine_without)}\n")

    # ----------- Bucket 1: skills with existing hooks (quality-graded) -----
    L.append("\n## 1. Skills with existing hooks — quality graded\n")
    if not has_hooks:
        L.append("_None detected. Nobody bundled hooks in their skill folder._\n")
    else:
        L.append("| Skill | Audit grade | Hooks grade | Hooks score | # hook files | Top issue |")
        L.append("|-------|-------------|-------------|-------------|--------------|-----------|")
        for r in sorted(has_hooks, key=lambda x: -(x.existing_hooks or {}).get("weighted_total", 0)):
            eh = r.existing_hooks or {}
            top_issue = next(iter(eh.get("summary_issues", [])), "—")
            top_issue = top_issue[:80] + ("…" if len(top_issue) > 80 else "")
            L.append(f"| `{r.skill_name}` | {r.audit_grade} | **{eh.get('grade', '?')}** | "
                     f"{eh.get('weighted_total', 0)} | {len(eh.get('hook_files', []))} | {top_issue} |")
        L.append("\n### Hook quality detail per skill\n")
        for r in sorted(has_hooks, key=lambda x: -(x.existing_hooks or {}).get("weighted_total", 0)):
            eh = r.existing_hooks or {}
            L.append(f"#### `{r.skill_name}` — hooks grade {eh.get('grade')} ({eh.get('weighted_total')}/10)\n")
            files = eh.get("hook_files", [])
            L.append(f"_Hook files: {len(files)} | Languages: {sorted({f['language'] for f in files})}_\n")
            L.append("\n**Hook quality scores:**\n")
            L.append("| Variable | Score | Weight | Rationale |")
            L.append("|----------|-------|--------|-----------|")
            for s in eh.get("scores", []):
                L.append(f"| {s['variable']} | {s['score']:.1f} | {s['weight']} | {s['rationale']} |")
            if eh.get("summary_issues"):
                L.append("\n**Issues:**\n")
                for iss in eh["summary_issues"]:
                    L.append(f"- {iss}")
            if eh.get("summary_recommendations"):
                L.append("\n**Recommendations:**\n")
                for rec in eh["summary_recommendations"]:
                    L.append(f"- {rec}")
            L.append("\n---\n")

    # ----------- Bucket 2: skills that need hooks (gap analysis) -----------
    L.append("\n## 2. Skills that should add hooks — gap analysis\n")
    if not needs_hooks:
        L.append("_No gaps detected._\n")
    else:
        # Repo-wide tally
        event_tally: dict[str, int] = {}
        for r in needs_hooks:
            for c in r.candidates:
                event_tally[c.event] = event_tally.get(c.event, 0) + 1
        L.append("### Hook events ranked by repo-wide demand\n")
        L.append("| Hook event | Skills suggesting it |")
        L.append("|------------|----------------------|")
        for ev, n in sorted(event_tally.items(), key=lambda kv: kv[1], reverse=True):
            L.append(f"| `{ev}` | {n} |")

        L.append("\n### Per-skill hook candidates\n")
        for r in sorted(needs_hooks, key=lambda x: -x.audit_score):
            L.append(f"#### `{r.skill_name}` — audit {r.audit_grade} ({r.audit_score}/10)\n")
            L.append("| Rank | Hook event | Score | Matcher hint | Rationale |")
            L.append("|------|------------|-------|--------------|-----------|")
            for i, c in enumerate(r.candidates[:5], 1):
                L.append(f"| {i} | `{c.event}` | {c.score} | `{c.matcher_hint or '—'}` | {c.rationale} |")
            if r.starter_snippet:
                L.append("\n**Starter snippet (top candidate):**\n")
                L.append("```python")
                L.append(r.starter_snippet.rstrip())
                L.append("```\n")
            L.append("")

    # ----------- Bucket 3: skills fine without hooks -----------------------
    L.append("\n## 3. Skills fine without hooks\n")
    if not fine_without:
        L.append("_None._\n")
    else:
        L.append("_These skills are pure procedural guidance — no signals suggest hooks would help._\n")
        for r in sorted(fine_without, key=lambda x: x.skill_name):
            note = r.notes[0] if r.notes else ""
            L.append(f"- `{r.skill_name}` ({r.audit_grade}, {r.audit_score}/10) {('— ' + note) if note else ''}")

    return "\n".join(L)


def main() -> int:
    p = argparse.ArgumentParser(description="Identify hook candidates from a skill audit.")
    p.add_argument("audit_json", help="Path to audit_report.json from skill_auditor.py")
    p.add_argument("--out-md", default="hook_candidates.md")
    p.add_argument("--out-json", default="hook_candidates.json")
    p.add_argument("--min-quality", type=float, default=6.0,
                   help="Minimum weighted audit score required to be considered for hooks.")
    pdf_group = p.add_mutually_exclusive_group()
    pdf_group.add_argument("--pdf", dest="pdf", action="store_true", default=None,
                            help="Also emit a PDF next to the markdown report (overrides config).")
    pdf_group.add_argument("--no-pdf", dest="pdf", action="store_false",
                            help="Do not emit a PDF even if config.json enables it.")
    args = p.parse_args()

    audits = json.loads(Path(args.audit_json).read_text(encoding="utf-8"))
    if not isinstance(audits, list):
        print("audit_json must be a list of audit records.", file=sys.stderr)
        return 1

    reports = build_report(audits, args.min_quality)

    Path(args.out_md).write_text(render_markdown(reports, args.min_quality), encoding="utf-8")
    # JSON serialisation
    json_payload = []
    for r in reports:
        json_payload.append({
            "skill_name": r.skill_name,
            "skill_path": r.skill_path,
            "audit_score": r.audit_score,
            "audit_grade": r.audit_grade,
            "eligible": r.eligible,
            "hook_status": r.hook_status,
            "existing_hooks": r.existing_hooks,
            "candidates": [c.__dict__ for c in r.candidates],
            "starter_snippet": r.starter_snippet,
            "notes": r.notes,
        })
    Path(args.out_json).write_text(json.dumps(json_payload, indent=2), encoding="utf-8")

    print(f"Wrote MD   -> {args.out_md}", file=sys.stderr)
    print(f"Wrote JSON -> {args.out_json}", file=sys.stderr)

    # Optional PDF emission — same resolution logic as the auditor
    try:
        import importlib.util as _ilu
        here = Path(__file__).resolve().parent
        for candidate in [here, here.parent]:
            mod_path = candidate / "pdf_export.py"
            if mod_path.exists():
                _spec = _ilu.spec_from_file_location("pdf_export", mod_path)
                _pe = _ilu.module_from_spec(_spec)
                sys.modules["pdf_export"] = _pe
                _spec.loader.exec_module(_pe)  # type: ignore
                _pe.maybe_emit_pdf(args.out_md, cli_pdf=args.pdf)
                break
    except Exception as e:
        print(f"[hook_identifier] PDF helper unavailable: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
