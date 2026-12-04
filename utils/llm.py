import os
import re
import logging
from dotenv import load_dotenv
from openai import OpenAI
from langsmith.wrappers import wrap_openai
from tenacity import (
    retry,
    stop_after_attempt,
    wait_exponential,
    retry_if_exception_type,
    before_sleep_log,
)
from openai import RateLimitError, APITimeoutError, APIConnectionError, InternalServerError

load_dotenv()
logger = logging.getLogger(__name__)

# ── Shared LLM client (NVIDIA API Catalog, OpenAI-compatible) ───────
# max_retries=0 -> the SDK does not retry on its own; tenacity below is the only retry layer.
client = wrap_openai(
    OpenAI(
        api_key=os.getenv("NVIDIA_API_KEY"),
        base_url=os.getenv("NVIDIA_BASE_URL", "https://integrate.api.nvidia.com/v1"),
        max_retries=0,
        timeout=float(os.getenv("LLM_TIMEOUT", "120")),
    )
)

MODEL = os.getenv("LLM_MODEL", "nvidia/nemotron-3.5-super-vl-120b-a12b")

# NVIDIA's recommended sampling for text on this model: temperature 1.0, top_p 0.95
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "1.0"))
LLM_TOP_P = float(os.getenv("LLM_TOP_P", "0.95"))

# Reasoning mode is configurable through the chat template (enable_thinking).
# Only sent when LLM_THINKING is explicitly "true"/"false"; unset = model default.
_THINKING = os.getenv("LLM_THINKING", "").strip().lower()

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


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
        The assistant's response text (any <think> block removed).
    """
    kwargs.setdefault("temperature", LLM_TEMPERATURE)
    kwargs.setdefault("top_p", LLM_TOP_P)

    extra_body = dict(kwargs.pop("extra_body", None) or {})
    if _THINKING in ("true", "false"):
        extra_body.setdefault("chat_template_kwargs", {"enable_thinking": _THINKING == "true"})
    if extra_body:
        kwargs["extra_body"] = extra_body

    response = client.chat.completions.create(
        model=model or MODEL,
        messages=messages,
        **kwargs,
    )
    content = response.choices[0].message.content
    if not content:
        # Reasoning models can spend the whole token budget on thinking and return nothing.
        raise ValueError("LLM returned empty content (check max_tokens / reasoning settings)")
    return _THINK_RE.sub("", content).strip()


# ── Diff truncation ────────────────────────────────────────────────

MAX_DIFF_CHARS = int(os.getenv("MAX_DIFF_CHARS", "30000"))

def truncate_diff(diff: str, max_chars: int = MAX_DIFF_CHARS) -> str:
    """Truncate a large diff to fit within LLM context limits.

    If the diff exceeds max_chars, it is cut at the last file boundary
    (files are joined with "\\n---\\n" by get_pr_diff) and a notice is appended.
    """
    if not diff or len(diff) <= max_chars:
        return diff

    truncated = diff[:max_chars]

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
