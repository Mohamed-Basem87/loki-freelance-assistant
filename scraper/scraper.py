"""Run every independent job scraper in one bounded cycle.

Each platform owns its own module, snapshot, and durable state. This
launcher only schedules them; a failure on one platform is reported without
stopping the others.

Launcher ticks every 60 seconds. Most direct scrapers are attempted on every
tick; Freelancer (360s) and Upwork (120s) are cadence-gated because their
snapshots feed the expensive LLM/notification-guard stages, whose shared
budget is ~400 guard calls/day. Politeness is still enforced per origin:

* Mostaql, Kafiil, Nafezly, and Freelancer use the shared direct-scraper engine,
  with bounded requests, pacing, and durable origin pauses;
* Upwork runs its own guest-search/detail pipeline with per-run budgets and a
  detail-fetch block cooldown;
* LinkedIn and Wuzzuf discovery blocks use a persisted launcher
  cooldown (5 minutes, doubling per consecutive hit, capped at 40 minutes).
  A clean run clears it, and a restart preserves the active cooldown.
"""
import asyncio
import time
from pathlib import Path

try:
    from .common import clear_rate_limit, pop_rate_limit, scraper_data_file
    from .direct_common import atomic_write_json, load_json
    from .freelancer_scraper import run as run_freelancer
    from .kafiil_scraper import run as run_kafiil
    from .linkedin_scraper import run as run_linkedin
    from .mostaql_scraper import run as run_mostaql
    from .nafezly_scraper import run as run_nafezly
    from .upwork_scraper import run as run_upwork
    from .wuzzuf_scraper import run as run_wuzzuf
except ImportError:  # direct execution from scraper/scraper.py
    from common import clear_rate_limit, pop_rate_limit, scraper_data_file
    from direct_common import atomic_write_json, load_json
    from freelancer_scraper import run as run_freelancer
    from kafiil_scraper import run as run_kafiil
    from linkedin_scraper import run as run_linkedin
    from mostaql_scraper import run as run_mostaql
    from nafezly_scraper import run as run_nafezly
    from upwork_scraper import run as run_upwork
    from wuzzuf_scraper import run as run_wuzzuf


# Cooldown for an origin that returned 429/403. The first hit pauses for the
# old 5-minute LinkedIn cadence; each consecutive hit doubles it, capped at
# 40 minutes. A clean run resets the streak, so a temporarily throttled
# origin recovers to the unified 60-second cadence automatically.
RATE_LIMIT_COOLDOWN_BASE_SECONDS = 300.0
RATE_LIMIT_COOLDOWN_CAP_SECONDS = 2400.0
LAUNCHER_STATE_FILE = scraper_data_file("scraper_launcher_state.json")

# name, runner, optional minimum seconds between attempts (0 = every tick).
# The scheduler ticks every 60s, so intervals must be multiples of 60s.
#
# Freelancer and Upwork are cadence-throttled instead of running every tick:
# both feed expensive downstream stages (LLM arbitration + notification
# guard), and the guard budget is ~400 calls/day for the whole deployment.
# Their scrapers emit one discovery card per poll, so the interval is the
# volume knob while still keeping the emitted job fresh:
#   * Freelancer 360s x 1 card -> at most 240 raw jobs/day (~65 guard calls)
#   * Upwork     120s x 1 card -> at most 720 raw jobs/day (~238 guard calls), and
#     the card is ranked by its own posted age with a 10-minute ceiling
#     (UPWORK_MAX_AGE_MINUTES), so stale postings never reach the snapshot.
PLATFORMS = (
    ("linkedin", run_linkedin, 0),
    ("wuzzuf", run_wuzzuf, 0),
    ("mostaql", run_mostaql, 0),
    ("kafiil", run_kafiil, 0),
    ("nafezly", run_nafezly, 0),
    ("freelancer", run_freelancer, 360),
    ("upwork", run_upwork, 120),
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
        cooldown_until = float(state.get(f"{name}_cooldown_until") or 0.0)
        if cooldown_until > current:
            reason = state.get(f"{name}_cooldown_reason") or "rate limited"
            print(
                f"[Scraper] skipping {name}: cooling down for "
                f"{cooldown_until - current:.0f}s more ({reason})"
            )
            continue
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


def _cooldown_seconds(streak, retry_after):
    base = min(
        RATE_LIMIT_COOLDOWN_CAP_SECONDS,
        RATE_LIMIT_COOLDOWN_BASE_SECONDS * (2 ** max(0, streak - 1)),
    )
    try:
        honored = float(retry_after or 0.0)
    except (TypeError, ValueError):
        honored = 0.0
    return max(base, min(honored, RATE_LIMIT_COOLDOWN_CAP_SECONDS))


def _apply_cooldown(state, name, current, signal):
    streak = int(state.get(f"{name}_rate_limit_streak") or 0) + 1
    delay = _cooldown_seconds(streak, signal.get("retry_after"))
    reason = str(signal.get("reason") or "rate limited")
    state[f"{name}_cooldown_until"] = current + delay
    state[f"{name}_cooldown_reason"] = reason
    state[f"{name}_rate_limit_streak"] = streak
    print(
        f"[Scraper] {name} cooling down for {delay:.0f}s "
        f"after {reason} (streak {streak})"
    )


def _clear_cooldown(state, name):
    state[f"{name}_cooldown_until"] = 0.0
    state[f"{name}_cooldown_reason"] = ""
    state[f"{name}_rate_limit_streak"] = 0


def _result_rate_limit(result, current):
    """Extract a rate-limit signal from a direct scraper result, if any."""
    if not isinstance(result, dict):
        return None
    blocked_until = float(result.get("blocked_until") or 0.0)
    if blocked_until <= current:
        return None
    return {
        "retry_after": blocked_until - current,
        "reason": result.get("request_error") or "origin blocked",
    }


async def main(now=None, state_file=None):
    """Run one cycle and return each selected platform's result.

    ``now`` accepts a timestamp or a callable (tests use deterministic
    clocks). ``state_file`` overrides the launcher timestamp file.
    """
    current = _current_timestamp(now)
    state_path = Path(state_file or LAUNCHER_STATE_FILE)
    state = _load_launcher_state(state_path)

    selected = _due_platforms(state, current)
    # Drop any stale in-process signal so this run's result is the only one
    # that can move the cooldown.
    for name, _runner in selected:
        clear_rate_limit(name)
    results = await asyncio.gather(
        *(runner() for _name, runner in selected),
        return_exceptions=True,
    )

    # Record every selected attempt. A rate-limit/refusal turns into a
    # durable cooldown instead of being retried on the very next tick.
    for (name, _runner), result in zip(selected, results):
        state[f"{name}_last_run_at"] = current
        signal = None
        if not isinstance(result, Exception):
            signal = _result_rate_limit(result, current)

        legacy_signal = pop_rate_limit(name)
        if legacy_signal is not None:
            signal = legacy_signal

        if signal is not None:
            _apply_cooldown(state, name, current, signal)
        elif not isinstance(result, Exception):
            state[f"{name}_last_success_at"] = current
            _clear_cooldown(state, name)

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
