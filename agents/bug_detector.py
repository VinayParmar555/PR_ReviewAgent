import os
from utils.llm import call_llm
from utils.verdict import BUG_SEVERITY_GUIDE
from schema.state import PRReviewState

def bug_detector(state: PRReviewState):
    """Agent 2 — Detects bugs, security issues and code smells"""
    
    SYSTEM_PROMPT = """
    You are an expert bug detection and security analysis agent.
    
    Analyze the code diff for:
    1. Logical bugs and errors
    2. Security vulnerabilities
    3. Edge cases not handled
    4. Potential runtime errors
    5. Memory leaks or resource issues
    
    For each issue found:
    - Start with its severity tag
    - Describe the bug clearly
    - Explain why it is a problem
    - Suggest a fix
    
    Style and formatting are reviewed by another agent; do not report them here.
    If no bugs found, say "No critical bugs found."
    Be specific and technical.
    """ + BUG_SEVERITY_GUIDE
    
    bugs = call_llm(messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"""
                Diff Analysis Context:
                {state.diff_analysis}

                Raw Diff:
                {state.pr_diff}"""
            }
        ])
    
    return {
        "bugs_found": [bugs]
    }