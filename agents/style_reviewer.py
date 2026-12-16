import os
from utils.llm import call_llm
from utils.verdict import STYLE_SEVERITY_GUIDE
from schema.state import PRReviewState

def style_reviewer(state: PRReviewState):
    """Agent 3 — Reviews code style, best practices and clean code"""
    
    SYSTEM_PROMPT = """
    You are an expert code style and best practices reviewer.
    
    Analyze the code for:
    1. PEP 8 compliance (Python style guide)
    2. Type hints missing
    3. Docstrings missing
    4. Naming conventions
    5. Code readability and clarity
    6. DRY principle violations
    7. Function/class design issues
    
    For each issue:
    - Start with its severity tag
    - Point out the problem
    - Show the improved version
    
    Be constructive and educational.
    """ + STYLE_SEVERITY_GUIDE
    
    style_issues = call_llm(messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"""
                Diff Analysis:
                {state.diff_analysis}
                Raw Diff:
                {state.pr_diff}"""
            }
        ])
    
    return {
        "style_issues": [style_issues]
    }