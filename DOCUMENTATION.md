# Loki Freelance Assistant

> Technical architecture and operations guide for the current two-node
> implementation of Loki: the Python ingestion/classification/guard node
> in this repository, plus a separate Node.js notification/delivery
> service.

Loki is a resilient freelance-job aggregation, classification, and
notification-guard system. It collects opportunities from multiple
sources, converts them into a common job model, deduplicates them,
classifies them against registered categories, arbitrates ambiguous cases
when required, applies the Notification Guard, and publishes durable
events to a Redis stream for a separate service to fan out and deliver.

Within **this repository**, the system is intentionally designed as a
**single-process `asyncio` application** with Postgres persistence, JSON
state, bounded workers, and durable recovery mechanisms. Notification
delivery itself is deliberately **not** part of this process any more.

------------------------------------------------------------------------

## Table of Contents

1.  [System Overview](#1-system-overview)
2.  [Runtime Architecture](#2-runtime-architecture)
3.  [Data Flow](#3-data-flow)
4.  [Source Ingestion](#4-source-ingestion)
5.  [Telegram Ingestion and Recovery](#5-telegram-ingestion-and-recovery)
6.  [Marketplace Scraping Architecture](#6-marketplace-scraping-architecture)
7.  [Marketplace Scraper Pipeline](#7-marketplace-scraper-pipeline)
8.  [Parsing, Normalization, and Identity](#8-parsing-normalization-and-identity)
9.  [Classification Architecture](#9-classification-architecture)
10. [LLM Subsystem](#10-llm-subsystem)
11. [Notification Guard](#11-notification-guard)
12. [Job Processing Pipeline](#12-job-processing-pipeline)
13. [Users, Categories, and Subscriptions](#13-users-categories-and-subscriptions)
14. [Notification Routing and Delivery](#14-notification-routing-and-delivery)
15. [Persistence](#15-persistence)
16. [Concurrency, Leases, and Race Prevention](#16-concurrency-leases-and-race-prevention)
17. [Failure and Recovery Model](#17-failure-and-recovery-model)
18. [Health, Observability, and Deployment](#18-health-observability-and-deployment)
19. [Testing](#19-testing)
20. [Adding and Maintaining Categories](#20-adding-and-maintaining-categories)
21. [Design Decisions and Known Boundaries](#21-design-decisions-and-known-boundaries)

------------------------------------------------------------------------

# 1. System Overview

Loki is split across **two cooperating nodes**:

1.  **Node 1 — this repository (Python).** Ingests and evaluates
    freelance opportunities, then publishes guard-approved jobs to a
    Redis stream as a durable hand-off.
2.  **Node 2 — a separate Node.js service.** Owns the user-facing
    Telegram bot, subscriptions, fan-out, rendering, and delivery.

``` text
+----------------------------------------------+
| Node 1 - this repository (Python)            |
|                                              |
|  Sources -> pipeline -> classification       |
|                |          |                  |
|                |          v                  |
|                |     LLM arbitration         |
|                |          |                  |
|                |          v                  |
|                |     Notification Guard      |
|                |       /        \            |
|                |   notify    do_not_notify   |
|                |      |            |         |
|                |      v            v         |
|                |  Postgres +    Suppressed   |
|                |  XADD jobs:notify           |
+----------------|------------------------------+
                 | Redis Stream (at-least-once)
                 v
+----------------------------------------------+
| Node 2 - separate service (Node.js)          |
|  consume -> route -> render -> deliver       |
|  own user / subscription / notification DB   |
+----------------------------------------------+
```

The key architectural property is unchanged from the earlier single-node
design: **sources are isolated from downstream processing**. A source only
needs to produce a normalized job candidate; the same processing pipeline
is reused regardless of where the job originated. What changed is where
that pipeline *ends*: at a durable Postgres state plus a Redis publish,
rather than at a Telegram send.

### Core principle

``` text
Sources
   |
   v
Common job model
   |
   v
One processing pipeline
   |
   v
One durable decision
   |
   v
One durable stream event
   |
   v
(Many notification destinations, in Node 2)
```

The central application boundary remains:

``` text
app.services.job_processor.process_job()
```

and the point at which a job leaves this node is:

``` text
app.services.job_processor._publish_and_mark_complete()
```

------------------------------------------------------------------------

# 2. Runtime Architecture

Loki runs as one Python process with several long-lived asynchronous
activities.

``` text
Application startup (app.bot.run)
      |
      +--------------> Startup steps
      |                  initialize_database (migrations)
      |                  state.load()
      |
      +--------------> Telegram worker ---------+
      |                (TelegramChannelWorker)  |
      |                                          |
      +--------------> Scraper file-source workers+
      |                (mostaql/kafiil/nafezly/  |
      |                 upwork/linkedin/wuzzuf)  |
      |                                          |
      +--------------> Scraper scheduler -------+  (only when a
      |                                          |   scraper_file source
      |                                          |   is enabled)
      +--------------> Classification retry ----+
      |                                          |
      +--------------> Notification retry ------+
      |                                          v
      |                                   Shared Job Pipeline
      |                                          |
      |                       +------------------+------------------+
      |                       v                                     v
      |                    Postgres                           JSON state
      |                       ^                                     ^
      |                       |                                     |
      |            retry workers / pipeline              source watermarks
      |
      +--------------> Heartbeat worker ------------> heartbeat file
                                                          |
                                              Healthcheck subprocess
```

All workers are registered in `app.wiring.workers.WorkerRegistry`, which
runs them under an `asyncio.TaskGroup` (structured concurrency). If any
worker raises, its siblings are cancelled and the whole process shuts
down in a controlled way rather than leaving orphaned tasks. Registered
shutdown hooks run exactly once.

## Main runtime responsibilities

  -----------------------------------------------------------------------
  Component                           Responsibility
  ----------------------------------- -----------------------------------
  Telegram worker                     Live Telegram ingestion, startup
                                      recovery, bounded reconnect

  Source workers                      Generic poll loop per enabled
  (mostaql/kafiil/nafezly/upwork/     `JobSource`; parse -> `process_job()`
  linkedin/wuzzuf)                    (one independent source each)

  Scraper scheduler                   Runs the in-image scraper launcher
                                      as a subprocess and keeps every
                                      platform JSON snapshot fresh

  Classification retry worker         Retries durably `Pending`
                                      classifications

  Notification retry worker           Re-drives jobs left before
                                      `Complete`/`Suppressed`

  Heartbeat worker                    Serializes per-worker liveness to
                                      the heartbeat file

  Postgres repository                 Durable jobs/guard/audit storage

  State manager                       Durable source watermarks and
                                      source-specific dedup state

  Healthcheck subprocess              Detects dead/stale workers and
                                      quarantine, plus Postgres/Redis
  -----------------------------------------------------------------------

> Note: `user_notifications` may still appear in the legacy
> `ENABLED_WORKERS` list, but no such worker is registered here any more -
> subscriber delivery moved to Node 2. The `heartbeat` worker is always
> registered.

------------------------------------------------------------------------

# 3. Data Flow

## 3.1 Complete job lifecycle (this node)

``` text
Source
  |
  v
Parser / normalizer
  |
  v
Job processor
  |
  v
Postgres identity / dedup check
  |
  +-------------- Duplicate --------------> Stop
  |
  v New job
Create durable job row (original URL)
  |
  v
Classification
  |
  +-------------- Confident --------------+
  |                                       |
  +-------------- Ambiguous --> LLM ------+
                                          v
                                  Notification Guard
                                     /          \
                                 notify     do_not_notify
                                    |             |
                                    v             v
                            URL shorten +     Suppressed
                            XADD jobs:notify
                                    |
                                    v
                            mark Notification Status
                                = "Complete"
                                    |
                                    v
                            (Node 2 fan-out/delivery)

Duplicate jobs return without entering the downstream pipeline.
```

## 3.2 State ownership

``` text
Job facts
(classification, guard decision, notification status)
          |
          v
     Postgres
          |
    +-----+---------------+
    v                     v
Job recovery      Guard/decision recovery
(classification   (durable notify /
 retry)            do_not_notify)

Telegram watermarks
Per-platform scraper cursors
Cross-source identity claims
          |
          v
Persistent JSON state
          |
          v
Source recovery
```

Postgres is the source of truth for durable job and guard state. JSON
state is used for source-specific progress that does not belong in the
job database.

------------------------------------------------------------------------

# 4. Source Ingestion

Loki currently supports three ingestion paths: Telegram, six independent
marketplace scrapers, and WhatsApp via Neonize.

``` text
Telegram channels
      |
      v
Telegram adapter
      |
      +---------------------+
      |                     |
      v                     |
Common job model <----------+
      ^                     |
      |                     |
Direct marketplace sources |
(Mostaql/Kafiil/Nafezly/   |
 Upwork)                   |
      |                     |
      v                     |
In-container scraper       |
(shared engine / Upwork)   |
-> per-site JSON snapshot  |
      |                     |
      v                     |
Per-site file adapter -----+

LinkedIn / Wuzzuf
      |
      v
In-container scraper -> JSON snapshot
      |
      v
Scraper file adapter
      |
      +--------------> Common job model
                              |
                              v
                        process_job()
```

The source boundary isolates transport and source-specific quirks from
classification and notification logic.

### Source characteristics

-   **Telegram:** event-driven live ingestion plus durable startup
    recovery.
-   **Marketplace scrapers (Mostaql, Kafiil, Nafezly, Upwork, LinkedIn,
    Wuzzuf):** each active platform has its own scraper module, settings,
    snapshot, and `JobSource` adapter. Freelancer remains configured but
    disabled. Mostaql/Kafiil/Nafezly share the direct-scraper engine; Upwork
    has a separate bounded search/detail flow; LinkedIn and Wuzzuf retain
    their legacy extractors. One platform's failure does not stop another.
    The in-container scrapers produce curated JSON snapshots. File-backed
    adapters poll at their configured intervals; the scraper launcher runs
    every 60 seconds in the current configuration. LinkedIn/Wuzzuf 429/403
    responses and blocked Upwork discovery trigger a persisted launcher
    cooldown (5 minutes, doubling per consecutive hit, capped at 40 minutes)
    instead of a hardcoded 300-second gate.
-   **WhatsApp groups/chats (Neonize):** a dedicated live worker
    (`NeonizeChannelWorker`) driving the Neonize SDK: QR login on first
    run, joined-group discovery logged at connect time, bounded reconnect
    backoff, and per-worker liveness. `MessageEv` and `HistorySyncEv` batches
    use the same parser and pipeline; history batches are ordered by message
    timestamp and staged in `sessions/neonize.db.pending.sqlite3` before
    processing begins. Per-chat locking preserves order. Failed normalized
    messages retry up to three times per callback and every 30 seconds from
    the durable queue; the queue is also exposed through `backfill()` and
    `mark_seen()`. As with Telegram's first-run seed, the initial
    `INITIAL_BOOTSTRAP` history is not replayed as new jobs; later history
    batches go through normal processing. The spool retains normalized
    message text only until the
    pipeline accepts it; protect the mounted session directory accordingly.
    QR payload bytes are never written to logs. Each job's
    stable WhatsApp chat/group JID is used as `identity_source` for internal
    identity. Telegram and Neonize jobs use `CHANNEL_SOURCE_ROUTES` to map
    each chat to a configured source ID. The known Telegram mappings are
    not hardcoded; add every Telegram ID, WhatsApp JID, or future channel as
    `chat_id=source_id` entries in `.env`. Unmapped chats use the generic
    `whatsapp_telegram_channels` source ID.
-   **RTJobs sector channels (Telegram):** 25 aggregator channels post
    link cards that mix LinkedIn, Wuzzuf, Indeed, Naukrigulf and other
    origins. These channels are deliberately NOT listed in
    `CHANNEL_SOURCE_ROUTES` (a per-chat route cannot split origins within
    one channel). Instead the job link, which is hidden behind the `View`
    text as a Telegram `MessageEntityTextUrl`, decides the marketplace per
    message: `linkedin`/`wuzzuf` are ingested, every other origin is
    skipped. A skipped post is still confirmed so the per-channel watermark
    advances. Ingested posts keep the numeric chat id as their internal
    identity (`Identity Source`) while their `Source` label is the resolved
    marketplace. Each post carries only a title and company, so the
    LinkedIn/Wuzzuf detail page is fetched inline (bounded by
    `RTJOBS_DETAIL_CONCURRENCY` and `RTJOBS_DETAIL_TIMEOUT_SECONDS`) before
    classification and the page parser reuse is identical to the direct
    scrapers. A blocked or timed-out page holds the message for retry
    (watermark stays put) up to `RTJOBS_DETAIL_MAX_ATTEMPTS`; after that it
    is processed title-only rather than fabricating a description.

### Configuration

Sources are configured in `config/project.json` under `job_sources` and
selected/overridden in the environment (`JOB_SOURCES`,
`JOB_SOURCE_<ID>_POLL_INTERVAL`, `JOB_SOURCE_<ID>_ENABLED`). A job source
runs only when it is both `enabled` and present in `ENABLED_WORKERS`.
Telegram can use either the live `telegram` worker or the poll-mode
`telegram_channels` source worker; enable only one because both drive the
same channel source and watermarks.

The enabled scraper sources use these independent snapshot paths:

``` text
database/scraper/mostaql_jobs.json
database/scraper/kafiil_jobs.json
database/scraper/nafezly_jobs.json
database/scraper/upwork_jobs.json
database/scraper/linkedin_jobs.json
database/scraper/wuzzuf_jobs.json
```

Freelancer remains configured but disabled; it has no active scraper or
file-source worker.

Each has its own runtime state file
(`database/scraper/<platform>_seen_jobs_state.json`) and the launcher
records per-platform attempt times in
`database/scraper/scraper_launcher_state.json`. All are runtime artifacts
and are gitignored. They live under `database/` because that is the
persisted runtime-data mount (`/app/database` in the container), so
snapshots, cursors, pending queues, and origin pauses survive container
recreation. Set `SCRAPER_DATA_DIR` to an absolute path (or a path relative
to the project root) to relocate this directory; the scraper and the
file-backed job sources resolve the same override, so the baseline relative
`file_path` values keep working. Explicit absolute `file_path` values are
always honored as written.

The top-level `sources` entries are source profiles. They define the valid
marketplace labels that Telegram and WhatsApp chats can select through
`CHANNEL_SOURCE_ROUTES`.

The Neonize source is safe by default: `config/project.json` disables it
and the default `ENABLED_WORKERS` does not include it, so no client is
constructed and no WhatsApp session is opened. To enable it, add
`neonize` to `ENABLED_WORKERS` and set `NEONIZE_GROUP_IDS` /
`NEONIZE_CHANNEL_IDS` to the comma-separated JIDs -- the worker logs every
joined group and subscribed Channel after the first login -- or set
`NEONIZE_ALL_GROUPS=true` / `NEONIZE_ALL_CHANNELS=true` to ingest every
joined group / subscribed Channel. The first login prints a scannable QR
code in the container logs (WhatsApp -> Linked devices -> Link a device).

WhatsApp Channels (newsletters) are the `@newsletter` counterpart of
groups. They are not returned by `get_joined_groups`; the worker lists them
separately through `get_subscribed_newletters`. Channel posts are
plaintext and arrive through the same live message handler, so they avoid
the group sender-key decryption path entirely. Group JIDs end in `@g.us`;
Channel JIDs end in `@newsletter`.

`NEONIZE_SESSION_PATH` defaults to `sessions/neonize.db`; that file (and
therefore the mounted `sessions/` directory) must persist across container
restarts, otherwise every restart requires another QR scan. JIDs are
deliberately not baked into the baseline configuration because WhatsApp
identifiers are only known after login. The dedicated worker is selected
through `ENABLED_WORKERS`, like the live Telegram worker;
`JOB_SOURCE_NEONIZE_ENABLED` only affects configuration-based source views
and does not start the worker.

------------------------------------------------------------------------

# 5. Telegram Ingestion and Recovery

Telegram ingestion uses Telethon as a logged-in Telegram user. There is
exactly **one** canonical implementation
(`app.adapters.sources.telegram`); `app.handlers.telegram` is a thin
compatibility re-export. The Telegram Bot API is no longer used in this
node.

## 5.1 Startup flow

``` text
Application starts
      |
      v
Load Telegram watermarks (JSON state)
      |
      v
Warm entity cache + resolve canonical chat ids
      |
      v
Acquire per-channel locks - register live handler
      |
      v
Recover missed messages
oldest -----------------> newest
      |
      v
Release barrier on COMPLETE
      |
      v
Process new live events
      |
      v
Persist progress
```

## 5.2 Live message flow

``` text
Telegram
   |
   v
Live NewMessage handler
   |
   v
Per-channel lock (serialization)
   |
   v
Message processor
   |
   v
Job processor
   |
   +--------> Postgres identity / processing
   |
   +--------> Source state / watermark
                 |
                 v
           Durable progress
```

## 5.3 Recovery

Telegram recovery uses durable per-channel watermarks with
oldest->newest ordering and a contiguous-head guarantee:

``` text
persisted watermark
        |
        v
find messages after watermark
        |
        v
recover in chronological order
        |
        v
process through normal pipeline
        |
        v
advance watermark only for the
contiguous confirmed head
```

The recovery pass is intentionally bounded at **2,000 messages**.
Reaching that cap produces a `CAPPED` outcome - not proof of catch-up.
Only a `COMPLETE` pass releases the channel's live barrier, so a live
message can never advance the watermark past still-unrecovered messages.

``` text
Older messages
      |
      v
   Recovery
      |
      +------------------+
      |                  |
      v                  v
Recovery barrier <---- Live events
      |
      v
Shared job pipeline
      |
      v
Durable watermark
```

The goal is:

> **Never let a newly received event make an older unrecovered message
> permanently unreachable.**

A transient Telegram disconnect triggers bounded exponential reconnect;
fatal auth/session/identity errors propagate and shut the process down.
Neonize reconnects exponentially with a 60-second delay cap and a limit of
10 consecutive failed/repeated disconnects; five minutes of stable
connection resets the counter. Exhaustion shuts the process down. Neonize
processes any `HistorySyncEv` batches supplied by the linked device, but it
does not request an application-managed history window or maintain a
Telethon-style watermark. Recovery of downtime messages therefore depends
on which history batches the SDK emits; this is not a completeness guarantee.

------------------------------------------------------------------------

# 6. Marketplace Scraping Architecture

Mostaql, Kafiil, Nafezly, Upwork, LinkedIn, and Wuzzuf are the six enabled
marketplace sources. Freelancer remains in configuration but is disabled.
Mostaql, Kafiil, and Nafezly share the bounded discovery and recovery
pipeline; Upwork uses a separate bounded search/detail flow, while LinkedIn
and Wuzzuf retain their platform-specific extraction modules. All six
snapshots are read by their matching file-backed `JobSource` and
enter the same `process_job()` pipeline as channel messages. No external job
aggregator is part of this ingestion architecture.

------------------------------------------------------------------------

# 7. Marketplace Scraper Pipeline

All six enabled marketplaces are independent scraper sources. Mostaql,
Kafiil, and Nafezly share the common direct-source pipeline; Upwork has a
separate bounded implementation, and LinkedIn and Wuzzuf use dedicated
extraction modules. Freelancer is disabled. The launcher attempts every
active scraper on its unified 60-second tick. Politeness is per origin:
when LinkedIn or Wuzzuf returns `429`/`403`, or Upwork discovery is blocked,
the launcher
persists a cooldown for that platform (5 minutes, doubling per consecutive
hit, capped at 40 minutes) and skips it until the cooldown expires. A clean
run clears the cooldown, so a throttled origin recovers automatically
without ever being hammered every minute. The small `scraper/scraper.py`
launcher schedules all six in one subprocess cycle; one platform failing is
reported but does not stop the others. There is no host-side cron:
`app.wiring.scraper_scheduler` runs the launcher inside the image.

``` text
scraper_scheduler worker (60s)
      |
      v
Launch scraper subprocess (scraper/scraper.py)
      |
      +------+--------+----------+---------+-----------+-----------+
      v      v        v          v         v           v
  Mostaql  Kafiil  Nafezly  Upwork       LinkedIn     Wuzzuf
   direct   direct   direct  separate     (cooldown)  (cooldown)
      |      |        |       |             |           |
      v      v        v          v         v           v
  mostaql kafiil nafezly upwork   linkedin    wuzzuf
  _jobs   _jobs   _jobs   _jobs    _jobs       _jobs
   .json   .json   .json   .json    .json       .json
      |      |       |       |         |           |
      +------+--------+----------+---------+-----------+
                             |
                    One file JobSource per platform
                             |
                             v
                    Shared Job Pipeline
```

Mostaql, Kafiil, and Nafezly own their URLs and parsers while sharing the
bounded discovery engine, durable pending queue, request budgets, retries,
`Retry-After` handling, and atomic writes in `scraper/direct_common.py`.
Upwork owns its separate bounded page/detail flow and per-URL detail cache.
LinkedIn and Wuzzuf remain independent legacy modules. Freelancer's scraper
and source adapter remain available but are disabled in the current config.

## 7.1 Per-platform sources and request bounds

| Platform | Discovery | Details | Identity | Per-cycle bounds |
| --- | --- | --- | --- | --- |
| Mostaql | `mostaql.com/projects?page=N`, 25 cards/page | HTML detail, description from `.carda__content` | numeric project id | 25 requests, 10 details, 2 listing pages, 1 catch-up page after a >15-min gap |
| Kafiil | `kafiil.com/projects?page=N`, 10 cards/page | HTML detail, `تفاصيل المشروع` block | numeric project id | 25 requests, 10 details, 2 listing pages, 1 catch-up page after a >15-min gap |
| Nafezly | `nafezly.com/projects?page=N`, 20 cards/page | tolerant JSON-LD `JobPosting` | numeric project id | 25 requests, 10 details, 2 listing pages, 1 catch-up page after a >15-min gap |
| Upwork | guest search at `/nx/search/jobs/` | detail JSON-LD/DOM, falls back to card description | URL job id | up to 3 listing pages and 15 detail targets per run; bounded retries/profile fallbacks; separate detail cooldown |
| LinkedIn | existing scraper | existing detail extraction | existing URL | 60s attempt; persisted cooldown on 429/403 |
| Wuzzuf | existing scraper | existing detail extraction | existing URL | 60s attempt; persisted cooldown on 429/403 |
| Freelancer | disabled in current config | not run | API numeric id | no requests while disabled |

All six enabled platforms are attempted on the unified 60-second scheduler tick. A
shared-engine direct cycle always fetches listing page 1, may fetch one more newer page
when page 1 contains new cards, and normally fetches at most one older
catch-up page (no more often than every 10 minutes). Catch-up opens **only
when the previous successful cycle is more than 15 minutes old**; once open
it stays open across subsequent successful cycles (each of which refreshes
`last_success_at`) and walks one page per catch-up interval (at most every
10 minutes) from just past the highest page the forward scan actually
fetched until it reaches an empty page or a page with no new cards. While
cycles keep succeeding without a gap,
page 1 is already current and the catch-up cursor is paused, so the scrapers
do not walk listing history. Discovery also drops listings that are
confidently older than the freshness cutoff (default 2 days, override with
`MAX_JOB_AGE_DAYS`; non-finite values fall back to the default, and a
non-positive value disables the cutoff); unknown/unparseable dates are
always kept. For these shared-engine sources, the request budget is a hard
per-cycle cap across listing and detail requests, including profile
fallbacks; when exhausted, remaining work stays pending for the next cycle.
Upwork searches at most three recency-sorted pages per run and enriches at
most 15 jobs. Its detail cache and ten-minute detail cooldown are independent
of the shared-engine cursor/pending state. LinkedIn, Wuzzuf, and blocked
Upwork discovery skip while a launcher cooldown is active and resume when it
expires. Freelancer has no active scrape cycle.

Conservative request estimates per platform:

-   HTML platforms (Mostaql/Kafiil/Nafezly): typically 1-3 listing
    requests plus up to 10 paced detail requests per cycle; at 1,440
    cycles/day that is roughly 1,500-17,000 requests/day depending on
    novelty, with a hard ceiling of 36,000/day (25 x 1,440).
-   Upwork: at most three listing pages and 15 detail targets per run. Each
    request has bounded retries/profile fallbacks, but Upwork does not use
    the shared engine's hard per-cycle request counter.
-   LinkedIn/Wuzzuf: attempted every 60 seconds, but a 429/403 or
    `Retry-After` puts the origin into a persisted cooldown (5 minutes
    doubling to a 40-minute cap), so sustained push-back reduces the real
    request rate automatically instead of increasing it.

These are deliberately conservative defaults, not throughput targets.
Tune them only with measured need, and reduce them when a site asks for
less traffic.

## 7.2 Incremental discovery, cursors, and recovery

For Mostaql, Kafiil, and Nafezly, discovery is newest-first but bounded. A
durable per-platform state file tracks:

-   `seen`: project ids already persisted, so a card is not refetched on
    every poll;
-   `pending`: discovered cards whose detail fetch/parse failed or was
    budget-limited, retried before newer work. A card that keeps failing on
    its own is abandoned after `max_detail_attempts` (8) attempts: its id is
    marked seen and it is retired from the queue/snapshot so one permanently
    broken detail page (e.g. a deleted project returning HTTP 500 forever)
    cannot consume the detail budget every cycle. Origin blocks and request
    budget exhaustion do not count toward that cap.
-   `catchup_page`, `catchup_recovering`, `last_catchup_at`, and
    `last_success_at`: a slow independent sweep over older listing pages.
    It opens only after a real gap (no successful cycle for more than 15
    minutes), so routine polling does not backfill history. The
    `catchup_recovering` flag keeps the sweep open across later successful
    cycles -- which refresh `last_success_at` and would otherwise close the
    gap gate after one page -- until it reaches an empty page or a page whose
    cards are all already known. On opening, the cursor resets to just past
    the highest page the forward scan actually fetched (not the configured
    maximum, which the forward loop may not reach) rather than resuming a
    possibly-deep legacy cursor; Mostaql also corrects a bumped listing date
    with the project's first bid before applying the 2-day cutoff;
-   `http_impersonation`: the last browser profile that passed a positive
    challenge fallback, reused by subsequent cycles for that origin;
-   `blocked_until` / `blocked_reason`: an origin-wide pause set by
    `401`/`403`/`999`, `429`, Cloudflare `520`-`524`, or a documented
    `Retry-After`;
-   `last_success_at`, `last_cycle_at`, and `last_error`: operator
    diagnostics.

For those shared-engine sources, the snapshot is written first. Only after
that write succeeds are the
corresponding ids added to `seen` and the cursor/state persisted. If the
snapshot write fails, no progress is recorded, so the same jobs are
rediscovered. A capped pending queue keeps the oldest entries and does not
mark dropped newest cards as seen; the catch-up cursor is rewound/held so
the gap is retried instead of skipped. On restart the pending queue and
cursor are resumed from disk; there is no full-history crawl.

All snapshots, state files, and the launcher timestamp file live under
`database/scraper/` (override with `SCRAPER_DATA_DIR`). In the container
`database/` is the persisted `/app/database` bind mount, while the code
directory `/app/scraper` is not persisted. Do not bind-mount the host
`scraper/` directory over the image's scraper code just to keep runtime
state; point `SCRAPER_DATA_DIR` at a persisted location instead. The
file-backed job sources apply the same override to the baseline relative
paths so writers and readers stay aligned.

## 7.3 Politeness, rate limits, and robots

-   Mostaql/Kafiil/Nafezly use their public listing/detail paths. Freelancer's
    documented public API remains available in its scraper but is disabled
    in the current config. Mostaql `/search*` and `/ajax/` are not requested;
    Freelancer's disallowed `/jobs/?*` and `/projects/browse.php*` paths
    are not requested; Kafiil authentication/non-content paths are not
    requested; Nafezly's robots policy allows the used paths. Upwork is a
    documented exception in the current code: its guest search uses `/nx/`,
    which the scraper module says is disallowed by Upwork's robots.txt. The
    implementation remains best-effort; an authorized API/partner feed is
    the intended alternative if available.
-   The shared-engine HTML scrapers use concurrency 1, pacing, and a hard
    per-cycle request budget; every underlying request counts against it.
    Upwork uses concurrency 2, 1.0s listing pacing, 1.5s detail pacing, at
    most three pages and 15 detail targets per run, plus bounded retries and
    profile fallbacks. It has no shared-engine request counter.
-   The shared direct engine uses bounded exponential backoff with jitter,
    honors capped `Retry-After` values, and pauses an origin after access
    refusals, rate limits, or Cloudflare errors. LinkedIn and Wuzzuf use the
    launcher cooldown after 429/403 signals. Blocked Upwork discovery uses
    that launcher cooldown; its detail flow has a separate ten-minute
    cooldown after a run of blocked/failed detail responses.
-   In the shared direct engine, fingerprint fallback requires positive
    challenge evidence, and the successful profile is saved in durable
    per-origin state. A bare 401/403/999 is treated as refusal. That engine
    retries Cloudflare edge/origin errors and pauses the origin; it also
    retires repeatedly failing individual details after a bounded number of
    attempts. These cursor, retry, and origin-pause rules do not apply to
    Upwork's separate implementation.
-   Upwork's current code retries its pinned browser profiles after a
    challenge marker or a 401/403/999 response, and remembers the working
    profile only for the process. This differs from the shared engine. It
    does not solve CAPTCHAs or rotate proxies/IPs. Because the Upwork search
    path is documented in the scraper as robots-disallowed, treat this as a
    source-specific exception whose use must remain consistent with the
    site's access rules.

## 7.4 Per-platform logging

Shared-engine cycles log request and listing counts, status codes, retry and
pause events, discovered/persisted jobs, detail failures, pending backlog,
catch-up state, and snapshot size. Upwork logs page results, detail progress,
discovery/output totals, alerts, and duration; LinkedIn/Wuzzuf retain their
platform-specific logs. The scheduler echoes each per-platform `cycle_end` or
error line even when the raw child tail is flooded with request logs, so the
per-platform outcome stays visible in `docker logs`. Response bodies,
credentials, and other sensitive payloads are not logged.

## 7.5 Why a subprocess rather than an import

-   The scraper drives `scrapling`/`curl_cffi` and runs its own event
    loop; isolating it keeps its network work out of the app's loop and
    out of the Postgres worker thread. A hung scrape is hard-killed after
    a timeout (600s) and only the child dies.
-   The application never imports `scrapling`, so app imports still work
    if only `requirements.txt` is installed.

The scraper is intentionally curated around detail extraction rather
than treating a listing card as a complete job. Mostaql, Kafiil, and
Nafezly fetch each project's detail page; Upwork falls back to its card
description when guest detail extraction is blocked or unavailable. Freelancer
is disabled. LinkedIn guest search is restricted to the newest
postings (newest-first, last 24h) and only head-slices detail fetches; a
Wuzzuf description can legitimately reach the scraper's 200K-char cap.

## 7.6 Scheduler health

A scraper subprocess can fail while its parent loop remains alive. The
scheduler therefore tracks consecutive failed runs.

``` text
Scraper scheduler
      |
      v
Run
      |
      v
Successful?
  |         |
 Yes        No
  |         |
  v         v
Alive    Failed run
             |
             v
      3 consecutive failures?
          |           |
         No          Yes
          |           |
          v           v
      Keep retrying   Dead
                         |
                         v
                  Health becomes
                    unhealthy

A later successful run returns the scheduler to Alive.
```

This distinguishes:

``` text
scheduler process is alive
```

from:

``` text
scraper data is actually being refreshed
```

The distinction is surfaced through worker liveness and container
health.

------------------------------------------------------------------------

# 8. Parsing, Normalization, and Identity

## 8.1 Parsing

Source adapters extract a common set of fields:

``` text
title
description
budget / metadata where available
URL
source
source identifier
```

## 8.2 Normalization

Normalization prepares text for deterministic matching while preserving
the original job content for storage and LLM review.

Typical operations include:

-   lowercasing
-   punctuation/separator normalization
-   whitespace cleanup
-   Arabic character normalization
-   diacritic handling
-   consistent textual representation

``` text
Raw source text
      |
      v
Parse fields
      |
   +--+---------------+
   v                  v
Normalize        Original job content
   |                  |
   v                  +------> Storage
Keyword classification
   |
   +--------------> Positive / supporting evidence
   |
   +--------------> Negative / excluding evidence
```

## 8.3 Identity

Identity is the guarantee that the same opportunity is not processed
twice, even when it arrives through different sources or under changed
wording.

``` text
Candidate job
      |
      v
Build identity (URL first, source id fallback)
      |
      v
Postgres identity claim
      |
   +--+------------------+
   v                     v
Already claimed       New claim
   |                     |
   v                     v
Duplicate -> Stop     Continue pipeline
```

Identity prefers the canonical URL; the source-specific identifier is
the fallback. Cross-source project claims are stored in the durable JSON
state (`claim_cross_source_project`), so a restart does not lose the
association.

------------------------------------------------------------------------

# 9. Classification Architecture

Classification decides which registered category (if any) a job belongs
to. Loki uses a deliberate two-stage design:

``` text
Normalized job
      |
      v
+----------------------+
| Deterministic stage  |   keyword / weighted rules
| (7 categories)       |
+----------------------+
      |
   +--+---------------------+
   v                        v
Confident                Ambiguous
   |                        |
   v                        v
Decided              LLM arbitration
                            |
                            v
                     Full Stack arbitration
                            |
                            v
                      One final category
```

## 9.1 Category set

Categories live under `app/domain/categories/<id>/profile.py` and are
auto-discovered by `app/domain/categories/registry.py`.

| Category id      | Display name              | Role              |
| ---------------- | ------------------------- | ----------------- |
| `data_analysis`  | Data Analysis             | Deterministic     |
| `ai_ml`          | AI/ML Data Science        | Deterministic     |
| `backend`        | Backend Development       | Deterministic     |
| `frontend`       | Frontend Development      | Deterministic     |
| `mobile_app`     | Mobile App Development    | Deterministic     |
| `game_dev`       | Game Development          | Deterministic     |
| `graphic_design` | Graphic Design            | Deterministic     |
| `full_stack`     | Full Stack Development    | Arbitration-only  |

`full_stack` is **arbitration-only**: it is never selected by the
deterministic stage. It exists so the LLM can resolve a genuine mix of
frontend and backend work, and so the Notification Guard can reclassify a
job into it when the content clearly spans both.

The registry exposes three views:

-   `enabled()` - every registered category.
-   `deterministic()` - categories eligible for the deterministic stage.
-   `arbitration_only()` - categories only the LLM/guard may choose.

## 9.2 Deterministic stage

Each deterministic category profile supplies keyword and weighting rules.
The stage produces either a confident category or an explicit "ambiguous"
outcome that defers to the LLM.

``` text
text -> normalize -> keyword hits -> weighted score
                                       |
                              confident threshold?
                                 |            |
                                yes           no
                                 |            |
                                 v            v
                             category      ambiguous
```

## 9.3 Input bounds

Classification input is bounded before it reaches an LLM:

``` text
MAX_CLASSIFY_TEXT_CHARS  = 32,000
MAX_CLASSIFY_TITLE_CHARS = 2,000
```

Bounding is applied in `app/domain/classification.py` and protects the
provider request size. Wuzzuf descriptions in particular can be very
large.

------------------------------------------------------------------------

# 10. LLM Subsystem

LLM configuration is declarative in `config/project.json`, with
environment overrides. The subsystem supports multiple providers and
rotates across models/keys when a provider is rate-limited, cooling down,
or failing.

``` text
Classification / Guard request
        |
        v
Provider registry (app.llm.registry)
        |
        v
Rotation / deadline control (app.llm.rotation)
        |
   +----+-------------------------------+
   v                                    v
Gemini provider                     Groq provider
(gemini-3.5-flash)                  (gpt-oss-120b,
                                     gpt-oss-20b,
                                     qwen3.8-27b)
```

## 10.1 Providers

``` text
gemini
  adapter: app.llm.gemini:GeminiProvider
  models:  gemini-3.5-flash
  max_output_tokens:             1000
  arbitration_max_output_tokens: 2000

groq
  adapter: app.llm.groq:GroqProvider
  models:  openai/gpt-oss-120b
           openai/gpt-oss-20b
           qwen/qwen3.8-27b
  max_output_tokens:              800
  arbitration_max_output_tokens: 1000
```

`LLM_PROVIDERS` defines the deployment order. Each provider may hold
multiple API keys, supplied as a comma-separated list (`GEMINI_API_KEYS`
for Gemini, `GROQ_API_KEY` for Groq); the rotation layer selects an
available key/model and respects cooldowns. Keys are tried key-major,
model-minor: every model on the first key, then every model on the next
key, and so on.

## 10.2 Rotation and deadlines

``` text
attempt
  |
  v
pick provider/key/model
  |
  v
within deadline?
  |
 +--+----------------+
 yes                 no
 |                    |
 v                    v
call provider     abandon attempt
 |                    |
 v                    v
success?          next rotation slot
 |     |
 yes   no
 |     |
 v     v
done  cooldown slot -> next
```

Key properties:

-   **Deadline-aware.** Each call is attempted inside an overall
    deadline; the rotation layer does not start a call it cannot finish.
-   **Cooldown on failure.** A rate-limited or failing key/model is
    parked for a cooldown window instead of being retried immediately.
-   **Total-outage behavior.** If every slot is cooling down or the
    deadline is exceeded, the classification is left durably `Pending`
    and the retry sweep picks it up later.

## 10.3 Legacy seam

`app/llm/manager.py` is retained as a compatibility seam for older call
sites. The real orchestration lives in `app.llm.registry` and
`app.llm.rotation` (`run_with_rotation`).

------------------------------------------------------------------------

# 11. Notification Guard

The Notification Guard is Loki's final quality gate. After a job is
classified, the guard decides whether it is genuinely worth notifying
subscribers. This is where "correctly categorized" is separated from
"appropriate to send".

``` text
Classified job
      |
      v
Build bounded guard input
      |
      v
Durable guard decision lookup
      |
   +--+--------------------------+
   v                             v
Prior notify/                No usable decision
do_not_notify                     |
   |                              v
   |                    Guard LLM evaluation
   |                              |
   |                       +------+------+
   |                       v             v
   |                   notify     do_not_notify
   |                       |             |
   +-----------+-----------+-------------+
               v
        Persist durable decision
               |
               v
   (guard may reclassify to full_stack)
```

## 11.1 Package layout

``` text
app/notification_guard/
    config.py       guard tuning, bounds, enabled flag
    guard.py        evaluation engine
    integration.py  pipeline integration point
    registry.py     registered guard providers
    groq.py         Groq guard provider
    decision.py     Gemini Decision 1 guard provider
    prompt.py       guard prompt construction
    provider.py     guard provider interface
    logger.py       guard audit logging
```

Registered providers are `groq` and `gemini-decision`. The active
chain is `NOTIFICATION_GUARD_PROVIDERS`; the default is `groq`, and a
production rollout with Decision 1 first and Groq as the fallback is
`gemini-decision,groq`. Providers are tried in order, first success
wins; a provider that raises (including during construction) falls
through to the next one, and if every provider fails the guard
fail-closes.

## 11.2 Durable decisions

The guard decision is durable per job:

-   A terminal `notify` or `do_not_notify` decision is **reused forever**;
    a rerun never flips a job from one to the other.
-   A transient `error` outcome is re-evaluated on a later pass.

This makes the guard idempotent and crash-safe: a restart or retry cannot
change an already-made decision.

## 11.3 Fail-closed and reclassification

-   **Fail-closed:** if the guard cannot obtain a trustworthy decision,
    the job is not sent.
-   **Reclassification:** the guard may move a job into `full_stack`
    when its content clearly combines frontend and backend work.
-   Guard input is bounded by `MAX_GUARD_TEXT_CHARS`,
    `MAX_GUARD_TITLE_CHARS`, and `MAX_GUARD_TOTAL_TOKENS` in
    `app/notification_guard/config.py`. This exists because Wuzzuf
    descriptions can reach ~200K characters and an oversized Groq request
    is rejected with HTTP 413.

## 11.4 Provider chain and Gemini Decision 1

Every provider implements the same two-method interface
(`GuardProvider.evaluate` and `GuardProvider.evaluate_with_category`),
so the pipeline and the persistence layer are provider-agnostic. A
provider is selected only through `NOTIFICATION_GUARD_PROVIDERS`; the
orchestration code in `guard.py` does not know which backend answered.

`gemini-decision` is the **Gemini Decision 1** provider. It is a
separate model family from Gemini 3.5, which remains the main
classification/arbitration model. The guard provider is the only
caller of Decision 1; the classification pipeline is untouched.

Decision 1 is a typed Decisions API call
(`client.decisions.create`), not a `generate_content` request, so it
cannot be selected by swapping a model ID in the Gemini text provider.
It asks **two independent binary questions in one API call** instead
of one three-way choice:

1. `should_notify` - `notify` vs. `do_not_notify`
2. `delivery_category` - the original category vs. `full_stack`

The category answer is used only when the first answer is `notify`, so
a weak category answer can never turn a delivery into a suppression.
Each binary question has a 50% baseline, unlike a three-way plurality
vote; this is the reason for the two-question shape. By default the
top answer wins (argmax). Setting
`GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE` above `0` adds a
confidence floor that only affects weak `full_stack` answers: the job
is still delivered, but under its original category. The default `0`
keeps argmax behavior.

The provider uses the same resilience machinery as the main Gemini
text provider:

- an SDK HTTP timeout (`RUNTIME.http_timeout_seconds`) passed through
  `HttpOptions.timeout` in milliseconds;
- `tenacity` retries on transient failures, bounded by
  `GEMINI_DECISION_GUARD_MAX_RETRIES`;
- per-key rotation and cooldown tracking through the shared
  `app.llm.rotation.run_with_rotation` executor;
- the same guard deadline for the whole rotation.

A content-safety block from the Decisions API is treated as a
suppression: the provider returns `do_not_notify` directly and does
**not** fall through to Groq, since the content was already rejected
on safety grounds. Other provider failures do fall through to the next
provider in the chain.

When the notify answer is valid but the optional category answer is
missing or invalid, the job stays eligible under its original category.
Decision 1 gets at most half of the remaining guard budget (capped at one
SDK HTTP timeout) when Groq follows it, leaving time for the fallback.

Decision 1 accepts a far larger context than Groq, but phase 1 still
bounds guard input with `_bound_guard_input()` to Groq's per-minute
token budget. This keeps a single job's input identical across the
provider chain, so a Groq fallback sees exactly what Decision 1 saw
and cannot fail deterministically on size.

## 11.5 Enabling the guard

`run_guarded.py` forces `NOTIFICATION_GUARD_ENABLED=true` **before**
importing the application. The ordering is load-bearing: configuration is
read at import time, so the environment must be set first.

``` text
python run.py          # guard controlled by environment
python run_guarded.py  # force-enables the guard before import
```

------------------------------------------------------------------------

# 12. Job Processing Pipeline

`app.services.job_processor.process_job()` is the single entry point used
by every source adapter. It owns the full lifecycle from raw candidate to
durable event.

``` text
process_job()
   |
   v
Validate + normalize
   |
   v
Identity / dedup claim (Postgres)
   |
   +-- Duplicate --> Stop
   |
   v
Create job row (original URL, Notification Status = Pending)
   |
   v
Classify
   |
   +-- Confident --> category
   |
   +-- Ambiguous --> LLM arbitration
   |
   v
Required category? (full_stack / guard reclassification)
   |
   v
Notification Guard decision
   |
   +-- do_not_notify --> Notification Status = Suppressed
   |
   +-- notify
          |
          v
    Shorten URL (idempotent)
          |
          v
    XADD jobs:notify (full job row, stringified)
          |
          v
    mark Notification Status = Complete
```

## 12.1 Publish-before-complete invariant

The single most important pipeline invariant:

> **A job is marked `Complete` only after its event has been written to
> the Redis stream.**

``` text
shorten URL
    |
    v
XADD jobs:notify
    |
 +--+------------------+
 ok                    failure
 |                       |
 v                       v
Notification        Notification Status
Status = Complete   stays "Pending"
                          |
                          v
                    notification_retry
                    sweep republishes
```

If the publish fails, the job is left recoverable and the notification
retry worker re-drives it. Because `XADD` can succeed after a crash
before the status write, the stream is **at-least-once**; Node 2 uses the
**Job UUID** as its idempotency key.

## 12.2 Bounds and leases

-   `CLASSIFICATION_CLAIM_LEASE_SECONDS = 120` - how long a worker may
    hold a classification claim before it is considered abandoned.
-   Job UUID namespace: `6f6e6465-7370-4a6f-6273-7570706f7274` (stable,
    so a replayed job keeps the same `Job UUID`).

------------------------------------------------------------------------

# 13. Users, Categories, and Subscriptions

**This concern has moved out of this repository.** Node 1 no longer owns
users, subscriptions, category preferences, or per-user routing, and it
no longer stores a user/notification schema.

``` text
Node 1 (here)                      Node 2 (separate service)
-------------                      -------------------------
knows: jobs, categories,           knows: users, subscriptions,
       guard decisions,                  category preferences,
       Notification Status               delivery state
                                   exposes: /start /categories /stop
```

The `user_notifications` entry that may still appear in the legacy
`ENABLED_WORKERS` default is vestigial: no worker is registered for it.

Consequences for this node:

-   No user table, no subscription table.
-   No per-user fan-out inside this process.
-   A single job produces a single stream event, regardless of how many
    subscribers Node 2 will eventually notify.

------------------------------------------------------------------------

# 14. Notification Routing and Delivery

This node's delivery responsibility ends at the Redis publish.

``` text
Node 1                                    Node 2
------                                    ------
publish job row  ---- Redis Stream ---->  consume (XREADGROUP)
to jobs:notify                            |
(stream: jobs:notify,                     v
 maxlen ~100_000)                   route by category
                                          |
                                          v
                                    render message
                                          |
                                          v
                                    deliver to subscribers
```

## 14.1 Stream contract

-   **Stream:** `jobs:notify`
-   **Payload:** the full job row, with every field stringified for Redis.
-   **Bounded:** `MAXLEN ~ 100_000` (approximate trimming).
-   **Semantics:** at-least-once. The `Job UUID` is the consumer's
    idempotency key.
-   **Suppressed jobs never enter the stream.** A `do_not_notify`
    decision sets `Notification Status = Suppressed`, which is terminal
    and never published.

## 14.2 Why a stream instead of direct sends

-   **Decoupling.** Delivery outages (Telegram limits, Node 2 restarts)
    can no longer stall ingestion or classification.
-   **Durability.** The event survives a Node 1 crash via the publish
    invariant plus the notification retry sweep.
-   **Clear ownership.** Delivery, users, and subscriptions live in the
    service that understands them.

------------------------------------------------------------------------

# 15. Persistence

Loki uses two persistence layers with different purposes.

``` text
Durable job / guard / audit state        Source progress state
             |                                    |
             v                                    v
          Postgres                      Persistent JSON state
   (SQLAlchemy Core + psycopg)      (Telegram watermarks, scraper cursors,
   migrations/postgres/*.sql         identity breadcrumbs)
```

## 15.1 Postgres

-   Engine: `postgres:16-alpine` in the compose stack; SQLAlchemy Core
    with `psycopg` (`psycopg[binary]`).
-   Schema: `migrations/postgres/0001_init.sql`.
-   Migration runner: `scripts/migrate_postgres.py`, tracked by a
    `schema_migrations` table.
-   Startup: `initialize_database` applies migrations before workers
    start.
-   Logical tables in `0001_init.sql`:

``` text
categories           category id/name/description/enabled
jobs                 full job row + classification + Notification Status
notification_guard   per-job guard audit (REAL read path:
                     get_latest_guard_decision)
gemini               write-only LLM audit
notifications        write-only notification audit
errors               write-only error audit
```

-   `notification_guard` is an operational read path, not just a log;
    `gemini`, `notifications`, and `errors` are write-only audit tables.
-   Subscriber/notification-delivery tables (`users`,
    `subscription_events`, `user_notifications`) are deliberately **not**
    defined here - that flow belongs to Node 2. There is no
    user/subscription schema in this node.

``` text
process starts
      |
      v
initialize_database
      |
      v
apply pending migrations
      |
      v
record in schema_migrations
      |
      v
workers start
```

## 15.2 JSON state

JSON state holds source-specific progress that does not belong in the job
database:

-   Telegram per-channel watermarks.
-   Per-platform scraper cursors and pending queues.
-   Cross-source identity breadcrumbs.

It is loaded at startup (`state.load()`) and persisted as the sources make
progress, giving bounded, restart-safe source recovery.

------------------------------------------------------------------------

# 16. Concurrency, Leases, and Race Prevention

Loki is a single process with concurrent workers, so correctness depends
on explicit serialization and leases rather than thread safety.

## 16.1 Structured concurrency

``` text
WorkerRegistry
      |
      v
asyncio.TaskGroup
      |
   +--+--+--+--+--+--+--+
   |  |  |  |  |  |  |  |
 worker siblings...
      |
      v
any worker raises -> cancel siblings -> shutdown hooks run once
```

## 16.2 Per-channel serialization

Telegram messages for a channel are processed under a per-channel lock so
live events and recovery cannot interleave and corrupt the watermark.

## 16.3 Leases and claims

``` text
worker picks up job
      |
      v
claim (lease = 120s)
      |
      v
work...
      |
 +----+---------------------+
 done                       lease expires
 |                          |
 v                          v
release claim          another pass may reclaim
                            |
                            v
                     idempotent re-processing
```

-   Classification claims carry a `CLASSIFICATION_CLAIM_LEASE_SECONDS`
    lease (default 120s) so an abandoned claim is eventually retried.
-   Identity claims prevent two ingestion paths from processing the same
    opportunity concurrently.
-   Guard decisions and job status transitions are durable and
    idempotent, so a reclaimed job cannot double-notify subscribers.

------------------------------------------------------------------------

# 17. Failure and Recovery Model

Loki assumes any component can fail and is designed so that failure
leaves work recoverable rather than lost.

``` text
Failure class              Protection
--------------             ------------------------------------------
Source disconnect          Bounded reconnect (Telegram/WhatsApp) / next poll
Missed Telegram messages    Durable watermark recovery, oldest->newest,
                           contiguous-head advance
Scraper subprocess hang     Subprocess timeout (600s), JSON snapshot
                           preserved
Scraper repeatedly fails    3 consecutive failures -> scheduler Dead ->
                           unhealthy
LLM outage / cooldown      Durable Pending classification + retry sweep
Guard transient error      Re-evaluated on a later pass
Redis publish failure      Notification Status stays Pending; retry
                           sweep republishes (publish-before-complete)
Process crash              Postgres state + JSON state + streams rebuild
                           progress; at-least-once via Job UUID
Dead/stale worker          Heartbeat + healthcheck marks container
                           unhealthy
```

## 17.1 The three durability guarantees

1.  **Publish-before-complete.** A job is `Complete` only once its event
    is in the stream.
2.  **Durable guard decisions.** `notify` / `do_not_notify` are terminal
    and never flipped by a rerun.
3.  **Watermark ordering.** Recovery cannot leapfrog unrecovered older
    messages.

## 17.2 Retry sweeps

Two workers close the gaps left by transient failure:

``` text
classification_retry worker
  -> re-drives jobs whose classification is durably "Pending"

notification_retry worker
  -> re-drives jobs not yet Complete/Suppressed
     (e.g. publish failed after classification)
```

Both sweeps are idempotent because the underlying state transitions and
guard decisions are durable.

------------------------------------------------------------------------

# 18. Health, Observability, and Deployment

## 18.1 Heartbeat

A dedicated `heartbeat` worker periodically snapshots the liveness of
every registered worker and writes it to the heartbeat file.

``` text
registered workers
      |
      v
heartbeat_loop (every ~15s)
      |
      v
compute liveness per worker:
   alive / reconnecting / dead
      |
      v
write heartbeat file
      |
      v
healthcheck subprocess reads it
```

-   Default heartbeat cadence: **15 seconds**.
-   A critical worker is considered **stale** after `3 x interval`
    (~45s).
-   Source workers emit their own liveness beats more frequently
    (`_LIVENESS_BEAT_CADENCE_SECONDS`, ~10s).

## 18.2 Healthcheck

`app/infra/healthcheck.py` runs as the container `HEALTHCHECK` (a
subprocess). It verifies:

-   Postgres reachable (`SELECT 1`).
-   Redis reachable (`PING`).
-   JSON state parses.
-   Process table is coherent.
-   Heartbeat snapshot shows no stale critical worker.

``` text
Docker HEALTHCHECK
      |
      +--> Postgres SELECT 1
      +--> Redis PING
      +--> parse JSON state
      +--> inspect process table
      +--> read heartbeat snapshot
      |
      v
healthy / unhealthy
```

A stale or `dead` critical worker (including the scraper scheduler after 3
consecutive failures) makes the container unhealthy.

The probe's own DB/Redis connect budget is 5 seconds per backend, and the
compose healthcheck allows 15 seconds before Docker kills the probe, with a
60-second `start_period`. These are deliberately looser than "instant": on a
busy host a healthy Postgres can take a moment to accept a *new* connection,
and a 2-second budget used to flip the container `unhealthy` during load
spikes even though the database was fine. A genuine outage still fails well
inside the timeout.

## 18.3 Deployment

``` text
docker-compose.yml
      |
   +--+---------------------+
   v                        v
postgres:16-alpine        loki container
(internal)                image:
                          mohamedbasem2/loki-freelance-assistant:latest
```

-   **Redis is external**, reached via `REDIS_URL`.
-   `DATABASE_URL` is overridden inside compose to the internal
    `postgres:5432`.
-   `./sessions` (Telethon session) and `./database` (JSON state) are
    bind-mounted for persistence. Per-platform scraper snapshots and durable
    cursors live under `./database/scraper` (the persisted `/app/database`
    mount), so they survive container recreation; `SCRAPER_DATA_DIR` can
    override the location.
-   The deploy workflow waits up to 4 minutes for Docker to report the new
    container `healthy` (longer than the healthcheck's own
    `start_period + retries x interval` convergence window, plus real
    startup) and only then considers the deployment successful. A crashing
    or genuinely unhealthy container still fails the deploy.
-   `scripts/migrate_postgres.py` is explicitly copied into the runtime
    image.
-   The image ships two runtime modes; the default `CMD` (and compose's
    `command`) is the guarded entry point:

``` text
python run_guarded.py  # default: force-enables the Notification Guard
python run.py          # standard: guard controlled by environment
```

## 18.4 Configuration surface

Primary configuration is `config/project.json`, overridable from the
environment (`.env`). Notable groups:

``` text
LLM_PROVIDERS                          provider order
GEMINI_API_KEYS / GROQ_API_KEY ...     provider credentials
                                       (comma-separated; each provider
                                       rotates across its keys in order)
JOB_SOURCES                            enabled sources
JOB_SOURCE_<ID>_POLL_INTERVAL          per-source cadence
ENABLED_WORKERS                        which workers to run
TARGET_CHANNEL_IDS                     Telegram channels to ingest
CHANNEL_SOURCE_ROUTES                  chat_id=source_id routing
RTJOBS_DETAIL_MAX_ATTEMPTS             RTJobs detail retries before title-only
RTJOBS_DETAIL_TIMEOUT_SECONDS          per-detail-page fetch ceiling
RTJOBS_DETAIL_CONCURRENCY              concurrent RTJobs detail fetches
NOTIFICATION_GUARD_ENABLED             guard on/off
NOTIFICATION_GUARD_PROVIDERS           guard provider order (groq, gemini-decision)
GROQ_NOTIFICATION_GUARD_API_KEY        Groq guard credentials
GROQ_NOTIFICATION_GUARD_MODELS         Groq guard model order
GEMINI_DECISION_GUARD_API_KEYS         Decision 1 guard keys (empty = GEMINI_API_KEYS)
GEMINI_DECISION_GUARD_MODEL            Decision 1 model id
GEMINI_DECISION_GUARD_MAX_RETRIES      Decision 1 transient retry ceiling
GEMINI_DECISION_GUARD_FULL_STACK_MIN_CONFIDENCE  full_stack floor (0 = argmax)
URL_SHORTENER_FAILURE_MODE             fail_open / fail_closed
DATABASE_URL / REDIS_URL               backing services
```

Current Telegram channels (`TARGET_CHANNEL_IDS`) are the 25 RTJobs sector
channels plus the Nafezly channel and the two Mostaql channels (28 total).
The Mostaql/Nafezly channels are mapped through `CHANNEL_SOURCE_ROUTES`;
the RTJobs channels are not (their marketplace is resolved per message from
the hidden job link):

``` text
-1003988370005,-1004425820060,-1004346024868,-1003928516745,
-1004430427793,-1004481901060,-1004376760849,-1003975819582,
-1003824971244,-1004291496143,-1004337731566,-1003904330679,
-1004492020685,-1003970695918,-1004276664107,-1003956530492,
-1004479897972,-1004356431831,-1003622178672,-1003796556210,
-1004331636603,-1003300129767,-1004482524685,-1004422066122,
-1004292712854,-1001335768304,-1002142292720,-1001994689105
```

The deployment workflow intentionally leaves the server's `.env` untouched.
Before deploying a change to Telegram channel coverage, update the server's
`TARGET_CHANNEL_IDS` and `CHANNEL_SOURCE_ROUTES` manually to match this list.
Telegram startup now fails if ingestion is enabled without any target channel;
invalid `RTJOBS_DETAIL_*` values also fail during composition.

------------------------------------------------------------------------

# 19. Testing

Tests live under `tests/` and run through `scripts/test.sh`.
Production dependency versions and artifact hashes are captured in
`requirements.lock`; update it from `requirements.txt` with:

```text
pip-compile --generate-hashes --pip-args='--python-version 3.11' \
  --output-file requirements.lock requirements.txt
```

``` text
scripts/test.sh
      |
      v
pytest tests/
```

``` text
tests/
    unit tests for parsing / normalization
    classification and category-registry tests
    LLM rotation / cooldown tests
    notification-guard decision tests
    job-processor pipeline and publish-invariant tests
    infrastructure / config tests
```

## 19.1 CI/CD

GitHub Actions workflows live under `.github/workflows/`:

``` text
ci.yml        push to main + pull_request
              postgres:16-alpine / redis:7-alpine services
              pip install -r requirements.txt
              pytest tests/ -q
              entrypoint probes (run / run_guarded, own process each)
              scripts/ci_smoke_test.py (real composition, no network)

docker.yml    push to main + workflow_dispatch
              test job (same as ci.yml)
              build-and-push -> Docker Hub image
              deploy -> Tailscale SSH -> docker compose up -d --pull always
              waits for container HEALTH = healthy, then prunes old images
```

`scripts/ci_smoke_test.py` builds the real dependency graph, initializes
the database, and checks a category's arbitration prompt without making
network calls.

------------------------------------------------------------------------

# 20. Adding and Maintaining Categories

Categories are added by creating a profile file; the registry discovers it
automatically.

``` text
app/domain/categories/
    registry.py          auto-discovery + enabled/deterministic/
                         arbitration_only views
    data_analysis/profile.py
    ai_ml/profile.py
    backend/profile.py
    frontend/profile.py
    mobile_app/profile.py
    game_dev/profile.py
    graphic_design/profile.py
    full_stack/profile.py    (arbitration-only)
```

Steps to add a deterministic category:

1.  Create `app/domain/categories/<id>/profile.py` following an existing
    profile (id, display name, keyword/weight rules).
2.  Add any downstream assumptions (category id used in the stream
    payload / Node 2 routing) in coordination with Node 2.
3.  Add or extend tests for the deterministic rules.
4.  If the category should be reachable only via LLM arbitration, model
    it like `full_stack` and keep it out of the deterministic set.

``` text
create profile.py
      |
      v
registry auto-discovers it
      |
      v
appears in enabled() / deterministic()
      |
      v
classification / guard can select it
```

------------------------------------------------------------------------

# 21. Design Decisions and Known Boundaries

## 21.1 Key design decisions

-   **Two nodes, one responsibility each.** Ingestion/evaluation and
    user-facing delivery are separate services with separate schemas.
-   **Postgres as the source of truth.** Jobs, guard decisions, and audit
    rows are durable and transactional.
-   **Redis stream as the hand-off.** At-least-once delivery, `Job UUID`
    as the idempotency key, suppressed jobs never published.
-   **Publish-before-complete.** A job is `Complete` only after its event
    is durably streamed.
-   **Durable guard decisions.** `notify` / `do_not_notify` are terminal.
-   **Sources isolated from processing.** Any source produces the common
    job model and reuses one pipeline.
-   **Structured concurrency.** `WorkerRegistry` + `TaskGroup` gives
    predictable startup/shutdown and exactly-once shutdown hooks.
-   **Scraper as a subprocess.** Isolation, timeout kill, and no
    `scrapling` import in the app.

## 21.2 Known boundaries and follow-ups

``` text
-  Mostaql, Kafiil, and Nafezly crawl a bounded window per cycle (page 1 plus
   at most one newer page, and one older catch-up page at most every 10
   minutes). Catch-up opens only after a >15-minute gap, then stays open
   across successful cycles until the missed window is fully walked; this
   is incremental catch-up, not a full-history guarantee. Discovery keeps
   only listings newer than the 2-day freshness cutoff. Durable project
   identity and the pending queue are the real completeness protection.
-  Upwork scans at most three recency-sorted pages and enriches up to 15
   details per run; it has no historical catch-up cursor.
-  Telegram recovery caps at 2,000 messages per pass; a CAPPED pass
   is not proof of catch-up.
-  Neonize processes history batches delivered by `HistorySyncEv`, but it
   does not request an application-managed history window or maintain a
   Telethon-style per-chat message watermark. Recovery of downtime messages
   therefore depends on which history batches the linked-device SDK emits.
-  The Redis stream is at-least-once: Node 2 must dedupe on Job UUID.
-  user_notifications remains in legacy ENABLED_WORKERS defaults but is
   not a registered worker.
-  No user/subscription/delivery schema exists in this node by design.
-  LLM model names / caps live in config/project.json and must be kept
   in sync with provider availability.
```

------------------------------------------------------------------------

# Operational Mental Model

``` text
SOURCES
Telegram (event-driven)
Mostaql/Kafiil/Nafezly/Upwork/LinkedIn/Wuzzuf (per-site snapshots)
WhatsApp (live channel events and history batches)
        |
        v
SHARED PIPELINE (process_job)
        |
        v
DURABLE STATE (Postgres + JSON state)
        |
        v
DURABLE DECISION (classification + guard)
        |
        v
DURABLE EVENT (XADD jobs:notify)
        |
        v
NODE 2 (delivery)
```

# Architecture Summary

Loki is a **single-process, multi-worker `asyncio` application** for
ingestion, classification, and notification guarding, plus a **separate
Node.js service** for user-facing delivery.

-   **Runtime:** one structured-concurrency process (`TaskGroup`),
    independent source workers, retry sweeps, heartbeat, healthcheck.
-   **Sources:** Telegram and WhatsApp channels, plus six independent
    marketplace scrapers with one snapshot each and per-origin cooldowns.
-   **Classification:** 7 deterministic categories plus `full_stack`
    arbitration-only, with bounded LLM arbitration.
-   **Guard:** fail-closed, durable terminal decisions, `full_stack`
    reclassification, bounded input.
-   **Persistence:** Postgres (jobs/guard/audit) + JSON state (source
    progress, identity claims).
-   **Hand-off:** at-least-once Redis stream `jobs:notify`, publish
    before complete, `Job UUID` idempotency.
-   **Recovery:** durable watermarks, retry sweeps, heartbeat/healthcheck,
    scraper 3-strike liveness.

