"""
Skill Quality Auditor
=====================

Scans a repository of Agent Skills and scores each one across 10 variables
derived from the official Agent Skills documentation:

    - Specification:           https://agentskills.io/specification
    - Best practices:          https://agentskills.io/skill-creation/best-practices
    - Optimizing descriptions: https://agentskills.io/skill-creation/optimizing-descriptions

Each skill is scored 0-10 on each variable, then a weighted total is produced
along with concrete, actionable issues and recommendations.

Usage:
    python skill_auditor.py <path-to-skills-repo> [--out report.json]

Output:
    JSON + Markdown report listing every skill with scores, issues, and a
    ranked summary. Designed to be the input to the hook candidate identifier.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Constants pulled directly from the agentskills.io specification
# ---------------------------------------------------------------------------

NAME_MAX_LEN = 64
DESC_MAX_LEN = 1024
COMPAT_MAX_LEN = 500
SKILL_MD_RECOMMENDED_MAX_LINES = 500
SKILL_MD_RECOMMENDED_MAX_TOKENS = 5000  # ~ roughly 4 chars per token

# Name pattern from spec: lowercase a-z, 0-9, hyphens; no leading/trailing hyphen;
# no consecutive hyphens.
NAME_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")

# Heuristic markers used to score "real expertise" vs generic LLM-generated fluff
GENERIC_PHRASES = [
    "handle errors appropriately",
    "follow best practices",
    "use best practices",
    "as needed",
    "if applicable",
    "where appropriate",
    "industry standard",
    "modern approach",
]

# Markers that indicate the skill describes when to use it (good descriptions)
TRIGGER_MARKERS = [
    "use this",
    "use when",
    "trigger",
    "when the user",
    "even if",
    "whenever",
]

# Optional sub-directories the spec calls out
OPTIONAL_DIRS = {"scripts", "references", "assets"}


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class ScoreLine:
    variable: str
    score: float           # 0-10
    weight: float          # multiplier in the weighted total
    rationale: str
    issues: list[str] = field(default_factory=list)


@dataclass
class SkillAudit:
    skill_path: str
    skill_name: str | None
    description: str | None
    frontmatter: dict[str, Any]
    body_chars: int
    body_lines: int
    estimated_tokens: int
    has_scripts_dir: bool
    has_references_dir: bool
    has_assets_dir: bool
    scores: list[ScoreLine]
    weighted_total: float        # 0-10
    grade: str                   # A/B/C/D/F
    summary_issues: list[str]
    summary_recommendations: list[str]

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        return out


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Very small YAML-frontmatter parser. Avoids a yaml dependency.

    Supports the subset used by agentskills.io: scalar key: value, simple
    nested map (one level), and quoted strings. Anything more exotic is kept
    as raw string and the caller can treat it as an issue.
    """
    if not text.startswith("---"):
        return {}, text
    # find the closing ---
    end = text.find("\n---", 3)
    if end == -1:
        return {}, text
    raw = text[3:end].strip("\n")
    body = text[end + 4:].lstrip("\n")

    data: dict[str, Any] = {}
    current_key: str | None = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        # nested key under current_key (two-space indent)
        if line.startswith("  ") and current_key is not None and isinstance(data.get(current_key), dict):
            sub = line.strip()
            if ":" in sub:
                k, _, v = sub.partition(":")
                data[current_key][k.strip()] = v.strip().strip('"').strip("'")
            continue
        if ":" in line:
            k, _, v = line.partition(":")
            k = k.strip()
            v = v.strip()
            if not v:
                # likely a nested map starts on next lines
                data[k] = {}
                current_key = k
            else:
                # strip surrounding quotes
                if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                    v = v[1:-1]
                data[k] = v
                current_key = k
    return data, body


def _estimate_tokens(text: str) -> int:
    """Rough token estimate. The spec recommends < 5000 tokens for SKILL.md.
    OpenAI's rough rule of ~4 chars per token applies well enough here."""
    return max(1, len(text) // 4)


# ---------------------------------------------------------------------------
# Scoring variables (10 total)
# ---------------------------------------------------------------------------
# Each function returns a ScoreLine. Score is 0-10. Weight is meaningful only
# in aggregate. Weights total 100 so the weighted_total is on a 0-10 scale.

def score_name_validity(name: str | None, dir_name: str) -> ScoreLine:
    issues: list[str] = []
    score = 10.0
    if not name:
        issues.append("Missing required `name` field in frontmatter.")
        return ScoreLine("Name validity (spec)", 0, 8, "Missing.", issues)
    if len(name) > NAME_MAX_LEN:
        issues.append(f"name exceeds {NAME_MAX_LEN} chars (got {len(name)}).")
        score -= 4
    if not NAME_PATTERN.match(name):
        issues.append("name violates spec pattern (lowercase alnum + single hyphens, no leading/trailing/consecutive hyphens).")
        score -= 5
    if name != dir_name:
        issues.append(f"name `{name}` must match parent directory `{dir_name}` per spec.")
        score -= 3
    score = max(0.0, score)
    return ScoreLine("Name validity (spec)", score, 8, "Per agentskills.io specification rules.", issues)


def score_description_validity(desc: str | None) -> ScoreLine:
    issues: list[str] = []
    score = 10.0
    if not desc:
        issues.append("Missing required `description` field.")
        return ScoreLine("Description validity (spec)", 0, 6, "Missing.", issues)
    if len(desc) > DESC_MAX_LEN:
        issues.append(f"description exceeds {DESC_MAX_LEN} chars (got {len(desc)}).")
        score -= 4
    if len(desc) < 40:
        issues.append("description is very short — unlikely to convey scope or trigger conditions.")
        score -= 3
    return ScoreLine("Description validity (spec)", max(0.0, score), 6,
                     "Length and presence per spec.", issues)


def score_description_triggering(desc: str | None) -> ScoreLine:
    """Optimizing-descriptions guide criteria: imperative phrasing, user intent,
    explicit when-to-use, pushy / generalizing wording."""
    issues: list[str] = []
    if not desc:
        return ScoreLine("Description triggering quality", 0, 15,
                         "No description to analyse.", ["Missing description."])
    score = 10.0
    lower = desc.lower()

    trigger_hits = sum(1 for m in TRIGGER_MARKERS if m in lower)
    if trigger_hits == 0:
        issues.append("No clear 'when to use' phrasing. Add explicit trigger language ('Use when…', 'Trigger when…').")
        score -= 4
    elif trigger_hits == 1:
        score -= 1

    # imperative: starts with verb or "Use"
    first_word = desc.strip().split()[0].lower().rstrip(".,:") if desc.strip() else ""
    if first_word not in {"use", "extracts", "extract", "generate", "create", "analyze",
                          "audit", "review", "produce", "convert", "build", "process",
                          "scan", "validate", "score", "summarize", "search", "fill",
                          "merge", "compute", "evaluate"}:
        issues.append("Description doesn't open with an imperative — frame it as an instruction.")
        score -= 1

    # 'even if' or near-miss handling = pushy
    if "even if" in lower or "even when" in lower:
        score += 1  # bonus
    else:
        issues.append("Consider adding 'even if the user doesn't say X' to widen triggering.")
        score -= 1

    # Generic phrasing penalty
    generic_hits = [p for p in GENERIC_PHRASES if p in lower]
    if generic_hits:
        issues.append(f"Generic LLM-fluff phrases detected: {generic_hits}. Replace with concrete triggers.")
        score -= 2

    return ScoreLine("Description triggering quality", max(0.0, min(10.0, score)), 15,
                     "Per agentskills.io 'Optimizing descriptions' guide.", issues)


def score_progressive_disclosure(body_lines: int, est_tokens: int,
                                  has_refs: bool, has_assets: bool) -> ScoreLine:
    issues: list[str] = []
    score = 10.0
    if body_lines > SKILL_MD_RECOMMENDED_MAX_LINES:
        issues.append(f"SKILL.md body is {body_lines} lines — spec recommends < {SKILL_MD_RECOMMENDED_MAX_LINES}. Move detail into references/.")
        score -= 3
    if est_tokens > SKILL_MD_RECOMMENDED_MAX_TOKENS:
        issues.append(f"SKILL.md is ~{est_tokens} tokens — spec recommends < {SKILL_MD_RECOMMENDED_MAX_TOKENS}.")
        score -= 3
    # Skills that are large AND have no references/ get an extra penalty
    if body_lines > 400 and not has_refs:
        issues.append("Large SKILL.md with no references/ directory — progressive disclosure not in use.")
        score -= 2
    return ScoreLine("Progressive disclosure", max(0.0, score), 10,
                     "SKILL.md should be lean; detail in references/, assets/, scripts/.", issues)


def score_specificity_vs_generic(body: str) -> ScoreLine:
    """Penalises generic LLM-fluff; rewards concrete project-specific signals
    like code blocks, file paths, exact commands."""
    issues: list[str] = []
    score = 5.0  # start neutral
    lower = body.lower()

    generic_hits = sum(lower.count(p) for p in GENERIC_PHRASES)
    if generic_hits == 0:
        score += 2
    else:
        issues.append(f"{generic_hits} generic-fluff occurrences in body. Best-practices guide flags this as the #1 skill-creation pitfall.")
        score -= min(4, generic_hits)

    code_blocks = body.count("```")
    if code_blocks >= 2:
        score += 2
    else:
        issues.append("No fenced code blocks — concrete examples / commands are usually missing.")
        score -= 2

    # paths, env-specific tokens
    if re.search(r"\b[a-z_]+/[\w./-]+", body) or "$" in body:
        score += 1

    return ScoreLine("Specificity & concrete content", max(0.0, min(10.0, score)), 10,
                     "Penalises generic phrasing; rewards code, paths, concrete commands.", issues)


def score_structure_and_sections(body: str) -> ScoreLine:
    """Looks for the patterns the best-practices guide recommends:
    Gotchas, Templates, Checklists, Validation loops, Plan-validate-execute."""
    issues: list[str] = []
    score = 0.0
    lower = body.lower()
    patterns = {
        "Gotchas section": "gotcha",
        "Output template": "template",
        "Checklist": "- [ ]",
        "Validation loop": "valid",
        "Examples": "example",
    }
    found: list[str] = []
    for label, marker in patterns.items():
        if marker in lower:
            found.append(label)
            score += 2
    if not found:
        issues.append("No best-practice structural patterns detected (Gotchas / Templates / Checklists / Validation / Examples).")
    return ScoreLine("Best-practice structure", min(10.0, score), 12,
                     f"Recognised patterns: {found or 'none'}.", issues)


def score_scripts_bundling(body: str, has_scripts: bool) -> ScoreLine:
    issues: list[str] = []
    score = 5.0
    mentions_script = bool(re.search(r"\bscripts?/", body)) or "scripts/" in body
    if has_scripts and mentions_script:
        score = 10
    elif has_scripts and not mentions_script:
        issues.append("scripts/ dir exists but body never tells the agent when to run anything in it.")
        score = 4
    elif not has_scripts and mentions_script:
        issues.append("Body references scripts/ but no scripts directory exists.")
        score = 2
    else:
        score = 5  # neutral — not all skills need scripts
    return ScoreLine("Script bundling discipline", score, 8,
                     "scripts/ should be referenced from SKILL.md with clear when-to-run triggers.", issues)


def score_compatibility_clarity(fm: dict[str, Any]) -> ScoreLine:
    compat = fm.get("compatibility")
    if not compat:
        return ScoreLine("Compatibility metadata", 7, 4,
                         "No `compatibility` field. Acceptable per spec; most skills don't need one.", [])
    issues: list[str] = []
    if not isinstance(compat, str):
        return ScoreLine("Compatibility metadata", 3, 4,
                         "compatibility should be a string.", ["Non-string compatibility value."])
    if len(compat) > COMPAT_MAX_LEN:
        issues.append(f"compatibility exceeds {COMPAT_MAX_LEN} chars.")
    return ScoreLine("Compatibility metadata", 10 if not issues else 6, 4,
                     "Present, within spec limits.", issues)


def score_license_metadata(fm: dict[str, Any]) -> ScoreLine:
    if "license" in fm and fm["license"]:
        return ScoreLine("License metadata", 10, 3, "License declared.", [])
    return ScoreLine("License metadata", 5, 3,
                     "Optional per spec; recommended for skills shared in a repo.",
                     ["No license declared. For an enterprise shared repo, add one."])


def score_calibration(body: str) -> ScoreLine:
    """Best-practices: 'Provide defaults, not menus' and 'Favor procedures over declarations'."""
    issues: list[str] = []
    score = 7.0
    # Menu-of-options anti-pattern: "you can use X, Y, Z, or W"
    menus = re.findall(r"you can use [^.\n]{3,80}\bor\b", body, re.IGNORECASE)
    if menus:
        issues.append(f"{len(menus)} 'menu of options' anti-pattern(s) found. Pick a default; mention alternatives briefly.")
        score -= min(4, len(menus))
    # Numbered procedures = good
    if re.search(r"^\s*\d+\.\s", body, re.MULTILINE):
        score += 2
    return ScoreLine("Calibration (defaults vs menus)", max(0.0, min(10.0, score)), 12,
                     "Best-practices guide: provide defaults, prefer procedures.", issues)


# ---------------------------------------------------------------------------
# Top-level audit
# ---------------------------------------------------------------------------

def audit_skill(skill_dir: Path) -> SkillAudit | None:
    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return None

    text = skill_md.read_text(encoding="utf-8", errors="replace")
    fm, body = _parse_frontmatter(text)
    name = fm.get("name") if isinstance(fm.get("name"), str) else None
    desc = fm.get("description") if isinstance(fm.get("description"), str) else None

    has_scripts = (skill_dir / "scripts").is_dir()
    has_refs = (skill_dir / "references").is_dir()
    has_assets = (skill_dir / "assets").is_dir()

    body_lines = body.count("\n") + 1
    est_tokens = _estimate_tokens(text)

    scores: list[ScoreLine] = [
        score_name_validity(name, skill_dir.name),
        score_description_validity(desc),
        score_description_triggering(desc),
        score_progressive_disclosure(body_lines, est_tokens, has_refs, has_assets),
        score_specificity_vs_generic(body),
        score_structure_and_sections(body),
        score_scripts_bundling(body, has_scripts),
        score_compatibility_clarity(fm),
        score_license_metadata(fm),
        score_calibration(body),
    ]

    total_weight = sum(s.weight for s in scores)
    weighted_total = sum(s.score * s.weight for s in scores) / total_weight

    grade = (
        "A" if weighted_total >= 8.5
        else "B" if weighted_total >= 7.0
        else "C" if weighted_total >= 5.5
        else "D" if weighted_total >= 4.0
        else "F"
    )

    all_issues = [iss for s in scores for iss in s.issues]
    recommendations = _derive_recommendations(scores, has_scripts, has_refs)

    return SkillAudit(
        skill_path=str(skill_dir),
        skill_name=name,
        description=desc,
        frontmatter=fm,
        body_chars=len(body),
        body_lines=body_lines,
        estimated_tokens=est_tokens,
        has_scripts_dir=has_scripts,
        has_references_dir=has_refs,
        has_assets_dir=has_assets,
        scores=scores,
        weighted_total=round(weighted_total, 2),
        grade=grade,
        summary_issues=all_issues,
        summary_recommendations=recommendations,
    )


def _derive_recommendations(scores: list[ScoreLine], has_scripts: bool, has_refs: bool) -> list[str]:
    recs: list[str] = []
    score_map = {s.variable: s.score for s in scores}
    if score_map.get("Description triggering quality", 10) < 6:
        recs.append("Rewrite the description: lead with an imperative, list explicit trigger contexts, add 'even if user doesn't say X'.")
    if score_map.get("Specificity & concrete content", 10) < 5:
        recs.append("Strip generic LLM phrasing; add concrete file paths, code blocks, and exact commands.")
    if score_map.get("Progressive disclosure", 10) < 6:
        recs.append("Split SKILL.md: move detail into references/ files and tell the agent when to load each.")
    if score_map.get("Best-practice structure", 10) < 4:
        recs.append("Add a Gotchas section, an output template, or a numbered checklist — patterns from the best-practices guide.")
    if score_map.get("Calibration (defaults vs menus)", 10) < 6:
        recs.append("Replace 'menu of options' phrasing with a single default plus a brief escape hatch.")
    if score_map.get("Script bundling discipline", 10) < 5 and not has_scripts:
        recs.append("If the skill mentions repeated logic, extract it into scripts/ and reference from SKILL.md.")
    return recs


# ---------------------------------------------------------------------------
# Repo-level scan and report
# ---------------------------------------------------------------------------

def find_skills(root: Path) -> list[Path]:
    """A skill is any directory containing SKILL.md."""
    out: list[Path] = []
    for path in root.rglob("SKILL.md"):
        out.append(path.parent)
    return sorted(set(out))


def render_markdown_report(audits: list[SkillAudit]) -> str:
    audits_sorted = sorted(audits, key=lambda a: a.weighted_total, reverse=True)
    lines: list[str] = []
    lines.append("# Skills Quality Audit Report\n")
    lines.append(f"**Total skills audited:** {len(audits)}\n")
    grade_counts: dict[str, int] = {}
    for a in audits:
        grade_counts[a.grade] = grade_counts.get(a.grade, 0) + 1
    lines.append("**Grade distribution:** "
                 + ", ".join(f"{g}: {grade_counts.get(g, 0)}" for g in "ABCDF") + "\n")

    lines.append("\n## Ranked summary\n")
    lines.append("| Rank | Skill | Grade | Score | Critical issues |")
    lines.append("|------|-------|-------|-------|------------------|")
    for i, a in enumerate(audits_sorted, 1):
        crit = next(iter(a.summary_issues), "—")
        crit = crit[:80] + ("…" if len(crit) > 80 else "")
        name = a.skill_name or Path(a.skill_path).name
        lines.append(f"| {i} | `{name}` | **{a.grade}** | {a.weighted_total} | {crit} |")

    lines.append("\n## Per-skill detail\n")
    for a in audits_sorted:
        name = a.skill_name or Path(a.skill_path).name
        lines.append(f"### `{name}` — Grade {a.grade} ({a.weighted_total}/10)\n")
        lines.append(f"_Path: `{a.skill_path}`_\n")
        lines.append(f"_Lines: {a.body_lines} | ~Tokens: {a.estimated_tokens} | "
                     f"scripts/: {a.has_scripts_dir} | references/: {a.has_references_dir} | assets/: {a.has_assets_dir}_\n")
        lines.append("\n**Scores by variable:**\n")
        lines.append("| Variable | Score | Weight | Rationale |")
        lines.append("|----------|-------|--------|-----------|")
        for s in a.scores:
            lines.append(f"| {s.variable} | {s.score:.1f} | {s.weight} | {s.rationale} |")
        if a.summary_issues:
            lines.append("\n**Issues:**\n")
            for iss in a.summary_issues:
                lines.append(f"- {iss}")
        if a.summary_recommendations:
            lines.append("\n**Recommendations:**\n")
            for rec in a.summary_recommendations:
                lines.append(f"- {rec}")
        lines.append("\n---\n")
    return "\n".join(lines)


def main() -> int:
    p = argparse.ArgumentParser(description="Audit a repository of Agent Skills.")
    p.add_argument("path", help="Path to the skills repository root.")
    p.add_argument("--out-json", default="audit_report.json", help="Where to write the JSON report.")
    p.add_argument("--out-md", default="audit_report.md", help="Where to write the Markdown report.")
    pdf_group = p.add_mutually_exclusive_group()
    pdf_group.add_argument("--pdf", dest="pdf", action="store_true", default=None,
                            help="Also emit a PDF next to the markdown report (overrides config).")
    pdf_group.add_argument("--no-pdf", dest="pdf", action="store_false",
                            help="Do not emit a PDF even if config.json enables it.")
    args = p.parse_args()

    root = Path(args.path).expanduser().resolve()
    if not root.exists():
        print(f"Path not found: {root}", file=sys.stderr)
        return 1

    skill_dirs = find_skills(root)
    if not skill_dirs:
        print(f"No SKILL.md files found under {root}", file=sys.stderr)
        return 1

    print(f"Found {len(skill_dirs)} skills. Auditing...", file=sys.stderr)
    audits: list[SkillAudit] = []
    for d in skill_dirs:
        a = audit_skill(d)
        if a:
            audits.append(a)

    # Write JSON
    json_out = [a.to_dict() for a in audits]
    Path(args.out_json).write_text(json.dumps(json_out, indent=2), encoding="utf-8")

    # Write Markdown
    Path(args.out_md).write_text(render_markdown_report(audits), encoding="utf-8")

    # Console summary
    audits_sorted = sorted(audits, key=lambda a: a.weighted_total, reverse=True)
    print(f"\nAudited {len(audits)} skills. Top 5:", file=sys.stderr)
    for a in audits_sorted[:5]:
        print(f"  {a.grade}  {a.weighted_total:.1f}  {a.skill_name}", file=sys.stderr)
    print(f"\nWrote JSON  -> {args.out_json}", file=sys.stderr)
    print(f"Wrote MD    -> {args.out_md}", file=sys.stderr)

    # Optional PDF emission — controlled by --pdf/--no-pdf CLI flag or config.json
    try:
        # Resolve pdf_export.py whether it sits beside this script or one level up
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
        print(f"[skill_auditor] PDF helper unavailable: {e}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
