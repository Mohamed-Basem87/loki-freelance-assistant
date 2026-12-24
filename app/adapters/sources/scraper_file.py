"""JobSources backed by platform-specific direct-scraper JSON snapshots.

Every direct platform scraper writes its own snapshot of already-normalized
records (title, description, raw_text, source, url, company). Each adapter
reads only its platform's file and feeds records through the normal pipeline:
poll() -> normalize() -> process_job -> mark_seen.

One concrete subclass per platform so each is its own JobSource (its own
worker, its own toggle, its own identity_source). A single class registered
under two config ids would trip the duplicate-adapter guard in app/wiring/workers.py
and could not be enabled/toggled independently.

This module never touches app.infra.config: the file path is injected through the
config job-source "settings".
"""

import asyncio
import json
import os
from collections import OrderedDict

from app.ports import JobSource

# Generous upper bound on the in-memory dedup cache. Durable Postgres
# (app/services/job_processor.py -> logger.get_job(job_uuid)) is the source of
# truth for job identity and processing state: process_job() fast-paths
# already-known rows and resumes incomplete notification/classification work.
# Evicting an old identity here can therefore never cause duplicate LLM work or
# duplicate notifications; at worst it causes one extra get_job() query before
# the durable fast path fires.
DEFAULT_SEEN_LIMIT = 75_000


class ScraperFileClient:
    """Reads one platform's records from the scraper-produced snapshot.

    The snapshot is the scraper's full discovered-job history, new jobs
    first. Feeding the whole snapshot back each poll is intentional and
    idempotent: process_job() fast-paths rows it already knows and the
    retry sweeps recover the rest (the historical host feeder did exactly
    this on a cron cadence).

    A stat fingerprint (mtime_ns, size, inode, device) guards the cached
    platform-filtered records: an unchanged fingerprint returns the cached
    records with no file read or JSON parse. Missing or malformed files never
    populate the cache, so the next poll always retries the file.

    FileJobSource uses ``read_for_poll()`` instead of ``read()`` so that only
    one cache of the snapshot is retained in memory (the source's normalized
    pending jobs), rather than both raw parsed records and normalized jobs.
    """

    def __init__(self, file_path, platform):
        self.file_path = file_path
        self.platform = platform
        self._cache_fingerprint = None
        self._cache_records = None

    @property
    def last_fingerprint(self):
        """Fingerprint of the currently cached valid parse, or None if none."""
        return self._cache_fingerprint

    def _stat_fingerprint(self):
        try:
            stat = os.stat(self.file_path)
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_dev)

    def _invalidate_cache(self):
        self._cache_fingerprint = None
        self._cache_records = None

    def _parse(self):
        try:
            with open(self.file_path, "r", encoding="utf-8") as handle:
                records = json.load(handle)
        except (OSError, ValueError):
            # Missing/truncated/partially-written snapshot: never cache a
            # failed read so the next poll retries the file.
            return None
        if not isinstance(records, (list, tuple)):
            return None
        return [
            record
            for record in records
            if isinstance(record, dict)
            and str(record.get("source") or "").strip().lower() == self.platform.lower()
        ]

    def read(self):
        """Return cached platform-filtered records, reparsing only on change."""
        fingerprint = self._stat_fingerprint()
        if fingerprint is None:
            self._invalidate_cache()
            return []
        if (
            fingerprint == self._cache_fingerprint
            and self._cache_records is not None
        ):
            return self._cache_records
        filtered = self._parse()
        if filtered is None:
            self._invalidate_cache()
            return []
        self._cache_fingerprint = fingerprint
        self._cache_records = filtered
        return filtered

    def read_for_poll(self, consumed_fingerprint=None):
        """Return ``(fingerprint, records)`` for FileJobSource.poll().

        ``records`` is None when the fingerprint is unchanged or the file is
        missing/malformed, so an unchanged poll needs no read, parse, or
        normalization. Unlike ``read()``, parsed records are not retained here:
        FileJobSource holds the normalized snapshot cache instead, avoiding
        two full copies of every job in memory.
        """
        fingerprint = self._stat_fingerprint()
        if fingerprint is None:
            self._invalidate_cache()
            return None, None
        if fingerprint == consumed_fingerprint:
            return fingerprint, None
        filtered = self._parse()
        if filtered is None:
            self._invalidate_cache()
            return None, None
        # The caller may fail or be cancelled during normalization. Only the
        # source can mark this fingerprint consumed after installing its jobs.
        return fingerprint, filtered

    def mark_poll_consumed(self, fingerprint):
        """Record a successfully installed poll without retaining raw records."""
        self._cache_fingerprint = fingerprint
        self._cache_records = None


class FileJobSource(JobSource):
    """Base JobSource over one platform's slice of a scraper snapshot file."""

    platform = ""
    seen_limit = DEFAULT_SEEN_LIMIT

    def __init__(self, client, *, seen_limit=None):
        self._client = client
        # OrderedDict LRU bounded by seen_limit. Eviction is safe because
        # durable Postgres dedup/state is authoritative (see DEFAULT_SEEN_LIMIT).
        self._seen = OrderedDict()
        self._seen_limit = int(seen_limit if seen_limit is not None else self.seen_limit)
        if self._seen_limit < 1:
            raise ValueError("seen_limit must be >= 1")
        self._fingerprint = None
        # Payloads of emitted-but-not-yet-marked-seen jobs, keyed by identity
        # in snapshot order. These are the only jobs that may need retrying on
        # an unchanged snapshot (failed processing); keeping just this bounded
        # pending set avoids pinning the entire discovered-job history in RAM
        # alongside the bounded _seen LRU. Seen identities are authoritative
        # in durable Postgres, so LRU eviction can at most cause an extra
        # get_job() query, never duplicate LLM work or notifications.
        self._pending = OrderedDict()

    @property
    def identity_source(self):
        return self.id

    def _normalize_snapshot(self, records):
        normalized_jobs = OrderedDict()
        for record in records:
            normalized = self.normalize(record)
            identity = normalized.get("job_id") or normalized.get("uid") or normalized.get("url")
            if not identity or str(identity).strip() == "":
                print(
                    f"[WARNING] {self.id}: skipping snapshot record without a "
                    f"URL/identity ({normalized.get('title', '')!r}); it would "
                    f"collide onto a fixed job_uuid and be silently dropped."
                )
                continue
            key = self.job_identity(normalized)
            if key in normalized_jobs:
                continue
            normalized_jobs[key] = normalized
        return normalized_jobs

    def _load(self):
        """Worker-thread helper: stat/cached read plus normalization on change."""
        fingerprint, records = self._client.read_for_poll(self._fingerprint)
        if fingerprint is None or records is None or fingerprint == self._fingerprint:
            # Unchanged snapshot (cache hit), or missing/malformed file:
            # keep the last pending payloads so retries survive.
            return fingerprint, None
        return fingerprint, self._normalize_snapshot(records)

    def _pending_jobs(self):
        return [job for key, job in self._pending.items() if key not in self._seen]

    async def poll(self):
        fingerprint, normalized = await asyncio.to_thread(self._load)
        if normalized is not None:
            # Filter against _seen on the event-loop thread: _load() runs in a
            # worker thread and must not touch the source's mutable cache.
            self._pending = OrderedDict(
                (key, job)
                for key, job in normalized.items()
                if key not in self._seen
            )
            self._fingerprint = fingerprint
            self._client.mark_poll_consumed(fingerprint)
        return self._pending_jobs()

    async def mark_seen(self, job):
        key = job.get("job_id") or job.get("uid") or job.get("url")
        if key:
            key = str(key)
            self._seen[key] = None
            self._seen.move_to_end(key)
            while len(self._seen) > self._seen_limit:
                self._seen.popitem(last=False)
            # Release the pending payload now that durable processing owns it.
            self._pending.pop(key, None)

    def normalize(self, record):
        title = (record.get("title") or "").strip()
        description = (record.get("description") or "").strip()
        url = (record.get("url") or "").strip()
        raw_text = (record.get("raw_text") or "").strip()
        if not raw_text:
            raw_text = f"{title}\n\n{description}".strip()
        return {
            "title": title,
            "description": description,
            "raw_text": raw_text,
            "source": (record.get("source") or self.platform or self.id),
            "company": (record.get("company") or "").strip(),
            "url": url,
            "job_id": url,
            "identity_source": self.identity_source,
        }


class LinkedInFileJobSource(FileJobSource):
    id = "linkedin"
    platform = "LinkedIn"


class WuzzufFileJobSource(FileJobSource):
    id = "wuzzuf"
    platform = "Wuzzuf"


class MostaqlFileJobSource(FileJobSource):
    id = "mostaql"
    platform = "Mostaql"


class KafiilFileJobSource(FileJobSource):
    id = "kafiil"
    platform = "Kafiil"


class FreelancerFileJobSource(FileJobSource):
    id = "freelancer"
    platform = "Freelancer"


class NafezlyFileJobSource(FileJobSource):
    id = "nafezly"
    platform = "Nafezly"


class UpworkFileJobSource(FileJobSource):
    id = "upwork"
    platform = "Upwork"
