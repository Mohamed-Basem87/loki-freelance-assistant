import asyncio
import heapq
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.infra.runtime_config import RUNTIME
from app.infra.heartbeat import liveness, STATE_ALIVE, STATE_DEAD


STATE_FILE = Path(RUNTIME.state_file_path)

# Cross-source dedup records are stored as:
# {
#     "project_id": {"job_uuid": "...", "claimed_at": 1234567890.0}
# }
#
# Keeping the timestamp lets us prune old IDs instead of growing
# state.json forever.
_CROSS_SOURCE_SEEN_KEY = "_cross_source_seen"

# How long a cross-source dedup claim lives before it expires.
#
# This is the window during which the SAME project id advertised by two
# different sources (e.g. a marketplace scraper and Telegram) is recognized as one
# project and only delivered once. After a claim is older than this it is
# pruned from state.json (see _prune_cross_source_seen) and a project id
# can be claimed again -- which is intentional: the value is the work
# against repeat notification of a project that is *actively* being
# advertised. A project reposted/re-listed after the window may reasonably
# be treated as new, and the bounded window is what keeps state.json from
# growing without bound over the life of the process.
#
# 30 days was chosen as ample margin over any realistic reprocessing
# horizon: retry sweeps (classification_retry / notification_retry) and
# crash-recovery re-claims all complete far within it, so a legitimate
# retry of an already-owned job never loses its claim (see
# claim_cross_source_project), while genuinely distinct re-listings
# eventually clear the window. Cross-source dedup is only best-effort at
# the JSON/state layer; the durable per-identity SQLite job_uuid dedup in
# app.services.job_processor remains the strong guarantee even after this window
# expires.
_CROSS_SOURCE_TTL_SECONDS = 30 * 24 * 60 * 60
_RTJOBS_DETAIL_ATTEMPTS_KEY = "_rtjobs_detail_attempts"
_RTJOBS_DETAIL_ATTEMPTS_TTL_SECONDS = 90 * 24 * 60 * 60

_EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="state-persist")
_EXECUTOR_POISONED = False

# save() does two rounds of blocking disk I/O (write_text + os.replace,
# for both state.json and its backup) with no timeout of its own. This
# executor has exactly one worker thread, so if that write ever blocks
# forever on the underlying syscall (e.g. a stalled disk, a hung
# network-mounted volume) every future state.run() call -- including
# ones from a completely different job -- queues up behind it forever,
# with no exception and nothing to log. This was diagnosed as the
# likely cause of a real incident (2 Sept 2026) where both Telegram
# and Telegram ingestion silently stopped producing jobs simultaneously
# while the bot's command interface (which never touches this module)
# kept working, the container stayed alive, and nothing appeared in
# the errors table -- exactly the signature this class of failure
# would produce, with a restart (a fresh executor) being what actually
# fixed it. run() below exists to turn that same failure
# mode into a loud, recoverable error instead of a silent, permanent
# freeze the next time it happens.
_STATE_TIMEOUT_SECONDS = RUNTIME.state_timeout_seconds


class StuckExecutorError(RuntimeError):
    """Raised when a state-persistence call didn't return within
    _STATE_TIMEOUT_SECONDS. See the comment above _STATE_TIMEOUT_SECONDS
    for why this exists.

    The stuck worker thread cannot be forcibly killed, so the shared
    state backend is QUARANTINED rather than replaced:
    _EXECUTOR_POISONED is set and every subsequent state.run() call
    fails closed with this exception until the process restarts. A
    fresh executor is deliberately NOT installed -- it could let a
    second worker mutate the same JSON state concurrently with the
    still-stuck one. The failing call is loud (its caller's existing
    per-item exception handling, e.g. the Telegram source worker
    loops, surfaces it), and a restart (a fresh process, hence a fresh
    executor) is the only recovery."""


class StateCorruptionError(RuntimeError):
    """Raised when state.json exists but cannot be parsed and no usable backup exists."""


def _cross_source_claimed_at(record):
    """Return a cross-source claim's numeric timestamp, or None if malformed."""
    if not isinstance(record, dict):
        return None
    try:
        return float(record.get("claimed_at", 0))
    except (TypeError, ValueError):
        return None


class StateManager:
    def __init__(self):
        self.data = {}
        # Lazy min-heap expiration index over _cross_source_seen entries:
        # (claimed_at, project_id). Built once per records dict identity/size
        # change so claim_cross_source_project() stays O(log N) instead of
        # scanning every claim on every call.
        self._cross_source_expiry_heap = None
        self._cross_source_index_records = None
        self._cross_source_index_len = 0

    def _reset_cross_source_index(self):
        self._cross_source_expiry_heap = None
        self._cross_source_index_records = None
        self._cross_source_index_len = 0

    def load(self):
        self._reset_cross_source_index()
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)

        if not STATE_FILE.exists():
            self.data = {}
            self.save()
            return

        try:
            self.data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            return
        except Exception as e:
            parse_error = e

        backup_path = STATE_FILE.with_suffix(".bak.json")

        if backup_path.exists():
            try:
                self.data = json.loads(backup_path.read_text(encoding="utf-8"))
            except Exception:
                pass
            else:
                print(
                    f"[STATE] {STATE_FILE} is corrupted ({parse_error}); "
                    f"recovered from {backup_path}. Some very recent "
                    "watermark updates made after that backup was written "
                    "may be re-processed."
                )
                self.save()
                return

        raise StateCorruptionError(
            f"{STATE_FILE} exists but is not valid JSON ({parse_error}), "
            f"and no usable backup was found at {backup_path}. Refusing to "
            "start with a silently-reset state."
        )

    def save(self):
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)

        # Serialize once for both the live file and its backup. Compact UTF-8
        # JSON cuts disk IO substantially on large states while staying valid
        # JSON for every reader (healthcheck, tests, operators).
        payload = json.dumps(
            self.data,
            separators=(",", ":"),
            ensure_ascii=False,
        )

        temp_path = STATE_FILE.with_suffix(".tmp.json")
        temp_path.write_text(payload, encoding="utf-8")
        os.replace(temp_path, STATE_FILE)

        backup_path = STATE_FILE.with_suffix(".bak.json")
        backup_temp_path = STATE_FILE.with_suffix(".bak.tmp.json")
        backup_temp_path.write_text(payload, encoding="utf-8")
        os.replace(backup_temp_path, backup_path)

    async def run(self, func, *args, **kwargs):
        """Run a StateManager method on the single dedicated
        state-persistence thread and await its result.

        Wrapped in a timeout specifically because the underlying
        writes are blocking disk I/O with no timeout of their own --
        see the comment above _STATE_TIMEOUT_SECONDS for the incident
        this is defending against. On timeout the shared state backend
        is QUARANTINED: _EXECUTOR_POISONED is set and this and every
        later call raises StuckExecutorError (fail-closed) until the
        process restarts. The stuck worker thread is never forcibly
        killed and no fresh executor is installed -- installing one
        could let two workers mutate the same JSON state concurrently.
        Restart (a fresh executor) is the only safe recovery.
        """
        global _EXECUTOR_POISONED

        if _EXECUTOR_POISONED:
            raise StuckExecutorError(
                "State worker is quarantined after a timed-out operation; "
                "restart the process before reusing the state backend."
            )

        loop = asyncio.get_running_loop()

        try:
            result = await asyncio.wait_for(
                loop.run_in_executor(_EXECUTOR, lambda: func(*args, **kwargs)),
                timeout=_STATE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            # wait_for cancels the Future, not the running thread. Starting
            # another executor here could let two workers mutate the same
            # JSON state concurrently. Quarantine instead; restart is the
            # only safe lifecycle boundary for a potentially stuck writer.
            _EXECUTOR_POISONED = True
            func_name = getattr(func, "__name__", repr(func))
            print(
                f"[STATE] {func_name} timed out after {_STATE_TIMEOUT_SECONDS}s. "
                "The worker thread cannot be killed safely, so the shared "
                "state backend is quarantined until process restart."
            )
            # Same reporting seam as app.services.logger.DBLogger.run -- see its
            # comment. Once poisoned every future call re-raises at the
            # guard above before reaching the success beat below, so this
            # can never be silently overwritten back to "alive".
            liveness.beat("state_worker", STATE_DEAD)
            raise StuckExecutorError(
                f"{func_name} did not complete within "
                f"{_STATE_TIMEOUT_SECONDS}s; state backend quarantined."
            ) from None
        liveness.beat("state_worker", STATE_ALIVE)
        return result

    def get_last_message_id(self, channel_id):
        return int(self.data.get(str(channel_id), 0))

    def set_last_message_id(self, channel_id, message_id):
        self.data[str(channel_id)] = message_id
        self.save()

    async def async_set_last_message_id(self, channel_id, message_id):
        await self.run(self.set_last_message_id, channel_id, message_id)

    def _prune_rtjobs_detail_attempts(self, now=None):
        records = self.data.get(_RTJOBS_DETAIL_ATTEMPTS_KEY, {})
        if not isinstance(records, dict):
            return False
        now = time.time() if now is None else now
        cutoff = now - _RTJOBS_DETAIL_ATTEMPTS_TTL_SECONDS
        changed = False
        for key, record in list(records.items()):
            try:
                updated_at = float(record.get("updated_at", 0) or 0)
            except (AttributeError, TypeError, ValueError):
                updated_at = 0
            if updated_at < cutoff:
                records.pop(key, None)
                changed = True
        return changed

    def increment_rtjobs_detail_attempt(self, identity_source, job_id):
        """Persist a retry count for a held RTJobs message."""
        now = time.time()
        records = self.data.setdefault(_RTJOBS_DETAIL_ATTEMPTS_KEY, {})
        if not isinstance(records, dict):
            records = {}
            self.data[_RTJOBS_DETAIL_ATTEMPTS_KEY] = records
        self._prune_rtjobs_detail_attempts(now)
        key = f"{identity_source}\x1f{job_id}"
        record = records.get(key, {})
        count = int(record.get("count", 0) or 0) + 1
        records[key] = {"count": count, "updated_at": now}
        self.save()
        return count

    def clear_rtjobs_detail_attempt(self, identity_source, job_id):
        records = self.data.get(_RTJOBS_DETAIL_ATTEMPTS_KEY, {})
        if isinstance(records, dict):
            key = f"{identity_source}\x1f{job_id}"
            if key in records:
                records.pop(key, None)
                self.save()

    def get_rtjobs_detail_attempt(self, identity_source, job_id):
        records = self.data.get(_RTJOBS_DETAIL_ATTEMPTS_KEY, {})
        if not isinstance(records, dict):
            return 0
        if self._prune_rtjobs_detail_attempts():
            self.save()
        record = records.get(f"{identity_source}\x1f{job_id}", {})
        try:
            return int(record.get("count", 0) or 0)
        except (AttributeError, TypeError, ValueError):
            return 0

    async def async_increment_rtjobs_detail_attempt(self, identity_source, job_id):
        return await self.run(self.increment_rtjobs_detail_attempt, identity_source, job_id)

    async def async_clear_rtjobs_detail_attempt(self, identity_source, job_id):
        await self.run(self.clear_rtjobs_detail_attempt, identity_source, job_id)

    async def async_get_rtjobs_detail_attempt(self, identity_source, job_id):
        return await self.run(self.get_rtjobs_detail_attempt, identity_source, job_id)

    # ------------------------------------------------------------
    # Cross-source dedup.
    #
    # IMPORTANT: claiming a project is one atomic operation because
    # every mutation runs on the single state executor thread.
    # This closes the check-then-add race between concurrent source workers.
    # ------------------------------------------------------------

    def _ensure_cross_source_index(self, records):
        """Build (or rebuild) the lazy expiration heap for ``records``.

        Rebuilds are O(N) and only happen when the records dict is replaced,
        its size changes externally, or stale heap entries accumulate -- never
        on each claim. Malformed records are dropped on build, matching the
        old full-scan prune.
        """
        heap = self._cross_source_expiry_heap
        if (
            heap is not None
            and self._cross_source_index_records is records
            and self._cross_source_index_len == len(records)
            and len(heap) <= 2 * len(records) + 64
        ):
            return heap, 0

        heap = []
        malformed = []
        for project_id, record in records.items():
            claimed_at = _cross_source_claimed_at(record)
            if claimed_at is None:
                malformed.append(project_id)
            else:
                heap.append((claimed_at, project_id))
        heapq.heapify(heap)
        for project_id in malformed:
            records.pop(project_id, None)

        self._cross_source_expiry_heap = heap
        self._cross_source_index_records = records
        self._cross_source_index_len = len(records)
        return heap, len(malformed)

    def _prune_cross_source_seen_with_count(self, now: float):
        """Prune expired claims via the heap; return (records, pruned_count)."""
        records = self.data.setdefault(_CROSS_SOURCE_SEEN_KEY, {})

        # Migrate the old list format if a previous version created it.
        if isinstance(records, list):
            records = {
                str(project_id): {
                    "job_uuid": "",
                    "claimed_at": now,
                }
                for project_id in records
            }
            self.data[_CROSS_SOURCE_SEEN_KEY] = records

        if not isinstance(records, dict):
            records = {}
            self.data[_CROSS_SOURCE_SEEN_KEY] = records

        heap, pruned = self._ensure_cross_source_index(records)
        cutoff = now - _CROSS_SOURCE_TTL_SECONDS

        while heap and heap[0][0] < cutoff:
            claimed_at, project_id = heapq.heappop(heap)
            record = records.get(project_id)
            if record is None:
                continue
            current = _cross_source_claimed_at(record)
            if current is None or current == claimed_at:
                records.pop(project_id, None)
                pruned += 1
            else:
                # Claimed_at was mutated in place; re-index its real timestamp
                # (the loop will handle it again if that timestamp is expired).
                heapq.heappush(heap, (current, project_id))

        self._cross_source_index_len = len(records)
        return records, pruned

    def _prune_cross_source_seen(self, now: float):
        records, _ = self._prune_cross_source_seen_with_count(now)
        return records

    def claim_cross_source_project(self, project_id: str, job_uuid: str) -> bool:
        """
        Atomically claim a project ID for a job.

        Returns True for the first claimant inside the active dedup
        window, and also for a retry from the same job_uuid that already
        owns the claim. A different job_uuid still loses the claim.
        The check and write happen in the same dedicated executor
        thread, so concurrent source calls cannot both win.

        This idempotent ownership check is important for crash recovery:
        a durable job row may be retried after the process has already
        persisted its cross-source claim but before classification
        finished.
        """
        now = time.time()
        records, pruned = self._prune_cross_source_seen_with_count(now)
        heap = self._cross_source_expiry_heap
        cutoff = now - _CROSS_SOURCE_TTL_SECONDS

        project_id = str(project_id)
        existing = records.get(project_id)

        if existing is not None:
            # Expiry is checked on the specific project even between heap
            # cleanup passes, so an expired claim is immediately reclaimable
            # by a different job_uuid with exact 30-day TTL semantics.
            claimed_at = _cross_source_claimed_at(existing)
            if claimed_at is None or claimed_at < cutoff:
                records.pop(project_id, None)
                self._cross_source_index_len = len(records)
                pruned += 1
                existing = None

        if existing is not None:
            # Retrying the same durable job after a crash must not make
            # it lose a claim it already owns. A different job_uuid is
            # still rejected as the cross-source duplicate.
            if pruned:
                self.save()
            return existing.get("job_uuid") == job_uuid

        records[project_id] = {
            "job_uuid": job_uuid,
            "claimed_at": now,
        }
        heapq.heappush(heap, (now, project_id))
        self._cross_source_index_len = len(records)
        self.save()
        return True

    async def async_claim_cross_source_project(
        self,
        project_id: str,
        job_uuid: str,
    ) -> bool:
        return await self.run(
            self.claim_cross_source_project,
            project_id,
            job_uuid,
        )

    def shutdown(self):
        """Deterministic lifecycle end: shut down the shared state
        persistence executor. Idempotent. Call only at process shutdown
        (see app.bot.run); after this call no state persistence can run."""
        global _EXECUTOR_POISONED
        try:
            _EXECUTOR.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        _EXECUTOR_POISONED = True


state = StateManager()
