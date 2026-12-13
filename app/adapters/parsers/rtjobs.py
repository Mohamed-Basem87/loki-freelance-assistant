"""Parser for RTJobs sector-channel posts.

RTJobs posts are link cards, not prose. The template is::

    🇪🇬 🆕 <title>            (or 🔁 for a repost)
    🏢 <company>
    🕐 Posted ...             (or 🕐 Reposted ... · first seen ...)
    👤 <recruiter> — ...      (optional)
    <blank>
    View

The hidden "View" link is a Telegram text-link entity, not message
text, so the URL is filled in by ``app.domain.telegram_links`` after
parsing. There is no description body here -- the detail page fetched by
the enrichment service supplies it.
"""
import re

from .common import _fallback_title

_HEADER_MARKS = "\u200e\u200f\u202a\u202b\u202c\u202d\u202e\ufeff"
_TITLE_RE = re.compile(
    rf"^[\s{_HEADER_MARKS}]*🇪🇬\ufe0f?\s*(?:🆕\ufe0f?|🔁\ufe0f?)\s*(.+?)\s*$"
)
_COMPANY_RE = re.compile(rf"^[\s{_HEADER_MARKS}]*🏢\ufe0f?\s*(.+?)\s*$")
_POSTED_RE = re.compile(rf"^[\s{_HEADER_MARKS}]*🕐\ufe0f?\s*(.+?)\s*$")
_RECRUITER_RE = re.compile(rf"^[\s{_HEADER_MARKS}]*👤\ufe0f?\s*(.+?)\s*$")


def _match_line(lines, pattern):
    for line in lines:
        match = pattern.match(line)
        if match:
            return match.group(1).strip()
    return ""


def parse(source: str, text: str) -> dict[str, str]:
    lines = (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")

    title = _match_line(lines, _TITLE_RE) or _fallback_title(text)
    company = _match_line(lines, _COMPANY_RE)
    posted = _match_line(lines, _POSTED_RE)
    recruiter = _match_line(lines, _RECRUITER_RE)

    return {
        "title": title,
        "description": "",
        "budget": "",
        "url": "",
        "company": company,
        "posted": posted,
        "recruiter": recruiter,
        "source": source,
        "raw_text": text,
    }
