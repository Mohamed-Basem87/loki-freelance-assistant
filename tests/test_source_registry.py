import pytest

from app.adapters.sources.registry import active_ids, build, register


def test_build_uses_composition_registered_factory():
    source = object()
    register("test_source", lambda **kw: source)
    assert build("test_source") is source


def test_build_without_registered_factory_raises():
    with pytest.raises(KeyError, match="no registered factory"):
        build("unregistered_source")


def test_marketplace_snapshot_source_normalization_preserves_identity():
    from app.adapters.sources.scraper_file import MostaqlFileJobSource

    source = MostaqlFileJobSource(client=object())
    record = {
        "title": "T",
        "description": "D",
        "source": "Mostaql",
        "url": "https://mostaql.example/project/abc",
    }
    normalized = source.normalize(record)
    assert normalized["job_id"] == record["url"]
    assert normalized["identity_source"] == "mostaql"


def test_job_sources_env_selector_is_authoritative(monkeypatch):
    import importlib
    import app.infra.runtime_config as rc

    monkeypatch.setenv("JOB_SOURCES", "mostaql")
    reloaded = importlib.reload(rc)
    try:
        assert tuple(cfg.id for cfg in reloaded.JOB_SOURCES) == ("mostaql",)
        assert active_ids() == ("mostaql",)
    finally:
        monkeypatch.delenv("JOB_SOURCES", raising=False)
        importlib.reload(rc)


def test_job_sources_env_selector_rejects_unknown_source(monkeypatch):
    import importlib
    import app.infra.runtime_config as rc

    monkeypatch.setenv("JOB_SOURCES", "does_not_exist")
    with pytest.raises(ValueError, match="JOB_SOURCES"):
        importlib.reload(rc)
    monkeypatch.delenv("JOB_SOURCES", raising=False)
    importlib.reload(rc)


def test_all_six_scraper_sources_are_active_by_default():
    assert {
        "mostaql", "kafiil", "nafezly", "linkedin", "wuzzuf", "upwork"
    } <= set(active_ids())
    assert "freelancer" not in set(active_ids())


def test_channel_source_profile_remains_available_for_routing():
    from app.domain.source_ids import CHANNELS_SOURCE_ID
    from app.infra.runtime_config import source_profile

    profile = source_profile(CHANNELS_SOURCE_ID)
    assert profile is not None
    assert profile.display_name == "Whatsapp/Telegram Channels"
