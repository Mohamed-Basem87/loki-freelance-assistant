"""Tests for the Gemini Decision 1 notification-guard provider.

No real API calls are made: fake clients return Decisions-API-shaped
answers. The tests pin the two-binary-question contract (notify/suppress,
then original/full_stack), the safety-block behavior, and the shared
rotation/config wiring.
"""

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
    primary = _provider(
        _FakeClient(RuntimeError("safety: blocked by content policy"))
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
