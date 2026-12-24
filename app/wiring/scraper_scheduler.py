"""Container-resident scheduler for the direct and legacy scrapers.

The scraper (scraper/scraper.py) and its deps now live inside the image,
so no host cron / host-side scraper is needed: this worker runs the
scraper as a subprocess on the same cadence the FileJobSource pollers read
its snapshots (the minimum enabled scraper-source poll interval). The
launcher attempts every platform on each tick and applies a durable
per-origin cooldown when LinkedIn/Wuzzuf push back with 429/403 or Upwork
discovery is blocked, so they can share the 60s tick without being hammered.
The whole ingestion pipeline
stays inside the container.

Why a subprocess and not an import:

  * scraper/scraper.py drives scrapling/curl_cffi machinery
    and calls asyncio.run() itself. Running it as a separate process keeps
    its network/browser work and its event loop entirely out of the app's
    own loop and DBLogger thread, and a hung/rogue scrape kills only the
    child, not the app (the child is also hard-killed on timeout).
  * The app itself therefore never imports scrapling, so app imports work
    even in environments where only requirements.txt is installed.

The loop is a normal WorkerRegistry worker: it beats liveness during its
idle sleep (see app.infra.heartbeat.sleep_with_beats) and keeps looping across
transient scrape failures, so a broken scrape degrades gracefully instead
of tripping the TaskGroup's whole-process shutdown.
"""

import asyncio
import sys
import time
from collections import deque
from contextlib import suppress
from pathlib import Path

from app.infra.heartbeat import (
    LIVENESS_BEAT_CADENCE_SECONDS,
    sleep_with_beats,
    liveness,
    STATE_ALIVE,
    STATE_DEAD,
)
from app.infra.runtime_config import BASE_DIR, RUNTIME


WORKER_ID = "scraper_scheduler"

# How many consecutive failed runs (non-zero exit, or a hang killed by
# the timeout guard) before this worker reports itself "dead" instead of
# "alive". A single transient failure is a normal, self-healing event --
# the loop already keeps running and retries next cycle -- so it must
# stay "alive" (worker liveness is about the loop still turning, not
# about the last run's outcome). But nothing before this fix ever
# surfaced *sustained* failure anywhere: the scheduler swallows every
# exception and loops forever, so a scraper that has been broken for
# hours (site markup changed, every parse raises) looked identical to a
# healthy one to both the heartbeat and the container healthcheck --
# LinkedIn/Wuzzuf data goes stale while the container stays HEALTHY.
# Crossing this threshold makes that failure visible: healthcheck.py
# already fails the container when any critical worker reports "dead",
# so escalating here, without any change to healthcheck.py's core
# state-checking logic, turns "ingestion has been silently broken for a
# while" into an actual UNHEALTHY container. It self-heals the moment a
# run succeeds again -- no restart required.
CONSECUTIVE_FAILURE_THRESHOLD = 3

# Every platform scraper writes its own snapshot and durable sidecar under
# the persisted database/scraper directory (database/ is the runtime-data
# bind mount, so these survive container recreation). The launcher runs all
# of them; each FileJobSource reads only its own snapshot.
SCRAPER_SCRIPT = Path(BASE_DIR) / "scraper" / "scraper.py"
SCRAPER_WORKDIR = Path(BASE_DIR) / "scraper"

# Both platform scrapes run concurrently; the timeout is a hang guard, not
# a scrape budget. A stuck child is killed without stalling the app.
SCRAPER_TIMEOUT_SECONDS = 600

# A healthy full pass can take ~40s per platform and therefore outlast the
# old 45s per-worker staleness window. Keep this worker's liveness fresh
# while a run is in progress, but only for a bounded budget: four heartbeat
# intervals (60s at the default 15s cadence) comfortably covers a real
# scrape while still letting a run that truly hangs go stale (and be killed
# by SCRAPER_TIMEOUT_SECONDS) instead of looking alive forever.
RUN_BEAT_SECONDS = 4 * RUNTIME.heartbeat_interval_seconds

# How much of the child's non-signal stdout to echo into the app log per run.
# Verbose request lines ("Fetched (200) ...") from whichever platform finishes
# last would otherwise fill a plain tail and hide every other platform's
# per-cycle outcome.
TAIL_LINES = 15

# Outcome/health lines that must always be echoed regardless of tail position.
# The scraper emits one ``cycle_end`` per platform per run plus occasional
# lifecycle events, so surfacing all of them is cheap and is the only way
# ``docker logs`` can prove every scraper actually ran and yielded work.
SIGNAL_MARKERS = (
    "cycle_end",
    "cycle_failed",
    "origin_paused",
    "pending_capped",
    "catchup_held",
)
# Defensive bound: a pathological run cannot flood the log with signals.
MAX_SIGNAL_LINES = 60

# Bounds for streaming child output. The old communicate() buffered the
# entire merged stdout/stderr of a scrape in memory until the child exited;
# a verbose high-volume run could therefore pin tens of MB in the app
# process. Read in fixed-size chunks and keep only the bounded signal/context
# lines and at most one bounded partial line.
_STREAM_READ_BYTES = 64 * 1024
_MAX_RAW_LINE_BYTES = 64 * 1024
_MAX_STORED_LINE_CHARS = 2000


async def _beat_during_run(awaitable, worker_id, state):
    """Await ``awaitable`` while keeping ``worker_id``'s liveness fresh.

    The worker used to beat only in its idle sleep, so a legitimate long
    scrape made healthcheck.py report ``stale_workers: scraper_scheduler``
    even though the child was progressing normally. Beating at the shared
    cadence during the run closes that gap. The beats stop after
    ``RUN_BEAT_SECONDS`` so a hung child cannot be kept "alive" forever by
    this helper -- the per-worker staleness check still fires for that case.
    """
    liveness.beat(worker_id, state)
    # A cancellation that lands while we are awaiting the cancelled beater
    # in `finally` must still escape: suppressing the beater's own
    # CancelledError must not swallow a cancellation of the worker task.
    worker_task = asyncio.current_task()

    async def _beater():
        remaining = float(RUN_BEAT_SECONDS)
        while remaining > 0:
            step = min(LIVENESS_BEAT_CADENCE_SECONDS, remaining)
            await asyncio.sleep(step)
            remaining -= step
            liveness.beat(worker_id, state)

    beater = asyncio.create_task(_beater())
    try:
        return await awaitable
    finally:
        beater.cancel()
        with suppress(asyncio.CancelledError):
            await beater
        if worker_task is not None and worker_task.cancelling():
            raise asyncio.CancelledError


async def _run_scraper_once(
    script_path, workdir, timeout=SCRAPER_TIMEOUT_SECONDS, platforms=None
):
    """Run one scrape as a child process; return its return code.

    Streams stdout/stderr (merged) in bounded chunks, draining continuously
    so the child cannot block on a full pipe and so high-volume output never
    accumulates in memory. Only bounded signal/context lines are retained
    and printed through the app's own log path, keeping `docker logs` the
    single observability surface.
    """
    command = [sys.executable, str(script_path)]
    if platforms:
        command.extend(["--platforms", ",".join(str(name) for name in platforms)])
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=str(workdir),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    signal_lines = deque(maxlen=MAX_SIGNAL_LINES)
    context_lines = deque(maxlen=TAIL_LINES)
    line_count = 0

    def _handle_line(raw_line):
        nonlocal line_count
        # Check markers on the full decoded line before bounding its length,
        # so a signal marker beyond the storage cap is still recognized.
        line = raw_line.decode("utf-8", errors="replace").rstrip("\r")
        if not line.strip():
            return
        line_count += 1
        stored = (
            line if len(line) <= _MAX_STORED_LINE_CHARS
            else line[:_MAX_STORED_LINE_CHARS] + "...[truncated]"
        )
        if any(marker in line for marker in SIGNAL_MARKERS):
            signal_lines.append(stored)
        else:
            context_lines.append(stored)

    async def _drain(stream):
        buffer = bytearray()
        dropping = False
        while True:
            chunk = await stream.read(_STREAM_READ_BYTES)
            if not chunk:
                break
            if dropping:
                # Discard until the next newline so one pathological line
                # produces one bounded marker, not one per read chunk.
                index = chunk.find(b"\n")
                if index < 0:
                    continue
                chunk = chunk[index + 1 :]
                buffer.clear()
                dropping = False
            buffer.extend(chunk)
            while True:
                index = buffer.find(b"\n")
                if index < 0:
                    break
                _handle_line(bytes(buffer[:index]))
                del buffer[: index + 1]
            # Bound an unterminated pathological line so a child printing
            # megabytes without a newline cannot exhaust app memory.
            if len(buffer) > _MAX_RAW_LINE_BYTES:
                _handle_line(bytes(buffer[:_MAX_RAW_LINE_BYTES]))
                buffer.clear()
                dropping = True
        if buffer and not dropping:
            _handle_line(bytes(buffer))

    started = time.monotonic()
    drain_task = asyncio.create_task(_drain(process.stdout))
    # asyncio.wait (unlike wait_for/gather) does not cancel its tasks on
    # timeout, so cleanup can explicitly stop the drain while letting the
    # process.wait task finish naturally after kill -- no orphan tasks.
    wait_task = asyncio.create_task(process.wait())

    async def _cleanup():
        # The child may have exited between the timeout and the kill; on
        # Windows TerminateProcess can then raise OSError. Still cancel and
        # await the tasks so no drain/wait task is left orphaned.
        with suppress(ProcessLookupError, OSError):
            process.kill()
        drain_task.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.gather(drain_task, wait_task, return_exceptions=True)

    try:
        _done, pending = await asyncio.wait(
            {drain_task, wait_task}, timeout=timeout
        )
        timed_out = bool(pending)
    except BaseException:
        # Cancellation (shutdown during a scrape) must not leave a live child
        # or pending tasks behind.
        await _cleanup()
        raise

    if timed_out:
        await _cleanup()
        raise TimeoutError(
            f"scraper did not finish within {timeout}s and was killed"
        )

    duration = round(time.monotonic() - started, 2)
    print(
        f"[SCRAPER] finished run exit={process.returncode} "
        f"lines={line_count} signals={len(signal_lines)} duration_s={duration}"
    )
    for line in signal_lines:
        print(f"[SCRAPER] {line}")
    for line in context_lines:
        print(f"[SCRAPER] {line}")
    return process.returncode


def scraper_scheduler_factory(
    script_path=None,
    workdir=None,
    interval=None,
    worker_id=WORKER_ID,
    enabled_platforms=None,
):
    """Build the `scraper_scheduler` worker factory.

    Runs once immediately (so a fresh snapshot exists as soon as the
    container starts, far ahead of the pollers' first tick), then every
    ``interval`` seconds. ``interval`` defaults to the FileJobSource poll
    interval (300s) so scheduling and polling stay in lockstep.
    """
    script_path = Path(SCRAPER_SCRIPT if script_path is None else script_path)
    workdir = Path(SCRAPER_WORKDIR if workdir is None else workdir)
    # Keep as a float: sleep_with_beats sleeps for exactly `interval` and
    # tests drive the loop with sub-second intervals. int() truncated
    # 0.05 to 0, turning the idle sleep into a busy-spin that starved the
    # rest of the event loop (and made CI flaky for a /different/ reason:
    # real subprocess spawn latency ate the tests' wait budgets).
    interval = 300 if interval is None else float(interval)

    async def _loop():
        consecutive_failures = 0
        # State from the previous outcome, carried into the next run so a
        # worker already reported dead is not temporarily marked alive just
        # because it started another attempt. It self-heals once that run
        # actually succeeds.
        loop_state = STATE_ALIVE
        while True:
            failed = False
            try:
                # Only pass the optional CLI override when an explicit
                # subset was configured; the default (all platforms) keeps
                # the original _run_scraper_once call signature intact.
                run_kwargs = (
                    {"platforms": enabled_platforms} if enabled_platforms else {}
                )
                returncode = await _beat_during_run(
                    _run_scraper_once(script_path, workdir, **run_kwargs),
                    worker_id,
                    loop_state,
                )
                if returncode != 0:
                    failed = True
                    print(
                        f"[SCRAPER] run exited with code {returncode}; "
                        "treating as a failed run."
                    )
            except Exception as exc:  # keep the worker alive across failures
                failed = True
                print(f"[SCRAPER] run failed: {type(exc).__name__}: {exc}")

            consecutive_failures = consecutive_failures + 1 if failed else 0

            if consecutive_failures >= CONSECUTIVE_FAILURE_THRESHOLD:
                if consecutive_failures == CONSECUTIVE_FAILURE_THRESHOLD:
                    print(
                        f"[SCRAPER] {consecutive_failures} consecutive failed "
                        "runs; LinkedIn/Wuzzuf data is now stale. Reporting "
                        f"worker {worker_id!r} as dead so the container "
                        "healthcheck stops reporting healthy while ingestion "
                        "is actually broken."
                    )
                loop_state = STATE_DEAD
            else:
                loop_state = STATE_ALIVE

            liveness.beat(worker_id, loop_state)
            await sleep_with_beats(interval, worker_id, state=loop_state)

    return _loop
