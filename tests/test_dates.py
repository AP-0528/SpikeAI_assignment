"""Relative dates are worked out from the data's last date, not today."""
from datetime import date

import pytest

from app.dates import (DateRangeError, Period, last_complete_week, previous_period,
                       resolve_named_period, utc_to_local_date, validate_range, week_calendar)

SAMPLE = Period(date(2026, 10, 12), date(2026, 12, 6))  # data ends on a Sunday


def test_last_week_matches_brief():
    lw = resolve_named_period("last_week", SAMPLE)
    assert (lw.start, lw.end) == (date(2026, 11, 30), date(2026, 12, 6))
    wbl = resolve_named_period("week_before_last", SAMPLE)
    assert (wbl.start, wbl.end) == (date(2026, 11, 23), date(2026, 11, 29))


def test_last_week_when_data_ends_midweek():
    data = Period(date(2026, 10, 12), date(2026, 12, 9))  # Wednesday
    lw = last_complete_week(data)
    assert (lw.start, lw.end) == (date(2026, 11, 30), date(2026, 12, 6))
    assert lw.start.weekday() == 0 and lw.end.weekday() == 6


def test_last_week_when_data_ends_monday():
    data = Period(date(2026, 10, 12), date(2026, 12, 7))
    assert last_complete_week(data).end == date(2026, 12, 6)


def test_no_complete_week():
    with pytest.raises(DateRangeError):
        last_complete_week(Period(date(2026, 12, 2), date(2026, 12, 6)))


def test_previous_period_same_length():
    p = Period(date(2026, 11, 1), date(2026, 11, 10))
    pp = previous_period(p)
    assert (pp.start, pp.end, pp.days) == (date(2026, 10, 22), date(2026, 10, 31), 10)


@pytest.mark.parametrize("start,end", [
    ("2026-12-07", "2026-12-13"),  # fully after the data
    ("2026-01-01", "2026-01-07"),  # fully before
])
def test_out_of_range_is_an_error_not_zeros(start, end):
    with pytest.raises(DateRangeError, match="No data"):
        validate_range(start, end, SAMPLE)


def test_partial_overlap_is_refused():
    with pytest.raises(DateRangeError, match="partly covered"):
        validate_range("2026-12-01", "2026-12-10", SAMPLE)


def test_inverted_and_malformed_ranges():
    with pytest.raises(DateRangeError):
        validate_range("2026-12-06", "2026-12-01", SAMPLE)
    with pytest.raises(DateRangeError):
        validate_range("last tuesday", "2026-12-01", SAMPLE)


def test_named_periods():
    assert resolve_named_period("last_7_days", SAMPLE).start == date(2026, 11, 30)
    m = resolve_named_period("last_month", SAMPLE)
    assert (m.start, m.end) == (date(2026, 11, 1), date(2026, 11, 30))
    assert resolve_named_period("previous week", SAMPLE).end == date(2026, 11, 29)
    with pytest.raises(DateRangeError):
        resolve_named_period("next_quarter", SAMPLE)


def test_last_month_when_data_ends_on_month_end():
    m = resolve_named_period("last_month", Period(date(2026, 10, 1), date(2026, 11, 30)))
    assert (m.start, m.end) == (date(2026, 11, 1), date(2026, 11, 30))


def test_weekday_calendar_maps_tuesday():
    cal = week_calendar(resolve_named_period("last_week", SAMPLE))
    assert {d["weekday"]: d["date"] for d in cal}["Tuesday"] == "2026-12-01"


def test_utc_timestamps_convert_to_account_date():
    # Early morning UTC on 2 Dec is still 1 Dec in New York.
    assert utc_to_local_date("2026-12-02T03:00:00Z", "America/New_York") == date(2026, 12, 1)
    assert utc_to_local_date("2026-12-01T14:05:00Z", "America/New_York") == date(2026, 12, 1)
    assert utc_to_local_date("2026-12-02T03:00:00Z", "Asia/Tokyo") == date(2026, 12, 2)
