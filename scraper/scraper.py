"""Run every independent direct job scraper in one bounded cycle.

Each platform owns its own module, snapshot, and durable state. This
launcher only schedules them; a failure on one platform is reported without
stopping the others.

The four direct marketplaces (Mostaql, Kafiil, Freelancer, Nafezly) run on
every scheduler tick. LinkedIn and Wuzzuf keep their original 300-second
cadence even though the scheduler now ticks every 60 seconds: the launcher
records a durable per-platform timestamp and skips a legacy platform until
its interval has elapsed. The timestamp records the attempt, not success, so
a failing legacy scrape is retried on its normal cadence instead of being
hammered every minute.
"""
import asyncio
import time
from pathlib import Path

try:
    from .common import scraper_data_file
    from .direct_common import atomic_write_json, load_json
    from .freelancer_scraper import run as run_freelancer
    from .kafiil_scraper import run as run_kafiil
    from .linkedin_scraper import run as run_linkedin
    from .mostaql_scraper import run as run_mostaql
    from .nafezly_scraper import run as run_nafezly
    from .wuzzuf_scraper import run as run_wuzzuf
except ImportError:  # direct execution from scraper/scraper.py
    from common import scraper_data_file
    from direct_common import atomic_write_json, load_json
    from freelancer_scraper import run as run_freelancer
    from kafiil_scraper import run as run_kafiil
    from linkedin_scraper import run as run_linkedin
    from mostaql_scraper import run as run_mostaql
    from nafezly_scraper import run as run_nafezly
    from wuzzuf_scraper import run as run_wuzzuf


LEGACY_INTERVAL_SECONDS = 300.0
LAUNCHER_STATE_FILE = scraper_data_file("scraper_launcher_state.json")

# name, runner, minimum seconds between attempts (0 = every tick).
PLATFORMS = (
    ("linkedin", run_linkedin, LEGACY_INTERVAL_SECONDS),
    ("wuzzuf", run_wuzzuf, LEGACY_INTERVAL_SECONDS),
    ("mostaql", run_mostaql, 0),
    ("kafiil", run_kafiil, 0),
    ("freelancer", run_freelancer, 0),
    ("nafezly", run_nafezly, 0),
)


def _current_timestamp(now):
    if now is None:
        return time.time()
    return float(now() if callable(now) else now)


def _load_launcher_state(path):
    data = load_json(path, {})
    return data if isinstance(data, dict) else {}


def _due_platforms(state, current):
    due = []
    for name, runner, interval in PLATFORMS:
        if interval > 0:
            last = float(state.get(f"{name}_last_run_at") or 0.0)
            age = current - last
            if last and age < interval:
                print(
                    f"[Scraper] skipping {name}: last attempt "
                    f"{age:.0f}s ago (interval {interval:.0f}s)"
                )
                continue
        due.append((name, runner))
    return due


async def main(now=None, state_file=None):
    """Run one cycle and return each selected platform's result.

    ``now`` accepts a timestamp or a callable (tests use deterministic
    clocks). ``state_file`` overrides the launcher timestamp file.
    """
    current = _current_timestamp(now)
    state_path = Path(state_file or LAUNCHER_STATE_FILE)
    state = _load_launcher_state(state_path)

    selected = _due_platforms(state, current)
    results = await asyncio.gather(
        *(runner() for _name, runner in selected),
        return_exceptions=True,
    )

    # Record every selected attempt. The interval is a cadence, not a
    # success watermark: a failed legacy run is retried after its normal
    # interval rather than on every 60-second scheduler tick.
    for (name, _runner), result in zip(selected, results):
        state[f"{name}_last_run_at"] = current
        if not isinstance(result, Exception):
            state[f"{name}_last_success_at"] = current
    if selected:
        atomic_write_json(state_path, state)

    failures = [result for result in results if isinstance(result, Exception)]
    if failures:
        for failure in failures:
            print(f"[Scraper] platform run failed: {type(failure).__name__}: {failure}")
        raise RuntimeError(f"{len(failures)} platform scraper(s) failed")
    return list(results)


if __name__ == "__main__":
    asyncio.run(main())
