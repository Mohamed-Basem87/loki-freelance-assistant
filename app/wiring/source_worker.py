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
    def __init__(self, source, process_job, interval, recovery=None, logger=None, parallelism=1):
        self.source, self.process_job, self.interval, self.recovery = source, process_job, interval, recovery
        self._logger = logger
        self.parallelism = max(1, int(parallelism))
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

    async def _process_one(self, job, semaphore=None):
        if job.get("skip"):
            await self.source.mark_seen(job)
            reason = job.get("skip_reason", "unsupported origin")
            print(
                f"[SOURCE] Skipped message {job.get('job_id', '')} "
                f"from {job.get('identity_source', '')}: {reason}"
            )
            return

        beat_task = asyncio.create_task(self._beat_during_processing())
        try:
            if semaphore is None:
                await self._call(self.process_job, job, self.source)
                await self.source.mark_seen(job)
                return

            async with semaphore:
                await self._call(self.process_job, job, self.source)
                await self.source.mark_seen(job)
        except Exception as exc:
            from app.services.job_processor import ClassificationPendingError
            from app.services.job_detail_enrichment import DetailEnrichmentPendingError
            if isinstance(exc, (ClassificationPendingError, DetailEnrichmentPendingError)):
                return
            uid = job.get("uid") or job.get("job_id", "")
            await self._logger.log_error(self.source.id, exc, uid)
        finally:
            beat_task.cancel()
            try:
                await beat_task
            except asyncio.CancelledError:
                pass

    async def _run_ordered_parallel(self, jobs):
        """Process each channel in order while allowing channels to overlap."""
        grouped = {}
        for index, job in enumerate(jobs):
            channel = str(job.get("identity_source", f"__job_{index}"))
            grouped.setdefault(channel, []).append(job)
        semaphore = asyncio.Semaphore(self.parallelism)

        async def process_channel(channel_jobs):
            for job in channel_jobs:
                await self._process_one(job, semaphore)

        await asyncio.gather(*(process_channel(batch) for batch in grouped.values()))

    async def run(self):
        if self.recovery is not None:
            await self.recovery.recover()
        # Report per-worker liveness so a healthy global heartbeat cannot
        # mask a dead source polling worker (see app/core/heartbeat.py).
        liveness.beat(self.source.id, STATE_ALIVE)
        while True:
            try:
                jobs = await self.source.poll()
                if self.parallelism > 1:
                    await self._run_ordered_parallel(jobs)
                else:
                    for job in jobs:
                        await self._process_one(job)
            except Exception as exc:
                await self._logger.log_error(self.source.id, exc)
            liveness.beat(self.source.id, STATE_ALIVE)
            await self._idle_loop(self.interval)
