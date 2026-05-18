"""
Existing Hooks Detector and Quality Grader
==========================================

Scans each skill folder for existing hook code (Python or TypeScript/JS) and
grades its quality against criteria from:
    https://code.claude.com/docs/en/agent-sdk/hooks

This module is consumed by hook_identifier.py to split the gap-analysis
output into three buckets:

    1. Skills with hooks already   -> quality-graded
    2. Skills that need hooks      -> the existing gap analysis
    3. Skills fine without hooks   -> listed but not noisy

Detection strategy: cast a wide net (the team didn't standardise yet).
We look at filenames, directory names, code imports, and SKILL.md frontmatter.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------------------
# Documented hook event names (verbatim from the agent SDK hooks page)
# Anything outside this set is an invented/invalid event name.
# ---------------------------------------------------------------------------

VALID_HOOK_EVENTS = {
    "PreToolUse", "PostToolUse", "PostToolUseFailure",
    "UserPromptSubmit", "Stop",
    "SubagentStart", "SubagentStop",
    "PreCompact", "PermissionRequest", "Notification",
    "SessionStart", "SessionEnd",
    "Setup", "TeammateIdle", "TaskCompleted",
    "ConfigChange", "WorktreeCreate", "WorktreeRemove",
}

# Filename signals — anything matching these is a candidate hook file
HOOK_FILENAME_PATTERNS = [
    re.compile(r"^hooks?\.(py|ts|js|mjs|cjs)$", re.IGNORECASE),
    re.compile(r"^.+_hooks?\.(py|ts|js|mjs|cjs)$", re.IGNORECASE),
    re.compile(r"^hook_.+\.(py|ts|js|mjs|cjs)$", re.IGNORECASE),
]

# Directory signals
HOOK_DIRNAMES = {"hooks", ".claude"}

# Code-content signals (presence == probably a hook file)
HOOK_CODE_SIGNALS = [
    "claude_agent_sdk",          # Python SDK
    "@anthropic-ai/claude-agent-sdk",  # TS SDK
    "HookMatcher",
    "HookCallback",
    "hookSpecificOutput",
    "permissionDecision",
    'hooks:',                    # config object
    'hooks={',                   # Python kwarg
    'hooks: [',                  # TS array
]


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class HookFile:
    path: str
    language: str               # "python" / "typescript" / "javascript" / "unknown"
    detected_events: list[str]  # which hook events appear in the file
    has_matcher: bool
    has_error_handling: bool
    has_proper_return: bool     # returns {} or hookSpecificOutput
    has_invalid_events: list[str]  # event names that aren't in VALID_HOOK_EVENTS
    has_async_flag: bool
    async_misuse: bool          # uses async but also tries to block/modify
    size_bytes: int


@dataclass
class HookScoreLine:
    variable: str
    score: float
    weight: float
    rationale: str
    issues: list[str] = field(default_factory=list)


@dataclass
class ExistingHooksReport:
    skill_name: str
    skill_path: str
    has_hooks: bool
    hook_files: list[HookFile]
    scores: list[HookScoreLine]
    weighted_total: float
    grade: str
    summary_issues: list[str]
    summary_recommendations: list[str]

    def to_dict(self) -> dict[str, Any]:
        out = asdict(self)
        return out


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

def _is_candidate_path(path: Path) -> bool:
    """Quick filename/dirname check before reading the file."""
    if path.is_dir():
        return False
    # filename match
    if any(p.match(path.name) for p in HOOK_FILENAME_PATTERNS):
        return True
    # inside a hooks/ or .claude/ directory
    if any(part.lower() in HOOK_DIRNAMES for part in path.parts):
        return True
    return False


# Strict signals — these require the file to actually IMPORT and USE the SDK,
# not merely mention SDK terms in strings or comments. A file that talks about
# hooks (e.g. an analyzer or documentation) won't trip these.
_IMPORT_PATTERNS = [
    # Python: `from claude_agent_sdk import ...` or `import claude_agent_sdk`
    re.compile(r"^\s*(from\s+claude_agent_sdk\s+import|import\s+claude_agent_sdk)",
               re.MULTILINE),
    # TypeScript: `from "@anthropic-ai/claude-agent-sdk"` or require(...)
    re.compile(r'''(from|require)\s*\(?\s*['"]@anthropic-ai/claude-agent-sdk['"]'''),
]

# A real hook callback has a recognisable signature. Documentation and
# analyzer files don't DEFINE the callback, they only mention or generate it.
_CALLBACK_DEF_PATTERNS = [
    # Python: async def my_hook(input_data, tool_use_id, context):
    re.compile(
        r"^\s*async\s+def\s+\w+\s*\(\s*\w*input[\w]*\s*,\s*\w*tool_use[\w]*\s*,\s*\w*context",
        re.MULTILINE,
    ),
    # TypeScript: HookCallback type annotation
    re.compile(r":\s*HookCallback\b"),
]


def _strip_strings_and_comments(text: str) -> str:
    """Remove triple-quoted strings and # comments so the import / callback
    regex doesn't match inside string literals (e.g. f-string templates that
    generate starter hook snippets in our own analyzer)."""
    # Drop triple-quoted strings (both ''' and """)
    out = re.sub(r"'''[\s\S]*?'''", "", text)
    out = re.sub(r'"""[\s\S]*?"""', "", out)
    # Drop single-line strings on import-looking lines (rare but possible)
    out = re.sub(r"#[^\n]*", "", out)
    return out


def _looks_like_hook_code(text: str) -> bool:
    """Confirm a candidate file actually defines a hook callback, rather than
    just mentioning SDK terms.

    Requires THREE things, all evaluated AFTER stripping string literals and
    comments (so f-string templates and docstrings don't false-positive):

      1. An SDK import (`from claude_agent_sdk import ...` or `import claude_agent_sdk`)
      2. A callback function defined with the SDK's signature OR a HookCallback type
      3. (Implicit) at least one registration site, checked by other patterns later

    This rules out analyzer-style false positives where SDK keywords appear
    only inside string data, catalogues, or generated-code templates."""
    code = _strip_strings_and_comments(text)
    has_import = any(p.search(code) for p in _IMPORT_PATTERNS)
    if not has_import:
        return False
    has_callback_def = any(p.search(code) for p in _CALLBACK_DEF_PATTERNS)
    return has_callback_def


def _detect_language(path: Path) -> str:
    ext = path.suffix.lower()
    return {
        ".py": "python",
        ".ts": "typescript",
        ".js": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
    }.get(ext, "unknown")


def _analyse_hook_file(path: Path, text: str) -> HookFile:
    # Find quoted event names
    quoted_events = set(re.findall(r'["\']([A-Z][A-Za-z]+)["\']', text))
    detected = [e for e in quoted_events if e in VALID_HOOK_EVENTS]
    invalid = []
    # Heuristic for invalid event names: things that look like an event name
    # (start with capital, used as a key) but aren't in the valid set.
    key_like = set(re.findall(r'["\']([A-Z][A-Za-z]+)["\']\s*:', text))
    for e in key_like:
        if e not in VALID_HOOK_EVENTS and re.match(r"^[A-Z][a-zA-Z]+[A-Z]", e):
            # Looks PascalCase-y, plausibly an attempt at a hook event
            invalid.append(e)

    has_matcher = bool(re.search(r"\bHookMatcher\b|\bmatcher\s*[:=]", text))
    has_error_handling = bool(re.search(r"\btry\b\s*:|\btry\s*{", text))
    has_proper_return = bool(
        re.search(r"return\s*\{\s*\}", text)
        or "hookSpecificOutput" in text
    )
    has_async_flag = bool(re.search(r'["\']async_?["\']\s*:\s*True|async\s*:\s*true', text))
    # Async misuse = uses async flag but also tries to block/deny/modify
    async_misuse = has_async_flag and (
        '"deny"' in text or "'deny'" in text
        or "updatedInput" in text or "permissionDecision" in text
    )

    return HookFile(
        path=str(path),
        language=_detect_language(path),
        detected_events=sorted(detected),
        has_matcher=has_matcher,
        has_error_handling=has_error_handling,
        has_proper_return=has_proper_return,
        has_invalid_events=sorted(set(invalid)),
        has_async_flag=has_async_flag,
        async_misuse=async_misuse,
        size_bytes=len(text),
    )


def find_hook_files(skill_dir: Path) -> list[HookFile]:
    out: list[HookFile] = []
    for path in skill_dir.rglob("*"):
        if not _is_candidate_path(path):
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            continue
        if not _looks_like_hook_code(text):
            continue
        out.append(_analyse_hook_file(path, text))
    return out


# ---------------------------------------------------------------------------
# Quality grading of existing hooks
# ---------------------------------------------------------------------------

def grade_event_correctness(files: list[HookFile]) -> HookScoreLine:
    issues: list[str] = []
    invalid_total = sum(len(f.has_invalid_events) for f in files)
    detected_total = sum(len(f.detected_events) for f in files)
    if not files:
        return HookScoreLine("Event correctness", 0, 20, "No hook files.", ["No hook files detected."])
    if invalid_total == 0 and detected_total > 0:
        return HookScoreLine("Event correctness", 10, 20,
                             "All event names match the documented SDK events.", [])
    if invalid_total > 0:
        offenders = sorted({e for f in files for e in f.has_invalid_events})
        issues.append(f"Found event names not in the documented SDK set: {offenders}. See agent SDK hooks doc for the canonical list.")
    if detected_total == 0:
        issues.append("No valid hook event names detected — file may not actually register a hook.")
    score = max(0.0, 10.0 - 3.0 * invalid_total - (5.0 if detected_total == 0 else 0))
    return HookScoreLine("Event correctness", score, 20,
                         "Per agent SDK hooks documentation event list.", issues)


def grade_return_shape(files: list[HookFile]) -> HookScoreLine:
    if not files:
        return HookScoreLine("Return shape correctness", 0, 20, "No hook files.", [])
    proper = sum(1 for f in files if f.has_proper_return)
    if proper == len(files):
        return HookScoreLine("Return shape correctness", 10, 20,
                             "All hook files have a recognisable return shape.", [])
    issues = [f"{len(files) - proper} hook file(s) lack `return {{}}` or `hookSpecificOutput`. Per SDK, callbacks must return one of these."]
    score = 10 * (proper / len(files))
    return HookScoreLine("Return shape correctness", score, 20,
                         "Per agent SDK callback output contract.", issues)


def grade_matcher_discipline(files: list[HookFile]) -> HookScoreLine:
    if not files:
        return HookScoreLine("Matcher discipline", 0, 15, "No hook files.", [])
    with_matcher = sum(1 for f in files if f.has_matcher)
    # If no file uses matchers, hooks may be firing on every event — flag it.
    if with_matcher == 0:
        return HookScoreLine("Matcher discipline", 3, 15,
                             "No matchers detected — hooks may fire too broadly.",
                             ["No HookMatcher / matcher field used. SDK docs recommend matchers to target specific tools."])
    score = 6 + 4 * (with_matcher / len(files))
    return HookScoreLine("Matcher discipline", round(score, 1), 15,
                         f"{with_matcher}/{len(files)} hook file(s) use matchers.", [])


def grade_error_handling(files: list[HookFile]) -> HookScoreLine:
    if not files:
        return HookScoreLine("Error handling", 0, 25, "No hook files.", [])
    with_try = sum(1 for f in files if f.has_error_handling)
    if with_try == len(files):
        return HookScoreLine("Error handling", 10, 25,
                             "All hook files include try/except guarding.", [])
    issues = [
        f"{len(files) - with_try} hook file(s) lack try/except. "
        "Per SDK docs: unhandled exceptions in a hook interrupt the agent."
    ]
    score = 10 * (with_try / len(files))
    return HookScoreLine("Error handling", score, 25,
                         "Per explicit warning in agent SDK hooks doc.", issues)


def grade_async_correctness(files: list[HookFile]) -> HookScoreLine:
    if not files:
        return HookScoreLine("Async-output correctness", 0, 20, "No hook files.", [])
    misuse_files = [f for f in files if f.async_misuse]
    if not misuse_files:
        # Either no async used at all, or async used correctly
        any_async = any(f.has_async_flag for f in files)
        rationale = "Async flag used correctly (no block/modify combined with async)." if any_async else "No async output used; not applicable."
        return HookScoreLine("Async-output correctness", 10, 20, rationale, [])
    issues = [
        f"{len(misuse_files)} hook file(s) combine an async flag with deny / "
        "updatedInput / permissionDecision. Per SDK docs, async hooks cannot "
        "block, modify, or inject context — the agent has already moved on."
    ]
    score = 10 - 4 * len(misuse_files)
    return HookScoreLine("Async-output correctness", max(0.0, score), 20,
                         "Per agent SDK 'Asynchronous output' section.", issues)


# ---------------------------------------------------------------------------
# Top-level analysis per skill
# ---------------------------------------------------------------------------

def analyse_existing_hooks(skill_dir: Path, skill_name: str) -> ExistingHooksReport:
    files = find_hook_files(skill_dir)
    if not files:
        return ExistingHooksReport(
            skill_name=skill_name,
            skill_path=str(skill_dir),
            has_hooks=False,
            hook_files=[],
            scores=[],
            weighted_total=0.0,
            grade="N/A",
            summary_issues=[],
            summary_recommendations=[],
        )

    scores = [
        grade_event_correctness(files),
        grade_return_shape(files),
        grade_matcher_discipline(files),
        grade_error_handling(files),
        grade_async_correctness(files),
    ]
    total_weight = sum(s.weight for s in scores)
    weighted = sum(s.score * s.weight for s in scores) / total_weight
    grade = (
        "A" if weighted >= 8.5
        else "B" if weighted >= 7.0
        else "C" if weighted >= 5.5
        else "D" if weighted >= 4.0
        else "F"
    )

    all_issues = [iss for s in scores for iss in s.issues]
    recs: list[str] = []
    score_map = {s.variable: s.score for s in scores}
    if score_map.get("Event correctness", 10) < 7:
        recs.append("Check event names against the agent SDK hooks reference — fix any that don't match.")
    if score_map.get("Return shape correctness", 10) < 7:
        recs.append("Make every callback return `{}` or a `hookSpecificOutput` dict; the SDK contract requires it.")
    if score_map.get("Matcher discipline", 10) < 7:
        recs.append("Add HookMatcher with a matcher pattern (e.g. `Bash|Write`) to scope hooks to specific tools.")
    if score_map.get("Error handling", 10) < 7:
        recs.append("Wrap external calls (webhooks, file IO) in try/except — unhandled exceptions interrupt the agent.")
    if score_map.get("Async-output correctness", 10) < 7:
        recs.append("Remove deny/updatedInput from async hooks, or remove the async flag — they're mutually exclusive.")

    return ExistingHooksReport(
        skill_name=skill_name,
        skill_path=str(skill_dir),
        has_hooks=True,
        hook_files=files,
        scores=scores,
        weighted_total=round(weighted, 2),
        grade=grade,
        summary_issues=all_issues,
        summary_recommendations=recs,
    )
