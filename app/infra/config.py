"""Compatibility configuration surface backed by runtime_config.

Credential validation is lazy: selecting an adapter is what requires that
adapter's credentials. This lets source-only/test processes import the app
without unrelated Telegram/LLM secrets while preserving the existing names
when the environment is configured.
"""
import os
from app.infra.runtime_config import BASE_DIR, RUNTIME, RECOVERY, source_profile, LLM_PROVIDERS, SOURCES
from dotenv import load_dotenv
load_dotenv(BASE_DIR / ".env")

def _require_env(name):
    value = os.getenv(name)
    if not value or not value.strip():
        raise RuntimeError(f"Missing required environment variable: {name}\nPlease set it in your .env file.")
    return value.strip()
def _require_int_env(name):
    try: return int(_require_env(name))
    except ValueError as e: raise RuntimeError(f"Environment variable '{name}' must be an integer.") from e
def _require_channel_ids(name):
    try: return {int(x.strip()) for x in _require_env(name).split(",") if x.strip()}
    except ValueError as e: raise RuntimeError(f"Environment variable '{name}' must contain comma-separated integer IDs.") from e

def get_api_id(): return _require_int_env("API_ID")
def get_api_hash(): return _require_env("API_HASH")
def get_phone_number(): return _require_env("PHONE_NUMBER")
def get_neonize_group_ids():
    """WhatsApp group/chat JIDs the live Neonize worker should ingest.

    Group JIDs are discovered after the first QR login (the worker logs
    every joined group at connect time), then configured here as a
    comma-separated list. An empty list is valid only together with
    ``NEONIZE_ALL_GROUPS=true``; the composition root rejects the
    ambiguous "enabled but nothing selected" case.
    """
    return tuple(
        value.strip()
        for value in os.getenv("NEONIZE_GROUP_IDS", "").split(",")
        if value.strip()
    )
def get_neonize_all_groups():
    """Process messages from every joined WhatsApp group, not just the
    configured JIDs (intended for discovery/first-run deployments)."""
    return os.getenv("NEONIZE_ALL_GROUPS", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
def get_neonize_channel_ids():
    """WhatsApp Channels (newsletters) the live Neonize worker should ingest.

    Channel JIDs are discovered after the first QR login (the worker logs
    every subscribed channel at connect time), then configured here as a
    comma-separated list of ``<id>@newsletter`` JIDs. An empty list is
    valid only together with ``NEONIZE_ALL_CHANNELS=true``; the
    composition root rejects the ambiguous "enabled but nothing selected"
    case.
    """
    return tuple(
        value.strip()
        for value in os.getenv("NEONIZE_CHANNEL_IDS", "").split(",")
        if value.strip()
    )
def get_neonize_all_channels():
    """Process messages from every subscribed WhatsApp Channel, not just
    the configured JIDs (intended for discovery/first-run deployments)."""
    return os.getenv("NEONIZE_ALL_CHANNELS", "").strip().lower() in {
        "1", "true", "yes", "on",
    }
def get_neonize_session_path():
    """SQLite session database used by Neonize (persisted under sessions/)."""
    value = os.getenv("NEONIZE_SESSION_PATH", "").strip()
    if not value:
        return str(BASE_DIR / "sessions" / "neonize.db")
    path = os.path.expanduser(value)
    return path if os.path.isabs(path) else str(BASE_DIR / path)
def get_gemini_api_keys():
    values=list(dict.fromkeys(x.strip() for x in _require_env("GEMINI_API_KEYS").split(",") if x.strip()))
    if not values: raise RuntimeError("GEMINI_API_KEYS is required")
    return values
def get_groq_api_keys():
    """All Groq keys, in order, from a comma-separated GROQ_API_KEY.

    A single key keeps working unchanged; multiple keys enable
    key-by-key rotation in app.llm.groq just like GEMINI_API_KEYS does
    for the Gemini provider.
    """
    values = list(dict.fromkeys(x.strip() for x in _require_env("GROQ_API_KEY").split(",") if x.strip()))
    if not values:
        raise RuntimeError("GROQ_API_KEY is required")
    return values
def get_groq_api_key():
    """Backward-compatible single key: the first configured Groq key."""
    return get_groq_api_keys()[0]
def get_target_channels(): return _require_channel_ids("TARGET_CHANNEL_IDS")

def get_channel_source_routes():
    """Return per-chat marketplace routes, overridable as ``chat=source`` pairs."""
    routes = {}
    configured = os.getenv("CHANNEL_SOURCE_ROUTES", "")
    for entry in configured.split(","):
        entry = entry.strip()
        if not entry:
            continue
        chat_id, separator, source_id = entry.partition("=")
        chat_id, source_id = chat_id.strip().lower(), source_id.strip().lower()
        valid_source_ids = {profile.id.lower() for profile in SOURCES}
        if not separator or not chat_id or source_id not in valid_source_ids:
            raise RuntimeError(
                "CHANNEL_SOURCE_ROUTES must contain comma-separated "
                "chat_id=<configured-source-id> entries."
            )
        routes[chat_id] = source_id
    return routes


# RTJobs coverage is part of the deployment contract, not an optional
# discovery set. Composition validates this list so an old server .env
# cannot silently start the new image with only the legacy channels.
RTJOBS_CHANNEL_IDS = frozenset({
    -1003988370005, -1004425820060, -1004346024868, -1003928516745,
    -1004430427793, -1004481901060, -1004376760849, -1003975819582,
    -1003824971244, -1004291496143, -1004337731566, -1003904330679,
    -1004492020685, -1003970695918, -1004276664107, -1003956530492,
    -1004479897972, -1004356431831, -1003622178672, -1003796556210,
    -1004331636603, -1003300129767, -1004482524685, -1004422066122,
    -1004292712854,
})
# Sources that must each have at least one explicit chat route. Mostaql may
# be served by any number of chats/bots (the two old Telegram channels were
# merged into a single bot), so its route is validated by source id rather
# than by a fixed chat id.
REQUIRED_ROUTED_SOURCES = frozenset({"nafezly", "mostaql"})
# Nafezly still has a single fixed channel identity. Keep this exact route so
# a stale .env cannot silently stop routing it.
REQUIRED_CHANNEL_SOURCE_ROUTES = {
    "-1001335768304": "nafezly",
}

# Backward-compatible values when configured; absent values stay None until an
# adapter is selected and asks for them.
API_ID = int(os.getenv("API_ID")) if os.getenv("API_ID", "").strip().isdigit() else None
API_HASH = os.getenv("API_HASH")
PHONE_NUMBER = os.getenv("PHONE_NUMBER")
GEMINI_API_KEYS = list(dict.fromkeys(x.strip() for x in os.getenv("GEMINI_API_KEYS", "").split(",") if x.strip()))
GROQ_API_KEY = os.getenv("GROQ_API_KEY")
TARGET_CHANNELS = _require_channel_ids("TARGET_CHANNEL_IDS") if os.getenv("TARGET_CHANNEL_IDS") else set()
SESSION_NAME = str(BASE_DIR / "sessions" / "telegram")
NOTIFICATION_RETRY_INTERVAL = RUNTIME.notification_retry_interval

def source_display_name(source):
    profile=source_profile(source)
    return profile.display_name if profile else source
