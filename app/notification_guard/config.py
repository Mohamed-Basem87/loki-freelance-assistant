from pathlib import Path
import os

from dotenv import load_dotenv


# The notification guard is intentionally independently importable.
# It may be initialized before app.infra.config is imported, so it must
# load the project's .env itself rather than relying on app.infra.config's
# import-time load_dotenv() side effect.

BASE_DIR = Path(__file__).resolve().parent.parent.parent

load_dotenv(BASE_DIR / ".env")


_ENABLED_VALUES = {"1", "true", "yes", "on"}


def _int_env(name: str, default: str) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer; got {os.getenv(name)!r}") from exc


def _float_env(name: str, default: str) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError as exc:
        raise ValueError(f"{name} must be numeric; got {os.getenv(name)!r}") from exc


NOTIFICATION_GUARD_ENABLED = (
    os.getenv(
        "NOTIFICATION_GUARD_ENABLED",
        "false",
    )
    .strip()
    .lower()
    in _ENABLED_VALUES
)


NOTIFICATION_GUARD_API_KEYS = [
    key.strip()
    for key in os.getenv("GROQ_NOTIFICATION_GUARD_API_KEY", "").split(",")
    if key.strip()
]
NOTIFICATION_GUARD_API_KEYS = list(dict.fromkeys(NOTIFICATION_GUARD_API_KEYS))


# Guard model order is deployment configuration, not orchestration code.
NOTIFICATION_GUARD_MODELS = tuple(
    x.strip() for x in os.getenv("GROQ_NOTIFICATION_GUARD_MODELS", os.getenv("GROQ_MODELS", "")).split(",") if x.strip()
)

NOTIFICATION_GUARD_MAX_RETRIES = _int_env("GROQ_NOTIFICATION_GUARD_MAX_RETRIES", "2")

NOTIFICATION_GUARD_PROVIDERS = tuple(dict.fromkeys(
    x.strip().lower()
    for x in os.getenv("NOTIFICATION_GUARD_PROVIDERS", "groq").split(",")
    if x.strip()
))


# Gemini Decision 1 guard provider. Dedicated keys are optional: when this
# is empty, the guard reuses the main pipeline's GEMINI_API_KEYS.
GEMINI_DECISION_GUARD_API_KEYS = [
    key.strip()
    for key in os.getenv("GEMINI_DECISION_GUARD_API_KEYS", "").split(",")
    if key.strip()
]
GEMINI_DECISION_GUARD_API_KEYS = list(dict.fromkeys(GEMINI_DECISION_GUARD_API_KEYS))

GEMINI_DECISION_GUARD_MODEL = (
    os.getenv("GEMINI_DECISION_GUARD_MODEL", "gemini-decision-1").strip()
    or "gemini-decision-1"
)

GEMINI_DECISION_GUARD_MAX_RETRIES = _int_env("GEMINI_DECISION_GUARD_MAX_RETRIES", "2")

# 0 disables the threshold (argmax for the category answer). When > 0, a
# full_stack win below this calibrated confidence keeps the job under its
# original category while still delivering it.
GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE = _float_env(
    "GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE", "0"
)


# Guard input bounding. Wuzzuf descriptions can legitimately sit at the
# scraper's 200K-char cap. The guard runs on Groq's on-demand tier, whose
# per-model budgets are small (verified in production: gpt-oss family
# 8,000 tokens/min, qwen family 7,000 input-tokens/min) and which rejects
# any single request that exceeds the budget with HTTP 413 "Request too
# large" (type rate_limit_exceeded). A 40K-char description alone is
# ~11K tokens -- larger than the entire per-minute allowance -- so that
# failure is deterministic and the provider rotation retries it forever
# ("error" guard rows are deliberately non-durable).
#
# The description cap is computed per request so it sits JUST below the
# budget rather than at a fixed conservative value: the guard's combined
# system prompt is large (~19.9K chars for frontend, ~21.8K for the
# largest, data_analysis) and consumes most of the allowance, so the
# remaining headroom varies by category. MAX_GUARD_TOTAL_TOKENS is the
# ceiling for the whole request (worst request must stay under the
# tightest bucket, qwen's 7,000 ITPM); the text cap for the description is
# (budget - prompt_tokens - title_tokens - framing) / tokens-per-char,
# floored at GUARD_MIN_TEXT_CHARS and capped at MAX_GUARD_TEXT_CHARS.
# GUARD_ESTIMATED_TOKENS_PER_CHAR is a measured ~0.27-0.28 (verified
# against Groq's reported "Requested" token counts for these messages).
MAX_GUARD_TOTAL_TOKENS = _int_env("MAX_GUARD_TOTAL_TOKENS", "6800")

GUARD_ESTIMATED_TOKENS_PER_CHAR = _float_env(
    "GUARD_ESTIMATED_TOKENS_PER_CHAR", "0.28"
)

MAX_GUARD_TEXT_CHARS = _int_env("MAX_GUARD_TEXT_CHARS", "8000")

MAX_GUARD_TITLE_CHARS = _int_env("MAX_GUARD_TITLE_CHARS", "1000")

GUARD_MIN_TEXT_CHARS = _int_env("GUARD_MIN_TEXT_CHARS", "800")


def validate():
    if NOTIFICATION_GUARD_MAX_RETRIES < 1:
        raise ValueError("GROQ_NOTIFICATION_GUARD_MAX_RETRIES must be >= 1")
    if GEMINI_DECISION_GUARD_MAX_RETRIES < 1:
        raise ValueError("GEMINI_DECISION_GUARD_MAX_RETRIES must be >= 1")
    if not 0 <= GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE <= 1:
        raise ValueError(
            "GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE must be between 0 and 1"
        )
    if not NOTIFICATION_GUARD_PROVIDERS:
        raise ValueError("NOTIFICATION_GUARD_PROVIDERS must contain at least one provider")

    providers = {x.strip().lower() for x in NOTIFICATION_GUARD_PROVIDERS}
    unknown = sorted(providers - {"groq", "gemini-decision"})
    if unknown:
        raise ValueError(f"NOTIFICATION_GUARD_PROVIDERS contains unknown provider(s): {', '.join(unknown)}")

    if NOTIFICATION_GUARD_ENABLED:
        if "groq" in providers:
            if not NOTIFICATION_GUARD_API_KEYS:
                raise ValueError("NOTIFICATION_GUARD_ENABLED=true with the groq provider requires GROQ_NOTIFICATION_GUARD_API_KEY")
            if not NOTIFICATION_GUARD_MODELS:
                raise ValueError("NOTIFICATION_GUARD_ENABLED=true with the groq provider requires GROQ_NOTIFICATION_GUARD_MODELS or GROQ_MODELS")
        if "gemini-decision" in providers:
            has_main_gemini_keys = any(
                key.strip() for key in os.getenv("GEMINI_API_KEYS", "").split(",")
            )
            if not GEMINI_DECISION_GUARD_API_KEYS and not has_main_gemini_keys:
                raise ValueError(
                    "NOTIFICATION_GUARD_ENABLED=true with the gemini-decision provider requires "
                    "GEMINI_DECISION_GUARD_API_KEYS or GEMINI_API_KEYS"
                )


validate()
