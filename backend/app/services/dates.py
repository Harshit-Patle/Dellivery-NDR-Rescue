"""IST date helpers for NDR re-attempt scheduling.

Rule from client brief & TMS API docs:
- Re-attempt dates: today to 3 days ahead (IST), NO Sundays.
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))

WEEKDAY_NAMES_EN = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

# Weekday index mapping (Monday=0 .. Sunday=6) across English, Hinglish, Hindi & Tamil.
_WEEKDAY_PATTERNS: list[tuple[int, re.Pattern[str]]] = [
    (0, re.compile(r"(?i)(\bmonday\b|\bmon\b|\bsomwar\b|\bsomvaar\b|सोमवार|திங்கள்|திங்கட்கிழமை)")),
    (1, re.compile(r"(?i)(\btuesday\b|\btue\b|\btues\b|\bmangalwar\b|\bmangalvaar\b|मंगलवार|செவ்வாய்|செவ்வாய்க்கிழமை)")),
    (2, re.compile(r"(?i)(\bwednesday\b|\bwed\b|\bbudhwar\b|\bbudhvaar\b|बुधवार|புதன்|புதன்கிழமை)")),
    (3, re.compile(r"(?i)(\bthursday\b|\bthu\b|\bthur\b|\bthurs\b|\bguruwar\b|\bguruvaar\b|\bveerwar\b|गुरुवार|वीरवार|வியாழன்|வியாழக்கிழமை)")),
    (4, re.compile(r"(?i)(\bfriday\b|\bfri\b|\bshukrawar\b|\bshukravaar\b|शुक्रवार|வெள்ளி|வெள்ளிக்கிழமை)")),
    (5, re.compile(r"(?i)(\bsaturday\b|\bsat\b|\bshaniwar\b|\bshanivaar\b|शनिवार|சனி|சனிக்கிழமை)")),
    (6, re.compile(r"(?i)(\bsunday\b|\bsun\b|\braviwar\b|\bravivaar\b|\bitwar\b|रविवार|इतवार|ஞாயிறு|ஞாயிற்றுக்கிழமை)")),
]


def parse_weekday_offset(text: str, now: datetime | None = None) -> tuple[int | None, str | None]:
    """Parse an explicit weekday name relative to today (IST).

    Returns:
    - (day_offset, None) when valid (0..3 days ahead, not Sunday)
    - (None, "sunday") when customer asked for Sunday
    - (None, "out_of_range") when weekday is 4..6 days away
    - (None, None) when no weekday name is present
    """
    matched_wd: int | None = None
    for wd, pat in _WEEKDAY_PATTERNS:
        if pat.search(text or ""):
            matched_wd = wd
            break
    if matched_wd is None:
        return None, None
    if matched_wd == 6:
        return None, "sunday"
    base = today_ist(now)
    offset = (matched_wd - base.weekday()) % 7
    if offset > 3:
        return None, "out_of_range"
    return offset, None


_MONTHS: dict[str, int] = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}

_MONTH_ALT = "|".join(sorted(_MONTHS.keys(), key=len, reverse=True))
_ISO_DATE_RE = re.compile(r"(?<!\d)(20\d{2})[-/](0?[1-9]|1[0-2])[-/](0?[1-9]|[12]\d|3[01])(?!\d)")
_DMY_DATE_RE = re.compile(r"(?<!\d)(0?[1-9]|[12]\d|3[01])[/-](0?[1-9]|1[0-2])(?:[/-](20\d{2}))?(?!\d)")
_DAY_MONTH_RE = re.compile(rf"(?i)(?<!\d)(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH_ALT})(?:\s+(20\d{{2}}))?\b")
_MONTH_DAY_RE = re.compile(rf"(?i)\b({_MONTH_ALT})\s+(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)?(?:\s*,?\s*(20\d{{2}}))?(?!\d)")
_ORDINAL_DAY_RE = re.compile(
    r"(?i)(?<!\d)(0?[1-9]|[12]\d|3[01])(?:st|nd|rd|th)\b"
    r"|(?<!\d)(0?[1-9]|[12]\d|3[01])\s*(?:ko|tareekh|tarikh|tarik|तारीख|தேதி)\b"
    r"|^\s*(0?[1-9]|[12]\d|3[01])\s*$"
)


def parse_explicit_date_offset(text: str, now: datetime | None = None) -> tuple[int | None, str | None]:
    """Parse explicit calendar dates relative to today (IST).

    Supports:
    - ISO: 2026-12-26
    - Indian DD/MM or DD-MM (optional YYYY): 26/12, 26-12-2026
    - Named month: 26 Dec, 26th December, Dec 26, 2 Jan
    - Day-of-month in delivery context: 26th, 26 ko, 26 तारीख, or bare "26"

    Returns (day_offset, None) | (None, "sunday") | (None, "out_of_range") | (None, None).
    """
    if not text:
        return None, None
    base = today_ist(now)
    target: date | None = None

    m = _ISO_DATE_RE.search(text)
    if m:
        try:
            target = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None, "out_of_range"

    if target is None:
        m = _DAY_MONTH_RE.search(text)
        if m:
            day_i, mon_i = int(m.group(1)), _MONTHS[m.group(2).lower()]
            yr_i = int(m.group(3)) if m.group(3) else base.year
            try:
                target = date(yr_i, mon_i, day_i)
                if not m.group(3) and (target - base).days < -180:
                    target = date(yr_i + 1, mon_i, day_i)
            except ValueError:
                return None, "out_of_range"

    if target is None:
        m = _MONTH_DAY_RE.search(text)
        if m:
            mon_i, day_i = _MONTHS[m.group(1).lower()], int(m.group(2))
            yr_i = int(m.group(3)) if m.group(3) else base.year
            try:
                target = date(yr_i, mon_i, day_i)
                if not m.group(3) and (target - base).days < -180:
                    target = date(yr_i + 1, mon_i, day_i)
            except ValueError:
                return None, "out_of_range"

    if target is None:
        m = _DMY_DATE_RE.search(text)
        if m:
            day_i, mon_i = int(m.group(1)), int(m.group(2))
            yr_i = int(m.group(3)) if m.group(3) else base.year
            try:
                target = date(yr_i, mon_i, day_i)
                if not m.group(3) and (target - base).days < -180:
                    target = date(yr_i + 1, mon_i, day_i)
            except ValueError:
                return None, "out_of_range"

    if target is None:
        m = _ORDINAL_DAY_RE.search(text)
        if m:
            day_str = m.group(1) or m.group(2) or m.group(3)
            # Avoid false matches on addresses like "2nd Cross" or "1st Floor"
            lowered = text.lower()
            if not re.search(r"\b(?:cross|floor|main|stage|block|phase|street|lane|sector)\b", lowered):
                day_i = int(day_str)
                # Try current month, else next month (handles e.g. "2nd" on Dec 30)
                try:
                    cand = date(base.year, base.month, day_i)
                except ValueError:
                    cand = None
                if cand is None or (cand - base).days < -15:
                    nm = 1 if base.month == 12 else base.month + 1
                    ny = base.year + 1 if base.month == 12 else base.year
                    try:
                        target = date(ny, nm, day_i)
                    except ValueError:
                        return None, "out_of_range"
                else:
                    target = cand

    if target is None:
        return None, None

    delta = (target - base).days
    if delta < 0 or delta > 3:
        return None, "out_of_range"
    if target.weekday() == 6:
        return None, "sunday"
    return delta, None


def today_ist(now: datetime | None = None) -> date:
    if now is None:
        return datetime.now(IST).date()
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc).astimezone(IST).date()
    return now.astimezone(IST).date()


def valid_reattempt_dates(now: datetime | None = None) -> list[date]:
    """Return all allowed re-attempt dates (today..+3 days IST, excluding Sunday)."""
    base = today_ist(now)
    return [d for offset in range(4) if (d := base + timedelta(days=offset)).weekday() != 6]


def resolve_reattempt_date(day_offset: int, now: datetime | None = None) -> tuple[date, bool]:
    """Resolve an integer day offset (0..3) into a valid non-Sunday IST date.

    Returns (resolved_date, shifted_for_sunday).
    """
    base = today_ist(now)
    clamped = max(0, min(3, day_offset))
    target = base + timedelta(days=clamped)
    shifted = False
    if target.weekday() == 6:  # Sunday
        shifted = True
        # Move to Monday if within today..+3 window, otherwise Saturday
        candidate = target + timedelta(days=1)
        if (candidate - base).days <= 3:
            target = candidate
        else:
            target = target - timedelta(days=1)
    return target, shifted


def validate_explicit_date(iso_date: str, now: datetime | None = None) -> tuple[date | None, str | None]:
    """Validate an ISO YYYY-MM-DD date string against TMS IST rules."""
    try:
        d = date.fromisoformat(iso_date)
    except ValueError:
        return None, "invalid_format"
    base = today_ist(now)
    delta = (d - base).days
    if delta < 0 or delta > 3:
        return None, "out_of_range"
    if d.weekday() == 6:
        return None, "sunday"
    return d, None


def format_date_human(d: date, language: str = "en") -> str:
    day_name = WEEKDAY_NAMES_EN[d.weekday()]
    return f"{day_name}, {d.strftime('%d %b %Y')}"
