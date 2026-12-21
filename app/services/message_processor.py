from app.services.job_processor import process_job, ClassificationPendingError
from app.services.job_detail_enrichment import DetailEnrichmentPendingError
from app.wiring.dependencies import logger
from app.wiring.dependencies import parser
from app.domain.source_ids import CHANNELS_SOURCE_ID
from app.domain.telegram_links import apply_rtjobs_routing, looks_like_rtjobs
from app.domain.telegram_chats import chat_display_name
from app.infra.config import get_channel_source_routes

def parse_job(source, text): return parser.parse(source, text)


async def process_message(event):

    failed = False

    try:

        text = event.raw_text or ""

        # Telethon exposes chat_id on both a live NewMessage event and
        # a plain Message object returned by iter_messages() (used
        # during startup recovery -- see app.handlers.telegram), so
        # this works identically on both call paths.
        chat_id = getattr(event, "chat_id", None)

        # A monitored chat can be a channel/supergroup (``title``) or a
        # user/bot such as Arab Lance (``first_name``/``last_name``/
        # ``username``). Reading ``chat.title`` directly raised
        # AttributeError for bot chats, so recovery stopped on its first
        # message and never wrote a job. The configured route is what
        # actually selects the parser below; this label is the fallback.
        source = chat_display_name(getattr(event, "chat", None), fallback=chat_id)

        route = get_channel_source_routes().get(str(chat_id or "").strip().lower())

        # RTJobs sector channels aggregate several origins in one chat, so
        # their per-message marketplace is decided by the hidden job link,
        # not by CHANNEL_SOURCE_ROUTES (which is per-chat and therefore
        # cannot split origins). Detect the template so a renamed channel
        # still gets the RTJobs parser, then let apply_rtjobs_routing pick
        # the allow-listed origin or mark the message skipped.
        is_rtjobs = looks_like_rtjobs(source, text)
        job = parse_job(route or ("RTJobs" if is_rtjobs else source), text)
        job["source"] = route or CHANNELS_SOURCE_ID

        if is_rtjobs and not route:
            apply_rtjobs_routing(job, getattr(event, "entities", None))
            if job.get("skip"):
                # A non-allow-listed origin (Indeed, Naukrigulf, ...) or a
                # post without a hidden job link. Confirming it as handled
                # keeps the watermark contiguous so one irrelevant post can
                # never stall the whole sector channel.
                print(
                    f"[RTJOBS] Skipped message {getattr(event, 'id', '')} "
                    f"from {chat_id}: {job.get('skip_reason', 'unsupported origin')}"
                )
                return True

        buttons = getattr(event, "buttons", None)

        if not job["url"] and buttons:

            for row in buttons:

                for button in row:

                    url = getattr(button, "url", None)

                    if not url:

                        inner_button = getattr(button, "button", None)
                        url = getattr(inner_button, "url", None)

                    if url:

                        job["url"] = url
                        break

                if job["url"]:
                    break

        await process_job(
            job=job,
            job_id=str(event.id),
            # The parser receives the channel title above for
            # source-specific parsing; the durable source label is the
            # shared channel source ID. The numeric chat_id remains the
            # stable internal identity used to derive job_uuid.
            identity_source=str(chat_id) if chat_id is not None else source,
        )

        # Callers use this explicit result to decide whether source
        # state may advance. A caught processing error must never look
        # like a successful message.
        return True

    except Exception as e:

        failed = True

        if not isinstance(e, (ClassificationPendingError, DetailEnrichmentPendingError)):
            # A ClassificationPendingError is expected control-flow: the
            # job is durably parked as Pending/claimed on another path
            # (attempt another process_job() caller owns), and any
            # underlying LLM/provider failure was already audited exactly
            # where it happened (see app.services.job_processor.process_job).
            #
            # A DetailEnrichmentPendingError is the RTJobs detail-fetch
            # hold: the message must be retried, not retired, until the
            # page is fetched or the attempt cap is reached. Neither is a
            # crash, so recording them as generic "Message Processor"
            # system errors would only duplicate the audit trail. Both
            # still count as "not processed" below, so callers never
            # advance the watermark/barrier on them.
            await logger.log_error("Message Processor", e)

    finally:

        # process_job() already saves once, on the single logger
        # thread, on its own happy/handled-error path. This is only a
        # safety net for the case where something raised *before*
        # process_job got a chance to (e.g. parse_job itself failing)
        # -- so any log_error() write above still reaches disk.
        # Skipped on the normal path to avoid an extra write per
        # message. Routed through logger.run() (the same single
        # dedicated thread every other database access uses -- see
        # app.services.logger.DBLogger.run) rather than a bare asyncio.to_thread(),
        # so this save can never overlap with another job's log write.
        if failed:
            try:
                await logger.save()
            except Exception as e:
                await logger.log_error("Logger", e)

    return False
