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


def test_unconfigured_neonize_source_does_not_log_in_or_poll():
    source = NeonizeChannelJobSource()
    assert asyncio.run(source.poll()) == []
    assert source.identity_source == "neonize"


def test_poll_assigns_whatsapp_chat_id_as_job_identity():
    async def poller(channels):
        assert channels == (GROUP,)
        return [
            {
                "chat_id": GROUP,
                "message_id": "message-7",
                "channel_title": "Freelance Jobs",
                "text": "Build an API",
            }
        ]

    source = NeonizeChannelJobSource(
        poller=poller,
        parser=_Parser(),
        channels=(GROUP,),
    )
    jobs = asyncio.run(source.poll())

    assert jobs == [
        {
            "title": "Job from Freelance Jobs",
            "description": "Build an API",
            "raw_text": "Build an API",
            "url": "",
            "job_id": "message-7",
            "identity_source": GROUP,
            "source": CHANNELS_SOURCE_ID,
        }
    ]
    assert source.identity_source == GROUP


def test_configured_channel_without_injected_poller_fails_explicitly():
    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=(GROUP,),
    )
    with pytest.raises(RuntimeError, match="injected poller"):
        asyncio.run(source.poll())


@pytest.mark.parametrize(
    "message",
    [
        {"message_id": "message-1", "text": "job"},
        {"chat_id": GROUP, "text": "job"},
    ],
)
def test_message_requires_stable_chat_and_message_ids(message):
    source = NeonizeChannelJobSource(parser=_Parser())
    with pytest.raises(ValueError):
        source._parse_message(message)


def test_parse_event_uses_group_chat_as_identity_source():
    source = NeonizeChannelJobSource(parser=_Parser(), channels=(GROUP,))
    job = source.parse_event(_event())

    assert job["job_id"] == "message-7"
    assert job["identity_source"] == GROUP
    assert job["source"] == CHANNELS_SOURCE_ID
    assert job["title"] == f"Job from {GROUP}"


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
    assert source.identity_source == "neonize"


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
    )

    assert asyncio.run(source.handle_event(_event())) is False


def test_handle_event_logs_unexpected_failures_without_raising(monkeypatch):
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

    assert asyncio.run(source.handle_event(_event())) is False
    assert logged == [("RuntimeError", "message-7")]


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
