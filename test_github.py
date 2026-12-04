import warnings
warnings.filterwarnings("ignore")

# from tools.github_mcp import get_pr_diff, get_pr_info

# repo = "VinayParmar555/PR_ReviewAgent"
# pr_number = 2  # jo PR number mila

# info = get_pr_info(repo, pr_number)
# print(info)

# diff = get_pr_diff(repo, pr_number)
# print(diff)


# Agent 1: TEST
# from agents.diff_analyzer import diff_analyzer
# from schema.state import PRReviewState

# state = PRReviewState(
#     pr_url="https://github.com/VinayParmar555/PR_ReviewAgent/pull/3",
#     pr_number=3,
#     repo_name="VinayParmar555/PR_ReviewAgent"
# )

# result = diff_analyzer(state)
# print(result["diff_analysis"])


# Agent 2: TEST
# from schema.state import PRReviewState
# from agents.diff_analyzer import diff_analyzer
# from agents.bug_detector import bug_detector
# from agents.style_reviewer import style_reviewer
# from agents.judge import judge

# state = PRReviewState(
#     pr_url="https://github.com/VinayParmar555/PR_ReviewAgent/pull/3",
#     pr_number=3,
#     repo_name="VinayParmar555/PR_ReviewAgent"
# )

# # Agent 1
# result1 = diff_analyzer(state)
# state = state.model_copy(update=result1)
# print("============================== Diff Analysis ==============================")
# print(state.diff_analysis)

# # Agent 2
# result2 = bug_detector(state)
# state = state.model_copy(update=result2)
# print("============================== Bugs Found =================================")
# print(state.bugs_found[0])

# # Agent 3
# result3 = style_reviewer(state)
# state = state.model_copy(update=result3)
# print("============================== Style Issues ===============================")
# print(state.style_issues[0])

# # Agent 4
# result4 = judge(state)
# state = state.model_copy(update=result4)
# print("\n============================== Final Review ==============================")
# print(state.final_review)

# from graph.workflow import graph
# from schema.state import PRReviewState

# state = PRReviewState(
#     pr_url="https://github.com/VinayParmar555/PR_ReviewAgent/pull/3",
#     pr_number=3,
#     repo_name="VinayParmar555/PR_ReviewAgent"
# )

# config = {
#     "configurable": 
#         {
#             "thread_id": f"{state.repo_name}-{state.pr_number}"
#         }
#     }
    
# result = graph.invoke(state, config=config)

# print("============================== Review Summary ==============================")
# print(result["review_summary"])
# print(result["review_id"])

# import asyncio
# from pprint import pprint
# from memory.mongo_store import get_review_by_pr, get_acceptance_rate, init_db

# async def main():
#     await init_db()
#     review = await get_review_by_pr("VinayParmar555/PR_ReviewAgent", 3)
#     pprint(review.model_dump())

#     stats = await get_acceptance_rate("VinayParmar555/PR_ReviewAgent")
#     print(stats)

# asyncio.run(main())

# from memory.qdrant_store import store_review, search_similar_reviews
# from schema.state import PRReviewState

# # Past review store karo
# state = PRReviewState(
#     pr_url="https://github.com/VinayParmar555/PR_ReviewAgent/pull/3",
#     pr_number=3,
#     repo_name="VinayParmar555/PR_ReviewAgent",
#     diff_analysis="test.py added with helloworld and add functions",
#     review_summary="Critical bugs found — syntax error and wrong function call",
#     final_review="REQUEST_CHANGES",
#     comments_posted=True
# )

# point_id = store_review(state)
# print(f"Stored: {point_id}")

# # Similar reviews search karo
# results = search_similar_reviews("syntax error in Python function")
# for r in results:
#     print(r)

from langsmith import Client

client = Client()

runs = list(client.list_runs(
    project_name="pr_review_agent",
    limit=5
))

for run in runs:
    print(f"✅ {run.name} | {run.status} | {run.error or 'No error'}")