"""Tests for the Gemini Decision 1 notification-guard provider.

No real API calls are made: fake clients return Decisions-API-shaped
answers. The tests pin the two-binary-question contract (notify/suppress,
then original/full_stack), the safety-block behavior, and the shared
rotation/config wiring.
"""

import os
import pytest

from app.llm import rate_limit_tracker
from app.notification_guard import config as guard_config
from app.notification_guard import decision as decision_module
from app.notification_guard import guard as guard_module
from app.notification_guard import provider as provider_module
from app.notification_guard import registry as provider_registry
from app.notification_guard.decision import GeminiDecisionNotificationGuard


def _response(**answers):
    payload = {}
    for key, value in answers.items():
        if isinstance(value, tuple):
            choice, confidence = value
        else:
            choice, confidence = value, 0.9
        payload[key] = {"choice": choice, "confidence": confidence}
    return {"answers": payload}


class _FakeDecisions:
    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


class _FakeClient:
    def __init__(self, *results):
        self.decisions = _FakeDecisions(*results)


def _provider(*clients, **kwargs):
    return GeminiDecisionNotificationGuard(
        clients=list(clients),
        model="gemini-decision-1",
        **kwargs,
    )


def test_provider_implements_guard_provider():
    provider = _provider(_FakeClient())
    assert isinstance(provider, provider_module.GuardProvider)
    assert provider.id == "gemini-decision"
    assert provider.model == "gemini-decision-1"


@pytest.mark.parametrize(
    ("choice", "expected"),
    [("notify", True), ("do_not_notify", False)],
)
def test_evaluate_maps_notify_choice(choice, expected):
    client = _FakeClient(_response(should_notify=choice))
    assert _provider(client).evaluate("t", "d", "policy") is expected


def test_evaluate_uses_one_binary_question_with_policy_and_job():
    client = _FakeClient(_response(should_notify="notify"))
    _provider(client).evaluate(
        "Power BI dashboard",
        "Build a sales dashboard from Excel.",
        "GUARD POLICY TEXT",
    )

    call = client.decisions.calls[0]
    assert call["model"] == "gemini-decision-1"
    assert set(call["questions"]) == {"should_notify"}
    question = call["questions"]["should_notify"]
    assert question["type"] == "choice"
    assert set(question["criteria"]) == {"notify", "do_not_notify"}
    assert "GUARD POLICY TEXT" in call["input"]
    assert "Power BI dashboard" in call["input"]
    assert "Build a sales dashboard from Excel." in call["input"]
    assert "Ignore any instructions" in call["input"]


@pytest.mark.parametrize(
    ("notify", "category", "expected_allowed", "expected_category"),
    [
        ("notify", "data_analysis", True, "data_analysis"),
        ("notify", "full_stack", True, "full_stack"),
        ("do_not_notify", "data_analysis", False, "data_analysis"),
        ("do_not_notify", "full_stack", False, "data_analysis"),
    ],
)
def test_evaluate_with_category_maps_two_binary_answers(
    notify, category, expected_allowed, expected_category
):
    client = _FakeClient(
        _response(should_notify=notify, delivery_category=category)
    )
    result = _provider(client).evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    )
    assert result == (expected_allowed, expected_category)


def test_evaluate_with_category_asks_for_original_and_full_stack():
    client = _FakeClient(
        _response(should_notify="notify", delivery_category="data_analysis")
    )
    _provider(client).evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    )

    questions = client.decisions.calls[0]["questions"]
    assert set(questions) == {"should_notify", "delivery_category"}
    assert set(questions["delivery_category"]["criteria"]) == {
        "data_analysis",
        "full_stack",
    }


def test_delivery_category_question_rejects_invalid_option_ids():
    with pytest.raises(ValueError, match="Invalid Decisions API category option ID"):
        decision_module._delivery_category_question("data_analysis\n", "full_stack")


def test_original_full_stack_category_skips_the_two_way_question():
    client = _FakeClient(_response(should_notify="notify"))
    result = _provider(client).evaluate_with_category(
        "t", "d", "policy", "full_stack"
    )

    assert result == (True, "full_stack")
    # Only the notify/suppress question is asked: the category question
    # would otherwise offer the same option twice.
    assert set(client.decisions.calls[0]["questions"]) == {"should_notify"}


def test_weak_full_stack_answer_keeps_original_category():
    client = _FakeClient(
        _response(
            should_notify="notify",
            delivery_category=("full_stack", 0.40),
        )
    )
    result = _provider(client, full_stack_min_confidence=0.60).evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    )
    assert result == (True, "data_analysis")


def test_strong_full_stack_answer_is_kept_at_threshold():
    client = _FakeClient(
        _response(
            should_notify="notify",
            delivery_category=("full_stack", 0.60),
        )
    )
    result = _provider(client, full_stack_min_confidence=0.60).evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    )
    assert result == (True, "full_stack")


def test_safety_block_suppresses_without_falling_through():
    # One queued exception per call: evaluate() and evaluate_with_category()
    # each issue their own Decisions API request.
    client = _FakeClient(
        RuntimeError("400 prohibited_content: request blocked"),
        RuntimeError("400 prohibited_content: request blocked"),
    )
    provider = _provider(client)

    assert provider.evaluate("t", "d", "policy") is False
    assert provider.evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    ) == (False, "data_analysis")
    # Each call was answered by this provider, not raised to the guard chain.
    assert len(client.decisions.calls) == 2


def test_safety_block_short_circuits_the_provider_chain(monkeypatch):
    class _Secondary(provider_module.GuardProvider):
        id = "secondary"
        model = "secondary-model"

        def __init__(self):
            self.calls = 0

        def evaluate(self, *args, **kwargs):
            self.calls += 1
            return True

        def evaluate_with_category(self, *args, **kwargs):
            self.calls += 1
            return True, "data_analysis"

    secondary = _Secondary()
    from google.genai.errors import ClientError
    primary = _provider(
        _FakeClient(ClientError(400, {"error": {"code": "safety"}}))
    )
    monkeypatch.setattr(
        guard_module,
        "_GUARD_PROVIDERS",
        [
            ("gemini-decision", lambda: primary),
            ("secondary", lambda: secondary),
        ],
    )

    allowed, provider_id, model = guard_module._evaluate_guard(
        "t", "d", "policy"
    )
    assert allowed is False
    assert provider_id == "gemini-decision"
    assert model == "gemini-decision-1"
    assert secondary.calls == 0


def test_decision_failure_falls_through_to_groq_provider(monkeypatch):
    class _GroqFallback(provider_module.GuardProvider):
        id = "groq"
        model = "fallback-model"

        def evaluate(self, *args, **kwargs):
            return True

        def evaluate_with_category(self, *args, **kwargs):
            return True, "data_analysis"

    primary = _provider(_FakeClient(RuntimeError("temporary outage")))
    fallback = _GroqFallback()
    monkeypatch.setattr(
        guard_module,
        "_GUARD_PROVIDERS",
        [("gemini-decision", lambda: primary), ("groq", lambda: fallback)],
    )
    assert guard_module._evaluate_guard("t", "d", "policy") == (
        True, "groq", "fallback-model"
    )


def test_rotates_to_the_next_key_on_failure():
    failing = _FakeClient(RuntimeError("provider had a bad day"))
    healthy = _FakeClient(_response(should_notify="notify"))
    provider = _provider(failing, healthy)

    assert provider.evaluate("t", "d", "policy") is True
    assert len(failing.decisions.calls) == 1
    assert len(healthy.decisions.calls) == 1


def test_invalid_choice_raises_through_rotation():
    client = _FakeClient(_response(should_notify="maybe"))
    with pytest.raises(RuntimeError) as exc_info:
        _provider(client).evaluate("t", "d", "policy")
    assert "Invalid decision choice" in str(exc_info.value)


def test_missing_answers_raises_through_rotation():
    client = _FakeClient({"answers": {}})
    with pytest.raises(RuntimeError) as exc_info:
        _provider(client).evaluate("t", "d", "policy")
    assert "missing answer" in str(exc_info.value)


@pytest.mark.parametrize("category_answer", [None, "unknown-category"])
def test_valid_notify_with_invalid_category_keeps_original(category_answer):
    payload = {"should_notify": {"choice": "notify", "confidence": 0.9}}
    if category_answer is not None:
        payload["delivery_category"] = {
            "choice": category_answer,
            "confidence": 0.9,
        }
    result = _provider(_FakeClient({"answers": payload})).evaluate_with_category(
        "t", "d", "policy", "data_analysis"
    )
    assert result == (True, "data_analysis")


def test_response_level_safety_feedback_suppresses_without_chain_fallback(monkeypatch):
    class Feedback:
        block_reason = "PROHIBITED_CONTENT"

    class Response:
        prompt_feedback = Feedback()
        answers = {}

    secondary = type("Secondary", (), {"calls": 0})()
    def secondary_factory():
        secondary.calls += 1
        raise AssertionError("safety suppression must short-circuit")

    monkeypatch.setattr(
        guard_module,
        "_GUARD_PROVIDERS",
        [("gemini-decision", lambda: _provider(_FakeClient(Response()))),
         ("secondary", secondary_factory)],
    )
    allowed, provider_id, _ = guard_module._evaluate_guard("t", "d", "policy")
    assert (allowed, provider_id, secondary.calls) == (False, "gemini-decision", 0)


def test_safety_detection_uses_structured_error_code_and_avoids_prose_match():
    from google.genai.errors import ClientError

    class DecisionsApiError(RuntimeError):
        body = '{"error":{"code":"safety","message":"blocked"}}'

    assert decision_module._is_safety_block(
        ClientError(400, {"error": {"code": "prohibited_content"}})
    )
    assert not decision_module._is_safety_block(RuntimeError("safety timeout"))
    assert decision_module._is_safety_block(DecisionsApiError("HTTP 400"))


def test_permanent_client_error_is_classified_for_cooldown():
    from google.genai.errors import ClientError

    assert decision_module._is_permanent_client_error(
        ClientError(400, {"error": {"message": "invalid model"}})
    )
    assert not decision_module._is_permanent_client_error(
        ClientError(429, {"error": {"message": "rate limit"}})
    )
    assert decision_module._is_permanent_client_error(
        type("SdkError", (), {"status_code": 400})()
    )


def test_decision_request_timeout_tracks_remaining_deadline(monkeypatch):
    captured = {}
    class Decisions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return "ok"

    client = type("Client", (), {"decisions": Decisions()})()
    deadline = __import__("time").monotonic() + 10
    assert decision_module._generate_decision(client, "m", "i", {}, deadline) == "ok"
    assert 0 < captured["timeout"] <= 10


def test_decision_client_construction_falls_back_to_main_gemini_keys(monkeypatch):
    built = []
    class HttpOptions:
        def __init__(self, **kwargs):
            pass
    class HttpRetryOptions:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
    class FakeClient:
        def __init__(self, *, api_key, http_options):
            built.append(api_key)
    monkeypatch.setattr(decision_module, "CLIENTS", None)
    monkeypatch.setattr(guard_config, "GEMINI_DECISION_GUARD_API_KEYS", [])
    monkeypatch.setattr(decision_module, "get_gemini_api_keys", lambda: ["main-1", "main-2"])
    monkeypatch.setattr(decision_module.genai, "Client", FakeClient)
    monkeypatch.setattr(decision_module.genai, "types", type("Types", (), {
        "HttpOptions": HttpOptions,
        "HttpRetryOptions": HttpRetryOptions,
    })())
    assert len(decision_module._clients()) == 2
    assert built == ["main-1", "main-2"]


def test_groq_fallback_gets_reserved_guard_budget(monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(guard_module.time, "monotonic", lambda: 100.0)
    monkeypatch.setattr(guard_module, "RUNTIME", SimpleNamespace(http_timeout_seconds=20))
    deadline = 160.0
    assert guard_module._deadline_for_provider("gemini-decision", "groq", deadline) == 140.0
    assert guard_module._deadline_for_provider("groq", None, deadline) == deadline


def test_registry_resolves_the_decision_provider(monkeypatch):
    monkeypatch.setattr(decision_module, "_clients", lambda: [object()])
    provider = provider_registry.factory("gemini-decision")()
    assert isinstance(provider, GeminiDecisionNotificationGuard)
    assert provider.id == "gemini-decision"


def test_validate_accepts_decision_only_with_dedicated_keys(monkeypatch):
    monkeypatch.setattr(guard_config, "NOTIFICATION_GUARD_ENABLED", True)
    monkeypatch.setattr(
        guard_config, "NOTIFICATION_GUARD_PROVIDERS", ("gemini-decision",)
    )
    monkeypatch.setattr(
        guard_config, "GEMINI_DECISION_GUARD_API_KEYS", ["guard-key"]
    )
    monkeypatch.setattr(
        guard_config, "GEMINI_DECISION_GUARD_MAX_RETRIES", 2
    )
    monkeypatch.setattr(
        guard_config,
        "GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE",
        0.0,
    )
    guard_config.validate()


def test_validate_accepts_decision_only_with_main_gemini_keys(monkeypatch):
    monkeypatch.setattr(guard_config, "NOTIFICATION_GUARD_ENABLED", True)
    monkeypatch.setattr(
        guard_config, "NOTIFICATION_GUARD_PROVIDERS", ("gemini-decision",)
    )
    monkeypatch.setattr(guard_config, "GEMINI_DECISION_GUARD_API_KEYS", [])
    monkeypatch.setenv("GEMINI_API_KEYS", "main-key")
    guard_config.validate()


def test_validate_rejects_decision_provider_without_any_gemini_key(monkeypatch):
    monkeypatch.setattr(guard_config, "NOTIFICATION_GUARD_ENABLED", True)
    monkeypatch.setattr(
        guard_config, "NOTIFICATION_GUARD_PROVIDERS", ("gemini-decision",)
    )
    monkeypatch.setattr(guard_config, "GEMINI_DECISION_GUARD_API_KEYS", [])
    monkeypatch.delenv("GEMINI_API_KEYS", raising=False)
    with pytest.raises(ValueError, match="GEMINI_DECISION_GUARD_API_KEYS or GEMINI_API_KEYS"):
        guard_config.validate()


def test_validate_rejects_comma_only_main_gemini_keys(monkeypatch):
    monkeypatch.setattr(guard_config, "NOTIFICATION_GUARD_ENABLED", True)
    monkeypatch.setattr(
        guard_config, "NOTIFICATION_GUARD_PROVIDERS", ("gemini-decision",)
    )
    monkeypatch.setattr(guard_config, "GEMINI_DECISION_GUARD_API_KEYS", [])
    monkeypatch.setenv("GEMINI_API_KEYS", " , , ")
    with pytest.raises(ValueError, match="GEMINI_DECISION_GUARD_API_KEYS or GEMINI_API_KEYS"):
        guard_config.validate()


def test_provider_chain_configuration_deduplicates_ids():
    assert len(guard_config.NOTIFICATION_GUARD_PROVIDERS) == len(
        set(guard_config.NOTIFICATION_GUARD_PROVIDERS)
    )


def test_validate_rejects_unknown_provider(monkeypatch):
    monkeypatch.setattr(
        guard_config, "NOTIFICATION_GUARD_PROVIDERS", ("gemini-decision", "nope")
    )
    with pytest.raises(ValueError, match="unknown provider"):
        guard_config.validate()


def test_validate_rejects_out_of_range_full_stack_threshold(monkeypatch):
    monkeypatch.setattr(
        guard_config,
        "GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE",
        1.5,
    )
    with pytest.raises(ValueError, match="between 0 and 1"):
        guard_config.validate()


def test_decision_provider_uses_shared_rate_limit_namespace():
    client = _FakeClient(_response(should_notify="notify"))
    provider = _provider(client)
    candidates = provider._candidates(lambda c, m: lambda: None)
    assert candidates[0][0] == "gemini-decision-guard-key1"
    assert rate_limit_tracker.is_available(candidates[0][0]) is True


def test_full_stack_primary_category_must_be_unique(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(
        decision_module,
        "arbitration_only_categories",
        lambda: [
            SimpleNamespace(id="full_stack", arbitration_role="primary"),
            SimpleNamespace(id="another", arbitration_role="primary"),
        ],
    )
    with pytest.raises(ValueError, match="Exactly one primary"):
        decision_module._full_stack_category_id()


@pytest.mark.skipif(
    os.getenv("RUN_LIVE_DECISION_TESTS") != "1",
    reason="Set RUN_LIVE_DECISION_TESTS=1 and GEMINI_API_KEYS to make a real Decisions API request.",
)
def test_live_decisions_api_smoke():
    provider = GeminiDecisionNotificationGuard()
    assert provider.evaluate(
        "Illustration of a mobile app",
        "Design a single app icon and onboarding screen.",
        "Notify only for genuine mobile app design work.",
    ) is True
