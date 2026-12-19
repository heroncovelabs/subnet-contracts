"""Parse a municipal public hearing notice into structured fields.

Sunlight on Government module for the plain-text public hearing notices that
municipalities, counties and local boards publish ahead of a hearing.  One
notice is reduced to objective, recorded facts and nothing else: the hearing
body that will sit, the date and time of the hearing, where it is held, the
matter items to be heard, the listed contact and the written-comment
deadline.  Any line that does not carry one of those facts is returned
verbatim (whitespace-collapsed) in :attr:`HearingNotice.unparsed_lines` so
nothing is silently invented or dropped.

Only the Python standard library is used and parsing is fully deterministic:
no "today" lookups, no locale dependence and no network access.  The same
notice text always yields exactly the same :class:`HearingNotice`.

Input normalization
-------------------
Text is normalized before any field is read:

* ``\\r\\n`` and ``\\r`` line endings become ``\\n``;
* HTML character entities are decoded with :func:`html.unescape` so a notice
  published through a content-management system (``&amp;``, ``&nbsp;``,
  ``&#8217;`` and friends) reads the same as its plain-text original;
* runs of whitespace inside a line collapse to one space and blank lines are
  kept only as paragraph boundaries.

Recognized input
----------------
Notices may be labeled lines, prose, or a mix of both, and prose may be
hard-wrapped::

    NOTICE OF PUBLIC HEARING
    The Zoning Board of Appeals will hold a public hearing on Tuesday,
    January 12, 2027 at 7:00 p.m. in the Council Chambers, 100 Main Street.
    Matter: Application 2027-014 for a variance at 12 Oak Ave.
    Contact: Jane Doe, Clerk, (555) 123-4567, clerk@springfield.gov
    Written comments must be received by January 8, 2027.

Consecutive prose lines form one paragraph and are joined with spaces before
sentences are split, so hard-wrapped sentences are read whole.  ``Label:``
lines are read on their own.

Fields
------
``hearing_body``
    The board, commission, council, committee or authority holding the
    hearing.  Taken from a label (``Hearing Body:``, ``Body:``, ``Board:``,
    ``Public Body:``, ``Authority:``, ``Commission:``, ``Committee:``,
    ``Council:``, ``Agency:``, ``Department:``) when present; otherwise from
    prose such as ``The Zoning Board of Appeals will hold a public hearing``,
    from a title line naming the body together with the words "public
    hearing" (``CITY COUNCIL - NOTICE OF PUBLIC HEARING``), or from a short
    line directly below the notice title that names a board, commission,
    council, committee or authority.
``hearing_date`` / ``hearing_time``
    The scheduled date and time.  Dates are read as ``January 12, 2027``
    (optionally after a weekday), ``Jan. 12th, 2027``, ``1/12/2027`` (month
    first) or ``2027-01-12``.  A year is required and impossible dates such
    as ``February 30, 2027`` are ignored.  Times are read as ``7:00 p.m.``,
    ``7 PM``, ``19:00``, ``noon`` and ``midnight``.  A date is the hearing
    date when its sentence mentions a hearing or meeting, or sits on a
    ``Date:``/``Hearing Date:``/``When:`` label line, or stands alone on a
    short header line below the notice title; a labeled ``Time:`` line is
    used when the hearing sentence carries no time.
``location``
    From a ``Location:``/``Place:``/``Where:``/``Venue:``/``Address:`` label
    or from the place named after ``held``/``hold``/``take place``/
    ``convene``/``meet`` ... ``at``/``in`` (a time such as ``at 7 PM`` is
    skipped).  A header line that is an address (a street number or a named
    room or hall) and follows the hearing date also names the location.
``matter_items``
    The matters to be heard, in notice order and de-duplicated.  Taken from
    a ``Matter:``/``Matters:``/``Subject:``/``Item:``/``Items:``/
    ``Agenda:`` label, from numbered or bulleted lines (``1.``, ``2)``,
    ``-``, ``*``, ``•``) and the lines that follow a bare ``Matters:``
    heading, or from the prose after "to consider"/"to hear"/"regarding".
    When no item is found this is an empty tuple.
``contact``
    A :class:`Contact` built from the person and/or phone/email/URL given on
    a ``Contact:``/``Contact Information:``/``Questions:``/``Inquiries:``
    label or a line that says who to contact (``For more information
    contact ...``, ``Please direct questions to ...``).  ``name``, ``phone``,
    ``email`` and ``url`` are filled from the same text and are ``None`` when
    absent.
``written_comment_deadline`` / ``written_comment_deadline_time``
    The deadline for written comment: a date whose sentence mentions
    comments together with a deadline cue (``no later than``, ``until``,
    ``by``, ``due``, ...); its nearest time in the same sentence becomes the
    deadline time when one is given.  A ``Comment Deadline:`` label line is
    honored directly.
``unparsed_lines``
    Every surviving notice line that contributed no field, in original
    order, whitespace-collapsed.

Output shape
------------
:func:`parse_public_hearing_notice` returns a :class:`HearingNotice`.
Missing fields are ``None`` and empty collections are empty tuples.  Use
:meth:`HearingNotice.to_dict` for a JSON-compatible plain mapping (dates use
``YYYY-MM-DD`` and times ``HH:MM``).
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import date, time
from typing import Any

__all__ = ["Contact", "HearingNotice", "parse_public_hearing_notice"]

_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_MONTH_NAME = (
    r"jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?"
    r"|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?"
)
_DATE_RE = re.compile(
    r"(?:\b(?:mon|tues|wednes|thurs|fri|satur|sun)day,?\s+)?(?:"
    rf"\b(?P<month>{_MONTH_NAME})\b\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>\d{{4}})\b"
    r"|(?<![\w/-])(?P<num_month>\d{1,2})/(?P<num_day>\d{1,2})/(?P<num_year>\d{4})(?![\w/-])"
    r"|(?<![\w/-])(?P<iso_year>\d{4})-(?P<iso_month>\d{2})-(?P<iso_day>\d{2})(?![\w/-])"
    r")",
    re.IGNORECASE,
)
_TIME_RE = re.compile(
    r"(?<![\w:.])(?:"
    r"(?P<hour>\d{1,2})(?::(?P<minute>[0-5]\d))?\s*(?P<meridiem>[ap])\.?\s?m\b\.?"
    r"|(?P<hour24>[01]?\d|2[0-3]):(?P<minute24>[0-5]\d)(?![\d:])"
    r"|\b(?P<named>noon|midnight)\b"
    r")",
    re.IGNORECASE,
)

_LABEL_RE = re.compile(
    r"^(?P<label>[A-Za-z][A-Za-z .#/&'()-]{0,40}?)\s*:\s*(?P<value>.*)$"
)
_ABBREVIATIONS = ("No", "Nos", "St", "Ave", "Rd", "Blvd", "Dr", "Ste", "Rm", "Mt", "Jr", "Sr")
_SENTENCE_BREAK_RE = re.compile(
    "".join(rf"(?<!\b{abbr}\.)" for abbr in _ABBREVIATIONS)
    + r"(?<=[.!?])\s+(?=[A-Z])|;\s*|\u2028\s*"
)

_COMMENT_RE = re.compile(r"\bcomments?\b", re.IGNORECASE)
_DEADLINE_CUE_RE = re.compile(
    r"\b(?:deadline|no\s+later\s+than|not\s+later\s+than|on\s+or\s+before"
    r"|until|prior\s+to|by|due|close[sd]?|received?|submitted?)\b",
    re.IGNORECASE,
)
_HEARING_CUE_RE = re.compile(
    r"\b(?:hearings?|meetings?|convene[sd]?|take\s+place|will\s+be\s+held|held\s+on"
    r"|will\s+hold|will\s+meet|will\s+convene)\b",
    re.IGNORECASE,
)

_BODY_LABEL_RE = re.compile(
    r"^(?:hearing\s+|public\s+)?(?:body|board|commission|council|committee|authority"
    r"|agency|department|hearing\s+body)\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_CAP = r"[A-Z][\w.'&-]*"
_CONNECT = r"(?:of|the|and|&|for)"
_BODY_VERB = (
    r"(?i:(?:will\s+)?(?:hold|holds|conduct|conducts|convene|convenes|schedule|schedules))"
)
_BODY_PROSE_RE = re.compile(
    rf"(?P<value>(?:{_CAP})(?:\s+(?:{_CONNECT}\s+)?{_CAP}){{0,6}})"
    rf"\s+{_BODY_VERB}\s+(?i:(?:a\s+|an\s+)?(?:public\s+|joint\s+|regular\s+)?hearing)\b"
)
# "CITY COUNCIL - NOTICE OF PUBLIC HEARING" / "NOTICE OF PUBLIC HEARING - ZONING BOARD"
_BODY_TITLE_RE = re.compile(
    r"^(?P<body>[A-Z][A-Za-z.'&/-]*(?:\s+[A-Za-z.'&/-]+){0,6})\s*"
    r"(?:-|–|—|\|)\s*(?:NOTICE\s+OF\s+)?PUBLIC\s+HEARING\b",
    re.IGNORECASE,
)
_BODY_TITLE_SUFFIX_RE = re.compile(
    r"\bNOTICE\s+OF\s+PUBLIC\s+HEARING\s*(?:-|–|—|\|)\s*"
    r"(?P<body>[A-Z][A-Za-z.'&/-]*(?:\s+[A-Za-z.'&/-]+){0,6})\s*$",
    re.IGNORECASE,
)
_NOTICE_TITLE_RE = re.compile(
    r"^(?:NOTICE\s+OF\s+)?(?:PUBLIC\s+)?(?:HEARING|PUBLIC\s+HEARING)\s*$",
    re.IGNORECASE,
)
# A short line naming a body on its own, e.g. "Zoning Board of Appeals".
_BODY_NAME_WORD = r"(?i:Board|Commission|Council|Committee|Authority|Agency|Department|Trustees)"
_BODY_NAME_CONNECT = r"(?i:of|the|and|for)"
_BODY_NAME_RE = re.compile(
    r"^(?:The\s+)?(?P<body>(?:(?:[A-Z][\w.'-]*|" + _BODY_NAME_CONNECT + r")\s+){0,6}"
    + _BODY_NAME_WORD
    + r"(?:\s+(?i:of)\s+" + _CAP + r"(?:\s+" + _CAP + r"){0,4})?)\s*$"
)

_DATE_LABEL_RE = re.compile(
    r"^(?:hearing\s+|meeting\s+|public\s+)?(?:date|when|day|hearing\s+date|meeting\s+date)\s*:",
    re.IGNORECASE,
)
_TIME_LABEL_RE = re.compile(
    r"^(?:hearing\s+|meeting\s+|start\s+)?(?:time|hour)\s*:", re.IGNORECASE
)
_LOCATION_LABEL_RE = re.compile(
    r"^(?:hearing\s+|meeting\s+)?(?:location|place|where|venue|address|meeting\s+place)"
    r"\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_LOCATION_PROSE_RE = re.compile(
    r"\b(?i:held|holds?|take\s+place|convene[sd]?|meets?|conducted)\b.*?\b(?i:at|in)\s+(?i:the\s+)?"
    r"(?!(?i:\d{1,2}(?::\d{2})?\s*[ap]\.?\s?m\b|\d{1,2}:\d{2}|noon\b|midnight\b))"
    r"(?P<value>[A-Z0-9][^;]*?)"
    r"(?=,?\s+(?i:on|at|beginning|starting|commencing|to\s+consider|for\s+the\s+purpose)\b"
    r"|[.;]?\s*$)"
)
_PLACE_PHRASE_RE = re.compile(
    r"\b(?:in|at)\s+(?:the\s+)?(?P<value>(?=[A-Z])[^;]*?"
    r"(?:Chambers?|Hall|Room|Rm\.?|Annex|Auditorium|Library|Center|Centre|Building|Office)"
    r"[^;]*)$",
)
_ADDRESS_HINT_RE = re.compile(
    r"(?:(?:^|\s)\d+\s+[A-Za-z][\w.'-]*\s+(?:Street|St\.?|Avenue|Ave\.?|Road|Rd\.?"
    r"|Boulevard|Blvd\.?|Drive|Dr\.?|Lane|Ln\.?|Way|Place|Pl\.?|Court|Ct\.?|Circle"
    r"|Terrace|Highway|Hwy\.?|Parkway|Pkwy\.?|Square|Sq\.?)\b)"
    r"|\b(?:Chambers?|Town\s+Hall|City\s+Hall|Village\s+Hall|Room|Rm\.?|Annex"
    r"|Auditorium|Library|Community\s+(?:Center|Room)|Municipal\s+Building"
    r"|Public\s+(?:Library|Meeting\s+Room))\b",
    re.IGNORECASE,
)

_MATTER_LABEL_RE = re.compile(
    r"^(?:matters?|agenda(?:\s+items?)?|items?|subjects?|applications?|cases?"
    r"|petitions?|docket(?:s|\s+items?)?|hearing\s+items?|matter\s+items?)"
    r"\s*(?:no\.?|#)?\s*:\s*(?P<value>.*)$",
    re.IGNORECASE,
)
_MATTER_BULLET_RE = re.compile(
    r"^\s*(?:\(?(?P<num>\d{1,2}|[a-zA-Z])[.)]\)?|[-*•·])\s+(?P<value>\S.*)$"
)
_MATTER_PROSE_RE = re.compile(
    r"\b(?:to\s+(?:consider|hear|discuss|review)|regarding|concerning)\s+"
    r"(?P<value>.+?)(?=[.;]?\s*$)",
    re.IGNORECASE,
)

_CONTACT_LABEL_RE = re.compile(
    r"^(?:contact(?:\s+(?:information|info|person|details))?|questions?|inquiries?"
    r"|for\s+more(?:\s+information)?|additional\s+information|comments?\s+to)"
    r"\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)
_CONTACT_PROSE_RE = re.compile(
    r"\b(?:for\s+more\s+information|questions?\s+(?:may|can|should)\s+be\s+(?:directed|sent)"
    r"|please\s+(?:contact|call|email|e-mail)|direct\s+(?:questions|inquiries)\s+to"
    r"|(?:may\s+be\s+)?(?:submitted|sent|mailed)\s+to"
    r"|contact(?:s)?)\b[:\s,]*(?P<value>.+)$",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE_RE = re.compile(
    r"(?<![\d\w])(?:\+?1[\s.-]?)?\(?(?P<area>\d{3})\)?[\s.-]?"
    r"(?P<exchange>\d{3})[\s.-]?(?P<line>\d{4})(?!\d)"
)
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>\"'()]+", re.IGNORECASE)

_COMMENT_DEADLINE_LABEL_RE = re.compile(
    r"^(?:written\s+|public\s+)?(?:comments?|comment)\s*(?:deadline|due(?:\s+date)?|period)"
    r"\s*:\s*(?P<value>.+)$",
    re.IGNORECASE,
)

_CONTACT_TITLE_WORDS = frozenset(
    {
        "clerk", "clerk's", "secretary", "administrator", "coordinator", "director",
        "planner", "chair", "chairman", "chairwoman", "chairperson", "staff",
        "coordinator's", "officer",
    }
)


@dataclass(frozen=True)
class Contact:
    """Who to contact about a public hearing notice."""

    name: str | None = None
    phone: str | None = None
    email: str | None = None
    url: str | None = None

    def to_dict(self) -> dict[str, str | None]:
        return {
            "name": self.name,
            "phone": self.phone,
            "email": self.email,
            "url": self.url,
        }


@dataclass(frozen=True)
class HearingNotice:
    """Structured facts parsed from one municipal public hearing notice."""

    hearing_body: str | None = None
    hearing_date: date | None = None
    hearing_time: time | None = None
    location: str | None = None
    matter_items: tuple[str, ...] = ()
    contact: Contact | None = None
    written_comment_deadline: date | None = None
    written_comment_deadline_time: time | None = None
    unparsed_lines: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "hearing_body": self.hearing_body,
            "hearing_date": None if self.hearing_date is None else self.hearing_date.isoformat(),
            "hearing_time": None
            if self.hearing_time is None
            else self.hearing_time.strftime("%H:%M"),
            "location": self.location,
            "matter_items": list(self.matter_items),
            "contact": None if self.contact is None else self.contact.to_dict(),
            "written_comment_deadline": None
            if self.written_comment_deadline is None
            else self.written_comment_deadline.isoformat(),
            "written_comment_deadline_time": None
            if self.written_comment_deadline_time is None
            else self.written_comment_deadline_time.strftime("%H:%M"),
            "unparsed_lines": list(self.unparsed_lines),
        }


# --- normalization ----------------------------------------------------------


def _text_lines(text: str) -> list[str]:
    """Normalize entities and whitespace; keep ``""`` as a paragraph break."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    normalized = html.unescape(normalized)
    return [" ".join(raw.split()) for raw in normalized.split("\n")]


def _date_from_match(match: re.Match[str]) -> date | None:
    if match.group("month"):
        parts = (match.group("year"), _MONTHS[match.group("month")[:3].lower()], match.group("day"))
    elif match.group("num_month"):
        parts = (match.group("num_year"), match.group("num_month"), match.group("num_day"))
    else:
        parts = (match.group("iso_year"), match.group("iso_month"), match.group("iso_day"))
    try:
        return date(*(int(part) for part in parts))
    except ValueError:
        return None


def _time_from_match(match: re.Match[str]) -> time | None:
    named = match.group("named")
    if named:
        return time(12) if named.lower() == "noon" else time(0)
    if match.group("hour24"):
        return time(int(match.group("hour24")), int(match.group("minute24")))
    hour = int(match.group("hour"))
    if not 1 <= hour <= 12:
        return None
    hour %= 12
    if match.group("meridiem").lower() == "p":
        hour += 12
    return time(hour, int(match.group("minute") or 0))


def _find_dates(text: str) -> list[tuple[int, int, date]]:
    found: list[tuple[int, int, date]] = []
    for match in _DATE_RE.finditer(text):
        value = _date_from_match(match)
        if value is not None:
            found.append((match.start(), match.end(), value))
    return found


def _first_date(text: str) -> date | None:
    for _, _, value in _find_dates(text):
        return value
    return None


def _nearest_time(text: str, start: int, end: int) -> time | None:
    best: tuple[int, time] | None = None
    for match in _TIME_RE.finditer(text):
        value = _time_from_match(match)
        if value is None:
            continue
        distance = max(match.start() - end, start - match.end(), 0)
        if best is None or distance < best[0]:
            best = (distance, value)
    return None if best is None else best[1]


def _first_time(text: str) -> time | None:
    for match in _TIME_RE.finditer(text):
        value = _time_from_match(match)
        if value is not None:
            return value
    return None


def _split_label(line: str) -> tuple[str | None, str | None]:
    match = _LABEL_RE.match(line)
    if match is None:
        return None, None
    return match.group("label").strip().lower(), match.group("value").strip()


# --- body -------------------------------------------------------------------


_BODY_TRAILING_VERBS = frozenset(
    {"will", "shall", "holds", "hold", "conducts", "conduct", "convenes", "convene",
     "schedules", "schedule", "has", "have"}
)


def _clean_body(value: str) -> str | None:
    body = value.strip(" .;-–—|")
    if body.lower().startswith("the "):
        body = body[4:].strip()
    words = body.split()
    while len(words) > 1 and words[-1].lower() in _BODY_TRAILING_VERBS:
        words.pop()
    body = " ".join(words)
    return body or None


def _body_from_line(line: str) -> str | None:
    match = _BODY_LABEL_RE.match(line)
    if match:
        return _clean_body(match.group("value"))
    match = _BODY_TITLE_RE.match(line)
    if match:
        return _clean_body(match.group("body"))
    match = _BODY_TITLE_SUFFIX_RE.search(line)
    if match:
        return _clean_body(match.group("body"))
    return None


def _body_from_prose(text: str) -> str | None:
    match = _BODY_PROSE_RE.search(text)
    if match is None:
        return None
    return _clean_body(match.group("value"))


# --- location ---------------------------------------------------------------


def _clean_location(value: str) -> str | None:
    location = value.strip(" .,;:")
    return location or None


def _location_from_line(line: str) -> str | None:
    match = _LOCATION_LABEL_RE.match(line)
    if match:
        return _clean_location(match.group("value"))
    return None


def _location_from_prose(text: str) -> str | None:
    match = _LOCATION_PROSE_RE.search(text)
    if match is not None:
        return _clean_location(match.group("value"))
    match = _PLACE_PHRASE_RE.search(text)
    if match is not None:
        return _clean_location(match.group("value"))
    return None


# --- matter items -----------------------------------------------------------


def _split_matter_list(value: str) -> list[str]:
    text = value.strip().strip(".; ")
    if not text:
        return []
    parts = re.split(r"\s*[;|]\s*", text)
    return [part.strip(" .;") for part in parts if part.strip(" .;")]


def _matter_from_label(line: str) -> list[str] | None:
    match = _MATTER_LABEL_RE.match(line)
    if match is None:
        return None
    return _split_matter_list(match.group("value"))


def _matter_from_bullet(line: str) -> str | None:
    match = _MATTER_BULLET_RE.match(line)
    if match is None:
        return None
    value = match.group("value").strip().strip(".; ")
    return value or None


# --- contact ----------------------------------------------------------------


def _contact_from_text(text: str) -> Contact | None:
    value = text.strip(" :;")
    if not value:
        return None
    email = None
    email_match = _EMAIL_RE.search(value)
    if email_match:
        email = email_match.group(0)
        value = value.replace(email_match.group(0), " ")
    phone = None
    phone_match = _PHONE_RE.search(value)
    if phone_match:
        phone = (
            f"({phone_match.group('area')}) "
            f"{phone_match.group('exchange')}-{phone_match.group('line')}"
        )
        value = value[: phone_match.start()] + " " + value[phone_match.end() :]
    url = None
    url_match = _URL_RE.search(value)
    if url_match:
        url = url_match.group(0).rstrip(".,;:)]")
        value = value.replace(url_match.group(0), " ")
    # The remaining text, if any, names the contact.  Keep the first
    # comma-separated fragment (a name before a title or office), after
    # stripping filler words and any word left dangling by the removals.
    name = _contact_name(value)
    if name is None and phone is None and email is None and url is None:
        return None
    return Contact(name=name, phone=phone, email=email, url=url)


def _contact_name(value: str) -> str | None:
    """Return the contact's name from the text left after removing its URLs."""
    cleaned = " ".join(value.split())
    cleaned = cleaned.strip(" ,;/:-")
    if not cleaned:
        return None
    previous = None
    while cleaned != previous:
        previous = cleaned
        cleaned = cleaned.strip(" ,;/:.-")
        cleaned = re.sub(
            r"^(?:please\s+)?(?:contact|call|email|e-mail)\b\s*",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        cleaned = re.sub(r"^the\s+", "", cleaned)
        cleaned = re.sub(r"^to\s+", "", cleaned)
        cleaned = re.sub(
            r"\b(?:at|via|by|email|e-mail|phone|telephone|or|and)\b\s*$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
    first = cleaned.split(",", 1)[0].strip(" .;:")
    if not first:
        return None
    # The name is the leading run of capitalized words ("Town Clerk",
    # "Jane Doe", "Planning Department"); the sentence continues in lower
    # case after it.
    words = first.split()
    name_words: list[str] = []
    for word in words:
        bare = word.strip(" .,;:")
        if not bare or (bare == bare.lower() and bare not in _NAME_CONNECTORS):
            break
        name_words.append(bare)
    if not name_words:
        return None
    if all(word.lower() in _CONTACT_TITLE_WORDS for word in name_words):
        return None
    return " ".join(name_words)


_NAME_CONNECTORS = frozenset({"of", "the", "and", "&", "for", "de", "la"})


def _contact_from_line(line: str) -> Contact | None:
    match = _CONTACT_LABEL_RE.match(line)
    if match:
        return _contact_from_text(match.group("value"))
    match = _CONTACT_PROSE_RE.search(line)
    if match:
        return _contact_from_text(match.group("value"))
    return None


# --- prose helpers ----------------------------------------------------------


def _is_standalone_date_text(text: str) -> bool:
    """True when ``text`` holds nothing but a date (and maybe a weekday/time)."""
    stripped = _DATE_RE.sub(" ", text)
    stripped = _TIME_RE.sub(" ", stripped)
    stripped = re.sub(r"\b(?:on|at|the|of)\b", " ", stripped, flags=re.IGNORECASE)
    stripped = stripped.strip(" .;,-–—")
    return not stripped


def _looks_like_header_date(line: str) -> bool:
    if len(line) > 90:
        return False
    return _is_standalone_date_text(line)


# --- main parser ------------------------------------------------------------


def parse_public_hearing_notice(text: str) -> HearingNotice:
    """Parse a municipal public hearing notice into a :class:`HearingNotice`.

    Raises :class:`TypeError` when ``text`` is not a string.  An empty or
    unrelated notice yields a notice whose fields are all empty and whose
    ``unparsed_lines`` are the surviving input lines.
    """
    if not isinstance(text, str):
        raise TypeError(f"text must be a str, got {type(text).__name__}")
    return _parse_lines(_text_lines(text))


def _parse_lines(raw_lines: list[str]) -> HearingNotice:
    """Extract the fields from already-normalized lines (``""`` = paragraph break)."""
    # Non-empty lines with their position in the original list.
    entries: list[tuple[int, str]] = [
        (index, line) for index, line in enumerate(raw_lines) if line
    ]
    lines = [line for _, line in entries]
    consumed = [False] * len(lines)
    paragraph_starts: set[int] = set()
    previous_raw = -1
    for position, (raw_index, _) in enumerate(entries):
        if raw_index != previous_raw + 1 and position:
            paragraph_starts.add(position)
        previous_raw = raw_index

    hearing_body: str | None = None
    hearing_date: date | None = None
    hearing_time: time | None = None
    location: str | None = None
    matter_items: list[str] = []
    contact: Contact | None = None
    deadline_date: date | None = None
    deadline_time: time | None = None

    matter_list_mode = False
    labeled_indices: set[int] = set()
    prose_indices: list[int] = []

    for position, line in enumerate(lines):
        if _NOTICE_TITLE_RE.match(line):
            consumed[position] = True
            matter_list_mode = False
            continue
        if _split_label(line)[0] is not None:
            labeled_indices.add(position)
            matter_list_mode = False
            if _DATE_LABEL_RE.match(line):
                consumed[position] = True
                found = _first_date(line)
                if found is not None and hearing_date is None:
                    hearing_date = found
                if hearing_time is None:
                    hearing_time = _first_time(line)
            elif _TIME_LABEL_RE.match(line):
                consumed[position] = True
                found_time = _first_time(line)
                if found_time is not None and hearing_time is None:
                    hearing_time = found_time
                found = _first_date(line)
                if found is not None and hearing_date is None:
                    hearing_date = found
            elif _LOCATION_LABEL_RE.match(line):
                consumed[position] = True
                if location is None:
                    location = _location_from_line(line)
            elif _COMMENT_DEADLINE_LABEL_RE.match(line):
                consumed[position] = True
                found = _first_date(line)
                if found is not None and deadline_date is None:
                    deadline_date = found
                    deadline_time = _nearest_time(line, 0, len(line))
            elif _BODY_LABEL_RE.match(line):
                consumed[position] = True
                if hearing_body is None:
                    hearing_body = _body_from_line(line)
            else:
                matter = _matter_from_label(line)
                if matter is not None:
                    consumed[position] = True
                    if matter:
                        matter_items.extend(matter)
                    else:
                        # A bare "Matters:" heading: the list follows.
                        matter_list_mode = True
                    continue
                found_contact = _contact_from_line(line)
                if found_contact is not None:
                    consumed[position] = True
                    if contact is None:
                        contact = found_contact
                    continue
                # An unrecognized label line carries none of the fields and
                # stays in unparsed_lines.
            continue
        if matter_list_mode:
            bullet = _matter_from_bullet(line)
            if bullet is not None:
                consumed[position] = True
                matter_items.append(bullet)
                continue
            # A continuation line of the last matter item.
            if (
                matter_items
                and not _is_headerish(line)
                and not _find_dates(line)
                and not _COMMENT_RE.search(line)
            ):
                consumed[position] = True
                matter_items[-1] = f"{matter_items[-1]} {line}".strip()
                continue
            matter_list_mode = False
        bullet = _matter_from_bullet(line)
        if bullet is not None:
            consumed[position] = True
            matter_items.append(bullet)
            matter_list_mode = True
            continue
        prose_indices.append(position)

    # Join prose lines into paragraphs and scan sentence by sentence.
    prose_paragraphs: list[list[int]] = []
    current: list[int] = []
    for position in prose_indices:
        if current and position in paragraph_starts:
            prose_paragraphs.append(current)
            current = []
        current.append(position)
    if current:
        prose_paragraphs.append(current)

    # A title line naming the body ("NOTICE OF PUBLIC HEARING - ZONING BOARD").
    if hearing_body is None:
        for position in prose_indices:
            match = _BODY_TITLE_RE.match(lines[position]) or _BODY_TITLE_SUFFIX_RE.search(
                lines[position]
            )
            if match is not None:
                hearing_body = _clean_body(match.group("body"))
                consumed[position] = True
                break

    for paragraph in prose_paragraphs:
        for sentence, positions in _prose_sentences(paragraph, lines):
            sentence_used = False
            if hearing_body is None:
                body = _body_from_prose(sentence) or _body_from_line(sentence)
                if body is not None:
                    hearing_body = body
                    sentence_used = True
            if location is None:
                loc = _location_from_prose(sentence)
                if loc is not None:
                    location = loc
                    sentence_used = True
            if contact is None:
                found_contact = _contact_from_line(sentence)
                if found_contact is not None:
                    contact = found_contact
                    sentence_used = True
            is_deadline = bool(
                _COMMENT_RE.search(sentence) and _DEADLINE_CUE_RE.search(sentence)
            )
            for start, end, value in _find_dates(sentence):
                nearest = _nearest_time(sentence, start, end)
                if is_deadline:
                    if deadline_date is None:
                        deadline_date = value
                        deadline_time = nearest
                    sentence_used = True
                elif _HEARING_CUE_RE.search(sentence) or _is_standalone_date_text(sentence):
                    if hearing_date is None or (
                        hearing_time is None and nearest is not None
                    ):
                        if hearing_date is None:
                            hearing_date = value
                        if hearing_time is None and nearest is not None:
                            hearing_time = nearest
                        sentence_used = True
            if sentence_used:
                for position in positions:
                    consumed[position] = True

    # A prose-only matter item ("... to consider an application ...").
    if not matter_items:
        for position in prose_indices:
            match = _MATTER_PROSE_RE.search(lines[position])
            if match is not None:
                value = match.group("value").strip(" .;")
                if value:
                    matter_items.append(value)
                    consumed[position] = True
                    break

    # Body named on its own line right after the notice title.
    if hearing_body is None:
        for position, line in enumerate(lines):
            if consumed[position] or position in labeled_indices:
                continue
            if position and not _NOTICE_TITLE_RE.match(lines[position - 1]):
                continue
            match = _BODY_NAME_RE.match(line)
            if match is not None and len(line) <= 80:
                hearing_body = _clean_body(match.group("body"))
                consumed[position] = True
                break
        else:
            for position, line in enumerate(lines[:4]):
                if consumed[position] or position in labeled_indices:
                    continue
                if _ADDRESS_HINT_RE.search(line):
                    continue
                match = _BODY_NAME_RE.match(line)
                if match is not None and len(line) <= 80:
                    hearing_body = _clean_body(match.group("body"))
                    consumed[position] = True
                    break

    # A line that only repeats the hearing body found from prose.
    if hearing_body is not None:
        for position, line in enumerate(lines):
            if consumed[position] or position in labeled_indices:
                continue
            if _BODY_NAME_RE.match(line) is not None and line.casefold() == hearing_body.casefold():
                consumed[position] = True

    # A bare date line near the top.
    if hearing_date is None:
        for position, line in enumerate(lines):
            if consumed[position] or position in labeled_indices:
                continue
            found = _first_date(line)
            if found is not None and _looks_like_header_date(line):
                hearing_date = found
                if hearing_time is None:
                    hearing_time = _first_time(line)
                consumed[position] = True
                break

    # A header line after the hearing date that names the place.
    if location is None and hearing_date is not None:
        date_position = None
        for position, line in enumerate(lines):
            if _first_date(line) == hearing_date:
                date_position = position
                break
        start = (date_position + 1) if date_position is not None else 0
        for position in range(start, len(lines)):
            if position in labeled_indices:
                continue
            line = lines[position]
            if _address_header(line):
                location = _clean_location(line)
                consumed[position] = True
                break

    return HearingNotice(
        hearing_body=hearing_body,
        hearing_date=hearing_date,
        hearing_time=hearing_time,
        location=location,
        matter_items=tuple(dict.fromkeys(matter_items)),
        contact=contact,
        written_comment_deadline=deadline_date,
        written_comment_deadline_time=deadline_time,
        unparsed_lines=tuple(line for position, line in enumerate(lines) if not consumed[position]),
    )


def _is_headerish(line: str) -> bool:
    return bool(_NOTICE_TITLE_RE.match(line) or _ADDRESS_HINT_RE.search(line))


_HEADER_CONNECTORS = frozenset({"the", "of", "at", "and", "on", "in", "for", "to"})


def _address_header(line: str) -> bool:
    """True when ``line`` reads as a location header rather than a sentence."""
    if len(line) > 100 or _find_dates(line) or _TIME_RE.search(line):
        return False
    if _COMMENT_RE.search(line) or _HEARING_CUE_RE.search(line):
        return False
    if not _ADDRESS_HINT_RE.search(line):
        return False
    words = re.findall(r"[A-Za-z]+", line)
    lower = [
        word for word in words
        if word[:1].islower() and word.lower() not in _HEADER_CONNECTORS
    ]
    return not lower


def _is_all_caps_heading(line: str) -> bool:
    words = re.findall(r"[A-Za-z]+", line)
    return bool(words) and all(word.isupper() for word in words if len(word) > 1)


def _is_body_name_line(line: str) -> bool:
    return len(line) <= 80 and _BODY_NAME_RE.match(line) is not None


def _prose_sentences(
    positions: list[int], lines: list[str]
) -> list[tuple[str, tuple[int, ...]]]:
    """Split a run of wrapped lines into sentences paired with their lines.

    A line ends a sentence when it ends with terminal punctuation; otherwise
    the following line is a hard-wrapped continuation and the lines are joined
    with a space before splitting.
    """
    units: list[list[int]] = []
    for position in positions:
        if not units:
            units.append([position])
            continue
        previous = lines[units[-1][-1]]
        line = lines[position]
        if (
            previous[-1:] in ".!?;:"
            or _is_all_caps_heading(previous)
            or _is_all_caps_heading(line)
            or _is_body_name_line(previous)
            or _is_body_name_line(line)
        ):
            units.append([position])
        else:
            units[-1].append(position)
    sentences: list[tuple[str, tuple[int, ...]]] = []
    for unit in units:
        joined = " ".join(lines[position] for position in unit)
        for sentence in _SENTENCE_BREAK_RE.split(joined):
            sentence = sentence.strip()
            if sentence:
                sentences.append((sentence, tuple(unit)))
    return sentences
