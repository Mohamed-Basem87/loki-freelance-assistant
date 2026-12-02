"""Live Neonize (WhatsApp) source and worker wiring.

These tests deliberately never import the Neonize SDK: the adapter imports
it lazily, so the source can be exercised with plain protobuf-shaped
objects while the rest of the test suite runs without the native library.
"""
import asyncio
import json
from pathlib import Path

import pytest

from app.adapters.sources.neonize import NeonizeChannelJobSource
from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.infra import config as config_module
from app.infra.runtime_config import BASE_DIR

GROUP = "120363000000000000@g.us"
OTHER_GROUP = "120363111111111111@g.us"
CHANNEL = "120363999999999999@newsletter"
OTHER_CHANNEL = "120363888888888888@newsletter"


def test_neonize_job_source_is_disabled_and_has_no_channel_configuration():
    with (BASE_DIR / "config" / "project.json").open(encoding="utf-8") as handle:
        config = json.load(handle)
    neonize = next(
        source for source in config["job_sources"] if source["id"] == "neonize"
    )

    assert neonize["adapter"] == (
        "app.adapters.sources.neonize:NeonizeChannelJobSource"
    )
    assert neonize["enabled"] is False
    # Group selection is environment-driven, not baked into the baseline.
    assert neonize["settings"] == {}
    assert "neonize" not in config["runtime"]["enabled_workers"]


def test_channel_source_routes_keep_current_telegram_marketplaces(monkeypatch):
    monkeypatch.delenv("CHANNEL_SOURCE_ROUTES", raising=False)
    routes = config_module.get_channel_source_routes()

    assert routes == {}

    monkeypatch.setenv(
        "CHANNEL_SOURCE_ROUTES",
        "120363000000000000@g.us=nafezly,120363888888888888@newsletter=linkedin",
    )
    routes = config_module.get_channel_source_routes()
    assert routes[GROUP] == "nafezly"
    assert routes[OTHER_CHANNEL] == "linkedin"

    monkeypatch.setenv("CHANNEL_SOURCE_ROUTES", f"{GROUP}=unknown-source")
    with pytest.raises(RuntimeError, match="configured-source-id"):
        config_module.get_channel_source_routes()


class _Obj:
    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _Parser:
    def parse(self, source, text):
        return {
            "title": f"Job from {source}",
            "description": text,
            "raw_text": text,
            "url": "",
        }


def _event(
    chat=GROUP,
    message_id="message-7",
    text="Build an API",
    is_from_me=False,
):
    return _Obj(
        Info=_Obj(
            ID=message_id,
            MessageSource=_Obj(Chat=chat, IsFromMe=is_from_me),
        ),
        Message=_Obj(conversation=text),
    )


def test_unconfigured_neonize_source_has_no_selected_chats():
    source = NeonizeChannelJobSource()
    assert source.channels == ()
    assert source.group_ids == ()
    assert source.newsletter_ids == ()


def test_parse_event_uses_group_chat_as_identity_source():
    source = NeonizeChannelJobSource(parser=_Parser(), channels=(GROUP,))
    job = source.parse_event(_event())

    assert job["job_id"] == "message-7"
    assert job["identity_source"] == GROUP
    assert job["source"] == CHANNELS_SOURCE_ID
    assert job["title"] == f"Job from {GROUP}"


def test_whatsapp_chat_route_selects_marketplace_parser_and_source():
    source = NeonizeChannelJobSource(
        parser=_Parser(), channels=(GROUP,), channel_routes={GROUP: "nafezly"}
    )
    job = source.parse_event(_event())

    assert job["source"] == "nafezly"
    assert job["title"] == "Job from nafezly"


def test_parse_event_ignores_own_messages_non_target_chats_and_empty_text():
    source = NeonizeChannelJobSource(parser=_Parser(), channels=(GROUP,))

    assert source.parse_event(_event(is_from_me=True)) is None
    assert source.parse_event(_event(chat=OTHER_GROUP)) is None
    assert source.parse_event(_event(text="   ")) is None


def test_parse_event_requires_a_stable_message_id():
    source = NeonizeChannelJobSource(parser=_Parser(), channels=(GROUP,))
    with pytest.raises(ValueError, match="message ID"):
        source.parse_event(_event(message_id=""))


def test_all_groups_mode_accepts_joined_groups_but_not_direct_chats():
    source = NeonizeChannelJobSource(parser=_Parser(), all_groups=True)

    assert source.parse_event(_event(chat=GROUP)) is not None
    assert source.parse_event(_event(chat=OTHER_GROUP)) is not None
    assert source.parse_event(_event(chat="1234567890@s.whatsapp.net")) is None
    assert source.parse_event(_event(chat=CHANNEL)) is None


def test_parse_event_uses_channel_jid_as_identity_source():
    source = NeonizeChannelJobSource(parser=_Parser(), newsletters=(CHANNEL,))
    job = source.parse_event(_event(chat=CHANNEL))

    assert job["job_id"] == "message-7"
    assert job["identity_source"] == CHANNEL
    assert job["source"] == CHANNELS_SOURCE_ID
    assert job["title"] == f"Job from {CHANNEL}"


def test_channels_and_groups_are_selected_independently():
    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=(GROUP,),
        newsletters=(CHANNEL,),
    )

    assert source.parse_event(_event(chat=GROUP)) is not None
    assert source.parse_event(_event(chat=CHANNEL)) is not None
    assert source.parse_event(_event(chat=OTHER_CHANNEL)) is None
    assert source.parse_event(_event(chat=OTHER_GROUP)) is None


def test_all_channels_mode_accepts_subscribed_channels_but_not_groups():
    source = NeonizeChannelJobSource(parser=_Parser(), all_newsletters=True)

    assert source.parse_event(_event(chat=CHANNEL)) is not None
    assert source.parse_event(_event(chat=OTHER_CHANNEL)) is not None
    assert source.parse_event(_event(chat=GROUP)) is None
    assert source.parse_event(_event(chat="1234567890@s.whatsapp.net")) is None


def test_handle_event_processes_the_job_with_its_whatsapp_identity():
    calls = []

    async def process_job(*, job, job_id, identity_source):
        calls.append((job, job_id, identity_source))

    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=(GROUP,),
        process_job=process_job,
    )

    assert asyncio.run(source.handle_event(_event())) is True
    assert calls == [
        (
            {
                "title": f"Job from {GROUP}",
                "description": "Build an API",
                "raw_text": "Build an API",
                "url": "",
                "job_id": "message-7",
                "identity_source": GROUP,
                "source": CHANNELS_SOURCE_ID,
            },
            "message-7",
            GROUP,
        )
    ]


def test_handle_event_treats_classification_pending_as_expected_control_flow():
    from app.services.job_processor import ClassificationPendingError

    async def process_job(**kwargs):
        raise ClassificationPendingError("waiting for classification retry")

    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=(GROUP,),
        process_job=process_job,
        pending_error_type=ClassificationPendingError,
    )

    assert asyncio.run(source.handle_event(_event())) is False


def test_handle_event_logs_and_raises_unexpected_failures(monkeypatch):
    logged = []

    async def _log_error(self, exc, job_id=""):
        logged.append((type(exc).__name__, job_id))

    async def process_job(**kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(NeonizeChannelJobSource, "_log_error", _log_error)
    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=(GROUP,),
        process_job=process_job,
    )

    with pytest.raises(RuntimeError, match="boom"):
        asyncio.run(source.handle_event(_event()))
    assert logged == [("RuntimeError", "message-7")]


def test_worker_uses_per_chat_locks():
    from app.adapters.sources.neonize import NeonizeChannelWorker

    worker = NeonizeChannelWorker(NeonizeChannelJobSource())
    assert worker._message_lock_for(_event(chat=GROUP)) is worker._message_lock_for(
        _event(chat=GROUP, message_id="another")
    )
    assert worker._message_lock_for(_event(chat=GROUP)) is not worker._message_lock_for(
        _event(chat=OTHER_GROUP)
    )


def test_worker_retries_event_failure_and_beats_during_processing(monkeypatch):
    from app.adapters.sources import neonize as neonize_module
    from app.adapters.sources.neonize import NeonizeChannelWorker

    calls = []
    beats = []

    async def process_job(**kwargs):
        calls.append(kwargs["job_id"])
        if len(calls) == 1:
            raise RuntimeError("transient failure")
        await asyncio.sleep(0.03)

    source = NeonizeChannelJobSource(
        parser=_Parser(), channels=(GROUP,), process_job=process_job,
        liveness_beat_interval_seconds=0.005,
    )
    worker = NeonizeChannelWorker(source)
    monkeypatch.setattr(neonize_module.liveness, "beat", lambda *args: beats.append(args))

    asyncio.run(worker._on_message(None, _event()))

    assert calls == ["message-7", "message-7"]
    assert len(beats) >= 3  # entry, active-processing beat, completion


def test_worker_stops_after_configured_reconnect_attempt_limit(monkeypatch):
    from app.adapters.sources import neonize as neonize_module
    from app.adapters.sources.neonize import NeonizeChannelWorker

    class _Client:
        def __init__(self):
            self.connect_calls = 0

        async def connect(self):
            self.connect_calls += 1
            raise OSError("offline")

    client = _Client()
    source = NeonizeChannelJobSource()
    source._build_client = lambda: client
    worker = NeonizeChannelWorker(source)
    worker._register_handlers = lambda _client: None
    monkeypatch.setattr(neonize_module, "_RECONNECT_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(neonize_module, "_RECONNECT_BASE_SECONDS", 0)
    monkeypatch.setattr(neonize_module, "_RECONNECT_MAX_SECONDS", 0)

    with pytest.raises(RuntimeError, match="after 2 attempts"):
        asyncio.run(worker.run())

    assert client.connect_calls == 2


def test_failed_normalized_event_survives_restart_and_replays(tmp_path):
    from app.adapters.sources.neonize import NeonizeEventSpool

    async def scenario():
        path = tmp_path / "pending.sqlite3"
        first_spool = NeonizeEventSpool(path)

        async def failing_process(**kwargs):
            raise OSError("temporary database failure")

        first_source = NeonizeChannelJobSource(
            parser=_Parser(), channels=(GROUP,), process_job=failing_process,
            event_spool=first_spool,
        )
        with pytest.raises(OSError):
            await first_source.handle_event(_event())
        assert len(await first_spool.pending()) == 1
        await first_spool.close()

        replay_spool = NeonizeEventSpool(path)
        replayed = []

        async def recovered_process(**kwargs):
            replayed.append(kwargs["job_id"])

        recovered_source = NeonizeChannelJobSource(
            parser=_Parser(), channels=(GROUP,), process_job=recovered_process,
            event_spool=replay_spool,
        )
        assert await recovered_source.replay_pending() == 1
        assert replayed == ["message-7"]
        assert await replay_spool.pending() == []
        await replay_spool.close()

    asyncio.run(scenario())


def test_history_sync_events_use_live_pipeline_in_timestamp_order():
    from app.adapters.sources.neonize import NeonizeChannelWorker

    processed = []

    async def process_job(*, job, job_id, identity_source):
        processed.append((job_id, identity_source, job["raw_text"]))

    source = NeonizeChannelJobSource(
        parser=_Parser(), channels=(GROUP,), process_job=process_job,
    )
    worker = NeonizeChannelWorker(source)
    history = {
        "Data": {
            "conversations": [{
                "ID": GROUP,
                "name": "Freelance Jobs",
                "messages": [
                    {"message": {
                        "key": {"remoteJID": GROUP, "ID": "newer", "fromMe": False},
                        "messageTimestamp": 20,
                        "message": {"conversation": "newer job"},
                    }},
                    {"message": {
                        "key": {"remoteJID": GROUP, "ID": "older", "fromMe": False},
                        "messageTimestamp": 10,
                        "message": {"conversation": "older job"},
                    }},
                ],
            }],
        },
    }

    asyncio.run(worker._on_history_sync(None, history))

    assert processed == [
        ("older", GROUP, "older job"),
        ("newer", GROUP, "newer job"),
    ]


def test_history_batch_is_fully_spooled_before_processing(tmp_path, monkeypatch):
    from app.adapters.sources import neonize as neonize_module
    from app.adapters.sources.neonize import NeonizeChannelWorker, NeonizeEventSpool

    async def scenario():
        spool = NeonizeEventSpool(tmp_path / "history.sqlite3")

        async def failing_process(**kwargs):
            raise OSError("pipeline unavailable")

        source = NeonizeChannelJobSource(
            parser=_Parser(), channels=(GROUP,), process_job=failing_process,
            event_spool=spool,
        )
        worker = NeonizeChannelWorker(source)
        history = {
            "Data": {"conversations": [{
                "ID": GROUP,
                "endOfHistoryTransfer": True,
                "messages": [
                    {"message": {
                        "key": {"remoteJID": GROUP, "ID": "one", "fromMe": False},
                        "messageTimestamp": 10,
                        "message": {"conversation": "first job"},
                    }},
                    {"message": {
                        "key": {"remoteJID": GROUP, "ID": "two", "fromMe": False},
                        "messageTimestamp": 20,
                        "message": {"conversation": "second job"},
                    }},
                ],
            }]},
        }
        monkeypatch.setattr(neonize_module, "_MESSAGE_RETRY_ATTEMPTS", 1)
        source._log_error = lambda *args: asyncio.sleep(0)

        await worker._on_history_sync(None, history)
        assert {job["job_id"] for job in await spool.pending()} == {"one", "two"}
        assert GROUP in worker._recovery_blocked
        assert GROUP in worker._history_end_seen

        replayed = []

        async def recovered_process(**kwargs):
            replayed.append(kwargs["job_id"])

        source.process_job = recovered_process
        await worker._recover_blocked_chats()
        assert replayed == ["one", "two"]
        assert GROUP not in worker._recovery_blocked
        assert await spool.pending() == []
        await spool.close()

    asyncio.run(scenario())


def test_initial_history_sync_seeds_without_replaying_old_messages():
    from app.adapters.sources.neonize import NeonizeChannelWorker

    processed = []

    async def process_job(**kwargs):
        processed.append(kwargs["job_id"])

    source = NeonizeChannelJobSource(
        parser=_Parser(), channels=(GROUP,), process_job=process_job,
    )
    worker = NeonizeChannelWorker(source)
    initial_sync = {
        "Data": {"syncType": 0, "conversations": [{
            "ID": GROUP,
            "endOfHistoryTransfer": True,
            "messages": [{"message": {
                "key": {"remoteJID": GROUP, "ID": "old", "fromMe": False},
                "messageTimestamp": 10,
                "message": {"conversation": "old job"},
            }}],
        }]},
    }

    asyncio.run(worker._on_history_sync(None, initial_sync))

    assert processed == []


def test_live_messages_wait_for_history_transfer_barrier(tmp_path):
    from app.adapters.sources.neonize import (
        NeonizeChannelWorker,
        NeonizeEventSpool,
    )

    async def scenario():
        processed = []

        async def process_job(*, job_id, **kwargs):
            processed.append(job_id)

        spool = NeonizeEventSpool(tmp_path / "barrier.sqlite3")
        source = NeonizeChannelJobSource(
            parser=_Parser(), channels=(GROUP,), process_job=process_job,
            event_spool=spool,
        )
        worker = NeonizeChannelWorker(source)
        partial_history = {"Data": {"syncType": 3, "conversations": [{
            "ID": GROUP,
            "endOfHistoryTransfer": False,
            "messages": [{"message": {
                "key": {"remoteJID": GROUP, "ID": "history", "fromMe": False},
                "messageTimestamp": 10,
                "message": {"conversation": "history job"},
            }}],
        }]}}
        final_chunk = {"Data": {"syncType": 3, "conversations": [{
            "ID": GROUP,
            "endOfHistoryTransfer": True,
            "messages": [],
        }]}}

        await worker._on_history_sync(None, partial_history)
        await worker._on_message(None, _event(message_id="live"))
        assert processed == ["history"]
        assert [job["job_id"] for job in await spool.pending()] == ["live"]

        await worker._on_history_sync(None, final_chunk)
        assert processed == ["history", "live"]
        assert await spool.pending() == []
        await spool.close()

    asyncio.run(scenario())


def test_discover_groups_logs_joined_groups_and_caches_titles(capsys):
    class _Client:
        async def get_joined_groups(self):
            return [
                _Obj(JID=GROUP, GroupName=_Obj(Name="Freelance Jobs")),
                _Obj(JID=OTHER_GROUP, GroupName=_Obj(Name="Other Jobs")),
            ]

    source = NeonizeChannelJobSource(parser=_Parser(), channels=(GROUP,))
    discovered = asyncio.run(source.discover_groups(_Client()))

    assert discovered == (
        (GROUP, "Freelance Jobs"),
        (OTHER_GROUP, "Other Jobs"),
    )
    # The configured group is marked; discovery output is the operator's
    # only way to learn the JIDs to put in NEONIZE_GROUP_IDS.
    output = capsys.readouterr().out
    assert f"* {GROUP} | Freelance Jobs" in output
    assert f"  {OTHER_GROUP} | Other Jobs" in output

    job = source.parse_event(_event())
    assert job["title"] == "Job from Freelance Jobs"


def test_discover_channels_logs_subscribed_channels_and_caches_titles(capsys):
    class _Client:
        async def get_subscribed_newletters(self):
            return [
                _Obj(
                    ID=CHANNEL,
                    ThreadMeta=_Obj(Name=_Obj(Text="Data & AI Hub")),
                ),
                _Obj(
                    ID=OTHER_CHANNEL,
                    ThreadMeta=_Obj(Name=_Obj(Text="Other Channel")),
                ),
            ]

    source = NeonizeChannelJobSource(parser=_Parser(), newsletters=(CHANNEL,))
    discovered = asyncio.run(source.discover_channels(_Client()))

    assert discovered == (
        (CHANNEL, "Data & AI Hub"),
        (OTHER_CHANNEL, "Other Channel"),
    )
    output = capsys.readouterr().out
    assert f"* {CHANNEL} | Data & AI Hub" in output
    assert f"  {OTHER_CHANNEL} | Other Channel" in output

    job = source.parse_event(_event(chat=CHANNEL))
    assert job["title"] == "Job from Data & AI Hub"


def test_neonize_channel_config_getters_are_environment_driven(monkeypatch):
    monkeypatch.setenv("NEONIZE_CHANNEL_IDS", f" {CHANNEL}, {OTHER_CHANNEL} ,,")
    monkeypatch.setenv("NEONIZE_ALL_CHANNELS", "on")

    assert config_module.get_neonize_channel_ids() == (CHANNEL, OTHER_CHANNEL)
    assert config_module.get_neonize_all_channels() is True


def test_neonize_config_getters_are_environment_driven(monkeypatch):
    monkeypatch.setenv("NEONIZE_GROUP_IDS", f" {GROUP}, {OTHER_GROUP} ,,")
    monkeypatch.setenv("NEONIZE_ALL_GROUPS", "YES")
    monkeypatch.setenv("NEONIZE_SESSION_PATH", "sessions/custom-neonize.db")

    assert config_module.get_neonize_group_ids() == (GROUP, OTHER_GROUP)
    assert config_module.get_neonize_all_groups() is True
    assert config_module.get_neonize_session_path() == str(
        BASE_DIR / "sessions" / "custom-neonize.db"
    )


def test_neonize_session_path_defaults_under_sessions_and_preserves_absolute(
    monkeypatch,
):
    monkeypatch.delenv("NEONIZE_GROUP_IDS", raising=False)
    monkeypatch.delenv("NEONIZE_ALL_GROUPS", raising=False)
    monkeypatch.delenv("NEONIZE_CHANNEL_IDS", raising=False)
    monkeypatch.delenv("NEONIZE_ALL_CHANNELS", raising=False)
    monkeypatch.delenv("NEONIZE_SESSION_PATH", raising=False)

    assert config_module.get_neonize_group_ids() == ()
    assert config_module.get_neonize_all_groups() is False
    assert config_module.get_neonize_channel_ids() == ()
    assert config_module.get_neonize_all_channels() is False
    assert config_module.get_neonize_session_path() == str(
        BASE_DIR / "sessions" / "neonize.db"
    )

    absolute = str(Path.cwd() / "custom-neonize.db")
    monkeypatch.setenv("NEONIZE_SESSION_PATH", absolute)
    assert config_module.get_neonize_session_path() == absolute


def test_default_registry_uses_the_dedicated_neonize_worker(monkeypatch):
    import app.wiring.workers as workers_module
    from app.infra.runtime_config import JobSourceConfig

    fake_sources = (
        JobSourceConfig(
            id="neonize",
            adapter="app.adapters.sources.neonize:NeonizeChannelJobSource",
            poll_interval=60,
            enabled=True,
        ),
    )
    built = []

    def _fake_build_source(source_id, **settings):
        built.append(source_id)
        return object()

    class _Source:
        async def aclose(self):
            return None

    class _Runtime:
        enabled_workers = ("neonize",)
        neonize_source = _Source()

    monkeypatch.setattr(workers_module, "JOB_SOURCES", fake_sources)
    monkeypatch.setattr(workers_module, "RUNTIME", _Runtime())
    monkeypatch.setattr(workers_module, "build_source", _fake_build_source)

    registry = workers_module.default_registry(_Runtime())
    registered = [worker_id for worker_id, _ in registry.factories()]

    assert registered.count("neonize") == 1
    assert "neonize" not in built, (
        "Neonize must not run through the generic SourceWorker polling loop"
    )


def test_default_registry_requires_the_live_neonize_source(monkeypatch):
    import app.wiring.workers as workers_module

    class _Runtime:
        enabled_workers = ("neonize",)
        neonize_source = None

    monkeypatch.setattr(workers_module, "JOB_SOURCES", ())
    monkeypatch.setattr(workers_module, "RUNTIME", _Runtime())

    with pytest.raises(RuntimeError, match="no live Neonize source"):
        workers_module.default_registry(_Runtime())
