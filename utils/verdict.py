"""Severity tags and deterministic verdict logic.

The bug detector and style reviewer tag every issue with a severity. Plain Python
then maps the highest severity to a verdict, so the verdict no longer depends on the
judge LLM's mood. This module is shared by agents/judge.py (production) and the
evaluation code, so both behave identically.

Verdict rule:
    REQUEST_CHANGES   at least one [CRITICAL] or [MAJOR] issue
    NEEDS_DISCUSSION  only [MINOR] issues (style issues alone never justify REQUEST_CHANGES)
    APPROVE           no issues, or only [NIT]s
"""

import re
import logging

logger = logging.getLogger(__name__)

APPROVE = "APPROVE"
REQUEST_CHANGES = "REQUEST_CHANGES"
NEEDS_DISCUSSION = "NEEDS_DISCUSSION"

_LEVEL = {"NIT": 0, "MINOR": 1, "MAJOR": 2, "CRITICAL": 3}
_NAME = {level: name for name, level in _LEVEL.items()}


# ── Prompt fragments (appended to the agents' system prompts) ───────

BUG_SEVERITY_GUIDE = """
Tag EVERY issue with exactly one severity tag at the start of its heading or line:
[CRITICAL] a security vulnerability, data loss, or a crash/failure in normal use
[MAJOR]    a logic bug, missing error handling that can break behaviour, a resource leak,
           or an unhandled edge case that produces wrong results
[MINOR]    a low-impact problem that does not change behaviour
[NIT]      trivial polish
Example of the format: "[MAJOR] Possible null dereference in load_user"
Only report issues you can point to in the diff. Do not pad the list with speculative points.
"""

STYLE_SEVERITY_GUIDE = """
Tag EVERY issue with exactly one severity tag at the start of its heading or line:
[MINOR] a real deviation from conventions that should be fixed (PEP 8, naming,
        missing type hints or docstrings, poor structure)
[NIT]   an optional preference or trivial polish
Style issues are never CRITICAL or MAJOR. Only report real deviations; if the code
already follows the conventions, say "No style issues found." and nothing else.
Example of the format: "[MINOR] Function name is not snake_case"
"""

JUDGE_SYSTEM_PROMPT = """You are a senior software engineer doing a final PR review.
You have received reports from 3 specialized agents:
1. Diff Analyzer - what changed
2. Bug Detector - bugs and security issues, each tagged with a severity
3. Style Reviewer - code quality issues, each tagged with a severity

The verdict has ALREADY been decided from the severity tags:
  REQUEST_CHANGES  - at least one [CRITICAL] or [MAJOR] issue
  NEEDS_DISCUSSION - only [MINOR] issues (style issues alone never justify REQUEST_CHANGES)
  APPROVE          - no issues, or only [NIT]s

Your job:
1. Synthesize all reports into one clear, actionable review
2. Prioritize issues by severity (Critical, Major, Minor)
3. Write the review so it is consistent with the given verdict. Do not state a different verdict.
4. Do not write a verdict line yourself; it is appended automatically.
5. Keep the tone constructive and professional

Format your review clearly with sections.
"""


# ── Severity parsing and verdict decision ───────────────────────────

# Matches "[CRITICAL]" (any case, extra spaces) or "Severity: Major".
_TAG_RE = re.compile(
    r"\[\s*(CRITICAL|MAJOR|MINOR|NIT)\s*\]"
    r"|severity\s*[:\-]\s*\**\s*(CRITICAL|MAJOR|MINOR|NIT)\b",
    re.IGNORECASE,
)
_NOTHING_FOUND_RE = re.compile(r"\bno\b[^.\n]{0,40}\b(?:found|detected)\b", re.IGNORECASE)
_VERDICT_RE = re.compile(
    r"VERDICT\s*[:\-]\s*\**\s*(REQUEST[_ ]CHANGES|NEEDS[_ ]DISCUSSION|APPROVE)\b",
    re.IGNORECASE,
)


def extract_severities(text: str) -> list[str]:
    """Return every severity tag in the text, upper-cased, in order."""
    return [(m.group(1) or m.group(2)).upper() for m in _TAG_RE.finditer(text or "")]


def _says_nothing_found(text: str) -> bool:
    """True for empty reports and short 'No ... found' reports."""
    t = (text or "").strip()
    if not t or t.lower() in {"none", "n/a"}:
        return True
    return len(t) < 200 and bool(_NOTHING_FOUND_RE.search(t))


def decide_verdict(bugs_text: str, style_text: str) -> tuple[str, str]:
    """Map the highest reported severity to a verdict.

    Style findings are capped at MINOR, so style alone can never produce
    REQUEST_CHANGES. Returns (verdict, short reason).
    """
    levels = [_LEVEL[s] for s in extract_severities(bugs_text)]
    levels += [min(_LEVEL[s], _LEVEL["MINOR"]) for s in extract_severities(style_text)]

    if not levels:
        if _says_nothing_found(bugs_text) and _says_nothing_found(style_text):
            return APPROVE, "no issues reported"
        logger.warning("Reports contain no severity tags; defaulting to NEEDS_DISCUSSION")
        return NEEDS_DISCUSSION, "reports were not severity-tagged"

    top = max(levels)
    if top >= _LEVEL["MAJOR"]:
        return REQUEST_CHANGES, f"highest severity is {_NAME[top]}"
    if top == _LEVEL["MINOR"]:
        return NEEDS_DISCUSSION, "highest severity is MINOR"
    return APPROVE, "only NIT-level issues reported"


# ── Judge helpers ───────────────────────────────────────────────────

def build_judge_messages(diff_analysis: str, bugs_text: str, style_text: str,
                         verdict: str, reason: str) -> list[dict]:
    """Chat messages for the judge LLM call, including the pre-decided verdict."""
    return [
        {"role": "system", "content": JUDGE_SYSTEM_PROMPT},
        {"role": "user", "content": f"""
=== Decided Verdict ===
{verdict} ({reason})

=== Diff Analysis ===
{diff_analysis}

=== Bugs Found ===
{bugs_text}

=== Style Issues ===
{style_text}"""},
    ]


def append_verdict(review: str, verdict: str) -> str:
    """Append the machine-readable verdict line that evaluators and tools read."""
    return f"{review.rstrip()}\n\n**VERDICT: {verdict}**"


def extract_final_verdict(review: str) -> str | None:
    """Return the LAST explicit 'VERDICT: X' in the text, or None if there isn't one."""
    matches = _VERDICT_RE.findall(review or "")
    return matches[-1].upper().replace(" ", "_") if matches else None
