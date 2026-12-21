from types import SimpleNamespace

from app.domain.telegram_chats import chat_display_name


def test_chat_display_name_prefers_channel_title():
    chat = SimpleNamespace(title="Nafezly Projects", first_name=None, last_name=None)
    assert chat_display_name(chat, fallback="-100123") == "Nafezly Projects"


def test_chat_display_name_supports_user_and_bot_entities():
    chat = SimpleNamespace(
        title=None,
        first_name="Arab",
        last_name="Lance",
        username="ArabLanceBot",
    )
    assert chat_display_name(chat, fallback="8803139465") == "Arab Lance"


def test_chat_display_name_falls_back_to_username_then_identifier():
    username_only = SimpleNamespace(username="ArabLanceBot")
    assert chat_display_name(username_only, fallback="8803139465") == "ArabLanceBot"
    assert chat_display_name(None, fallback="8803139465") == "8803139465"
