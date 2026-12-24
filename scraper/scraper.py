"""Run every independent job scraper in one bounded cycle.

Each platform owns its own module, snapshot, and durable state. This
launcher only schedules them; a failure on one platform is reported without
stopping the others.

Every platform is attempted on every 60-second scheduler tick, so there is
one unified cadence instead of a 60s/300s split. Politeness is enforced per
origin rather than by a hardcoded interval:

* Mostaql, Kafiil, Nafezly, and Freelancer use the shared direct-scraper engine,
  with bounded requests, pacing, and durable origin pauses;
* Upwork has a separate bounded page/detail flow and reports blocked
  discovery to the launcher;
* LinkedIn, Wuzzuf, and Upwork discovery blocks use a persisted launcher
  cooldown (5 minutes, doubling per consecutive hit, capped at 40 minutes).
  A clean run clears it, and a restart preserves the active cooldown.
"""
import asyncio
import sys
import time
from pathlib import Path

try:
    from .common import clear_rate_limit, pop_rate_limit, scraper_data_file
    from .direct_common import load_json, write_json_if_changed
    from .freelancer_scraper import run as run_freelancer
    from .kafiil_scraper import run as run_kafiil
    from .linkedin_scraper import run as run_linkedin
    from .mostaql_scraper import run as run_mostaql
    from .nafezly_scraper import run as run_nafezly
    from .upwork_scraper import run as run_upwork
    from .wuzzuf_scraper import run as run_wuzzuf
except ImportError:  # direct execution from scraper/scraper.py
    from common import clear_rate_limit, pop_rate_limit, scraper_data_file
    from direct_common import load_json, write_json_if_changed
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
# Direct marketplaces and the legacy pair all run every tick; the interval
# slot remains supported for tests/overrides but is not used as a cadence.
PLATFORMS = (
    ("linkedin", run_linkedin, 0),
    ("wuzzuf", run_wuzzuf, 0),
    ("mostaql", run_mostaql, 0),
    ("kafiil", run_kafiil, 0),
    ("nafezly", run_nafezly, 0),
    ("upwork", run_upwork, 0),
    ("freelancer", run_freelancer, 0),
)


def _current_timestamp(now):
    if now is None:
        return time.time()
    return float(now() if callable(now) else now)


def _load_launcher_state(path):
    data = load_json(path, {})
    return data if isinstance(data, dict) else {}


def _due_platforms(state, current, platforms=None):
    allowed = None if platforms is None else set(platforms)
    due = []
    for name, runner, interval in PLATFORMS:
        if allowed is not None and name not in allowed:
            continue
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


async def main(now=None, state_file=None, platforms=None):
    """Run one cycle and return each selected platform's result.

    ``now`` accepts a timestamp or a callable (tests use deterministic
    clocks). ``state_file`` overrides the launcher timestamp file.
    ``platforms`` optionally restricts the launcher to the enabled file-source
    platform IDs; None (the default) preserves all configured PLATFORMS.
    """
    current = _current_timestamp(now)
    state_path = Path(state_file or LAUNCHER_STATE_FILE)
    state = _load_launcher_state(state_path)

    selected = _due_platforms(state, current, platforms=platforms)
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
        write_json_if_changed(state_path, state)

    failures = [result for result in results if isinstance(result, Exception)]
    if failures:
        for failure in failures:
            print(f"[Scraper] platform run failed: {type(failure).__name__}: {failure}")
        raise RuntimeError(f"{len(failures)} platform scraper(s) failed")
    return list(results)


def _platforms_from_argv(argv=None):
    """Parse an optional --platforms id1,id2 CLI override.

    Returns None when the flag is absent (or contains no known platform IDs)
    so the default enabled set is unchanged. Unknown IDs are ignored rather
    than failing a scrape cycle.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    known = {name for name, _runner, _interval in PLATFORMS}
    for index, arg in enumerate(args):
        raw = None
        if arg == "--platforms" and index + 1 < len(args):
            raw = args[index + 1]
        elif arg.startswith("--platforms="):
            raw = arg.partition("=")[2]
        if raw is not None:
            names = {
                name.strip().lower()
                for name in raw.split(",")
                if name.strip().lower() in known
            }
            return names or None
    return None


if __name__ == "__main__":
    asyncio.run(main(platforms=_platforms_from_argv()))
