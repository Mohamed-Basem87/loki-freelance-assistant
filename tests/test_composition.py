"""State and cross-source dedup adapters follow their separate ports."""

import asyncio

from app.ports import DedupStore, StateStore


def test_json_state_store_implements_only_the_state_port():
    from app.adapters.state.json import JsonStateStore

    assert issubclass(JsonStateStore, StateStore)
    assert not issubclass(JsonStateStore, DedupStore)
    assert not hasattr(JsonStateStore, "claim_cross_source_project")


def test_state_dedup_store_claims_cross_source_identity_serially(tmp_path, monkeypatch):
    from app.adapters.state.dedup import StateDedupStore
    import app.services.state as state_module
    from app.services.state import StateManager

    monkeypatch.setattr(state_module, "STATE_FILE", tmp_path / "state.json")
    manager = StateManager()
    manager.load()
    dedup = StateDedupStore(manager)

    async def scenario():
        assert await dedup.claim_cross_source_project("marketplace-123", "job-a")
        assert await dedup.claim_cross_source_project("marketplace-123", "job-a")
        assert not await dedup.claim_cross_source_project("marketplace-123", "job-b")

    asyncio.run(scenario())


def test_compose_wires_state_and_dedup_to_the_shared_manager():
    import inspect

    import app.wiring.composition as composition_module

    source = inspect.getsource(composition_module.compose)
    assert "state = JsonStateStore(_state_manager)" in source
    assert "dedup = StateDedupStore(_state_manager)" in source
