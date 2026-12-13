"""
app.llm.groq tests. Same pattern as test_llm_gemini.py: app.llm.groq.
CLIENT is monkeypatched with a fake object recording how it was
called, so the default (offline) test suite never makes a real Groq
API call.
"""

import json
import os

import pytest

from app.domain.filters import keyword_filter
from app.domain.categories.data_analysis.profile import PROFILE
from app.llm import groq
from app.llm.utils import GENERIC_SYSTEM_PROMPT


TEXT = """
Need a Power BI dashboard built from an Excel sales dataset.
The dashboard should include KPIs, charts, slicers,
and DAX measures.
"""

FILTER_RESULT = keyword_filter(TEXT, title="Power BI Dashboard Needed", profile=PROFILE)

_VALID_RESPONSE_JSON = json.dumps(
    {
        "decision": "accept",
        "confidence": 0.9,
        "project_type": "Business Intelligence",
        "primary_deliverable": "Power BI dashboard",
        "reason": "Primary deliverable is a BI dashboard with DAX measures.",
        "skills_detected": ["Power BI", "DAX"],
    }
)


class _FakeMessage:
    def __init__(self, content):
        self.content = content


class _FakeChoice:
    def __init__(self, content, finish_reason="stop"):
        self.message = _FakeMessage(content)
        self.finish_reason = finish_reason


class _FakeCompletionResponse:
    def __init__(self, content):
        self.choices = [_FakeChoice(content)]


class _FakeCompletions:
    def __init__(self, responses):
        # `responses` is a list of either a JSON string (success) or
        # an Exception instance (failure), consumed in call order --
        # models are tried in app.llm.groq.GROQ_MODELS order.
        self._responses = list(responses)
        self.calls = []

    def create(self, *, model, messages, response_format=None, max_tokens=None):
        self.calls.append(
            {
                "model": model,
                "messages": messages,
                "response_format": response_format,
                "max_tokens": max_tokens,
            }
        )
        outcome = self._responses.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return _FakeCompletionResponse(outcome)


class _FakeChat:
    def __init__(self, completions):
        self.completions = completions


class _FakeClient:
    def __init__(self, responses):
        self.completions = _FakeCompletions(responses)
        self.chat = _FakeChat(self.completions)


def test_groq_request_has_system_and_user_roles(monkeypatch):
    fake_client = _FakeClient([_VALID_RESPONSE_JSON])
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    result = groq.evaluate_job(TEXT, FILTER_RESULT)

    assert result["decision"] == "accept"
    assert len(fake_client.completions.calls) == 1

    call = fake_client.completions.calls[0]
    assert call["model"] == groq.GROQ_MODELS[0]

    roles = [m["role"] for m in call["messages"]]
    assert roles == ["system", "user"]
    assert call["messages"][0]["content"] == GENERIC_SYSTEM_PROMPT
    assert "Power BI dashboard" in call["messages"][1]["content"]


def test_groq_rotates_across_models_on_failure(monkeypatch):
    fake_client = _FakeClient(
        [
            RuntimeError("model 1 down"),
            RuntimeError("model 2 down"),
            _VALID_RESPONSE_JSON,
        ]
    )
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    result = groq.evaluate_job(TEXT, FILTER_RESULT)

    assert result["decision"] == "accept"
    assert len(fake_client.completions.calls) == 3
    # Only the first 3 models are expected to have been tried -- the
    # 3rd call succeeds, so the loop stops there regardless of how
    # many more models GROQ_MODELS happens to have configured after
    # it (not hardcoding the full list length here, since that's an
    # operator config choice, not something this test should pin).
    assert (
        [c["model"] for c in fake_client.completions.calls]
        == list(groq.GROQ_MODELS[:3])
    )


def test_groq_raises_after_all_models_fail(monkeypatch):
    fake_client = _FakeClient(
        [RuntimeError(f"{m} down") for m in groq.GROQ_MODELS]
    )
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    with pytest.raises(RuntimeError, match="down"):
        groq.evaluate_job(TEXT, FILTER_RESULT)

    assert len(fake_client.completions.calls) == len(groq.GROQ_MODELS)


def test_groq_400_json_validate_failed_is_raised_as_truncation(monkeypatch):
    """Groq's json_object validation truncates a response that hits
    max_tokens before finishing valid JSON, but reports it as a server-side
    400 json_validate_failed with 'max completion tokens reached' text --
    NOT as a 200 with finish_reason=='length'. _generate_response must
    normalize that 400 into TruncatedResponseError (so run_with_rotation
    treats it as a per-request response-length issue, never a permanent
    candidate failure), exactly like the finish_reason path.

    The function-level TruncatedResponseError is caught by run_with_rotation,
    which accumulates failures and ultimately raises RuntimeError wrapping
    them -- so the public surface is RuntimeError, not TruncatedResponseError.
    The key invariant is that the candidate is NOT marked permanently broken
    (available again immediately), verified by checking
    rate_limit_tracker.is_available returns True for the candidate id after
    the rotation fails."""
    from app.llm import rate_limit_tracker

    error_text = (
        "{'error': {'message': \"Failed to generate JSON. Please adjust your "
        "prompt. See 'failed_generation' for more details.\", 'type': "
        "'invalid_request_error', 'code': 'json_validate_failed', "
        "'failed_generation': 'max completion tokens reached before generating "
        "a valid document'}}"
    )

    class _Raises400(RuntimeError):
        def __init__(self, msg):
            super().__init__(f"Error code: 400 - {msg}")

    fake_client = _FakeClient([_Raises400(error_text)] * len(groq.GROQ_MODELS))
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    with pytest.raises(RuntimeError, match="All Groq candidates failed"):
        groq.evaluate_job(TEXT, FILTER_RESULT)

    for model in groq.GROQ_MODELS:
        candidate_id = f"groq-model-{model}"
        assert rate_limit_tracker.is_available(candidate_id), (
            f"candidate {candidate_id} must NOT be marked permanently broken "
            f"after a truncation -- it should be available for the next call"
        )


def test_groq_400_json_validate_failed_without_truncation_text_passes_through(monkeypatch):
    """A 400 json_validate_failed whose cause is NOT a token cap (e.g. a
    genuinely malformed schema the prompt cannot satisfy) is a real candidate
    problem and must NOT be rewritten as TruncatedResponseError -- it should
    propagate unchanged so run_with_rotation's mark_permanently_broken
    classification applies."""
    error_text = (
        "{'error': {'message': \"Failed to validate JSON. Please adjust your "
        "prompt.\", 'type': 'invalid_request_error', 'code': "
        "'json_validate_failed', 'failed_generation': ''}}"
    )

    fake_client = _FakeClient(
        [RuntimeError(f"Error code: 400 - {error_text}")] * len(groq.GROQ_MODELS)
    )
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    with pytest.raises(RuntimeError, match="All Groq candidates failed"):
        groq.evaluate_job(TEXT, FILTER_RESULT)


_VALID_ARBITRATION_RESPONSE_JSON = json.dumps(
    {
        "selected_category": "data_analysis",
        "confidence": 88,
        "reason": "Primary deliverable is a BI dashboard.",
    }
)

_ARBITRATION_CANDIDATES = [
    {
        "id": "data_analysis",
        "name": "Data Analysis",
        "description": "Analytics and BI.",
        "arbitration_context": "Primary deliverable is analysis or BI.",
        "result": {"reason": "mixed signals", "categories": ["power_bi"], "negative_categories": []},
    },
]


def test_groq_module_level_arbitration_initializes_provider_lazily(monkeypatch):
    """Direct regression test for the P0 defect: the module-level
    evaluate_category_arbitration() compatibility function called
    `_provider.evaluate_category_arbitration(...)` directly while
    `_provider` was still `None` (only evaluate_job() went through the
    lazy `_get_provider()` accessor). Since app.llm.manager's Groq
    arbitration fallback calls this exact module-level function, and
    nothing calls evaluate_job() first to incidentally initialize
    `_provider`, every real arbitration request raised AttributeError
    before ever reaching the SDK. This test resets `_provider` to None
    (its true module-load state) and asserts the fake client actually
    receives the arbitration request.
    """
    monkeypatch.setattr(groq, "_provider", None)
    fake_client = _FakeClient([_VALID_ARBITRATION_RESPONSE_JSON])
    monkeypatch.setattr(groq, "CLIENT", fake_client)

    result = groq.evaluate_category_arbitration(
        TEXT, _ARBITRATION_CANDIDATES, "system prompt"
    )

    assert result["selected_category"] == "data_analysis"
    assert len(fake_client.completions.calls) == 1
    assert groq._provider is not None


def test_groq_rotates_across_keys_before_retrying_a_model(monkeypatch):
    key_one = _FakeClient(
        [RuntimeError(f"{m} down") for m in groq.GROQ_MODELS]
    )
    key_two = _FakeClient([_VALID_RESPONSE_JSON])
    monkeypatch.setattr(groq, "CLIENT", None)
    monkeypatch.setattr(groq, "CLIENTS", [key_one, key_two])

    result = groq.evaluate_job(TEXT, FILTER_RESULT)

    assert result["decision"] == "accept"
    assert [c["model"] for c in key_one.completions.calls] == list(
        groq.GROQ_MODELS
    )
    assert len(key_two.completions.calls) == 1
    assert key_two.completions.calls[0]["model"] == groq.GROQ_MODELS[0]


def test_groq_multi_key_candidate_ids_include_the_key_index(monkeypatch):
    monkeypatch.setattr(groq, "CLIENT", None)
    monkeypatch.setattr(groq, "CLIENTS", [object(), object()])

    candidates = groq.GroqProvider()._candidates(
        lambda client, model: lambda: None
    )

    assert [candidate_id for candidate_id, _, _ in candidates] == [
        f"groq-key{key}-{model}"
        for key in (1, 2)
        for model in groq.GROQ_MODELS
    ]


def test_groq_single_key_keeps_legacy_candidate_ids(monkeypatch):
    monkeypatch.setattr(groq, "CLIENT", None)
    monkeypatch.setattr(groq, "CLIENTS", [object()])

    candidates = groq.GroqProvider()._candidates(
        lambda client, model: lambda: None
    )

    assert [candidate_id for candidate_id, _, _ in candidates] == [
        f"groq-model-{model}" for model in groq.GROQ_MODELS
    ]


def test_groq_api_keys_are_comma_separated(monkeypatch):
    from app.infra import config as infra_config

    monkeypatch.setenv("GROQ_API_KEY", " key1, key2 ,, key1, key3 ")
    assert infra_config.get_groq_api_keys() == ["key1", "key2", "key3"]
    # Backward-compatible single-key accessor.
    assert infra_config.get_groq_api_key() == "key1"


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_LLM_TESTS") != "1",
    reason=(
        "Live-provider integration test -- makes a real Groq API "
        "call. Opt in explicitly with RUN_LIVE_LLM_TESTS=1 and a real "
        "GROQ_API_KEY in .env; never runs as part of the default "
        "offline test suite."
    ),
)
def test_groq_live_call_returns_a_valid_decision():
    result = groq.evaluate_job(TEXT, FILTER_RESULT)
    assert result["decision"] in {"accept", "reject"}
