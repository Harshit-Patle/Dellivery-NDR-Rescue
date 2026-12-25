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
