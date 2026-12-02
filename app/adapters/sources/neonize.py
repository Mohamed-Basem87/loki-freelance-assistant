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
import json
import os
import sqlite3
import sys
from pathlib import Path

from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.infra.heartbeat import (
    liveness,
    STATE_ALIVE,
    STATE_RECONNECTING,
)
from app.infra.timeouts import call_with_timeout

DEFAULT_SESSION_PATH = "sessions/neonize.db"
DEFAULT_LIVENESS_BEAT_SECONDS = 15.0

_RECONNECT_BASE_SECONDS = 1.0
_RECONNECT_MAX_SECONDS = 60.0
_RECONNECT_MAX_ATTEMPTS = 10
_RECONNECT_RESET_AFTER_SECONDS = 300.0
_MESSAGE_RETRY_ATTEMPTS = 3
_PENDING_REPLAY_INTERVAL_SECONDS = 30.0


class NeonizeEventSpool:
    """Durable queue for normalized messages not yet accepted by the pipeline."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._db = sqlite3.connect(self.path, timeout=30)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS pending_events ("
            "chat_id TEXT NOT NULL, message_id TEXT NOT NULL, payload TEXT NOT NULL, "
            "queued_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, "
            "PRIMARY KEY (chat_id, message_id))"
        )
        self._db.commit()

    async def put(self, job):
        async with self._lock:
            self._db.execute(
                "INSERT OR IGNORE INTO pending_events (chat_id, message_id, payload) "
                "VALUES (?, ?, ?)",
                (
                    str(job["identity_source"]),
                    str(job["job_id"]),
                    json.dumps(job, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            self._db.commit()

    async def remove(self, job):
        async with self._lock:
            self._db.execute(
                "DELETE FROM pending_events WHERE chat_id = ? AND message_id = ?",
                (str(job["identity_source"]), str(job["job_id"])),
            )
            self._db.commit()

    async def pending(self):
        async with self._lock:
            rows = self._db.execute(
                "SELECT payload FROM pending_events ORDER BY queued_at, rowid"
            ).fetchall()
        return [json.loads(row[0]) for row in rows]

    async def close(self):
        async with self._lock:
            self._db.close()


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


class NeonizeChannelJobSource:
    """Live WhatsApp event source consumed by :class:`NeonizeChannelWorker`."""

    id = "neonize"

    def __init__(
        self,
        parser=None,
        channels=(),
        *,
        all_groups=False,
        newsletters=None,
        all_newsletters=False,
        session_path=None,
        client=None,
        process_job=None,
        error_handler=None,
        pending_error_type=None,
        event_spool=None,
        liveness_beat_interval_seconds=None,
        channel_routes=None,
    ):
        self.parser = parser
        self.channels = tuple(channels or ())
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
        self.error_handler = error_handler
        self.pending_error_type = pending_error_type
        self.event_spool = event_spool
        self.channel_routes = {
            str(chat_id).strip().lower(): str(source_id).strip().lower()
            for chat_id, source_id in (channel_routes or {}).items()
        }
        self._processing_locks = {}
        self.liveness_beat_interval_seconds = float(
            liveness_beat_interval_seconds
            or DEFAULT_LIVENESS_BEAT_SECONDS
        )
        self._chat_titles = {}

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

        route = self.channel_routes.get(chat_id.strip().lower())
        job = self.parser.parse(route or channel_title, text)
        job["job_id"] = message_id
        job["identity_source"] = chat_id
        job["source"] = route or CHANNELS_SOURCE_ID
        return job

    async def _process(self, job):
        identity_source = str(job["identity_source"])
        lock = self._processing_locks.get(identity_source)
        if lock is None:
            lock = self._processing_locks[identity_source] = asyncio.Lock()
        async with lock:
            if self.event_spool is not None:
                await self.event_spool.put(job)
            process = self.process_job
            if process is None:
                from app.services.job_processor import process_job

                process = process_job
            try:
                await process(
                    job=job,
                    job_id=str(job["job_id"]),
                    identity_source=identity_source,
                )
            except Exception as exc:
                if (
                    self.pending_error_type is not None
                    and isinstance(exc, self.pending_error_type)
                ):
                    if self.event_spool is not None:
                        await self.event_spool.remove(job)
                raise
            else:
                if self.event_spool is not None:
                    await self.event_spool.remove(job)

    async def _log_error(self, exc, job_id=""):
        try:
            if self.error_handler is not None:
                await self.error_handler(self.id, exc, job_id, save=False)
            else:
                print(
                    f"[NEONIZE] Error processing message {job_id!r}: {exc}",
                    file=sys.stderr,
                    flush=True,
                )
        except Exception:
            print(
                f"[NEONIZE] Error audit failed for message {job_id!r}",
                file=sys.stderr,
                flush=True,
            )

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
            if self.pending_error_type is not None and isinstance(exc, self.pending_error_type):
                return False
            job_id = str(job.get("job_id", "")) if job else ""
            await self._log_error(exc, job_id)
            raise

    async def replay_pending(
        self, *, chat_ids=None, exclude_chat_ids=(), only_history=False
    ):
        """Retry normalized events that survived a process restart."""
        if self.event_spool is None:
            return 0
        allowed = None if chat_ids is None else {str(chat) for chat in chat_ids}
        excluded = {str(chat) for chat in exclude_chat_ids}
        replayed = 0
        for job in await self.event_spool.pending():
            chat_id = str(job.get("identity_source", ""))
            if (allowed is not None and chat_id not in allowed) or chat_id in excluded:
                continue
            if only_history and not job.get("_history_recovery"):
                continue
            try:
                await self._process(job)
            except Exception as exc:
                if self.pending_error_type is not None and isinstance(exc, self.pending_error_type):
                    continue
                await self._log_error(exc, str(job.get("job_id", "")))
                continue
            replayed += 1
        return replayed

    async def stage_live_event(self, event):
        """Durably queue a live event while its chat's history barrier is closed."""
        job = self.parse_event(event)
        if job is not None and self.event_spool is not None:
            await self.event_spool.put(job)
        return job

    def history_sync_events(self, event):
        """Normalize messages carried by Neonize's linked-device history sync."""
        data = _value(event, "Data")
        conversations = _value(data, "conversations", ()) or ()
        batches = []
        for conversation in conversations:
            chat_id = _jid_to_string(_value(conversation, "ID"))
            if not self._accepts_chat(chat_id):
                continue
            title = str(_value(conversation, "name", "") or "").strip()
            if title:
                self._chat_titles[chat_id] = title
            history_messages = list(_value(conversation, "messages", ()) or ())
            history_messages.sort(
                key=lambda item: int(
                    _value(_value(item, "message"), "messageTimestamp", 0) or 0
                )
            )
            normalized = []
            for history_item in history_messages:
                message = _value(history_item, "message")
                key = _value(message, "key")
                if message is None or key is None:
                    continue
                remote_chat = _jid_to_string(_value(key, "remoteJID")) or chat_id
                normalized.append({
                    "Info": {
                        "ID": _value(key, "ID", ""),
                        "MessageSource": {
                            "Chat": remote_chat,
                            "IsFromMe": bool(_value(key, "fromMe", False)),
                        },
                    },
                    "Message": _value(message, "message"),
                })
            batches.append((
                chat_id,
                normalized,
                bool(_value(conversation, "endOfHistoryTransfer", False)),
            ))
        return batches

    async def stage_history_events(self, events):
        """Persist a whole history batch before processing its first message."""
        if self.event_spool is None:
            return
        for event in events:
            job = self.parse_event(event)
            if job is not None:
                job["_history_recovery"] = True
                await self.event_spool.put(job)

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

    async def shutdown(self):
        await self.aclose()
        if self.event_spool is not None:
            await self.event_spool.close()


class NeonizeChannelWorker:
    """Canonical live WhatsApp worker.

    Owns the QR login, event subscription, group discovery, reconnect
    loop, liveness beats, and deterministic shutdown. Message processing
    is serialized so a burst of events cannot race the pipeline's
    classification/claim logic.
    """

    def __init__(self, source):
        self.source = source
        self._message_locks = {}
        self._recovery_blocked = set()
        self._history_end_seen = set()
        self._deferred_jobs = {}

    def _message_lock_for(self, event):
        info = _value(event, "Info")
        source = _value(info, "MessageSource")
        chat_id = _jid_to_string(_value(source, "Chat"))
        return self._message_lock_by_id(chat_id)

    def _message_lock_by_id(self, chat_id):
        key = chat_id or "__unknown__"
        lock = self._message_locks.get(key)
        if lock is None:
            lock = self._message_locks[key] = asyncio.Lock()
        return lock

    async def _beat_during_message(self):
        try:
            while True:
                await asyncio.sleep(self.source.liveness_beat_interval_seconds)
                liveness.beat("neonize", STATE_ALIVE)
        except asyncio.CancelledError:
            return

    async def _replay_pending_loop(self):
        while True:
            try:
                await self.source.replay_pending(
                    exclude_chat_ids=self._recovery_blocked
                )
                await self._recover_blocked_chats()
                await asyncio.sleep(_PENDING_REPLAY_INTERVAL_SECONDS)
            except asyncio.CancelledError:
                return
            except Exception as exc:
                await self.source._log_error(exc, "pending-event-replay")
                await asyncio.sleep(_PENDING_REPLAY_INTERVAL_SECONDS)

    async def _recover_blocked_chats(self):
        await self._recover_blocked_chats_for(tuple(self._recovery_blocked))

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
            print("[NEONIZE] QR rendering failed; payload withheld from logs.", flush=True)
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
        chat_id = _jid_to_string(
            _value(_value(_value(event, "Info"), "MessageSource"), "Chat")
        )
        if chat_id in self._recovery_blocked:
            job = await self.source.stage_live_event(event)
            if job is not None and self.source.event_spool is None:
                self._deferred_jobs.setdefault(chat_id, []).append(job)
            return
        await self._process_event_with_retry(event, self._message_lock_for(event))

    async def _on_history_sync(self, _client, event):
        data = _value(event, "Data")
        sync_type = _value(data, "syncType", -1)
        initial_bootstrap = sync_type is not None and int(sync_type) == 0
        for chat_id, messages, end_of_history in self.source.history_sync_events(event):
            self._recovery_blocked.add(chat_id)
            if end_of_history:
                self._history_end_seen.add(chat_id)
            lock = self._message_lock_by_id(chat_id)
            async with lock:
                if not initial_bootstrap:
                    await self.source.stage_history_events(messages)
                    for message_event in messages:
                        try:
                            await self._process_event_with_retry(
                                message_event,
                                lock,
                                lock_already_acquired=True,
                            )
                        except Exception:
                            break
            await self._recover_blocked_chat(chat_id)

    async def _recover_blocked_chat(self, chat_id):
        await self._recover_blocked_chats_for((chat_id,))

    async def _recover_blocked_chats_for(self, chat_ids):
        # Recovery is oldest-first from the durable spool. The barrier is
        # released only after the SDK marks history complete and every
        # history row for that chat has been confirmed by the common pipeline.
        for chat_id in chat_ids:
            async with self._message_lock_by_id(chat_id):
                if self.source.event_spool is None:
                    if chat_id in self._history_end_seen:
                        self._recovery_blocked.discard(chat_id)
                        self._history_end_seen.discard(chat_id)
                        await self._drain_chat(chat_id)
                    continue
                await self.source.replay_pending(
                    chat_ids=(chat_id,), only_history=True
                )
                if chat_id not in self._history_end_seen:
                    continue
                pending = await self.source.event_spool.pending()
                if any(
                    job.get("identity_source") == chat_id
                    and job.get("_history_recovery")
                    for job in pending
                ):
                    continue
                self._recovery_blocked.discard(chat_id)
                self._history_end_seen.discard(chat_id)
                await self.source.replay_pending(chat_ids=(chat_id,))

    async def _drain_chat(self, chat_id):
        if self.source.event_spool is not None:
            await self.source.replay_pending(chat_ids=(chat_id,))
            return
        for job in self._deferred_jobs.pop(chat_id, []):
            await self.source._process(job)

    async def _process_event_with_retry(
        self, event, lock, *, lock_already_acquired=False
    ):
        liveness.beat("neonize", STATE_ALIVE)
        beat_task = asyncio.create_task(self._beat_during_message())
        try:
            async def process_locked():
                for attempt in range(1, _MESSAGE_RETRY_ATTEMPTS + 1):
                    try:
                        await self.source.handle_event(event)
                        break
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        if attempt >= _MESSAGE_RETRY_ATTEMPTS:
                            raise
                        await asyncio.sleep(min(2 ** (attempt - 1), 5))
            if lock_already_acquired:
                await process_locked()
            else:
                async with lock:
                    await process_locked()
        finally:
            beat_task.cancel()
            await asyncio.gather(beat_task, return_exceptions=True)
            liveness.beat("neonize", STATE_ALIVE)

    def _register_handlers(self, client):
        from neonize.aioze.events import ConnectedEv, HistorySyncEv, MessageEv

        client.event(MessageEv)(self._on_message)
        client.event(HistorySyncEv)(self._on_history_sync)
        client.event(ConnectedEv)(self._on_connected)
        # Must be registered before connect(); otherwise the first login
        # prints no scannable QR in the container logs.
        client.qr(self._on_qr)

    async def run(self):
        delay = _RECONNECT_BASE_SECONDS
        attempts = 0
        liveness.register("neonize", STATE_ALIVE)

        while True:
            connected_at = None
            try:
                await self.source.replay_pending()
                client = self.source._build_client()
                self._register_handlers(client)
                liveness.beat("neonize", STATE_ALIVE)

                beat_task = asyncio.create_task(
                    self._beat_while_connected()
                )
                replay_task = asyncio.create_task(self._replay_pending_loop())
                try:
                    await call_with_timeout(
                        client.connect(),
                        label="Neonize connect",
                    )
                    connected_at = asyncio.get_running_loop().time()
                    # connect() starts the Go-side session and returns its
                    # task; idle() keeps the worker here until the live
                    # session ends. Do not put a timeout around a healthy,
                    # intentionally long-lived connection.
                    await client.idle()
                    if (
                        asyncio.get_running_loop().time() - connected_at
                        >= _RECONNECT_RESET_AFTER_SECONDS
                    ):
                        attempts = 0
                        delay = _RECONNECT_BASE_SECONDS
                finally:
                    beat_task.cancel()
                    replay_task.cancel()
                    await asyncio.gather(beat_task, replay_task, return_exceptions=True)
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

            if (
                connected_at is not None
                and asyncio.get_running_loop().time() - connected_at
                >= _RECONNECT_RESET_AFTER_SECONDS
            ):
                attempts = 0
                delay = _RECONNECT_BASE_SECONDS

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
