import os
import re
import json
from dotenv import load_dotenv
from utils.llm import call_llm, MODEL as LLM_MODEL
from utils.verdict import extract_final_verdict

load_dotenv()

# Judge model: defaults to the same Nemotron LLM as the pipeline. Set JUDGE_MODEL to use a
# different NVIDIA-hosted model (a judge that differs from the generator reduces self-preference bias).
JUDGE_MODEL = os.getenv("JUDGE_MODEL", LLM_MODEL)

# CODE-BASED EVALUATORS (deterministic, fast)

def verdict_correctness(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Check if the agent's verdict matches the expected verdict.
    
    Returns:
        dict with 'score' (bool) and 'reason' (str)
    """
    expected = reference_outputs.get("expected_verdict", "").upper()
    review = outputs.get("final_review", "")

    # Prefer the explicit "VERDICT: X" line (appended by the judge); fall back to scanning
    # the whole text for older outputs that don't have one.
    detected_verdict = extract_final_verdict(review)
    if detected_verdict is None:
        for verdict in ["REQUEST_CHANGES", "NEEDS_DISCUSSION", "APPROVE"]:
            if verdict in review.upper().replace(" ", "_"):
                detected_verdict = verdict
                break

    is_correct = detected_verdict == expected

    return {
        "key": "verdict_correctness",
        "score": is_correct,
        "comment": (
            f"Expected: {expected}, Detected: {detected_verdict or 'NONE'}. "
            f"{'✅ Correct' if is_correct else '❌ Incorrect verdict'}"
        ),
    }


def _llm_covered_issues(pr_diff: str, bugs_report: str, expected: list[str]) -> set[str]:
    """Ask the judge which expected issues the bug report identifies, in ANY wording.

    Used as a second chance for issues the keyword check missed (e.g. a report saying
    "file descriptor leak" should count for the expected label "resource leak").
    Returns the subset of `expected` judged covered. Raises on LLM/parse failure.
    """
    prompt = f"""You are checking whether an AI code reviewer's bug report identifies specific known issues in a code diff.

Code diff:
{pr_diff[:2000]}

Bug report:
{bugs_report[:3000]}

Known issues to look for (short labels):
{json.dumps(expected)}

For each label, decide whether the report identifies that underlying problem, in ANY wording
(for example "file descriptor leak" covers "resource leak"; a crash when the divisor is 0
covers "division by zero"). Be strict: the report must clearly describe the problem. Merely
mentioning the affected function, or a vaguely related concern, is NOT enough.

Respond ONLY with valid JSON: {{"covered": ["label", ...]}} using the exact labels above."""

    result_text = call_llm(
        messages=[
            {"role": "system", "content": "You are a precise, strict evaluator. Respond ONLY with valid JSON."},
            {"role": "user", "content": prompt},
        ],
        model=JUDGE_MODEL,
        temperature=0,
    )
    json_match = re.search(r'\{[\s\S]*\}', result_text)
    if not json_match:
        raise ValueError("No JSON found in judge response")
    covered = json.loads(json_match.group()).get("covered", [])
    by_lower = {label.lower(): label for label in expected}
    return {by_lower[c.lower()] for c in covered if isinstance(c, str) and c.lower() in by_lower}


def bug_detection_recall(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Measures what fraction of known bugs the agent actually detected.
    
    Checks if must-detect keywords appear in the bug report.
    Recall = (bugs found) / (bugs expected)
    """
    must_detect = reference_outputs.get("must_detect_bugs", [])

    if not must_detect:
        return {
            "key": "bug_detection_recall",
            "score": 1.0,
            "comment": "No bugs expected — correctly skipped.",
        }

    bugs_report_raw = outputs.get("bugs_found", "")
    bugs_report = bugs_report_raw.lower()

    found = []
    missed = []
    for bug_keyword in must_detect:
        if bug_keyword.lower() in bugs_report:
            found.append(bug_keyword)
        else:
            missed.append(bug_keyword)

    # Keyword misses get a second chance: an LLM judge decides whether the report describes
    # the same problem in different words. It can only ADD credit (keyword hits are never
    # revoked), and every such credit is labelled "matched by meaning" so it can be audited.
    semantic_note = ""
    if missed and bugs_report.strip():
        try:
            covered = _llm_covered_issues(inputs.get("pr_diff", ""), bugs_report_raw, list(missed))
            for bug_keyword in list(missed):
                if bug_keyword in covered:
                    found.append(f"{bug_keyword} (matched by meaning)")
                    missed.remove(bug_keyword)
        except Exception as e:
            semantic_note = f" | semantic check unavailable, keyword-only score ({e})"

    recall = len(found) / len(must_detect)

    return {
        "key": "bug_detection_recall",
        "score": recall,
        "comment": (
            f"Recall: {recall:.0%} — Found: {found or 'none'}, "
            f"Missed: {missed or 'none'}{semantic_note}"
        ),
    }


def style_detection_recall(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Measures what fraction of known style issues the agent detected.
    
    Checks if must-detect style keywords appear in the style report.
    """
    must_detect = reference_outputs.get("must_detect_style", [])

    if not must_detect:
        return {
            "key": "style_detection_recall",
            "score": 1.0,
            "comment": "No style issues expected — correctly skipped.",
        }

    style_report = outputs.get("style_issues", "").lower()

    found = []
    missed = []
    for keyword in must_detect:
        if keyword.lower() in style_report:
            found.append(keyword)
        else:
            missed.append(keyword)

    recall = len(found) / len(must_detect)

    return {
        "key": "style_detection_recall",
        "score": recall,
        "comment": (
            f"Recall: {recall:.0%} — Found: {found or 'none'}, "
            f"Missed: {missed or 'none'}"
        ),
    }


def false_positive_check(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """For clean-code PRs (APPROVE expected), checks if the agent falsely flagged issues.
    
    A false positive = agent reports critical/major bugs on clean code.
    """
    expected_verdict = reference_outputs.get("expected_verdict", "")
    expected_severity = reference_outputs.get("severity", "")

    if expected_verdict != "APPROVE":
        return {
            "key": "false_positive_rate",
            "score": 1.0,
            "comment": "N/A — this PR has real issues, skipping false positive check.",
        }

    review = outputs.get("final_review", "").lower()

    # If the review carries an explicit "VERDICT: X" line, judge it by that: a false positive
    # means REQUEST_CHANGES on clean code. (The word "critical" can appear harmlessly, e.g.
    # "no critical issues".) Older outputs without a verdict line use the keyword scan.
    explicit_verdict = extract_final_verdict(review)
    if explicit_verdict is not None:
        false_flags = ["request_changes"] if explicit_verdict == "REQUEST_CHANGES" else []
    else:
        # Check if the agent incorrectly flagged critical/major issues
        critical_flags = ["critical", "security vulnerability", "major bug", "request_changes"]
        false_flags = [flag for flag in critical_flags if flag in review]

    is_clean = len(false_flags) == 0

    return {
        "key": "false_positive_rate",
        "score": 1.0 if is_clean else 0.0,
        "comment": (
            f"{'✅ No false positives' if is_clean else '❌ False positives detected: ' + str(false_flags)}"
        ),
    }


def review_has_structure(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Checks if the final review has proper structure (sections, formatting).
    
    Looks for markdown headers, bullet points, and a verdict section.
    """
    review = outputs.get("final_review", "")

    checks = {
        "has_sections": bool(re.search(r'#{1,3}\s', review)),
        "has_bullet_points": bool(re.search(r'[-*]\s', review)),
        "has_verdict": any(
            v in review.upper() for v in ["APPROVE", "REQUEST_CHANGES", "NEEDS_DISCUSSION"]
        ),
        "min_length": len(review) > 100,
    }

    score = sum(checks.values()) / len(checks)

    return {
        "key": "review_structure",
        "score": score,
        "comment": (
            f"Structure score: {score:.0%} — "
            + ", ".join(f"{k}: {'✅' if v else '❌'}" for k, v in checks.items())
        ),
    }


#  LLM-AS-JUDGE EVALUATORS (semantic, using Nemotron)

def review_quality_llm_judge(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Uses an LLM to holistically score the review quality.
    
    Evaluates: relevance, actionability, accuracy, professionalism.
    Returns a score from 0.0 to 1.0.
    """
    pr_diff = inputs.get("pr_diff", "")
    final_review = outputs.get("final_review", "")
    expected_verdict = reference_outputs.get("expected_verdict", "")
    must_detect = reference_outputs.get("must_detect_bugs", [])

    judge_prompt = f"""You are an expert evaluator scoring the quality of an AI-generated PR code review.

    The PR diff being reviewed:
    {pr_diff[:2000]}

    The AI-generated review:
    {final_review[:3000]}

    Known ground truth:
    - Expected verdict: {expected_verdict}
    - Known issues that MUST be detected: {must_detect}

    Score this review on a scale of 0.0 to 1.0 across these criteria:
    1. **Relevance** (0.0-1.0): Does the review address the actual changes in the diff?
    2. **Accuracy** (0.0-1.0): Are the identified bugs/issues real (not hallucinated)?
    3. **Actionability** (0.0-1.0): Are suggestions specific and implementable?
    4. **Completeness** (0.0-1.0): Does it catch the known issues listed above?
    5. **Professionalism** (0.0-1.0): Is the tone constructive and clear?

    Respond ONLY with valid JSON in this exact format:
    {{
        "relevance": 0.0,
        "accuracy": 0.0,
        "actionability": 0.0,
        "completeness": 0.0,
        "professionalism": 0.0,
        "overall": 0.0,
        "reasoning": "Brief explanation"
    }}"""

    try:
        result_text = call_llm(
            messages=[
                {"role": "system", "content": "You are a precise evaluation judge. Respond ONLY with valid JSON."},
                {"role": "user", "content": judge_prompt}
            ],
            model=JUDGE_MODEL,
            temperature=0,
        )
        
        # Extract JSON from response (handle markdown code blocks)
        json_match = re.search(r'\{[\s\S]*\}', result_text)
        if json_match:
            scores = json.loads(json_match.group())
        else:
            raise ValueError("No JSON found in judge response")

        overall = scores.get("overall", 0.0)

        return {
            "key": "review_quality",
            "score": float(overall),
            "comment": (
                f"Overall: {overall:.2f} | "
                f"Relevance: {scores.get('relevance', 'N/A')} | "
                f"Accuracy: {scores.get('accuracy', 'N/A')} | "
                f"Actionability: {scores.get('actionability', 'N/A')} | "
                f"Completeness: {scores.get('completeness', 'N/A')} | "
                f"Professionalism: {scores.get('professionalism', 'N/A')} | "
                f"Reasoning: {scores.get('reasoning', 'N/A')}"
            ),
        }

    except Exception as e:
        return {
            "key": "review_quality",
            "score": 0.0,
            "comment": f"❌ LLM judge failed: {str(e)}",
        }


def hallucination_check(inputs: dict, outputs: dict, reference_outputs: dict) -> dict:
    """Uses an LLM to detect if the review hallucinates bugs not in the diff.
    
    A hallucination = the agent reports a specific bug or file that doesn't
    exist in the provided diff.
    """
    pr_diff = inputs.get("pr_diff", "")
    bugs_report = outputs.get("bugs_found", "")

    if not bugs_report or bugs_report.strip() in ["None", "No critical bugs found."]:
        return {
            "key": "hallucination_score",
            "score": 1.0,
            "comment": "No bugs reported — no hallucination possible.",
        }

    judge_prompt = f"""You are a hallucination detector. Your job is to check if an AI code reviewer 
    invented bugs that DO NOT actually exist in the provided code diff.

    The ACTUAL code diff:
    {pr_diff[:2000]}

    The AI's bug report:
    {bugs_report[:2000]}

    For each bug mentioned:
    1. Is it actually present in the diff? (grounded)
    2. Or did the AI make it up? (hallucinated)

    Respond ONLY with valid JSON:
    {{
        "total_bugs_mentioned": 0,
        "grounded_bugs": 0,
        "hallucinated_bugs": 0,
        "hallucination_rate": 0.0,
        "details": "Brief explanation"
    }}"""

    try:
        result_text = call_llm(
            messages=[
                {"role": "system", "content": "You are a precise hallucination detector. Respond ONLY with valid JSON."},
                {"role": "user", "content": judge_prompt}
            ],
            model=JUDGE_MODEL,
            temperature=0,
        )
        json_match = re.search(r'\{[\s\S]*\}', result_text)
        if json_match:
            result = json.loads(json_match.group())
        else:
            raise ValueError("No JSON found in judge response")

        hallucination_rate = result.get("hallucination_rate", 0.0)
        # Score = 1 - hallucination_rate (higher is better)
        score = max(0.0, 1.0 - float(hallucination_rate))

        return {
            "key": "hallucination_score",
            "score": score,
            "comment": (
                f"Grounded: {result.get('grounded_bugs', 'N/A')}, "
                f"Hallucinated: {result.get('hallucinated_bugs', 'N/A')}, "
                f"Rate: {hallucination_rate} | {result.get('details', '')}"
            ),
        }

    except Exception as e:
        return {
            "key": "hallucination_score",
            "score": 0.0,
            "comment": f"❌ Hallucination check failed: {str(e)}",
        }

# Export all evaluators

ALL_EVALUATORS = [
    verdict_correctness,
    bug_detection_recall,
    style_detection_recall,
    false_positive_check,
    review_has_structure,
    review_quality_llm_judge,
    hallucination_check,
]
