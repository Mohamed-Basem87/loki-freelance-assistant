"""Regression tests for StateManager persistence and the cross-source dedup
expiration index.

Covers: exact 30-day TTL / claim ownership, per-lookup expiry between cleanup
passes, old list-format migration, atomic UTF-8 saves + backup recovery, no
unnecessary saves, and O(log N) (never O(N) per claim) pruning on large states.
"""

import json

import pytest

import app.services.state as state_module
from app.services.state import StateCorruptionError, StateManager


@pytest.fixture()
def isolated_state_file(tmp_path, monkeypatch):
    fake_state_file = tmp_path / "state.json"
    monkeypatch.setattr(state_module, "STATE_FILE", fake_state_file)
    return fake_state_file


class CountingDict(dict):
    """Records full-iteration attempts so tests can prove no O(N) scan."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.iterations = 0

    def __iter__(self):
        self.iterations += 1
        return super().__iter__()

    def items(self):
        self.iterations += 1
        return super().items()

    def keys(self):
        self.iterations += 1
        return super().keys()

    def values(self):
        self.iterations += 1
        return super().values()


def test_exact_ttl_expiry_and_claim_ownership(isolated_state_file, monkeypatch):
    now = 1_700_000_000.0
    monkeypatch.setattr(state_module.time, "time", lambda: now)

    manager = StateManager()
    manager.load()
    ttl = state_module._CROSS_SOURCE_TTL_SECONDS
    key = state_module._CROSS_SOURCE_SEEN_KEY

    # Fresh claim: owned by job-a; same UUID retries, other UUID rejected.
    assert manager.claim_cross_source_project("fresh", "job-a") is True
    assert manager.claim_cross_source_project("fresh", "job-a") is True
    assert manager.claim_cross_source_project("fresh", "job-b") is False
    assert manager.data[key]["fresh"]["job_uuid"] == "job-a"

    # Exact boundary: claimed_at == now - ttl is NOT expired (strict < cutoff).
    manager.data[key]["boundary"] = {
        "job_uuid": "job-boundary",
        "claimed_at": now - ttl,
    }
    assert manager.claim_cross_source_project("boundary", "job-other") is False

    # Just past the boundary: expired, reclaimable by a different UUID.
    manager.data[key]["expired"] = {
        "job_uuid": "job-old",
        "claimed_at": now - ttl - 0.001,
    }
    assert manager.claim_cross_source_project("expired", "job-new") is True
    assert manager.data[key]["expired"]["job_uuid"] == "job-new"
    assert manager.data[key]["expired"]["claimed_at"] == now

    # Same UUID reclaiming its own already-expired claim also works.
    manager.data[key]["expired-own"] = {
        "job_uuid": "job-same",
        "claimed_at": now - ttl - 100,
    }
    assert manager.claim_cross_source_project("expired-own", "job-same") is True
    assert manager.data[key]["expired-own"]["claimed_at"] == now


def test_expiry_works_even_between_cleanup_passes(isolated_state_file, monkeypatch):
    """An externally injected expired claim must be reclaimable immediately,
    even while its heap entry has not been popped by a cleanup pass."""
    now = 1_700_000_000.0
    monkeypatch.setattr(state_module.time, "time", lambda: now)

    manager = StateManager()
    manager.load()
    ttl = state_module._CROSS_SOURCE_TTL_SECONDS
    key = state_module._CROSS_SOURCE_SEEN_KEY

    # Build the heap index with project "early" inside the TTL window.
    manager.data.setdefault(key, {})["early"] = {
        "job_uuid": "job-early",
        "claimed_at": now,
    }
    assert manager.claim_cross_source_project("early", "job-other") is False

    # Mutate its claimed_at in place to be expired without changing dict size,
    # so the index has no way to notice until lookup.
    manager.data[key]["early"]["claimed_at"] = now - ttl - 1.0
    assert manager.claim_cross_source_project("early", "job-new") is True
    assert manager.data[key]["early"]["job_uuid"] == "job-new"
    assert manager.data[key]["early"]["claimed_at"] == now


def test_expiration_index_verifies_claimed_at_before_deleting(isolated_state_file, monkeypatch):
    """Stale heap entries must never delete a record whose claimed_at was
    changed in place."""
    now = 1_700_000_000.0
    monkeypatch.setattr(state_module.time, "time", lambda: now)

    manager = StateManager()
    manager.load()
    ttl = state_module._CROSS_SOURCE_TTL_SECONDS
    key = state_module._CROSS_SOURCE_SEEN_KEY

    # Build the heap with an expired timestamp (relative to `now`) while
    # calling prune at an earlier time so nothing is deleted yet.
    earlier = now - ttl - 200
    manager.data.setdefault(key, {})["refreshed"] = {
        "job_uuid": "job-a",
        "claimed_at": now - ttl - 100,
    }
    assert manager._prune_cross_source_seen(earlier) is manager.data[key]

    # Refresh the record in place (same dict size/identity): the stale heap
    # entry must not delete the fresh claim.
    manager.data[key]["refreshed"]["claimed_at"] = now
    manager._prune_cross_source_seen(now)
    assert manager.data[key]["refreshed"]["job_uuid"] == "job-a"
    assert manager.claim_cross_source_project("refreshed", "job-a") is True
    assert manager.claim_cross_source_project("refreshed", "job-b") is False

    # A genuinely expired claim whose timestamp changed to another expired
    # timestamp is still pruned by the heap pass.
    manager.data[key]["still-expired"] = {
        "job_uuid": "job-old",
        "claimed_at": now - ttl - 300,
    }
    manager._prune_cross_source_seen(earlier)
    manager.data[key]["still-expired"]["claimed_at"] = now - ttl - 50
    manager._prune_cross_source_seen(now)
    assert "still-expired" not in manager.data[key]


def test_old_list_format_migration_still_works(isolated_state_file):
    now = 1_700_000_000.0
    manager = StateManager()
    manager.load()
    manager.data[state_module._CROSS_SOURCE_SEEN_KEY] = ["100", "200", 300]

    migrated = manager._prune_cross_source_seen(now)
    assert migrated == {
        "100": {"job_uuid": "", "claimed_at": now},
        "200": {"job_uuid": "", "claimed_at": now},
        "300": {"job_uuid": "", "claimed_at": now},
    }
    assert manager.data[state_module._CROSS_SOURCE_SEEN_KEY] is migrated

    # Migration preserves claim ownership for the empty job_uuid.
    assert manager.claim_cross_source_project("100", "") is True
    assert manager.claim_cross_source_project("100", "job-other") is False


def test_corrupted_state_raises_without_backup_and_recovers_with_backup(isolated_state_file):
    isolated_state_file.parent.mkdir(parents=True, exist_ok=True)
    isolated_state_file.write_text("{ broken json ]!!", encoding="utf-8")

    with pytest.raises(StateCorruptionError):
        StateManager().load()

    isolated_state_file.unlink()  # genuine first run with no corrupted file
    manager = StateManager()
    manager.load()
    manager.set_last_message_id(-100123, 5678)

    isolated_state_file.write_text("{ broken json ]!!", encoding="utf-8")
    backup = isolated_state_file.with_suffix(".bak.json")
    assert backup.exists()

    recovered = StateManager()
    recovered.load()
    assert recovered.get_last_message_id(-100123) == 5678
    assert json.loads(isolated_state_file.read_text(encoding="utf-8"))["-100123"] == 5678


def test_save_is_atomic_with_backup_and_utf8_multilingual_roundtrip(isolated_state_file):
    manager = StateManager()
    manager.load()

    multilingual = {
        "عربي-مشروع": "مهمة برمجة",
        "日本語-案件": "デザイン",
        "café-ñ": "résumé",
    }
    for key, value in multilingual.items():
        manager.data[key] = value
    assert manager.claim_cross_source_project("مشروع-١٢٣", "وظيفة-أ") is True

    temp_path = isolated_state_file.with_suffix(".tmp.json")
    bak_temp_path = isolated_state_file.with_suffix(".bak.tmp.json")
    backup_path = isolated_state_file.with_suffix(".bak.json")
    assert not temp_path.exists()
    assert not bak_temp_path.exists()
    assert backup_path.exists()

    main_bytes = isolated_state_file.read_bytes()
    backup_bytes = backup_path.read_bytes()
    assert main_bytes == backup_bytes
    assert "عربي-مشروع".encode("utf-8") in main_bytes

    on_disk = json.loads(main_bytes.decode("utf-8"))
    for key, value in multilingual.items():
        assert on_disk[key] == value
    assert on_disk[state_module._CROSS_SOURCE_SEEN_KEY]["مشروع-١٢٣"]["job_uuid"] == "وظيفة-أ"

    reloaded = StateManager()
    reloaded.load()
    for key, value in multilingual.items():
        assert reloaded.data[key] == value
    assert reloaded.claim_cross_source_project("مشروع-١٢٣", "وظيفة-أ") is True
    assert reloaded.claim_cross_source_project("مشروع-١٢٣", "وظيفة-ب") is False


def test_idempotent_and_conflicting_claims_do_not_trigger_save(isolated_state_file, monkeypatch):
    monkeypatch.setattr(state_module.time, "time", lambda: 1_700_000_000.0)
    manager = StateManager()
    manager.load()

    saves = []
    monkeypatch.setattr(manager, "save", lambda: saves.append(1))

    assert manager.claim_cross_source_project("p1", "job-a") is True
    assert len(saves) == 1
    assert manager.claim_cross_source_project("p1", "job-a") is True
    assert manager.claim_cross_source_project("p1", "job-b") is False
    assert len(saves) == 1, "no-save for idempotent retry or conflicting claim"


def test_large_state_pruning_does_not_scan_all_claims_per_call(isolated_state_file, monkeypatch):
    """5k claims + many claims/prunes must not iterate the claims dict per call."""
    now = 1_700_000_000.0
    monkeypatch.setattr(state_module.time, "time", lambda: now)

    manager = StateManager()
    manager.load()

    claims = CountingDict(
        {f"project-{i:05d}": {"job_uuid": f"job-{i:05d}", "claimed_at": now - 60.0}
         for i in range(5_000)}
    )
    manager.data[state_module._CROSS_SOURCE_SEEN_KEY] = claims

    saves = []
    monkeypatch.setattr(manager, "save", lambda: saves.append(1))

    # First call builds the lazy index (one O(N) pass); subsequent calls must
    # not iterate the dict at all.
    assert manager.claim_cross_source_project("fresh-0", "new-job") is True
    assert claims.iterations == 1

    for i in range(1, 60):
        assert manager.claim_cross_source_project(f"fresh-{i}", f"new-job-{i}") is True
        assert manager.claim_cross_source_project(f"fresh-{i}", f"new-job-{i}") is True
        assert manager.claim_cross_source_project(f"fresh-{i}", "conflict") is False
        manager._prune_cross_source_seen(now)

    assert claims.iterations == 1, "no O(N) per-claim or per-prune iteration"
    assert len(saves) == 60, "only new claims trigger save()"
    assert len(manager.data[state_module._CROSS_SOURCE_SEEN_KEY]) == 5_000 + 60


def test_index_rebuilds_when_records_dict_is_externally_replaced(isolated_state_file, monkeypatch):
    now = 1_700_000_000.0
    monkeypatch.setattr(state_module.time, "time", lambda: now)
    ttl = state_module._CROSS_SOURCE_TTL_SECONDS
    key = state_module._CROSS_SOURCE_SEEN_KEY

    manager = StateManager()
    manager.load()
    assert manager.claim_cross_source_project("a", "job-a") is True

    # load() replaces self.data with a fresh dict; stale index must be dropped.
    isolated_state_file.write_text(
        json.dumps({key: {"old": {"job_uuid": "job-old", "claimed_at": now - ttl - 10}}}),
        encoding="utf-8",
    )
    manager.load()
    assert manager.claim_cross_source_project("old", "job-new") is True
    assert manager.data[key]["old"]["job_uuid"] == "job-new"

    # Direct _prune_cross_source_seen(now) with an explicit cutoff prunes expired.
    manager.data[key]["another"] = {
        "job_uuid": "job-another",
        "claimed_at": now - ttl - 10,
    }
    assert "another" not in manager._prune_cross_source_seen(now)
