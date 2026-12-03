import re

from .common import _extract_url, _fallback_title, _normalize_description

# A one-line post has no separate body line. When that line is only a
# link, taking the first line as the title (the default behavior) titles
# the job with the raw URL itself. Use a neutral label instead.
_LINK_ONLY_TITLE = "Job opportunity"

# A cleaned one-line body longer than this is split into a headline title
# plus the full text as the description, so the card is not just one long
# title and the description is not empty.
_SINGLE_LINE_TITLE_LIMIT = 100

_URL_RE = re.compile(r"https?://\S+")


def _strip_urls(text: str) -> str:
    """Remove embedded http(s) URLs and collapse the leftover whitespace."""
    return re.sub(r"\s{2,}", " ", _URL_RE.sub(" ", text)).strip()


def _headline(text: str) -> str:
    """Return a short, readable headline from a one-line body."""
    for separator in (". ", "? ", "! ", " | ", " - ", " – ", " — ", ": ", ", "):
        if separator in text:
            candidate = text.split(separator, 1)[0].strip()
            if candidate:
                return candidate
    if len(text) <= _SINGLE_LINE_TITLE_LIMIT:
        return text
    return text[:_SINGLE_LINE_TITLE_LIMIT].rsplit(" ", 1)[0].rstrip(" ,;:-")


def _single_line_fields(line: str) -> tuple[str, str]:
    """Split a one-line post into (title, description).

    One-line posts are either a bare link or a sentence carrying a link.
    Neither has a separate body line, so the generic first-line-as-title
    split would put the raw URL (or the whole sentence including it) into
    the title and leave the description empty.
    """
    line = line.strip()
    if not _URL_RE.search(line):
        return line, ""

    text = _strip_urls(line)
    if not text:
        return _LINK_ONLY_TITLE, ""
    if len(text) <= _SINGLE_LINE_TITLE_LIMIT:
        return text, ""
    return _headline(text), text


def parse(source: str, text: str) -> dict[str, str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    meaningful = [line for line in lines if line.strip()]

    # Single-line posts: there is no body line to take as the description,
    # so handle the line explicitly instead of dumping it all into the
    # title (and, for a bare link, putting a raw URL in the title).
    if len(meaningful) <= 1:
        single = meaningful[0].strip() if meaningful else ""
        title, description = _single_line_fields(single)
        return {
            "title": title,
            "description": description,
            "budget": "",
            "url": _extract_url(text),
            "source": source,
            "raw_text": text,
        }

    title = _fallback_title(text)
    title_index = next((i for i, line in enumerate(lines) if line.strip()), None)
    description_text = "\n".join(lines[title_index + 1:]) if title_index is not None else ""
    return {
        "title": title,
        "description": _normalize_description(description_text),
        "budget": "",
        "url": _extract_url(text),
        "source": source,
        "raw_text": text,
    }
