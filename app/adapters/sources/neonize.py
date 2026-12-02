"""WhatsApp channel JobSource backed by Neonize.

The adapter follows the Telegram channel source boundary: parsed jobs carry
the stable chat/group ID as ``identity_source`` while the channel title stays
display metadata. SDK, login, and group selection are deliberately injected
later by the composition root.
"""

from app.ports import JobSource
from app.domain.source_ids import CHANNELS_SOURCE_ID


class NeonizeChannelJobSource(JobSource):
    id = "neonize"

    def __init__(self, poller=None, parser=None, channels=()):
        self._poller = poller
        self.parser = parser
        self.channels = tuple(channels or ())

    @property
    def identity_source(self):
        return str(self.channels[0]) if len(self.channels) == 1 else self.id

    async def poll(self):
        if not self.channels:
            return []
        if self._poller is None:
            raise RuntimeError(
                "NeonizeChannelJobSource requires an injected message poller; "
                "no Neonize login or group connection is performed by this "
                "adapter."
            )
        if self.parser is None:
            raise RuntimeError(
                "NeonizeChannelJobSource requires an injected parser to "
                "turn WhatsApp messages into job payloads."
            )
        messages = await self._poller(self.channels)
        return [self._parse_message(message) for message in messages]

    def _parse_message(self, message):
        chat_id = message.get("chat_id")
        message_id = message.get("message_id")
        text = str(message.get("text") or "")
        if chat_id is None or str(chat_id).strip() == "":
            raise ValueError("Neonize message is missing its stable WhatsApp chat ID")
        if message_id is None or str(message_id).strip() == "":
            raise ValueError("Neonize message is missing its stable message ID")
        chat_id = str(chat_id)
        channel_title = str(message.get("channel_title") or chat_id).strip()
        job = self.parser.parse(channel_title, text)
        job["job_id"] = str(message_id)
        job["identity_source"] = chat_id
        job["source"] = CHANNELS_SOURCE_ID
        return job

    def normalize(self, job):
        return job
