"""Live WhatsApp ingestion backed by Neonize.

This is the WhatsApp counterpart of :mod:`app.adapters.sources.telegram`:
a real SDK-backed source plus a dedicated long-running worker. The worker
owns the login/QR lifecycle, message event subscription, reconnect/backoff,
liveness reporting, group/channel discovery, and shutdown.

Both WhatsApp groups and Channels (Newsletters) arrive through the same
``MessageEv``: group chats use a ``@g.us`` JID while Channels use a
``@newsletter`` JID and are delivered as plaintext. Parsed jobs still cross
the same source boundary as every other adapter:

* the stable WhatsApp chat/group JID is the internal ``identity_source``
  (used by ``process_job`` to derive the durable job UUID), and
* the distributed source label is the shared
  ``whatsapp_telegram_channels`` ID.

Neonize itself is imported lazily. Importing this module (and running the
rest of the app/tests with the source disabled) therefore never downloads
the native library or requires the SDK to be installed.
"""

import asyncio
import traceback
from pathlib import Path

from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.infra.heartbeat import (
    liveness,
    STATE_ALIVE,
    STATE_RECONNECTING,
)
from app.infra.timeouts import call_with_timeout
from app.ports import JobSource

DEFAULT_SESSION_PATH = "sessions/neonize.db"
DEFAULT_LIVENESS_BEAT_SECONDS = 15.0

_RECONNECT_BASE_SECONDS = 1.0
_RECONNECT_MAX_SECONDS = 60.0
_RECONNECT_MAX_ATTEMPTS = 0  # 0 = unlimited (bounded only by backoff cap)


def _value(obj, name, default=None):
    """Read a field from either a protobuf-like object or a plain mapping.

    Keeping this tiny helper duck-typed makes the message normalization
    testable without importing the native Neonize SDK.
    """
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _jid_to_string(jid):
    """Return the canonical WhatsApp JID string (same format as Neonize's
    ``Jid2String``) without requiring the SDK at import time."""
    if jid is None:
        return ""
    if isinstance(jid, str):
        return jid.strip()

    user = str(_value(jid, "User", "") or "")
    server = str(_value(jid, "Server", "") or "")
    raw_agent = int(_value(jid, "RawAgent", 0) or 0)
    device = int(_value(jid, "Device", 0) or 0)

    if raw_agent > 0:
        return f"{user}.{raw_agent}:{device}@{server}"
    if device > 0:
        return f"{user}:{device}@{server}"
    if user:
        return f"{user}@{server}"
    return server


def _fallback_extract_text(message):
    """Small fallback used only when the SDK helper cannot read the message.

    Production always goes through ``neonize.utils.extract_text``; this
    keeps normalization working for tests and for protobuf objects that
    are not a full Neonize ``Message``.
    """
    conversation = _value(message, "conversation", "")
    if conversation:
        return str(conversation)
    for field in (
        "extendedTextMessage",
        "imageMessage",
        "videoMessage",
        "documentMessage",
    ):
        nested = _value(message, field)
        if nested is None:
            continue
        text = _value(nested, "text", None)
        if text is None:
            text = _value(nested, "caption", "")
        if text:
            return str(text)
    return ""


def _extract_message_text(message):
    try:
        from neonize.utils import extract_text
    except ImportError:
        return _fallback_extract_text(message)
    try:
        return str(extract_text(message) or "")
    except Exception:
        return _fallback_extract_text(message)


class NeonizeChannelJobSource(JobSource):
    """WhatsApp groups/chats exposed through the common ``JobSource`` port.

    ``poll()`` remains available for the generic-poller seam (and tests),
    but production runs the dedicated :class:`NeonizeChannelWorker`, which
    feeds live ``MessageEv`` events into :meth:`handle_event`.
    """

    id = "neonize"

    def __init__(
        self,
        poller=None,
        parser=None,
        channels=(),
        *,
        groups=None,
        all_groups=False,
        newsletters=None,
        all_newsletters=False,
        session_path=None,
        client=None,
        process_job=None,
        liveness_beat_interval_seconds=None,
    ):
        self._poller = poller
        self.parser = parser
        self.channels = tuple(channels or groups or ())
        self.group_ids = tuple(
            dict.fromkeys(
                str(group).strip()
                for group in self.channels
                if str(group).strip()
            )
        )
        self._group_id_set = {group.lower() for group in self.group_ids}
        self.newsletter_ids = tuple(
            dict.fromkeys(
                str(channel).strip()
                for channel in (newsletters or ())
                if str(channel).strip()
            )
        )
        self._newsletter_id_set = {
            channel.lower() for channel in self.newsletter_ids
        }
        self.all_groups = bool(all_groups)
        self.all_newsletters = bool(all_newsletters)
        self.session_path = str(session_path or DEFAULT_SESSION_PATH)
        self.client = client
        self.process_job = process_job
        self.liveness_beat_interval_seconds = float(
            liveness_beat_interval_seconds
            or DEFAULT_LIVENESS_BEAT_SECONDS
        )
        self._chat_titles = {}

    @property
    def identity_source(self):
        selected = (*self.group_ids, *self.newsletter_ids)
        if len(selected) == 1:
            return selected[0]
        return self.id

    def _accepts_chat(self, chat_id):
        normalized = str(chat_id or "").strip().lower()
        if not normalized:
            return False
        if normalized.endswith("@newsletter"):
            if self.all_newsletters:
                return True
            return normalized in self._newsletter_id_set
        if self.all_groups:
            return normalized.endswith("@g.us")
        return normalized in self._group_id_set

    def _build_client(self):
        if self.client is not None:
            return self.client

        from neonize.aioze.client import NewAClient

        session_file = Path(self.session_path)
        if not session_file.is_absolute():
            from app.infra.runtime_config import BASE_DIR

            session_file = BASE_DIR / session_file
        session_file.parent.mkdir(parents=True, exist_ok=True)
        self.client = NewAClient(str(session_file))
        return self.client

    def _client_instance(self):
        return self._build_client()

    def parse_event(self, event):
        """Normalize one Neonize ``MessageEv`` into the common job model.

        Returns ``None`` for messages the worker must ignore (own messages,
        non-target chats, empty/non-text payloads). Raises ``ValueError`` if
        a target message lacks the stable IDs the pipeline depends on.
        """
        info = _value(event, "Info")
        source = _value(info, "MessageSource")
        if source is None:
            return None
        if bool(_value(source, "IsFromMe", False)):
            return None

        chat_id = _jid_to_string(_value(source, "Chat"))
        if not self._accepts_chat(chat_id):
            return None

        message_id = str(_value(info, "ID", "") or "").strip()
        if not message_id:
            raise ValueError("Neonize message is missing its stable message ID")

        text = _extract_message_text(_value(event, "Message"))
        if not text.strip():
            return None

        channel_title = self._chat_titles.get(chat_id, chat_id)
        if self.parser is None:
            raise RuntimeError(
                "NeonizeChannelJobSource requires an injected parser to "
                "turn WhatsApp messages into job payloads."
            )

        job = self.parser.parse(channel_title, text)
        job["job_id"] = message_id
        job["identity_source"] = chat_id
        job["source"] = CHANNELS_SOURCE_ID
        return job

    async def _process(self, job):
        process = self.process_job
        if process is None:
            from app.services.job_processor import process_job

            process = process_job
        await process(
            job=job,
            job_id=str(job["job_id"]),
            identity_source=str(job["identity_source"]),
        )

    async def _log_error(self, exc, job_id=""):
        try:
            from app.wiring.dependencies import logger

            await logger.log_error("Neonize", exc, job_id, save=False)
        except Exception:
            # Never let an audit-path failure kill the live message handler.
            traceback.print_exc()

    async def handle_event(self, event):
        """Parse and process one live WhatsApp event.

        Returns True when a target message was accepted, False when it was
        intentionally ignored or handed to another retry path. Expected
        classification-pending control flow is not treated as a failure.
        """
        job = None
        try:
            job = self.parse_event(event)
            if job is None:
                return False
            await self._process(job)
            return True
        except Exception as exc:
            from app.services.job_processor import ClassificationPendingError

            if isinstance(exc, ClassificationPendingError):
                return False
            job_id = str(job.get("job_id", "")) if job else ""
            await self._log_error(exc, job_id)
            return False

    async def discover_groups(self, client):
        """Enumerate joined groups, log their JIDs/names, and cache titles.

        The first production login has no group JIDs in configuration yet;
        this log is the operator-facing discovery surface. It never raises
        into the connection loop -- a failed discovery leaves the current
        group filter unchanged and is retried on the next connection.
        """
        groups = await call_with_timeout(
            client.get_joined_groups(),
            label="Neonize get_joined_groups",
        )

        discovered = []
        for group in groups:
            jid = _jid_to_string(_value(group, "JID"))
            if not jid:
                continue
            name_obj = _value(group, "GroupName")
            title = str(_value(name_obj, "Name", "") or "").strip() or jid
            discovered.append((jid, title))
            self._chat_titles[jid] = title

        print(
            f"[NEONIZE] Joined groups ({len(discovered)}):",
            flush=True,
        )
        for jid, title in discovered:
            marker = "*" if self._accepts_chat(jid) else " "
            print(f"[NEONIZE] {marker} {jid} | {title}", flush=True)

        if self.all_groups:
            print(
                "[NEONIZE] NEONIZE_ALL_GROUPS is enabled; processing "
                "messages from every joined group.",
                flush=True,
            )
        else:
            joined = {jid.lower() for jid, _ in discovered}
            missing = [
                group for group in self.group_ids
                if group.lower() not in joined
            ]
            if missing:
                print(
                    "[NEONIZE] Configured group(s) not found in joined "
                    f"groups: {', '.join(missing)}",
                    flush=True,
                )
        return tuple(discovered)

    async def discover_channels(self, client):
        """Enumerate subscribed WhatsApp Channels (newsletters) and cache
        their titles.

        Channels are the ``@newsletter`` counterpart of groups: Neonize
        delivers their posts through the same ``MessageEv`` but they are
        not returned by ``get_joined_groups``. Like group discovery, this
        is the operator-facing surface for learning the JIDs to put in
        ``NEONIZE_CHANNEL_IDS`` and never raises into the connection loop.
        """
        newsletters = await call_with_timeout(
            client.get_subscribed_newletters(),
            label="Neonize get_subscribed_newletters",
        )

        discovered = []
        for newsletter in newsletters:
            jid = _jid_to_string(_value(newsletter, "ID"))
            if not jid:
                continue
            thread_meta = _value(newsletter, "ThreadMeta")
            name_obj = _value(thread_meta, "Name")
            title = str(_value(name_obj, "Text", "") or "").strip() or jid
            discovered.append((jid, title))
            self._chat_titles[jid] = title

        print(
            f"[NEONIZE] Subscribed channels ({len(discovered)}):",
            flush=True,
        )
        for jid, title in discovered:
            marker = "*" if self._accepts_chat(jid) else " "
            print(f"[NEONIZE] {marker} {jid} | {title}", flush=True)

        if self.all_newsletters:
            print(
                "[NEONIZE] NEONIZE_ALL_CHANNELS is enabled; processing "
                "messages from every subscribed channel.",
                flush=True,
            )
        else:
            subscribed = {jid.lower() for jid, _ in discovered}
            missing = [
                channel for channel in self.newsletter_ids
                if channel.lower() not in subscribed
            ]
            if missing:
                print(
                    "[NEONIZE] Configured channel(s) not found in subscribed "
                    f"channels: {', '.join(missing)}",
                    flush=True,
                )
        return tuple(discovered)

    async def poll(self):
        """Generic-poller compatibility path (not used in production).

        The live worker drives :meth:`handle_event`; this method exists so
        the adapter still satisfies the port and can be exercised/tested
        with an injected poller.
        """
        if not self.group_ids and not self.all_groups:
            return []
        if self._poller is None:
            raise RuntimeError(
                "NeonizeChannelJobSource requires the dedicated "
                "NeonizeChannelWorker for live messages, or an injected "
                "poller in tests."
            )
        if self.parser is None:
            raise RuntimeError(
                "NeonizeChannelJobSource requires an injected parser to "
                "turn WhatsApp messages into job payloads."
            )
        messages = await self._poller(self.group_ids)
        return [self._parse_message(message) for message in messages]

    def _parse_message(self, message):
        """Normalize a plain dict message (poller seam/tests)."""
        chat_id = message.get("chat_id")
        message_id = message.get("message_id")
        text = str(message.get("text") or "")
        if chat_id is None or str(chat_id).strip() == "":
            raise ValueError("Neonize message is missing its stable WhatsApp chat ID")
        if message_id is None or str(message_id).strip() == "":
            raise ValueError("Neonize message is missing its stable message ID")
        if not self._accepts_chat(chat_id):
            return None
        chat_id = str(chat_id)
        channel_title = str(message.get("channel_title") or chat_id).strip()
        job = self.parser.parse(channel_title, text)
        job["job_id"] = str(message_id)
        job["identity_source"] = chat_id
        job["source"] = CHANNELS_SOURCE_ID
        return job

    def normalize(self, job):
        return job

    async def aclose(self):
        """Stop the SDK client exactly once, tolerating an already-broken
        socket so shutdown/reconnect is never blocked by cleanup."""
        client, self.client = self.client, None
        if client is None:
            return

        for method_name in ("stop", "disconnect"):
            method = getattr(client, method_name, None)
            if method is None:
                continue
            try:
                await call_with_timeout(
                    method(),
                    label=f"Neonize {method_name}",
                )
            except Exception as exc:
                print(
                    f"[NEONIZE] Client {method_name} during cleanup failed "
                    f"(continuing): {exc}",
                    flush=True,
                )


class NeonizeChannelWorker:
    """Canonical live WhatsApp worker.

    Owns the QR login, event subscription, group discovery, reconnect
    loop, liveness beats, and deterministic shutdown. Message processing
    is serialized so a burst of events cannot race the pipeline's
    classification/claim logic.
    """

    def __init__(self, source):
        self.source = source
        self._message_lock = asyncio.Lock()

    async def _beat_while_connected(self):
        while True:
            liveness.beat("neonize", STATE_ALIVE)
            try:
                await asyncio.sleep(
                    self.source.liveness_beat_interval_seconds
                )
            except asyncio.CancelledError:
                return

    async def _on_qr(self, _client, data):
        print(
            "[NEONIZE] QR code received. Scan it with WhatsApp "
            "(Linked devices -> Link a device):",
            flush=True,
        )
        try:
            import segno

            segno.make_qr(data).terminal(compact=True)
        except Exception:
            try:
                payload = data.decode(errors="replace")
            except Exception:
                payload = repr(data)
            print(f"[NEONIZE] QR payload: {payload}", flush=True)
        liveness.beat("neonize", STATE_ALIVE)

    async def _on_connected(self, client, _event):
        liveness.beat("neonize", STATE_ALIVE)
        print("[NEONIZE] Connected to WhatsApp.", flush=True)
        for label, discovery in (
            ("Group", self.source.discover_groups),
            ("Channel", self.source.discover_channels),
        ):
            try:
                await discovery(client)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(
                    f"[NEONIZE] {label} discovery failed (will retry next "
                    f"connection): {exc}",
                    flush=True,
                )

    async def _on_message(self, _client, event):
        liveness.beat("neonize", STATE_ALIVE)
        async with self._message_lock:
            await self.source.handle_event(event)
        liveness.beat("neonize", STATE_ALIVE)

    def _register_handlers(self, client):
        from neonize.aioze.events import ConnectedEv, MessageEv

        client.event(MessageEv)(self._on_message)
        client.event(ConnectedEv)(self._on_connected)
        # Must be registered before connect(); otherwise the first login
        # prints no scannable QR in the container logs.
        client.qr(self._on_qr)

    async def run(self):
        delay = _RECONNECT_BASE_SECONDS
        attempts = 0
        liveness.register("neonize", STATE_ALIVE)

        while True:
            try:
                client = self.source._client_instance()
                self._register_handlers(client)
                liveness.beat("neonize", STATE_ALIVE)

                beat_task = asyncio.create_task(
                    self._beat_while_connected()
                )
                try:
                    await call_with_timeout(
                        client.connect(),
                        label="Neonize connect",
                    )
                    # connect() starts the Go-side session and returns its
                    # task; idle() keeps the worker here until the live
                    # session ends. Do not put a timeout around a healthy,
                    # intentionally long-lived connection.
                    await client.idle()
                finally:
                    beat_task.cancel()
                    await asyncio.gather(beat_task, return_exceptions=True)
                    await self.source.aclose()

                print(
                    "[NEONIZE] Worker disconnected; attempting reconnection...",
                    flush=True,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(
                    f"[NEONIZE] Transient error: {exc}; attempting "
                    "reconnection...",
                    flush=True,
                )
                try:
                    await self.source.aclose()
                except Exception as cleanup_exc:
                    print(
                        "[NEONIZE] Client cleanup before reconnect failed "
                        f"(continuing anyway): {cleanup_exc}",
                        flush=True,
                    )

            attempts += 1
            if (
                _RECONNECT_MAX_ATTEMPTS > 0
                and attempts >= _RECONNECT_MAX_ATTEMPTS
            ):
                raise RuntimeError(
                    f"Neonize worker failed to reconnect after "
                    f"{attempts} attempts; giving up."
                )

            liveness.beat("neonize", STATE_RECONNECTING)
            print(
                f"[NEONIZE] Reconnecting in {delay:.1f}s "
                f"(attempt {attempts})...",
                flush=True,
            )
            await asyncio.sleep(delay)
            delay = min(delay * 2, _RECONNECT_MAX_SECONDS)

    async def aclose(self):
        await self.source.aclose()
