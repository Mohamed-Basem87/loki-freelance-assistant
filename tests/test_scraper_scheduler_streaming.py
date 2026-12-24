"""Regression tests for bounded streaming scraper logs and platform filtering."""

import asyncio
import json
import os
import subprocess
import tracemalloc

import pytest

import app.wiring.scraper_scheduler as scheduler_module
import scraper.scraper as launcher
from app.wiring.scraper_scheduler import _run_scraper_once, scraper_scheduler_factory


def test_streaming_high_volume_output_stays_bounded_and_keeps_signals(tmp_path, capsys):
    """A chatty child must not pin its whole stdout in the app's memory.

    The old communicate() implementation buffered every byte until exit;
    streaming in chunks with bounded deques keeps both captured logs and
    parent allocations small while still surfacing per-platform signals.
    """
    script = tmp_path / "scraper.py"
    script.write_text(
        "import sys\n"
        'print("[DirectScraper:First] cycle_end new=7", flush=True)\n'
        "line = 'Fetched (200) ' + 'x' * 180 + '\\n'\n"
        "for _ in range(6000):\n"
        "    sys.stdout.write(line)\n"
        'print("[DirectScraper:Last] cycle_end new=3", flush=True)\n',
        encoding="utf-8",
    )

    tracemalloc.start()
    try:
        code = asyncio.run(_run_scraper_once(script, tmp_path))
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    out = capsys.readouterr().out
    assert code == 0
    assert "lines=6002 signals=2" in out
    assert "DirectScraper:First" in out
    assert "DirectScraper:Last" in out
    # ~1.2 MB emitted by the child; the parent keeps only <= 60 signal +
    # <= 15 context lines, each capped at 2000 chars.
    assert len(out) < 160_000
    assert peak < 8 * 1024 * 1024


def test_streaming_unterminated_giant_line_is_bounded(tmp_path, capsys):
    """A child printing megabytes without a newline cannot exhaust memory."""
    script = tmp_path / "scraper.py"
    script.write_text(
        "import sys\n"
        "sys.stdout.write('no-newline ' + 'y' * (2 * 1024 * 1024))\n"
        "sys.stdout.flush()\n",
        encoding="utf-8",
    )

    code = asyncio.run(_run_scraper_once(script, tmp_path))

    out = capsys.readouterr().out
    assert code == 0
    assert "...[truncated]" in out
    assert len(out) < 10_000


def _hung_child(tmp_path, pid_file):
    return (
        "import os, pathlib, time\n"
        f"pathlib.Path({str(pid_file)!r}).write_text(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )


def _pid_alive(pid):
    """Check liveness with stdlib only (psutil is not a project dependency)."""
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True, text=True, check=False,
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def test_timeout_kills_child_and_drains_tasks(tmp_path):
    pid_file = tmp_path / "child.pid"
    script = tmp_path / "scraper.py"
    script.write_text(_hung_child(tmp_path, pid_file), encoding="utf-8")

    async def scenario():
        with pytest.raises(TimeoutError):
            await _run_scraper_once(script, tmp_path, timeout=0.7)
        # The drain task must have been cancelled and awaited, not orphaned.
        leftovers = [
            task for task in asyncio.all_tasks() if task is not asyncio.current_task()
        ]
        assert not leftovers
        assert not _pid_alive(int(pid_file.read_text()))

    asyncio.run(scenario())


def test_cancellation_kills_child_and_drains_tasks(tmp_path):
    pid_file = tmp_path / "child.pid"
    script = tmp_path / "scraper.py"
    script.write_text(_hung_child(tmp_path, pid_file), encoding="utf-8")

    async def scenario():
        task = asyncio.create_task(_run_scraper_once(script, tmp_path, timeout=60))
        for _ in range(200):
            if pid_file.exists():
                break
            await asyncio.sleep(0.01)
        assert pid_file.exists()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        leftovers = [
            t for t in asyncio.all_tasks() if t is not asyncio.current_task()
        ]
        assert not leftovers
        assert not _pid_alive(int(pid_file.read_text()))

    asyncio.run(scenario())


def test_platforms_from_argv_filters_known_ids():
    assert launcher._platforms_from_argv([]) is None
    assert launcher._platforms_from_argv(["--platforms", "mostaql, KAFIIL"]) == {
        "mostaql",
        "kafiil",
    }
    assert launcher._platforms_from_argv(["--platforms=upwork,unknown"]) == {"upwork"}
    assert launcher._platforms_from_argv(["--platforms=unknown"]) is None


def test_due_platforms_and_main_respect_enabled_subset(monkeypatch, tmp_path):
    invoked = []

    def make_runner(name):
        async def runner():
            invoked.append(name)
            return {"platform": name}

        return runner

    platforms = tuple(
        (name, make_runner(name), 0)
        for name in ("mostaql", "kafiil", "upwork", "freelancer")
    )
    monkeypatch.setattr(launcher, "PLATFORMS", platforms)
    state_file = tmp_path / "launcher.json"

    results = asyncio.run(
        launcher.main(
            now=1000.0, state_file=state_file, platforms={"kafiil", "unknown"}
        )
    )

    assert invoked == ["kafiil"]
    assert results == [{"platform": "kafiil"}]
    state = json.loads(state_file.read_text(encoding="utf-8"))
    assert "kafiil_last_run_at" in state
    assert "mostaql_last_run_at" not in state


def test_scheduler_forwards_enabled_platforms(monkeypatch, tmp_path):
    captured = []

    async def fake_run(script_path, workdir, timeout=600, platforms=None):
        captured.append(platforms)
        return 0

    async def fake_idle(seconds, worker_id, state=None, cadence=None):
        raise asyncio.CancelledError

    monkeypatch.setattr(scheduler_module, "_run_scraper_once", fake_run)
    monkeypatch.setattr(scheduler_module, "sleep_with_beats", fake_idle)

    loop = scraper_scheduler_factory(
        script_path=tmp_path / "scraper.py",
        workdir=tmp_path,
        interval=60,
        enabled_platforms=["kafiil", "mostaql"],
    )

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(loop())

    assert captured == [["kafiil", "mostaql"]]
