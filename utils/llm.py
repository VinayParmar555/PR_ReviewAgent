
import os
import logging
from openai import OpenAI
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)
from openai import RateLimitError, APITimeoutError, APIConnectionError, InternalServerError

logger = logging.getLogger(__name__)

# ── Shared LLM client ──────────────────────────────────────────────

client = OpenAI(
    api_key=os.getenv("GROQ_API_KEY"),
    base_url="https://api.groq.com/openai/v1",
)

MODEL = os.getenv("LLM_MODEL", "qwen/qwen3.8-27b")

# ── Retry-wrapped LLM call ─────────────────────────────────────────

@retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=2, min=2, max=30),
    retry=retry_if_exception_type((RateLimitError, APITimeoutError, APIConnectionError, InternalServerError)),
    before_sleep=before_sleep_log(logger, logging.WARNING),
)
def call_llm(messages: list, model: str | None = None, **kwargs) -> str:
    """Call the LLM with automatic retries on transient failures.

    Args:
        messages: Chat messages (system + user).
        model: Override model name (defaults to MODEL env/config).
        **kwargs: Extra args forwarded to chat.completions.create.

    Returns:
        The assistant's response text.
    """
    model_name = model or MODEL

    # Qwen models can return <think> blocks inside the content; ask Groq to hide them
    if model_name.startswith("qwen/"):
        kwargs["extra_body"] = {"reasoning_format": "hidden", **kwargs.get("extra_body", {})}

    response = client.chat.completions.create(
        model=model_name,
        messages=messages,
        **kwargs,
    )
    return response.choices[0].message.content


# ── Diff truncation ────────────────────────────────────────────────

MAX_DIFF_CHARS = int(os.getenv("MAX_DIFF_CHARS", "30000"))

def truncate_diff(diff: str, max_chars: int = MAX_DIFF_CHARS) -> str:
    """Truncate a large diff to fit within LLM context limits.

    If the diff exceeds max_chars, it is cut and a notice is appended
    so the LLM knows the input was shortened.

    Args:
        diff: The raw diff string.
        max_chars: Maximum allowed characters (default 30 000 ≈ 8K tokens).

    Returns:
        The original diff or a truncated version with a marker.
    """
    if not diff or len(diff) <= max_chars:
        return diff

    truncated = diff[:max_chars]

    # Try to cut at the last file boundary so we don't split mid-hunk
    last_boundary = truncated.rfind("\n---\n")
    if last_boundary > max_chars // 2:
        truncated = truncated[:last_boundary]

    lines_dropped = diff.count("\n") - truncated.count("\n")
    chars_dropped = len(diff) - len(truncated)

    truncated += (
        f"\n\n[TRUNCATED — {chars_dropped:,} characters / ~{lines_dropped} lines "
        f"omitted to fit context window. Review covers the changes shown above.]"
    )

    logger.warning(
        f"Diff truncated: {len(diff):,} → {len(truncated):,} chars "
        f"({chars_dropped:,} dropped)"
    )
    return truncated
