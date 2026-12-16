import warnings
warnings.filterwarnings("ignore")
import os
import logging
import contextvars
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
load_dotenv()
from langsmith import Client, traceable, evaluate
from evaluation.dataset import GOLDEN_EXAMPLES, EVAL_DATASET_NAME
from evaluation.evaluators import ALL_EVALUATORS, JUDGE_MODEL
from agents.diff_analyzer import diff_analyzer
from agents.bug_detector import bug_detector
from agents.style_reviewer import style_reviewer
from agents.judge import judge as judge_agent
from utils.llm import call_llm, MODEL as LLM_MODEL
from utils.verdict import decide_verdict, build_judge_messages, append_verdict
from memory.qdrant_store import EMBED_MODEL, RERANK_MODEL
from schema.state import PRReviewState

logging.basicConfig(level=logging.INFO, format="%(asctime)s — %(levelname)s — %(message)s")
logger = logging.getLogger(__name__)

ls_client = Client()

# Examples evaluated in parallel. NVIDIA's free tier is about 40 requests/min, and each
# example uses roughly 6-7 requests/min, so 3-4 is safe. Override with EVAL_CONCURRENCY.
EVAL_CONCURRENCY = int(os.getenv("EVAL_CONCURRENCY", "4"))

#  Step 1: Create or reuse the golden dataset in LangSmith

def setup_dataset() -> str:
    """Create the evaluation dataset in LangSmith if it doesn't exist."""

    # Check if dataset already exists
    existing_datasets = list(ls_client.list_datasets(dataset_name=EVAL_DATASET_NAME))
    
    if existing_datasets:
        dataset = existing_datasets[0]
        logger.info(f"Reusing existing dataset: '{EVAL_DATASET_NAME}' (id={dataset.id})")
        return EVAL_DATASET_NAME

    # Create new dataset
    dataset = ls_client.create_dataset(
        dataset_name=EVAL_DATASET_NAME,
        description="Golden test cases for evaluating the PR Review Agent pipeline. "
                    "Contains realistic PR diffs with known bugs, style issues, and expected verdicts."
    )

    ls_client.create_examples(
        dataset_id=dataset.id,
        examples=[
            {
                "inputs": example["inputs"],
                "outputs": example["outputs"],
            }
            for example in GOLDEN_EXAMPLES
        ]
    )

    logger.info(f"✅ Created dataset '{EVAL_DATASET_NAME}' with {len(GOLDEN_EXAMPLES)} examples")
    return EVAL_DATASET_NAME


#  Step 2: Define the target function (the system under test)

@traceable(name="pr_review_pipeline")
def target(inputs: dict) -> dict:
    """Run the full PR review pipeline on a synthetic PR diff.

    This simulates the agent pipeline without hitting the real GitHub API.
    Instead of fetching the diff from GitHub, we inject the diff directly.
    
    Args:
        inputs: Dict with 'pr_diff', 'pr_title', 'pr_description'
    
    Returns:
        Dict with 'diff_analysis', 'bugs_found', 'style_issues', 'final_review'
    """
    pr_diff = inputs["pr_diff"]
    pr_title = inputs.get("pr_title", "Test PR")
    pr_description = inputs.get("pr_description", "")

    #  Agent 1: Diff Analyzer (bypass GitHub API, inject diff directly)

    diff_analysis = call_llm(messages=[
            {"role": "system", "content": 
                """You are an expert code diff analyzer.
                Analyze:
                1. What files were changed
                2. What new functions/classes were added
                3. What was modified or deleted
                4. The overall purpose of this PR
                Be concise and technical."""
            },
            {"role": "user", "content": f"PR Title: {pr_title}\nPR Description: {pr_description}\nDiff:\n{pr_diff}"}
        ])

    #  Agents 2 + 3: Bug Detector and Style Reviewer run in PARALLEL,
    #  matching the real LangGraph workflow (both fan out from diff_analyzer).
    #  Each copy of the context keeps the LangSmith trace nested under this run.
    state_for_review = PRReviewState(
        pr_url="https://github.com/eval/test/pull/1",
        pr_number=1,
        repo_name="eval/test",
        pr_diff=pr_diff,
        diff_analysis=diff_analysis,
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        bug_future = pool.submit(contextvars.copy_context().run, bug_detector, state_for_review)
        style_future = pool.submit(contextvars.copy_context().run, style_reviewer, state_for_review)
        bug_result = bug_future.result()
        style_result = style_future.result()

    #  Agent 4: Judge (skip GitHub comment posting + DB saves).
    #  Same shared logic as agents/judge.py: code decides the verdict from the
    #  severity tags, the LLM writes the review, and the verdict line is appended.
    state_for_judge = state_for_review.model_copy(update={**bug_result, **style_result})

    bugs_text = state_for_judge.bugs_found[0] if state_for_judge.bugs_found else "None"
    style_text = state_for_judge.style_issues[0] if state_for_judge.style_issues else "None"
    verdict, reason = decide_verdict(bugs_text, style_text)

    final_review = append_verdict(
        call_llm(messages=build_judge_messages(
            state_for_judge.diff_analysis, bugs_text, style_text, verdict, reason
        )),
        verdict,
    )

    # NOTE: the production judge also makes a second LLM call to write a short GitHub
    # summary. No evaluator scores it, so the eval skips it to save time.
    return {
        "diff_analysis": diff_analysis,
        "bugs_found": bug_result["bugs_found"][0] if bug_result.get("bugs_found") else "",
        "style_issues": style_result["style_issues"][0] if style_result.get("style_issues") else "",
        "final_review": final_review,
    }


#  Step 3: Run the evaluation

def run_evaluation():
    """Execute the full LangSmith evaluation pipeline."""

    logger.info("=" * 60)
    logger.info("  PR Review Agent — LangSmith Evaluation")
    logger.info("=" * 60)

    # Setup dataset
    dataset_name = setup_dataset()

    # Experiment metadata (shows in LangSmith UI)
    experiment_metadata = {
        "models": [f"nvidia:{LLM_MODEL}", f"nvidia:{EMBED_MODEL}", f"nvidia:{RERANK_MODEL}"],
        "judge_model": f"nvidia:{JUDGE_MODEL}",
        "prompts": ["diff_analyzer_v1", "bug_detector_v1", "style_reviewer_v1", "judge_v1"],
    }

    # Run evaluation
    logger.info(f"🚀 Starting evaluation on dataset '{dataset_name}'...")
    logger.info(f"   Evaluators: {len(ALL_EVALUATORS)}")
    logger.info(f"   Examples: {len(GOLDEN_EXAMPLES)}")

    results = evaluate(
        target,
        data=dataset_name,
        evaluators=ALL_EVALUATORS,
        experiment_prefix="pr-review-agent",
        description="Full pipeline evaluation: diff analysis → bug detection → style review → judge",
        max_concurrency=EVAL_CONCURRENCY,  # examples in flight at once; ~6-7 requests/min each
        metadata=experiment_metadata,
    )

    #  Print local summary
    logger.info("\n" + "=" * 60)
    logger.info("  EVALUATION RESULTS")
    logger.info("=" * 60)

    for result in results:
        # Access as attributes, not dict keys
        example = result.get("example")
        pr_title = example.inputs.get("pr_title", "Unknown") if example else "Unknown"
        logger.info(f"\n📄 PR: {pr_title}")

        eval_results = result.get("evaluation_results", {})
        if hasattr(eval_results, "results"):
            eval_results = eval_results.results
        else:
            eval_results = []

        for eval_result in eval_results:
            key = getattr(eval_result, "key", "unknown")
            score = getattr(eval_result, "score", "N/A")
            comment = getattr(eval_result, "comment", "")
            emoji = "✅" if (isinstance(score, (int, float)) and score >= 0.7) else "❌"
            logger.info(f"  {emoji} {key}: {score} — {comment}")

    logger.info("\n" + "=" * 60)
    logger.info("📊 View detailed results in LangSmith Dashboard:")
    logger.info(f"   https://smith.langchain.com → Project: {os.getenv('LANGCHAIN_PROJECT', 'default')}")
    logger.info("=" * 60)

    return results

if __name__ == "__main__":
    run_evaluation()
