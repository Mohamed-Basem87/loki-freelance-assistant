"""Regression tests for external-backend hang containment.

An offline Redis peer leaves established TCP sockets that black-hole writes
instead of raising. Ingestion must not hang on such a socket: Redis client
calls get socket-level ceilings, the publish choke point is bounded and
propagates the timeout so the row stays Pending, and process shutdown is
bounded so PID 1 cannot pin the container and block a Docker restart.
"""
import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

import app.services.job_processor as jp
import app.wiring.composition as composition
import app.wiring.workers as workers
from app.infra.timeouts import (
    REDIS_PUBLISH_TIMEOUT_SECONDS,
    REDIS_SOCKET_TIMEOUT_SECONDS,
)
from app.wiring.workers import WorkerRegistry
from tests.test_redis_publish_replay import _DurableRepo, _dto_row


def test_composition_bounds_redis_socket_timeouts(monkeypatch):
    calls = []

    def fake_from_url(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace()

    monkeypatch.setattr(composition, "PostgresRepository", lambda url: SimpleNamespace())
    # Keep compose() from rebinding the process-global dependency proxies.
    monkeypatch.setattr(composition, "configure", lambda **kw: None)
    monkeypatch.setattr(
        composition,
        "RUNTIME",
        replace(
            composition.RUNTIME,
            enabled_workers=(),
            url_shortener_domain="http://test-shortener.invalid",
            url_shortener_endpoint="/shorten",
        ),
    )
    monkeypatch.setattr(composition._redis, "from_url", fake_from_url)
    monkeypatch.setenv("DATABASE_URL", "postgresql://fake:fake@localhost:5432/fake")
    monkeypatch.setenv("REDIS_URL", "redis://fake-host:6379/0")

    composition.compose()

    assert len(calls) == 1
    url, kwargs = calls[0]
    assert url == "redis://fake-host:6379/0"
    assert kwargs["socket_connect_timeout"] == REDIS_SOCKET_TIMEOUT_SECONDS
    assert kwargs["socket_timeout"] == REDIS_SOCKET_TIMEOUT_SECONDS
    assert 0 < REDIS_SOCKET_TIMEOUT_SECONDS <= 10


def test_publish_timeout_propagates_and_leaves_row_pending(monkeypatch):
    class _HangingPublisher:
        async def publish(self, event):
            await asyncio.Event().wait()

    durable = _dto_row("hang-1")
    repo = _DurableRepo(durable)
    monkeypatch.setattr(jp, "logger", repo)
    monkeypatch.setattr(jp, "stream_publisher", _HangingPublisher())
    monkeypatch.setattr(jp, "REDIS_PUBLISH_TIMEOUT_SECONDS", 0.05)

    with pytest.raises(TimeoutError, match="Redis stream publish timed out"):
        asyncio.run(jp._publish_and_mark_complete("hang-1", dict(durable)))

    assert repo.updates == []
    assert durable["Notification Status"] == "Pending"


def test_worker_shutdown_hooks_do_not_hang_on_a_stuck_cleanup(monkeypatch):
    monkeypatch.setattr(workers, "SHUTDOWN_STEP_TIMEOUT_SECONDS", 0.05)
    ran = []

    async def stuck():
        await asyncio.Event().wait()

    def quick():
        ran.append("quick")

    registry = WorkerRegistry()
    registry.register_shutdown(stuck)
    registry.register_shutdown(quick)

    async def scenario():
        await asyncio.wait_for(registry._run_shutdown_hooks(), timeout=2.0)

    asyncio.run(scenario())
    assert ran == ["quick"]


def test_runtime_shutdown_does_not_hang_on_a_stuck_hook(monkeypatch):
    monkeypatch.setattr(composition, "SHUTDOWN_STEP_TIMEOUT_SECONDS", 0.05)

    async def stuck():
        await asyncio.Event().wait()

    runtime = composition.Runtime(
        repository=SimpleNamespace(),
        state=SimpleNamespace(),
        dedup=SimpleNamespace(),
        stream_publisher=SimpleNamespace(close=stuck),
        parser_registry=SimpleNamespace(),
    )

    async def scenario():
        await asyncio.wait_for(runtime.shutdown(), timeout=2.0)

    asyncio.run(scenario())
