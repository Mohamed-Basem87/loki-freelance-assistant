"""Single composition root: configuration -> adapters -> application runtime.

All dependency construction happens here. Workers, sources, and services
receive their dependencies via constructor injection from this root rather
than constructing their own infrastructure.
"""
import asyncio
import os
import sys
from functools import partial
from pathlib import Path

from app.adapters.repositories.postgres import PostgresRepository
from app.adapters.state.json import JsonStateStore
from app.adapters.state.dedup import StateDedupStore
from app.services.state import state as _state_manager
from app.adapters.streams.redis_publisher import RedisJobStreamPublisher
import redis.asyncio as _redis
from app.adapters.http.aiohttp import AioHttpTransport
from app.wiring.dependencies import configure
from app.services.parser import get_parser_registry
from app.notification_guard.guard import NotificationGuard
from app.notification_guard.integration import NotificationGuardIntegration
from app.infra.url_shortener import UrlShortenerService
from app.infra.runtime_config import JOB_SOURCES, RUNTIME, RECOVERY, BASE_DIR
from app.infra.timeouts import (
    REDIS_SOCKET_TIMEOUT_SECONDS,
    SHUTDOWN_STEP_TIMEOUT_SECONDS,
)
from app.domain.categories.registry import enabled_categories
import importlib as _importlib
from app.adapters.sources.registry import register as register_source_factory
from app.adapters.sources.telegram import TelegramChannelJobSource
from app.adapters.sources.neonize import (
    NeonizeChannelJobSource,
    NeonizeEventSpool,
)
from app.adapters.sources.scraper_file import (
    FreelancerFileJobSource,
    KafiilFileJobSource,
    LinkedInFileJobSource,
    MostaqlFileJobSource,
    NafezlyFileJobSource,
    ScraperFileClient,
    UpworkFileJobSource,
    WuzzufFileJobSource,
)
from app.infra.config import (
    TARGET_CHANNELS,
    RTJOBS_CHANNEL_IDS,
    REQUIRED_CHANNEL_SOURCE_ROUTES,
    REQUIRED_ROUTED_SOURCES,
    get_api_id,
    get_api_hash,
    get_phone_number,
    get_neonize_all_channels,
    get_neonize_all_groups,
    get_neonize_channel_ids,
    get_neonize_group_ids,
    get_neonize_session_path,
    get_channel_source_routes,
    SESSION_NAME,
)


class Runtime:
    """Owns every resource the application needs. The single
    authoritative place the full dependency graph is held, making
    resource ownership explicit and lifecycle/shutdown deterministic."""

    def __init__(self, repository, state, dedup, stream_publisher,
                 parser_registry, guard=None,
                 http_transport=None,
                 shutdown_hooks=(), telegram_source=None,
                 neonize_source=None):
        self.repository = repository
        self.state = state
        self.dedup = dedup
        self.stream_publisher = stream_publisher
        self.parser_registry = parser_registry
        self.guard = guard
        self.http_transport = http_transport
        self.shutdown_hooks = tuple(shutdown_hooks)
        self.telegram_source = telegram_source
        self.neonize_source = neonize_source

    async def initialize_database(self):
        await self.repository.initialize()

    async def shutdown(self):
        """Deterministic resource cleanup. Run exactly once after all
        workers stop. Each resource is cleaned up exactly once, even
        if shutdown is called multiple times."""
        if self.http_transport is not None:
            try:
                await asyncio.wait_for(
                    self.http_transport.close(),
                    timeout=SHUTDOWN_STEP_TIMEOUT_SECONDS,
                )
            except Exception as exc:
                # Cleanup must never block the shutdown sequence. Surface the
                # failure so a resource leak is visible in the logs instead
                # of being swallowed.
                print(f"[SHUTDOWN] error closing http transport (continuing): {exc}", file=sys.stderr)
        if self.stream_publisher is not None:
            close = getattr(self.stream_publisher, "close", None)
            if close is not None:
                try:
                    result = close()
                    if asyncio.iscoroutine(result):
                        await asyncio.wait_for(result, timeout=SHUTDOWN_STEP_TIMEOUT_SECONDS)
                except Exception as exc:
                    print(f"[SHUTDOWN] error closing stream publisher (continuing): {exc}", file=sys.stderr)
        for hook in self.shutdown_hooks:
            try:
                result = hook()
                if asyncio.iscoroutine(result):
                    await asyncio.wait_for(result, timeout=SHUTDOWN_STEP_TIMEOUT_SECONDS)
            except Exception as exc:
                print(f"[SHUTDOWN] shutdown hook failed (continuing): {exc}", file=sys.stderr)


def _scraper_data_dir():
    configured = os.environ.get("SCRAPER_DATA_DIR", "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else BASE_DIR / path
    return BASE_DIR / "database" / "scraper"


def _resolve_scraper_file_path(configured_path, platform):
    """Resolve a file-source snapshot path consistently with the scraper.

    The baseline config paths are relative and live under
    ``database/scraper``. When ``SCRAPER_DATA_DIR`` relocates that directory,
    retarget those paths too so the adapter reads exactly where the scraper
    writes. Explicit absolute paths are always honored as-is.
    """
    default_dir = BASE_DIR / "database" / "scraper"
    data_dir = _scraper_data_dir()
    if not configured_path:
        return str(data_dir / f"{platform.lower()}_jobs.json")
    path = Path(configured_path)
    if path.is_absolute():
        return str(path)
    resolved = BASE_DIR / path
    if data_dir != default_dir:
        try:
            relative = resolved.relative_to(default_dir)
        except ValueError:
            pass
        else:
            resolved = data_dir / relative
    return str(resolved)


def compose():
    telegram_channels_enabled = "telegram" in RUNTIME.enabled_workers or any(
        cfg.enabled
        and cfg.id.lower() == "telegram_channels"
        and cfg.id in RUNTIME.enabled_workers
        for cfg in JOB_SOURCES
    )
    if telegram_channels_enabled:
        if not TARGET_CHANNELS:
            raise RuntimeError(
                "TARGET_CHANNEL_IDS must contain at least one channel when "
                "Telegram ingestion is enabled."
            )
        missing_rtjobs = RTJOBS_CHANNEL_IDS - TARGET_CHANNELS
        if missing_rtjobs:
            missing = ",".join(str(channel) for channel in sorted(missing_rtjobs))
            raise RuntimeError(
                "TARGET_CHANNEL_IDS must contain all 25 RTJobs channels; "
                f"missing RTJobs IDs: {missing}. Update the server .env "
                "before deploying."
            )
        configured_routes = get_channel_source_routes()
        numeric_routes = {
            int(chat_id): source_id
            for chat_id, source_id in configured_routes.items()
            if chat_id.lstrip("-").isdigit()
        }
        wrong_fixed_routes = {
            chat_id: source_id
            for chat_id, source_id in REQUIRED_CHANNEL_SOURCE_ROUTES.items()
            if configured_routes.get(chat_id) != source_id
        }
        missing_sources = sorted(
            source_id
            for source_id in REQUIRED_ROUTED_SOURCES
            if source_id not in configured_routes.values()
        )
        unrouted_targets = sorted(
            chat_id
            for chat_id in TARGET_CHANNELS - RTJOBS_CHANNEL_IDS
            if chat_id not in numeric_routes
        )
        routes_outside_targets = sorted(
            chat_id for chat_id in numeric_routes if chat_id not in TARGET_CHANNELS
        )
        rtjobs_routes = sorted(RTJOBS_CHANNEL_IDS & numeric_routes.keys())
        if (
            wrong_fixed_routes
            or missing_sources
            or unrouted_targets
            or routes_outside_targets
            or rtjobs_routes
        ):
            raise RuntimeError(
                "CHANNEL_SOURCE_ROUTES must route every non-RTJobs "
                "TARGET_CHANNEL_IDS entry, include a route for each of "
                f"{','.join(sorted(REQUIRED_ROUTED_SOURCES))}, retain the fixed "
                "Nafezly route, and must not contain RTJobs channels. "
                f"Wrong fixed routes: {wrong_fixed_routes or 'none'}; "
                f"missing sources: {missing_sources or 'none'}; "
                f"unrouted targets: {unrouted_targets or 'none'}; "
                f"routes outside targets: {routes_outside_targets or 'none'}; "
                f"RTJobs routes: {rtjobs_routes or 'none'}."
            )
        from app.services.job_detail_enrichment import validate_config
        validate_config()

    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        raise RuntimeError("Missing required environment variable: DATABASE_URL")
    repository = PostgresRepository(database_url)
    state = JsonStateStore(_state_manager)
    # Cross-source claims use the raw serialized backend so check-and-claim
    # stays atomic on the StateManager executor.
    dedup = StateDedupStore(_state_manager)
    parser_registry = get_parser_registry()

    if RUNTIME.rejection_reason_category_id and RUNTIME.rejection_reason_category_id not in {p.id for p in enabled_categories()}:
        raise ValueError(
            f"REJECTION_REASON_CATEGORY_ID references an unknown or disabled category: {RUNTIME.rejection_reason_category_id!r}"
        )

    # Build the shared HTTP transport used by outbound HTTP adapters.
    http_transport = AioHttpTransport()

    # URL shortener: reuses the same shared HTTP transport/connection pool
    # (see app.infra.url_shortener) rather than opening a second one.
    # Required-at-composition-time, not required-at-import-time -- see the
    # comment above RUNTIME.url_shortener_failure_mode's validation in
    # app/core/runtime_config.py for why domain/endpoint aren't validated there.
    if not RUNTIME.url_shortener_domain:
        raise RuntimeError("Missing required environment variable: URL_SHORTENER_DOMAIN")
    if not RUNTIME.url_shortener_endpoint:
        raise RuntimeError("Missing required environment variable: URL_SHORTENER_ENDPOINT")
    url_shortener_service = UrlShortenerService(
        transport=http_transport,
        domain=RUNTIME.url_shortener_domain,
        endpoint=RUNTIME.url_shortener_endpoint,
        failure_mode=RUNTIME.url_shortener_failure_mode,
    )

    # Build every enabled job source's collaborators here and register a
    # per-source factory (a closure over those collaborators) with the source
    # registry. The registry therefore remains a pure wiring table -- it
    # performs no dependency discovery, and the adapters never construct
    # infrastructure or read configuration themselves.
    



    def _telegram_channels_factory(**overrides):
        return TelegramChannelJobSource(
            client=overrides.pop("client", None),
            channels=tuple(overrides.pop("channels", None) or TARGET_CHANNELS),
            parser=overrides.pop("parser", None) or parser_registry,
            state_store=overrides.pop("state_store", None) or state,
            api_id=overrides.pop("api_id", get_api_id()),
            api_hash=overrides.pop("api_hash", get_api_hash()),
            phone_number=overrides.pop("phone_number", get_phone_number()),
            session_name=overrides.pop("session_name", SESSION_NAME),
            channel_routes=overrides.pop(
                "channel_routes", get_channel_source_routes()
            ),
            batch_limit=overrides.pop("batch_limit", None),
            max_recovery_messages=overrides.pop(
                "max_recovery_messages", RECOVERY.telegram_max_messages
            ),
            recovery_retry_base_seconds=overrides.pop(
                "recovery_retry_base_seconds",
                RECOVERY.telegram_retry_base_seconds,
            ),
            recovery_retry_cap_seconds=overrides.pop(
                "recovery_retry_cap_seconds", RECOVERY.telegram_retry_cap_seconds
            ),
        )

    def _scraper_file_factory(source_class, **overrides):
        file_path = overrides.pop("file_path", None)
        file_path = _resolve_scraper_file_path(file_path, source_class.platform)
        client = overrides.pop("client", None) or ScraperFileClient(
            file_path=file_path,
            platform=source_class.platform,
        )
        return source_class(client=client)

    for _cfg in JOB_SOURCES:
        if not _cfg.enabled:
            continue
        _adapter = _adapter_type(_cfg.adapter)
        if _adapter is NeonizeChannelJobSource:
            # Neonize is constructed once as a live session owner below;
            # it has no generic poll-mode source factory.
            continue
        if _adapter is TelegramChannelJobSource:
            register_source_factory(_cfg.id, _telegram_channels_factory)
        elif _adapter in (
            LinkedInFileJobSource,
            WuzzufFileJobSource,
            MostaqlFileJobSource,
            KafiilFileJobSource,
            FreelancerFileJobSource,
            NafezlyFileJobSource,
            UpworkFileJobSource,
        ):
            register_source_factory(
                _cfg.id, partial(_scraper_file_factory, _adapter)
            )
        else:
            raise RuntimeError(
                f"No composition wiring for job-source adapter {_cfg.adapter!r}"
            )

    # Canonical live Telegram production source (drives the 'telegram'
    # worker). Built only when that worker is enabled so a source-only
    # deployment never requires Telegram credentials.
    telegram_source = None
    if "telegram" in RUNTIME.enabled_workers:
        telegram_source = TelegramChannelJobSource(
            channels=tuple(TARGET_CHANNELS),
            parser=parser_registry,
            state_store=state,
            api_id=get_api_id(),
            api_hash=get_api_hash(),
            phone_number=get_phone_number(),
            session_name=SESSION_NAME,
            channel_routes=get_channel_source_routes(),
            max_recovery_messages=RECOVERY.telegram_max_messages,
            recovery_retry_base_seconds=RECOVERY.telegram_retry_base_seconds,
            recovery_retry_cap_seconds=RECOVERY.telegram_retry_cap_seconds,
            liveness_beat_interval_seconds=RUNTIME.heartbeat_interval_seconds,
        )

    # Canonical live WhatsApp source (drives the 'neonize' worker). Group
    # and Channel (newsletter) JIDs are operator-supplied because WhatsApp
    # identifiers are only known after the first QR login; the worker logs
    # every joined group and subscribed channel at connect time so they can
    # be copied into NEONIZE_GROUP_IDS / NEONIZE_CHANNEL_IDS. Refuse an
    # enabled-but-unconfigured worker instead of silently connecting and
    # ingesting nothing.
    neonize_source = None
    if "neonize" in RUNTIME.enabled_workers:
        neonize_groups = get_neonize_group_ids()
        neonize_all_groups = get_neonize_all_groups()
        neonize_channels = get_neonize_channel_ids()
        neonize_all_channels = get_neonize_all_channels()
        if not (
            neonize_groups
            or neonize_all_groups
            or neonize_channels
            or neonize_all_channels
        ):
            raise RuntimeError(
                "The 'neonize' worker is enabled but no WhatsApp chats are "
                "selected. Set NEONIZE_GROUP_IDS / NEONIZE_CHANNEL_IDS to "
                "the comma-separated JIDs logged by the first login, or set "
                "NEONIZE_ALL_GROUPS=true / NEONIZE_ALL_CHANNELS=true to "
                "ingest every joined group / subscribed channel."
            )
        from app.services.job_processor import (
            ClassificationPendingError,
            process_job,
        )

        neonize_source = NeonizeChannelJobSource(
            parser=parser_registry,
            channels=neonize_groups,
            all_groups=neonize_all_groups,
            newsletters=neonize_channels,
            all_newsletters=neonize_all_channels,
            session_path=get_neonize_session_path(),
            channel_routes=get_channel_source_routes(),
            process_job=process_job,
            error_handler=repository.log_error,
            pending_error_type=ClassificationPendingError,
            event_spool=NeonizeEventSpool(
                f"{get_neonize_session_path()}.pending.sqlite3"
            ),
            liveness_beat_interval_seconds=RUNTIME.heartbeat_interval_seconds,
        )

    # Guard stays in this node: it durably decides notify/do_not_notify
    # per job. Everything downstream of that decision (fan-out,
    # rendering, delivery) moved to a separate service that consumes
    # the Redis stream published below.
    guard = NotificationGuard(repository=repository)
    guard_integration = NotificationGuardIntegration(guard, repository=repository)

    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        raise RuntimeError("Missing required environment variable: REDIS_URL")
    redis_client = _redis.from_url(
        redis_url,
        socket_connect_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
        socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
    )
    stream_publisher = RedisJobStreamPublisher(
        redis_client,
        stream=os.getenv("JOB_STREAM_NAME", "jobs:notify"),
    )

    # Bind all dependencies into the proxy layer for legacy callers.
    configure(
        persistence=repository,
        state_store=state,
        dedup_store=dedup,
        parser_registry=parser_registry,
        notification_resolver=guard_integration.resolve_category,
        guard_allow_fn=guard_integration.allow,
        stream_publisher_service=stream_publisher,
        url_shortener_service=url_shortener_service,
    )

    def _shutdown_state():
        from app.services.state import state as _state_manager
        _state_manager.shutdown()

    def _shutdown_db_engine():
        # dispose() no-ops when the repository was quarantined (a stuck
        # worker thread may still hold a pooled connection) -- see
        # PostgresRepository.dispose().
        repository.dispose()

    def _shutdown_llm_clients():
        from app.llm import gemini, groq
        from app.notification_guard import decision, groq as guard_groq
        for close_clients in (
            gemini.close_clients,
            groq.close_clients,
            decision.close_clients,
            guard_groq.close_clients,
        ):
            close_clients()

    return Runtime(
        repository, state, dedup, stream_publisher,
        parser_registry, guard,
        http_transport=http_transport,
        shutdown_hooks=(_shutdown_db_engine, _shutdown_state, _shutdown_llm_clients),
        telegram_source=telegram_source,
        neonize_source=neonize_source,
    )

def _adapter_type(adapter_path):
    module_name, sep, attr = adapter_path.partition(":")
    if not sep:
        raise ValueError(
            f"Invalid source adapter path: {adapter_path!r}; "
            "expected module:Class"
        )
    return getattr(_importlib.import_module(module_name), attr)
