"""Tests for the severity-based verdict logic (utils/verdict.py) and how the
evaluators read the verdict line."""

from utils.verdict import (
    decide_verdict,
    extract_severities,
    extract_final_verdict,
    append_verdict,
    build_judge_messages,
    APPROVE,
    REQUEST_CHANGES,
    NEEDS_DISCUSSION,
)


class TestExtractSeverities:
    def test_bracket_tags_any_case(self):
        text = "[CRITICAL] a\n**[Major]** b\n[ minor ] c\n[NIT] d"
        assert extract_severities(text) == ["CRITICAL", "MAJOR", "MINOR", "NIT"]

    def test_severity_label_form(self):
        assert extract_severities("Severity: **Critical** - SQL injection") == ["CRITICAL"]

    def test_no_tags(self):
        assert extract_severities("Some free text with no tags") == []
        assert extract_severities("") == []


class TestDecideVerdict:
    def test_critical_bug_requests_changes(self):
        verdict, _ = decide_verdict("[CRITICAL] Command injection", "[NIT] spacing")
        assert verdict == REQUEST_CHANGES

    def test_major_bug_requests_changes(self):
        verdict, _ = decide_verdict("[MAJOR] Missing error handling", "No style issues found.")
        assert verdict == REQUEST_CHANGES

    def test_style_only_needs_discussion(self):
        verdict, _ = decide_verdict("No critical bugs found.", "[MINOR] Class name is not PascalCase")
        assert verdict == NEEDS_DISCUSSION

    def test_style_issue_is_capped_at_minor(self):
        """A style reviewer that wrongly emits MAJOR must not trigger REQUEST_CHANGES."""
        verdict, _ = decide_verdict("No critical bugs found.", "[MAJOR] Ugly naming")
        assert verdict == NEEDS_DISCUSSION

    def test_nits_only_approves(self):
        verdict, _ = decide_verdict("No critical bugs found.", "[NIT] Optional blank line")
        assert verdict == APPROVE

    def test_nothing_found_approves(self):
        verdict, _ = decide_verdict("No critical bugs found.", "No style issues found.")
        assert verdict == APPROVE

    def test_empty_and_none_reports_approve(self):
        assert decide_verdict("", "")[0] == APPROVE
        assert decide_verdict("None", "None")[0] == APPROVE

    def test_untagged_long_report_falls_back_to_needs_discussion(self):
        long_untagged = "This code has several problems. " * 20
        verdict, reason = decide_verdict(long_untagged, "None")
        assert verdict == NEEDS_DISCUSSION
        assert "not severity-tagged" in reason


class TestVerdictLine:
    def test_append_and_extract_roundtrip(self):
        review = append_verdict("Looks fine.\n", APPROVE)
        assert review.endswith("**VERDICT: APPROVE**")
        assert extract_final_verdict(review) == APPROVE

    def test_last_explicit_verdict_wins(self):
        text = "Earlier I considered Verdict: REQUEST_CHANGES.\n\n**VERDICT: APPROVE**"
        assert extract_final_verdict(text) == APPROVE

    def test_plain_mentions_do_not_count(self):
        """Mentioning 'request changes' in prose is not a verdict."""
        assert extract_final_verdict("We might request changes later.") is None

    def test_space_separated_verdict_is_normalised(self):
        assert extract_final_verdict("VERDICT: needs discussion") == NEEDS_DISCUSSION

    def test_no_verdict_returns_none(self):
        assert extract_final_verdict("") is None


class TestJudgeMessages:
    def test_includes_decided_verdict_and_reports(self):
        msgs = build_judge_messages("analysis", "bugs text", "style text", REQUEST_CHANGES, "why")
        assert msgs[0]["role"] == "system"
        user = msgs[1]["content"]
        assert "REQUEST_CHANGES (why)" in user
        assert "analysis" in user and "bugs text" in user and "style text" in user


class TestEvaluatorsReadVerdictLine:
    def test_verdict_correctness_ignores_prose_mentions(self):
        from evaluation.evaluators import verdict_correctness
        review = "I will not request changes here, nothing critical.\n\n**VERDICT: APPROVE**"
        result = verdict_correctness(
            inputs={},
            outputs={"final_review": review},
            reference_outputs={"expected_verdict": "APPROVE"},
        )
        assert result["score"] is True

    def test_false_positive_ignores_the_word_critical(self):
        from evaluation.evaluators import false_positive_check
        review = "No critical issues found.\n\n**VERDICT: APPROVE**"
        result = false_positive_check(
            inputs={},
            outputs={"final_review": review},
            reference_outputs={"expected_verdict": "APPROVE", "severity": "none"},
        )
        assert result["score"] == 1.0

    def test_false_positive_flags_request_changes_verdict(self):
        from evaluation.evaluators import false_positive_check
        result = false_positive_check(
            inputs={},
            outputs={"final_review": "Some issues.\n\n**VERDICT: REQUEST_CHANGES**"},
            reference_outputs={"expected_verdict": "APPROVE", "severity": "none"},
        )
        assert result["score"] == 0.0
