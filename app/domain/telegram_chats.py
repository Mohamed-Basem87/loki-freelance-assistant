"""Telegram chat-entity display helpers.

Telethon uses different entity classes for chats: channels/supergroups expose
``title``, while users and bots expose ``first_name``/``last_name`` and
``username``. The Telegram ingestion path accepts numeric user/bot IDs as
monitored chats, so any code that reads ``chat.title`` unguarded raises
``AttributeError`` for those sources before a single job can be processed.

Keeping the label derivation here lets the live handler, recovery processor,
and poll-mode parser agree on one duck-typed implementation without importing
the Telethon SDK into the domain or service layers.
"""


def chat_display_name(chat, fallback=""):
    """Return a readable label for a Telethon chat-like entity.

    ``None``/missing entities and test stand-ins are tolerated. Channels and
    supergroups keep their exact ``title`` (load-bearing for Nafezly-style
    source detection); users/bots fall back to their full name, then
    username, then the caller's stable identifier fallback.
    """
    title = getattr(chat, "title", None)
    if title:
        return str(title)

    name = " ".join(
        part.strip()
        for part in (
            getattr(chat, "first_name", None),
            getattr(chat, "last_name", None),
        )
        if part and str(part).strip()
    )
    if name:
        return name

    username = getattr(chat, "username", None)
    if username:
        return str(username)

    return str(fallback or "")
