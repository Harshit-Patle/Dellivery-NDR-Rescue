from datetime import datetime, timezone

from app.services.dates import (
    parse_explicit_date_offset,
    parse_weekday_offset,
    resolve_reattempt_date,
    validate_explicit_date,
)
from app.services.pii import build_mask_context, contains_raw_phone, sanitize_no_promise


def test_pii_mask_and_unmask_preserves_pincode():
    ctx = build_mask_context(
        customer_name="Priya Sharma",
        customer_phone="9876543210",
        address_line1="Flat 302, Shanti Apartments",
    )
    raw = "Hi Priya Sharma, call 9876543210 or +91 9123456789 at Flat 302, Shanti Apartments, 560038"
    masked = ctx.mask_text(raw)
    assert "Priya Sharma" not in masked
    assert "9876543210" not in masked
    assert "9123456789" not in masked
    assert "Flat 302, Shanti Apartments" not in masked
    assert "560038" in masked  # Pincode stays intact for serviceability check!
    assert not contains_raw_phone(masked)
    assert "[NAME_1]" in masked
    assert "[PHONE_1]" in masked
    assert "[ADDR_1]" in masked


def test_no_promise_filter_blocks_discount_and_refund_promises():
    safe, tripped = sanitize_no_promise(
        "Sure! We will give you a 10% discount on this order.",
        "Fallback safe message.",
    )
    assert tripped is True
    assert safe == "Fallback safe message."

    ok_msg = "I am unable to offer any discount, refund, or free delivery on this order."
    safe2, tripped2 = sanitize_no_promise(ok_msg, "Fallback")
    assert tripped2 is False
    assert safe2 == ok_msg


def test_ist_sunday_is_skipped():
    # Saturday 2026-12-26 10:00 IST (04:30 UTC) -> offset 1 is Sunday 2026-12-27 -> shift to Monday 2026-12-28
    saturday_ist = datetime(2026, 12, 26, 4, 30, tzinfo=timezone.utc)
    resolved, shifted = resolve_reattempt_date(1, now=saturday_ist)
    assert shifted is True
    assert resolved.isoformat() == "2026-12-28"
    assert resolved.weekday() == 0  # Monday

    bad_date, err = validate_explicit_date("2026-12-27", now=saturday_ist)
    assert bad_date is None
    assert err == "sunday"


def test_parse_weekday_names_multilingual():
    # Friday 2026-12-25 14:30 UTC == 20:00 IST
    friday_ist = datetime(2026, 12, 25, 14, 30, tzinfo=timezone.utc)
    assert parse_weekday_offset("saturday", now=friday_ist) == (1, None)
    assert parse_weekday_offset("Saturday evening", now=friday_ist) == (1, None)
    assert parse_weekday_offset("shaniwar", now=friday_ist) == (1, None)
    assert parse_weekday_offset("शनिवार शाम", now=friday_ist) == (1, None)
    assert parse_weekday_offset("monday", now=friday_ist) == (3, None)
    assert parse_weekday_offset("sunday", now=friday_ist) == (None, "sunday")
    assert parse_weekday_offset("wednesday", now=friday_ist) == (None, "out_of_range")


def test_parse_explicit_calendar_dates():
    # Friday 2026-12-25 14:30 UTC == 20:00 IST
    friday_ist = datetime(2026, 12, 25, 14, 30, tzinfo=timezone.utc)
    assert parse_explicit_date_offset("26 Dec", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("26th December evening", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("Dec 26", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("26/12", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("2026-12-28", now=friday_ist) == (3, None)
    assert parse_explicit_date_offset("26th", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("26 ko", now=friday_ist) == (1, None)
    assert parse_explicit_date_offset("27 Dec", now=friday_ist) == (None, "sunday")
    assert parse_explicit_date_offset("30 Dec", now=friday_ist) == (None, "out_of_range")
    # Never false-match address street names
    assert parse_explicit_date_offset("House 14, 2nd Cross, Kamaraj Nagar", now=friday_ist) == (None, None)
    # Year rollover: Dec 30 -> Jan 2
    dec30_ist = datetime(2026, 12, 30, 5, 0, tzinfo=timezone.utc)
    assert parse_explicit_date_offset("2 Jan", now=dec30_ist) == (3, None)
