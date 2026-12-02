from datetime import datetime, timedelta, timezone

import pytest

from core.utils.jsonHandler import JSONHandler
from core.utils.stringHandler import StringHandler
from core.utils.timezoneHandler import TimezoneHandler as TZ


# ---------- timezone ----------
def test_now_is_timezone_aware_in_both_zones():
    assert TZ.now("UTC").utcoffset() == timedelta(0)
    assert TZ.now("cairo").tzinfo is not None


def test_to_isoformat_utc_and_cairo():
    dt = datetime(2025, 1, 1, 12, 0, tzinfo=timezone.utc)
    assert TZ.to_isoformat(dt).endswith("+00:00")
    assert TZ.to_isoformat(dt, "cairo").startswith("2025-01-01T14:00")


def test_format_datetime_default_and_custom():
    dt = datetime(2025, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
    assert TZ.format_datetime(dt) == "2025-03-04 05:06:07"
    assert TZ.format_datetime(dt, format="%Y") == "2025"


def test_from_isoformat_accepts_t_space_and_date_only():
    assert TZ.from_isoformat("2025-01-01T10:00:00+00:00").hour == 10
    assert TZ.from_isoformat("2025-01-01 10:00:00+00:00").hour == 10
    # date-only is interpreted as midnight Cairo time -> converted to UTC
    assert TZ.from_isoformat("2025-01-01").hour in (21, 22)


def test_from_isoformat_accepts_datetime_and_cairo_target():
    dt = datetime(2025, 1, 1, 10, 0, tzinfo=timezone.utc)
    assert TZ.from_isoformat(dt, "cairo").hour == 12


def test_to_date_strips_time():
    dt = datetime(2025, 1, 1, 10, 30, 5, 99, tzinfo=timezone.utc)
    assert TZ.to_date(dt) == datetime(2025, 1, 1, tzinfo=timezone.utc)


def test_add_helpers_with_explicit_base():
    base = datetime(2025, 1, 1, tzinfo=timezone.utc)
    assert TZ.add_days(2, base) == base + timedelta(days=2)
    assert TZ.add_hours(3, base) == base + timedelta(hours=3)
    assert TZ.add_minutes(-5, base) == base - timedelta(minutes=5)


def test_add_helpers_default_to_now():
    before = TZ.now("UTC")
    assert TZ.add_days(1) > before
    assert TZ.add_hours(1) > before
    assert TZ.add_minutes(1) > before


def test_abs_diff_later_minus_earlier():
    a = datetime(2025, 1, 1, tzinfo=timezone.utc)
    b = a + timedelta(days=2, hours=5)
    assert TZ.get_abs_diff_in_days(b, a) == 2
    assert TZ.get_abs_diff_in_hours(b, a) == 53


@pytest.mark.xfail(
    strict=True,
    raises=AssertionError,
    reason=(
        "KNOWN BUG: get_abs_diff_in_days/hours floor BEFORE abs(), so the result depends "
        "on argument order (2d5h gives 2 one way and 3 the other). An 'absolute "
        "difference' must be symmetric; use abs() on the seconds first."
    ),
)
@pytest.mark.parametrize("func", [TZ.get_abs_diff_in_days, TZ.get_abs_diff_in_hours])
def test_abs_diff_is_symmetric(func):
    a = datetime(2025, 1, 1, tzinfo=timezone.utc)
    b = a + timedelta(days=2, hours=5, minutes=30)
    assert func(a, b) == func(b, a)


def test_abs_diff_defaults_to_now():
    assert TZ.get_abs_diff_in_days(TZ.now("UTC") + timedelta(days=3, hours=1)) == 3
    assert TZ.get_abs_diff_in_hours(TZ.now("UTC") + timedelta(hours=5, minutes=5)) == 5


@pytest.mark.parametrize(
    "delta,expected",
    [
        (timedelta(minutes=-5), None),  # already past
        (timedelta(minutes=30), None),  # under an hour
        (timedelta(hours=1, minutes=5), "1 hour"),
        (timedelta(hours=5, minutes=5), "5 hours"),
        (timedelta(days=1, hours=1), "1 day"),
        (timedelta(days=3, hours=1), "3 days"),
    ],
)
def test_get_due_as_str(delta, expected):
    assert TZ.get_due_as_str(TZ.now("UTC") + delta) == expected


# ---------- strings ----------
def test_random_string_has_requested_length_and_charset():
    s = StringHandler.generate_random_string(32)
    assert len(s) == 32 and s.isalnum()


def test_random_string_embeds_timestamp_when_long_enough():
    s = StringHandler.generate_random_string(32)
    assert s[-14:].isdigit()  # YYYYmmddHHMMSS suffix


def test_short_random_string_is_not_timestamped_and_keeps_length():
    assert len(StringHandler.generate_random_string(8)) == 8


def test_random_number_digits_only():
    n = StringHandler.generate_random_number(6)
    assert len(n) == 6 and n.isdigit()


def test_random_number_rejects_non_positive_length():
    with pytest.raises(ValueError):
        StringHandler.generate_random_number(0)


# ---------- json ----------
def test_json_round_trip():
    assert JSONHandler.parse(JSONHandler.stringify({"a": [1, 2]})) == {"a": [1, 2]}


def test_json_stringify_unserializable_raises_value_error():
    with pytest.raises(ValueError):
        JSONHandler.stringify({"a": object()})


@pytest.mark.parametrize("bad", ["{not json", None])
def test_json_parse_invalid_raises_value_error(bad):
    with pytest.raises(ValueError):
        JSONHandler.parse(bad)
