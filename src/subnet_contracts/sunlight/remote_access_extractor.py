"""Deterministic remote-access extraction from official meeting notices.

The public entry point is :func:`extract_remote_access`. Given the text of a
public meeting notice (plain text, or HTML which is flattened first) it
returns a :class:`RemoteAccess` record with:

- ``meeting_links``: Zoom and Webex join URLs, with the numeric meeting id
  when the URL carries one;
- ``livestreams``: watch-only stream URLs (YouTube, Facebook, Vimeo, Granicus,
  Swagit, ...), plus any other non-meeting URL on a line that talks about a
  livestream or broadcast;
- ``dial_ins``: North American dial-in numbers in E.164 form. A number counts
  when it is written with a ``+`` country code, or when its line or the
  previous non-blank line mentions dialing in / joining by phone;
- ``meeting_ids`` and ``passcodes``: labelled access codes, digits only;
- ``comment_instructions``: sentences that explain how to sign up for or
  submit public comment, with the signup URLs and emails they mention.

Everything is pure text matching: no network access, no clock. Every list is
deduplicated and kept in order of first appearance, so the same notice always
yields the same result.
"""
from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from typing import Any
from urllib.parse import urlsplit

__all__ = ["DialIn", "Livestream", "MeetingLink", "RemoteAccess", "extract_remote_access"]

_MEETING_HOSTS: tuple[tuple[str, str], ...] = (
    ("zoom.us", "zoom"),
    ("zoomgov.com", "zoom"),
    ("webex.com", "webex"),
)

_STREAM_HOSTS: tuple[tuple[str, str], ...] = (
    ("youtube.com", "youtube"),
    ("youtu.be", "youtube"),
    ("facebook.com", "facebook"),
    ("fb.watch", "facebook"),
    ("vimeo.com", "vimeo"),
    ("granicus.com", "granicus"),
    ("swagit.com", "swagit"),
    ("twitch.tv", "twitch"),
    ("livestream.com", "livestream"),
    ("boxcast.tv", "boxcast"),
)

_TOLL_FREE_AREA_CODES = frozenset({"800", "833", "844", "855", "866", "877", "888"})

_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'\[\]{}|\\^`]+", re.IGNORECASE)
_URL_TRAILING = ".,;:!?)'\""
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<![\d\w])(?P<plus>\+)?(?:1[\s.-]?)?\(?(?P<area>[2-9]\d{2})\)?[\s.-]?"
    r"(?P<exchange>[2-9]\d{2})[\s.-]?(?P<line>\d{4})(?!\d)"
)
_DIAL_CONTEXT_RE = re.compile(
    r"\b(?:dial(?:[- ]in)?|dial by|call[- ]in|by (?:tele)?phone|teleconference|"
    r"toll[- ]free|toll|audio(?: only)?|join by phone|phone in)\b",
    re.IGNORECASE,
)
_FAX_RE = re.compile(r"\bfax\b", re.IGNORECASE)
_MEETING_ID_RE = re.compile(
    r"\b(?:meeting|webinar|event|access)\s+(?:id|number|code)\b\s*(?:is\b)?\s*[:#]?\s*"
    r"(\d[\d -]{6,}\d)",
    re.IGNORECASE,
)
_PASSCODE_RE = re.compile(
    r"\b(?:passcode|password)\b\s*(?:is\b)?\s*[:#]?\s*([A-Za-z0-9]{3,20})\b",
    re.IGNORECASE,
)
_ZOOM_ID_PATH_RE = re.compile(r"^/(?:j|w|s|wc/join)/(\d{9,11})(?:/|$)")
_LIVESTREAM_CONTEXT_RE = re.compile(
    r"\b(?:live[- ]?stream(?:ed|ing)?|stream(?:ed|ing)? live|watch live|watch online|"
    r"broadcast|webcast)\b",
    re.IGNORECASE,
)
_COMMENT_TOPIC_RE = re.compile(
    r"\b(?:(?:public|written) comments?|public testimony|testimony|speak(?:er|ers|ing)?|"
    r"address the (?:council|board|commission|committee))\b",
    re.IGNORECASE,
)
_COMMENT_ACTION_RE = re.compile(
    r"(?:\b(?:sign[- ]?up|register(?:ed)?|registration|speaker cards?|request to speak|"
    r"submit(?:ted)?|e-?mail(?:ed)?|raise (?:your|their) hand|deadline|comment form)\b|\*9)",
    re.IGNORECASE,
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"(])")

_HTML_TAG_RE = re.compile(r"<[a-zA-Z/!][^>]*>")
_HTML_ANCHOR_RE = re.compile(
    r"<a\b[^>]*?\bhref\s*=\s*[\"']([^\"']+)[\"'][^>]*>(.*?)</a\s*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_BREAK_RE = re.compile(r"<(?:br|/p|/div|/li|/h[1-6]|/tr|p|div|li)\b[^>]*>", re.IGNORECASE)
_HTML_DROP_RE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class MeetingLink:
    platform: str
    url: str
    meeting_id: str | None = None


@dataclass(frozen=True)
class Livestream:
    platform: str
    url: str


@dataclass(frozen=True)
class DialIn:
    number: str
    toll_free: bool


@dataclass(frozen=True)
class RemoteAccess:
    meeting_links: tuple[MeetingLink, ...] = ()
    livestreams: tuple[Livestream, ...] = ()
    dial_ins: tuple[DialIn, ...] = ()
    meeting_ids: tuple[str, ...] = ()
    passcodes: tuple[str, ...] = ()
    comment_instructions: tuple[str, ...] = ()
    comment_signup_urls: tuple[str, ...] = ()
    comment_emails: tuple[str, ...] = ()

    @property
    def has_remote_access(self) -> bool:
        return bool(self.meeting_links or self.livestreams or self.dial_ins)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _dedupe(values: list[Any]) -> tuple[Any, ...]:
    return tuple(dict.fromkeys(values))


def _html_to_text(text: str) -> str:
    text = _HTML_DROP_RE.sub(" ", text)
    text = _HTML_ANCHOR_RE.sub(lambda m: f"{m.group(2)} {m.group(1)}", text)
    text = _HTML_BREAK_RE.sub("\n", text)
    text = _HTML_TAG_RE.sub(" ", text)
    return html.unescape(text)


def _find_urls(text: str) -> list[str]:
    urls = []
    for match in _URL_RE.finditer(text):
        url = match.group(0).rstrip(_URL_TRAILING)
        if url.lower().startswith("www."):
            url = "https://" + url
        if urlsplit(url).hostname:
            urls.append(url)
    return urls


def _host_platform(url: str, hosts: tuple[tuple[str, str], ...]) -> str | None:
    host = (urlsplit(url).hostname or "").lower()
    for domain, platform in hosts:
        if host == domain or host.endswith("." + domain):
            return platform
    return None


def _meeting_link(url: str, platform: str) -> MeetingLink:
    meeting_id = None
    if platform == "zoom":
        match = _ZOOM_ID_PATH_RE.match(urlsplit(url).path)
        if match:
            meeting_id = match.group(1)
    return MeetingLink(platform=platform, url=url, meeting_id=meeting_id)


def _dial_ins(lines: list[str]) -> list[DialIn]:
    found = []
    previous = ""
    for line in lines:
        if not line.strip():
            continue
        in_context = bool(_DIAL_CONTEXT_RE.search(line) or _DIAL_CONTEXT_RE.search(previous))
        if not _FAX_RE.search(line):
            for match in _PHONE_RE.finditer(line):
                if in_context or match.group("plus"):
                    area = match.group("area")
                    number = f"+1{area}{match.group('exchange')}{match.group('line')}"
                    found.append(DialIn(number=number, toll_free=area in _TOLL_FREE_AREA_CODES))
        previous = line
    return found


def _sentences(text: str) -> list[str]:
    sentences = []
    for paragraph in re.split(r"\n\s*\n", text):
        flat = " ".join(paragraph.split())
        if flat:
            sentences.extend(_SENTENCE_SPLIT_RE.split(flat))
    return sentences


def extract_remote_access(notice: str) -> RemoteAccess:
    """Extract remote attendance and public-comment details from ``notice``.

    ``notice`` is the full notice text; HTML is detected and flattened (anchor
    targets are kept next to their link text). Raises ``TypeError`` for
    non-string input. An empty or unrelated notice yields an empty record.
    """
    if not isinstance(notice, str):
        raise TypeError(f"notice must be a str, got {type(notice).__name__}")
    text = notice.replace("\r\n", "\n").replace("\r", "\n")
    if _HTML_TAG_RE.search(text):
        text = _html_to_text(text)
    lines = text.split("\n")

    meeting_links: list[MeetingLink] = []
    livestreams: list[Livestream] = []
    for line in lines:
        for url in _find_urls(line):
            platform = _host_platform(url, _MEETING_HOSTS)
            if platform:
                meeting_links.append(_meeting_link(url, platform))
                continue
            stream_platform = _host_platform(url, _STREAM_HOSTS)
            if stream_platform is None and _LIVESTREAM_CONTEXT_RE.search(line):
                stream_platform = "other"
            if stream_platform:
                livestreams.append(Livestream(platform=stream_platform, url=url))

    meeting_ids = [re.sub(r"\D", "", m.group(1)) for m in _MEETING_ID_RE.finditer(text)]
    meeting_ids = [mid for mid in meeting_ids if 8 <= len(mid) <= 13]
    meeting_ids += [link.meeting_id for link in meeting_links if link.meeting_id]
    passcodes = [m.group(1) for m in _PASSCODE_RE.finditer(text) if any(c.isdigit() for c in m.group(1))]

    access_urls = {link.url for link in meeting_links} | {stream.url for stream in livestreams}
    instructions: list[str] = []
    signup_urls: list[str] = []
    emails: list[str] = []
    for sentence in _sentences(text):
        if _COMMENT_TOPIC_RE.search(sentence) and _COMMENT_ACTION_RE.search(sentence):
            instructions.append(sentence)
            signup_urls += [url for url in _find_urls(sentence) if url not in access_urls]
            emails += [email.lower() for email in _EMAIL_RE.findall(sentence)]

    return RemoteAccess(
        meeting_links=_dedupe(meeting_links),
        livestreams=_dedupe(livestreams),
        dial_ins=_dedupe(_dial_ins(lines)),
        meeting_ids=_dedupe(meeting_ids),
        passcodes=_dedupe(passcodes),
        comment_instructions=_dedupe(instructions),
        comment_signup_urls=_dedupe(signup_urls),
        comment_emails=_dedupe(emails),
    )
