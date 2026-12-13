"""Generic source worker for every JobSource implementation."""
import asyncio
import inspect
from app.ports import Worker
from app.infra.heartbeat import liveness, STATE_ALIVE

# Sub-window cadence for liveness beats during idle sleeps AND during
# long-running job processing. The healthcheck flags a critical "alive"
# worker as stale/hung when its last beat is older than 3 *
# heartbeat_interval (45s at the default 15s cadence). A legitimate
# process_job() call (source poll -> many jobs -> classification ->
# multiple LLM attempts -> persistence -> notification) can exceed that
# window, so the worker must beat during active processing as well as
# during idle sleep.
_LIVENESS_BEAT_CADENCE_SECONDS = 10.0

class SourceWorker(Worker):
    id = "source"
    def __init__(self, source, process_job, interval, recovery=None, logger=None):
        self.source, self.process_job, self.interval, self.recovery = source, process_job, interval, recovery
        self._logger = logger
        if self._logger is None:
            from app.wiring.dependencies import logger as _default_logger
            self._logger = _default_logger

    async def _call(self, value, *args):
        result = value(*args)
        return await result if inspect.isawaitable(result) else result

    async def _idle_loop(self, duration):
        """Sleep through the poll interval while still reporting liveness
        on a sub-window cadence, so a source whose poll interval is longer
        than the healthcheck staleness window is never flagged stale/hung
        while legitimately idle between polls."""
        remaining = float(duration)
        while True:
            step = min(_LIVENESS_BEAT_CADENCE_SECONDS, remaining)
            await asyncio.sleep(step)
            remaining -= step
            if remaining <= 0:
                break
            liveness.beat(self.source.id, STATE_ALIVE)

    async def _beat_during_processing(self):
        """Background task: beat liveness on a fixed cadence while a
        job is being processed, so a long-running process_job() call
        (classification, LLM, notification) cannot make the worker appear
        stale to the healthcheck."""
        try:
            while True:
                liveness.beat(self.source.id, STATE_ALIVE)
                await asyncio.sleep(_LIVENESS_BEAT_CADENCE_SECONDS)
        except asyncio.CancelledError:
            return

    async def run(self):
        if self.recovery is not None:
            await self.recovery.recover()
        # Report per-worker liveness so a healthy global heartbeat cannot
        # mask a dead source polling worker (see app/core/heartbeat.py).
        liveness.beat(self.source.id, STATE_ALIVE)
        while True:
            try:
                jobs = await self.source.poll()
                for job in jobs:
                    if job.get("skip"):
                        # A message the source deliberately does not ingest
                        # (e.g. an RTJobs post from an unsupported origin).
                        # Confirm it so the contiguous watermark advances;
                        # otherwise one skipped post would stall the whole
                        # channel forever.
                        await self.source.mark_seen(job)
                        continue
                    beat_task = asyncio.create_task(self._beat_during_processing())
                    try:
                        await self._call(self.process_job, job, self.source)
                        await self.source.mark_seen(job)
                    except Exception as exc:
                        from app.services.job_processor import ClassificationPendingError
                        from app.services.job_detail_enrichment import DetailEnrichmentPendingError
                        if isinstance(exc, (ClassificationPendingError, DetailEnrichmentPendingError)):
                            # Expected control-flow from process_job:
                            # * ClassificationPendingError (P3-B): the job
                            #   is durably pending/claimed on another path.
                            # * DetailEnrichmentPendingError: an RTJobs
                            #   detail page must be retried before the job
                            #   can be processed.
                            # Neither owns the retry here and neither is a
                            # worker failure. Do NOT mark it seen (that
                            # would falsely retire a still-retryable
                            # message) and do NOT record it as a worker
                            # error (any underlying failure is audited
                            # where it happened). The next poll/watcher
                            # re-supplies the message.
                            continue
                        uid = job.get("uid") or job.get("job_id", "")
                        await self._logger.log_error(self.source.id, exc, uid)
                    finally:
                        beat_task.cancel()
                        try:
                            await beat_task
                        except asyncio.CancelledError:
                            pass
            except Exception as exc:
                await self._logger.log_error(self.source.id, exc)
            liveness.beat(self.source.id, STATE_ALIVE)
            await self._idle_loop(self.interval)
