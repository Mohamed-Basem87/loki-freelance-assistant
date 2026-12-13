"""Gemini Decision 1 notification-guard provider.

This is the Decisions API counterpart to ``app.notification_guard.groq``.
It reuses the same two-method ``GuardProvider`` contract, the same bounded
input built by ``app.notification_guard.prompt``, and the same shared
key-rotation/timeout machinery as the main Gemini provider, but it asks
two independent binary questions instead of requesting a JSON document:

1. ``should_notify``      -- notify vs. do_not_notify
2. ``delivery_category``  -- original category vs. full_stack

The category answer is only applied when the first answer is ``notify``.
Splitting the old three-way guard decision into two binary questions
avoids a low-confidence plurality deciding whether a job is delivered.
"""

from google import genai
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_fixed

from app.domain.categories.registry import arbitration_only_categories
from app.infra.config import get_gemini_api_keys
from app.infra.runtime_config import LLM_PROVIDERS, RUNTIME
from app.llm import rate_limit_tracker
from app.llm.rotation import run_with_rotation
from app.notification_guard import config as guard_config
from app.notification_guard.prompt import build_prompt
from app.notification_guard.provider import GuardProvider


# The same bounded-HTTP-lifetime policy as app.llm.gemini: a synchronous
# guard call runs on a worker thread, and asyncio.wait_for cannot cancel a
# thread blocked in the SDK. The SDK-level timeout is what makes the call
# return; the retry/rotation layers then classify the failure normally.
_HTTP_TIMEOUT_SECONDS = float(RUNTIME.http_timeout_seconds)

# google-genai's HttpOptions.timeout is in milliseconds.
_HTTP_TIMEOUT_MILLISECONDS = int(_HTTP_TIMEOUT_SECONDS * 1000)

_DECISION_LABEL = "Gemini Decision guard"

# Decisions API safety blocks come back as HTTP 400 with a named code.
# They are content-based, not transient, and must suppress rather than
# falling through to the Groq fallback (which could otherwise deliver a
# prohibited posting).
_SAFETY_BLOCK_MARKERS = (
    "prohibited_content",
    "content_blocked",
    "image_safety",
    "blocklist",
    "safety",
)

_NOTIFY = "notify"
_DO_NOT_NOTIFY = "do_not_notify"


CLIENTS = None


def _api_keys() -> list[str]:
    """Guard keys, falling back to the main pipeline's Gemini keys."""
    if guard_config.GEMINI_DECISION_GUARD_API_KEYS:
        return list(guard_config.GEMINI_DECISION_GUARD_API_KEYS)
    return get_gemini_api_keys()


def _clients():
    global CLIENTS
    if CLIENTS is None:
        CLIENTS = [
            genai.Client(
                api_key=key,
                http_options=genai.types.HttpOptions(
                    api_version="v1beta",
                    timeout=_HTTP_TIMEOUT_MILLISECONDS,
                ),
            )
            for key in _api_keys()
        ]
    return CLIENTS


@retry(
    retry=retry_if_exception(rate_limit_tracker.is_transient),
    stop=stop_after_attempt(guard_config.GEMINI_DECISION_GUARD_MAX_RETRIES),
    wait=wait_fixed(
        next(
            (
                p.retry.wait_seconds
                for p in LLM_PROVIDERS
                if p.provider_id == "gemini"
            ),
            1,
        )
    ),
    reraise=True,
)
def _generate_decision(client, model: str, input_text: str, questions: dict):
    return client.decisions.create(
        model=model,
        input=input_text,
        questions=questions,
    )


def _is_safety_block(exc: Exception) -> bool:
    text = str(exc).lower()
    return any(marker in text for marker in _SAFETY_BLOCK_MARKERS)


def _answer_field(answer, name: str):
    if isinstance(answer, dict):
        return answer.get(name)
    return getattr(answer, name, None)


def _choice_answer(response, key: str, allowed: set[str]) -> tuple[str, float]:
    answers = response.get("answers") if isinstance(response, dict) else getattr(response, "answers", None)
    if answers is None:
        raise ValueError("Decision response has no answers")

    try:
        answer = answers[key]
    except (KeyError, TypeError):
        answer = getattr(answers, key, None)
    if answer is None:
        raise ValueError(f"Decision response is missing answer {key!r}")

    choice = _answer_field(answer, "choice")
    if not isinstance(choice, str) or choice not in allowed:
        raise ValueError(f"Invalid decision choice for {key!r}: {choice!r}")

    confidence = _answer_field(answer, "confidence")
    try:
        confidence = float(confidence)
    except (TypeError, ValueError):
        confidence = 0.0
    return choice, confidence


def _build_input(system_prompt: str, title: str, description: str) -> str:
    policy = (system_prompt or "").strip()
    return (
        "You are the final notification guard for a freelance job monitoring "
        "system. Apply the guard policy below to the job posting.\n\n"
        "<GuardPolicy>\n"
        f"{policy}\n"
        "</GuardPolicy>\n\n"
        "The policy above may contain a legacy JSON output format. Ignore "
        "that output format; the answer is returned through the typed "
        "questions instead.\n\n"
        + build_prompt(title, description)
    )


def _should_notify_question() -> dict:
    return {
        "type": "choice",
        "instructions": (
            "Should this job posting be delivered to subscribers under the "
            "guard policy above? Choose notify only when the primary "
            "deliverable genuinely qualifies. Choose do_not_notify when it "
            "is out of scope, not a genuine match, or a prohibited "
            "deliverable."
        ),
        "criteria": {
            _NOTIFY: (
                "The primary deliverable genuinely qualifies under the guard "
                "policy above."
            ),
            _DO_NOT_NOTIFY: (
                "The posting is out of scope, is not a genuine match, or asks "
                "for a prohibited deliverable."
            ),
        },
    }


def _delivery_category_question(original_category_id: str, full_stack_id: str) -> dict:
    return {
        "type": "choice",
        "instructions": (
            "Assuming this job is delivered, which category fits its primary "
            f"deliverable: the original category {original_category_id!r} or "
            f"{full_stack_id!r}? Choose {full_stack_id!r} only when the work "
            "genuinely spans multiple layers; otherwise choose the original "
            "category."
        ),
        "criteria": {
            original_category_id: (
                "The job is genuinely work in the original category and should "
                "be delivered under it."
            ),
            full_stack_id: (
                "The job genuinely spans multiple layers and should be "
                "delivered as full_stack."
            ),
        },
    }


def _full_stack_category_id() -> str:
    profiles = [
        profile
        for profile in arbitration_only_categories()
        if profile.arbitration_role == "primary"
    ]
    if not profiles:
        raise ValueError(
            "No primary arbitration-only category is registered "
            "(arbitration_role='primary')"
        )
    return profiles[0].id


class GeminiDecisionNotificationGuard(GuardProvider):

    id = "gemini-decision"

    def __init__(
        self,
        *,
        clients=None,
        model=None,
        full_stack_min_confidence=None,
    ):
        self.model = (
            model
            or guard_config.GEMINI_DECISION_GUARD_MODEL
            or "gemini-decision-1"
        )
        self.clients = list(_clients() if clients is None else clients)
        self.full_stack_min_confidence = (
            float(guard_config.GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE)
            if full_stack_min_confidence is None
            else float(full_stack_min_confidence)
        )

    def _candidates(self, thunk_factory):
        return [
            (
                f"gemini-decision-guard-key{key_index}",
                f"key #{key_index}, model: {self.model}",
                thunk_factory(client, self.model),
            )
            for key_index, client in enumerate(self.clients, start=1)
        ]

    def evaluate(self, title: str, description: str, system_prompt: str, deadline=None) -> bool:
        input_text = _build_input(system_prompt, title, description)
        questions = {"should_notify": _should_notify_question()}

        def make_thunk(client, model):
            def thunk():
                try:
                    response = _generate_decision(
                        client, model, input_text, questions
                    )
                except Exception as exc:
                    if _is_safety_block(exc):
                        return False
                    raise
                choice, _ = _choice_answer(
                    response,
                    "should_notify",
                    {_NOTIFY, _DO_NOT_NOTIFY},
                )
                return choice == _NOTIFY

            return thunk

        result, _, _ = run_with_rotation(
            _DECISION_LABEL,
            self._candidates(make_thunk),
            mark_unknown_as_permanent=False,
            deadline=deadline,
        )
        return result

    def evaluate_with_category(
        self,
        title: str,
        description: str,
        system_prompt: str,
        original_category_id: str,
        deadline=None,
    ) -> tuple[bool, str]:
        if not original_category_id:
            raise ValueError("original_category_id is required")

        full_stack_id = _full_stack_category_id()

        # full_stack is arbitration-only, so a deterministic keyword match
        # can never hand it to the guard. Keep this branch anyway: a direct
        # caller (or a future tiering change) must not produce a
        # single-option decision question, which the Decisions API would
        # reject and the guard would then fail-closed on.
        if original_category_id == full_stack_id:
            allowed = self.evaluate(
                title, description, system_prompt, deadline=deadline
            )
            return allowed, original_category_id

        input_text = _build_input(system_prompt, title, description)
        questions = {
            "should_notify": _should_notify_question(),
            "delivery_category": _delivery_category_question(
                original_category_id, full_stack_id
            ),
        }

        def make_thunk(client, model):
            def thunk():
                try:
                    response = _generate_decision(
                        client, model, input_text, questions
                    )
                except Exception as exc:
                    if _is_safety_block(exc):
                        return False, original_category_id
                    raise

                notify_choice, _ = _choice_answer(
                    response,
                    "should_notify",
                    {_NOTIFY, _DO_NOT_NOTIFY},
                )
                if notify_choice == _DO_NOT_NOTIFY:
                    return False, original_category_id

                category, confidence = _choice_answer(
                    response,
                    "delivery_category",
                    {original_category_id, full_stack_id},
                )
                if (
                    category == full_stack_id
                    and self.full_stack_min_confidence > 0
                    and confidence < self.full_stack_min_confidence
                ):
                    # Weak full_stack evidence: keep the job deliverable but
                    # leave it under its original category rather than
                    # rerouting it on a low-confidence plurality.
                    category = original_category_id
                return True, category

            return thunk

        result, _, _ = run_with_rotation(
            _DECISION_LABEL,
            self._candidates(make_thunk),
            mark_unknown_as_permanent=False,
            deadline=deadline,
        )
        return result
