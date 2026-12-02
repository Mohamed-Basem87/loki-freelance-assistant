import asyncio
import json

import pytest

from app.adapters.sources.neonize import NeonizeChannelJobSource
from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.infra.runtime_config import BASE_DIR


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
    assert neonize["settings"] == {}
    assert "neonize" not in config["runtime"]["enabled_workers"]


class _Parser:
    def parse(self, source, text):
        return {
            "title": f"Job from {source}",
            "description": text,
            "raw_text": text,
            "url": "",
        }


def test_unconfigured_neonize_source_does_not_log_in_or_poll():
    source = NeonizeChannelJobSource()
    assert asyncio.run(source.poll()) == []
    assert source.identity_source == "neonize"


def test_poll_assigns_whatsapp_chat_id_as_job_identity():
    async def poller(channels):
        assert channels == ("120363000@g.us",)
        return [
            {
                "chat_id": "120363000@g.us",
                "message_id": "message-7",
                "channel_title": "Freelance Jobs",
                "text": "Build an API",
            }
        ]

    source = NeonizeChannelJobSource(
        poller=poller,
        parser=_Parser(),
        channels=("120363000@g.us",),
    )
    jobs = asyncio.run(source.poll())

    assert jobs == [
        {
            "title": "Job from Freelance Jobs",
            "description": "Build an API",
            "raw_text": "Build an API",
            "url": "",
            "job_id": "message-7",
            "identity_source": "120363000@g.us",
            "source": CHANNELS_SOURCE_ID,
        }
    ]
    assert source.identity_source == "120363000@g.us"


def test_configured_channel_without_injected_poller_fails_explicitly():
    source = NeonizeChannelJobSource(
        parser=_Parser(),
        channels=("120363000@g.us",),
    )
    with pytest.raises(RuntimeError, match="injected message poller"):
        asyncio.run(source.poll())


@pytest.mark.parametrize(
    "message",
    [
        {"message_id": "message-1", "text": "job"},
        {"chat_id": "120363000@g.us", "text": "job"},
    ],
)
def test_message_requires_stable_chat_and_message_ids(message):
    source = NeonizeChannelJobSource(parser=_Parser())
    with pytest.raises(ValueError):
        source._parse_message(message)
