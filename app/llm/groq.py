from groq import Groq
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_fixed
import threading

from app.infra.config import get_groq_api_keys
from app.infra.runtime_config import LLM_PROVIDERS, RUNTIME
from app.llm import rate_limit_tracker
from app.llm.provider import LLMProvider
from app.llm.rotation import run_with_rotation
from app.llm.utils import build_prompt, build_arbitration_prompt, parse_response, parse_arbitration_response, GENERIC_SYSTEM_PROMPT


# ---------------------------------------------------------------------------
# BUG #2: bounded HTTP lifetime on the Groq SDK (see the matching comment in
# app.llm.gemini for the full reasoning). The sync SDK call must always
# return within a bounded wall-clock window so it can never indefinitely
# block the dedicated asyncio.to_thread worker that runs it.
# ---------------------------------------------------------------------------
_HTTP_TIMEOUT_SECONDS = float(RUNTIME.http_timeout_seconds)


CLIENT = None
CLIENTS = None
_CLIENTS_LOCK = threading.Lock()

def _clients():
    """One Groq client per configured key, in GROQ_API_KEY order.

    CLIENT remains a single-client test/extension seam: when a caller
    (or a test) sets it directly, that one client is the whole
    candidate set, exactly as before multi-key support. Production
    leaves it None and builds one client per key from the
    comma-separated GROQ_API_KEY.
    """
    global CLIENTS
    if CLIENT is not None:
        return [CLIENT]
    if CLIENTS is None:
        with _CLIENTS_LOCK:
            if CLIENTS is None:
                CLIENTS = [
                    Groq(
                        api_key=key,
                        timeout=_HTTP_TIMEOUT_SECONDS,
                    )
                    for key in get_groq_api_keys()
                ]
    return CLIENTS


def close_clients():
    global CLIENTS
    with _CLIENTS_LOCK:
        clients, CLIENTS = CLIENTS or [], None
    for client in clients:
        client.close()

def _client():
    """First configured client, kept for backward compatibility."""
    return _clients()[0]

GROQ_MODELS = next(p.models for p in LLM_PROVIDERS if p.provider_id == "groq")
# Re-exported from rate_limit_tracker for backward compatibility --
# existing code/tests may still refer to app.llm.groq.TruncatedResponseError.
TruncatedResponseError = rate_limit_tracker.TruncatedResponseError


def _raise_if_truncated(response):
    finish_reason = response.choices[0].finish_reason
    if finish_reason == "length":
        raise TruncatedResponseError(
            f"Completion was cut off by max_tokens before finishing "
            f"its JSON (finish_reason='length')."
        )


@retry(
    # See app.llm.gemini for why this only retries transient errors.
    retry=retry_if_exception(rate_limit_tracker.is_transient),
    stop=stop_after_attempt(next(p.retry.max_attempts for p in LLM_PROVIDERS if p.provider_id == "groq")),
    wait=wait_fixed(next(p.retry.wait_seconds for p in LLM_PROVIDERS if p.provider_id == "groq")),
    reraise=True,
)
def _generate_response(client: Groq, model: str, prompt: str, system_prompt: str, max_tokens: int):
    """
    max_tokens is capped well below the point where Groq's own
    output-tokens-per-minute (OTPM) pre-flight check starts rejecting
    the request outright -- confirmed directly in production logs:
    'Request too large for model `qwen/qwen3.6-27b`... on output
    tokens per minute (OTPM): Limit 1000, Requested 1164', for a
    response that only ever needed a small JSON object. Without an
    explicit cap, Groq's rate limiter has to assume the *model's own*
    default maximum output length when deciding whether a request
    fits the remaining per-minute budget -- for a reasoning-capable
    model like qwen3.6-27b, that assumed ceiling is large even though
    the actual answer is tiny, so the request gets rejected before
    generation even starts. Explicitly bounding it here lets Groq see
    the true (small) upper bound instead of the model's worst case.

    The cap is sized per caller (see GroqProvider.evaluate_job/
    evaluate_category_arbitration below), not a single shared
    constant, since evaluate_job's REQUIRED_KEYS response is
    materially larger (two free-text fields plus a list) than
    arbitration's three-field schema and needs more headroom to avoid
    truncating a genuine response mid-JSON.

    A response that hits this cap before finishing valid JSON is
    reported by Groq in one of two ways depending on timing: a 200 with
    finish_reason=='length' (caught by _raise_if_truncated after a
    successful return), or -- when json_object response_format is set,
    as here -- a server-side 400 json_validate_failed whose
    failed_generation text is 'max completion tokens reached before
    generating a valid document'. Both are the same truncation and must
    surface as TruncatedResponseError (never a permanent-failure
    classification in run_with_rotation); this try/except normalizes
    the 400 variant.
    """
    try:
        return client.chat.completions.create(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": system_prompt,
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            response_format={"type": "json_object"},
            max_tokens=max_tokens,
        )
    except Exception as exc:
        error_text = str(exc).lower()
        if "json_validate_failed" in error_text and "max completion tokens" in error_text:
            raise TruncatedResponseError(
                "Completion was cut off by max_tokens before finishing its "
                "JSON (Groq json_validate_failed: max completion tokens reached)."
            ) from exc
        raise


class GroqProvider(LLMProvider):

    id = "groq"

    def _candidates(self, thunk_factory):
        """(candidate_id, display_label, thunk) triples, one per
        (key, model) combination, in key-major/model-minor order.
        thunk_factory(client, model) must return a zero-argument
        callable performing that combination's actual request + parse.

        A single key keeps the historical ``groq-model-<model>``
        candidate ids (and cooldown keys); with multiple keys the key
        index is included so a bad key is cooled down independently of
        the others.
        """
        clients = _clients()
        single_key = len(clients) == 1
        candidates = []
        for key_index, client in enumerate(clients, start=1):
            for model in GROQ_MODELS:
                candidate_id = (
                    f"groq-model-{model}"
                    if single_key
                    else f"groq-key{key_index}-{model}"
                )
                display_label = (
                    f"model: {model}"
                    if single_key
                    else f"key #{key_index}, model: {model}"
                )
                candidates.append(
                    (candidate_id, display_label, thunk_factory(client, model))
                )
        return candidates

    def evaluate_job(self, text: str, filter_result: dict, system_prompt: str = None, deadline=None) -> dict:

        if system_prompt is None:
            system_prompt = GENERIC_SYSTEM_PROMPT
        prompt = build_prompt(text, filter_result)

        def make_thunk(client, model):
            def thunk():
                response = _generate_response(client, model, prompt, system_prompt, max_tokens=next(p.max_output_tokens for p in LLM_PROVIDERS if p.provider_id == "groq"))
                _raise_if_truncated(response)
                return parse_response(response.choices[0].message.content)
            return thunk

        result, _, _ = run_with_rotation("Groq", self._candidates(make_thunk), deadline=deadline)
        return result

    def evaluate_category_arbitration(
        self, text: str, candidates: list[dict], system_prompt: str = None, deadline=None
    ) -> dict:
        prompt = build_arbitration_prompt(text, candidates)
        allowed = {item["id"] for item in candidates}

        def make_thunk(client, model):
            def thunk():
                response = _generate_response(client, model, prompt, system_prompt, max_tokens=next(p.arbitration_max_output_tokens for p in LLM_PROVIDERS if p.provider_id == "groq"))
                _raise_if_truncated(response)
                return parse_arbitration_response(
                    response.choices[0].message.content, allowed
                )
            return thunk

        result, _, _ = run_with_rotation("Groq", self._candidates(make_thunk), deadline=deadline)
        return result


# Module-level singleton + free functions, kept for backward
# compatibility with existing callers/tests that import
# app.llm.groq.evaluate_job / evaluate_category_arbitration directly
# (and that monkeypatch app.llm.groq.CLIENT / CLIENTS / GROQ_MODELS --
# GroqProvider reads these module-level globals at call time, not at
# construction, so that monkeypatch pattern keeps working unchanged).
# CLIENT is the historical single-client seam; CLIENTS is the multi-key
# list built lazily from GROQ_API_KEY.
_provider = None

def _get_provider():
    global _provider
    if _provider is None:
        _provider = GroqProvider()
    return _provider


def evaluate_job(text: str, filter_result: dict, system_prompt: str = None, deadline=None) -> dict:
    return _get_provider().evaluate_job(text, filter_result, system_prompt, deadline=deadline)


def evaluate_category_arbitration(
    text: str, candidates: list[dict], system_prompt: str = None, deadline=None
) -> dict:
    return _get_provider().evaluate_category_arbitration(text, candidates, system_prompt, deadline=deadline)
