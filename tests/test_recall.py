"""Tests for the semantic (LLM) second chance in bug_detection_recall.

Keyword matching runs first. Only keywords it missed are sent to the judge, which can
add credit when the report describes the same problem in different words.
"""

import json
from unittest.mock import patch

from evaluation.evaluators import bug_detection_recall, _llm_covered_issues

PATCH_COVERED = "evaluation.evaluators._llm_covered_issues"

LEAK_REPORT = "[MAJOR] File descriptor leak: the file handle is never closed."
EXPECTED = {"must_detect_bugs": ["resource leak", "file not closed"]}


class TestSemanticRecall:
    def test_missed_keywords_matched_by_meaning_get_credit(self):
        with patch(PATCH_COVERED, return_value={"resource leak", "file not closed"}) as judge:
            result = bug_detection_recall({"pr_diff": "d"}, {"bugs_found": LEAK_REPORT}, EXPECTED)
        assert result["score"] == 1.0
        assert "matched by meaning" in result["comment"]
        # Only the keywords the keyword pass missed are sent to the judge.
        assert judge.call_args.args[2] == ["resource leak", "file not closed"]

    def test_partial_semantic_credit(self):
        with patch(PATCH_COVERED, return_value={"resource leak"}):
            result = bug_detection_recall({"pr_diff": "d"}, {"bugs_found": LEAK_REPORT}, EXPECTED)
        assert result["score"] == 0.5
        assert "file not closed" in result["comment"]

    def test_keyword_hits_are_not_sent_to_the_judge(self):
        report = "Resource leak found; also the file descriptor is never released."
        with patch(PATCH_COVERED, return_value={"file not closed"}) as judge:
            result = bug_detection_recall({"pr_diff": "d"}, {"bugs_found": report}, EXPECTED)
        assert judge.call_args.args[2] == ["file not closed"]
        assert result["score"] == 1.0

    def test_no_judge_call_when_all_keywords_match(self):
        with patch(PATCH_COVERED) as judge:
            result = bug_detection_recall(
                {"pr_diff": "d"},
                {"bugs_found": "resource leak and file not closed"},
                EXPECTED,
            )
        judge.assert_not_called()
        assert result["score"] == 1.0

    def test_no_judge_call_for_empty_report(self):
        with patch(PATCH_COVERED) as judge:
            result = bug_detection_recall({"pr_diff": "d"}, {"bugs_found": ""}, EXPECTED)
        judge.assert_not_called()
        assert result["score"] == 0.0

    def test_judge_failure_falls_back_to_keyword_score_not_zero_penalty(self):
        report = "Resource leak in the loader."  # one keyword hit, one miss
        with patch(PATCH_COVERED, side_effect=Exception("API timeout")):
            result = bug_detection_recall({"pr_diff": "d"}, {"bugs_found": report}, EXPECTED)
        assert result["score"] == 0.5
        assert "semantic check unavailable" in result["comment"]

    def test_semantic_check_never_lowers_the_keyword_score(self):
        with patch(PATCH_COVERED, return_value=set()):
            result = bug_detection_recall(
                {"pr_diff": "d"}, {"bugs_found": "Resource leak found."}, EXPECTED
            )
        assert result["score"] == 0.5


class TestLlmCoveredIssues:
    """The judge helper: prompt contents and defensive parsing of the reply."""

    def test_returns_only_labels_that_were_asked_about(self):
        reply = json.dumps({"covered": ["resource leak", "made up label", "FILE NOT CLOSED"]})
        with patch("evaluation.evaluators.call_llm", return_value=reply) as llm:
            covered = _llm_covered_issues("diff", "report", ["resource leak", "file not closed"])
        assert covered == {"resource leak", "file not closed"}
        assert llm.call_args.kwargs["temperature"] == 0

    def test_tolerates_text_around_the_json(self):
        reply = 'Sure!\n{"covered": ["resource leak"]}\nHope that helps.'
        with patch("evaluation.evaluators.call_llm", return_value=reply):
            assert _llm_covered_issues("d", "r", ["resource leak"]) == {"resource leak"}

    def test_raises_when_reply_has_no_json(self):
        with patch("evaluation.evaluators.call_llm", return_value="no json here"):
            try:
                _llm_covered_issues("d", "r", ["resource leak"])
            except ValueError:
                return
        raise AssertionError("expected ValueError")
