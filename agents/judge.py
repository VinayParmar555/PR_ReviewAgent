import os
import logging
from tools.github_tools import post_pr_comment
from utils.llm import call_llm
from utils.verdict import decide_verdict, build_judge_messages, append_verdict
from schema.state import PRReviewState
from memory.mongo_store import save_review_sync
from memory.qdrant_store import store_review

logger = logging.getLogger(__name__)

def judge(state: PRReviewState):
    """Agent 4 — Combines all reports and generates final review.

    The verdict is decided by code from the severity tags the detectors attach to each
    issue (see utils/verdict.py); the LLM only writes the review text around it.
    """
    
    bugs_text = state.bugs_found[0] if state.bugs_found else "None"
    style_text = state.style_issues[0] if state.style_issues else "None"
    verdict, reason = decide_verdict(bugs_text, style_text)
    logger.info(f"Verdict decided by code: {verdict} ({reason})")

    final_review = append_verdict(
        call_llm(messages=build_judge_messages(
            state.diff_analysis, bugs_text, style_text, verdict, reason
        )),
        verdict,
    )
    
    summary = call_llm(messages=[
            {"role": "system", "content": "Summarize this PR review in 5-6 bullet points max. Keep it concise for GitHub comment."},
            {"role": "user", "content": final_review}
        ])

    # posted = post_pr_comment(
        repo_name=state.repo_name,
        pr_number=state.pr_number,
        comment=f"## 🤖 AI PR Review\n\n{summary}\n\n**VERDICT: {verdict}**"
    )
    
    state_with_review = state.model_copy(
        update={
            "final_review": final_review,
            "review_summary" : summary,
            "comments_posted" : posted,
        }
    )

    review_id = None
    point_id = None

    try:
        review_id = save_review_sync(state_with_review)
        logger.info(f"MongoDB saved: {review_id}")
    except Exception as e:
        logger.error(f"MongoDB save failed: {e}")

    try:
        point_id = store_review(state_with_review)
        logger.info(f"Qdrant saved: {point_id}")
    except Exception as e:
        logger.error(f"Qdrant save failed: {e}")

    return {
        "final_review": final_review,
        "review_summary" : summary,
        "comments_posted": posted,
        "review_id": review_id,
        "point_id": point_id
    }