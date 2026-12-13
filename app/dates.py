"""Date handling in code so the model never works out dates itself."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class DateRangeError(ValueError):
    """Requested range is malformed or outside the data."""


def parse_date(value: str | date) -> date:
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip())
    except ValueError as e:
        raise DateRangeError(f"Bad date {value!r}: use YYYY-MM-DD.") from e


@dataclass(frozen=True)
class Period:
    start: date
    end: date
    label: str = ""

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def contains(self, d: str | date) -> bool:
        return self.start <= parse_date(d) <= self.end

    def to_dict(self) -> dict:
        out = {"start": self.start.isoformat(), "end": self.end.isoformat(), "days": self.days}
        if self.label:
            out["label"] = self.label
        return out


def previous_period(p: Period, label: str = "") -> Period:
    """Period of the same length right before this one."""
    end = p.start - timedelta(days=1)
    return Period(end - timedelta(days=p.days - 1), end, label)


def last_complete_week(data: Period) -> Period:
    """Latest full Monday to Sunday week in the data."""
    days_back_to_sunday = (data.end.weekday() + 1) % 7  # days since the last Sunday
    sunday = data.end - timedelta(days=days_back_to_sunday)
    week = Period(sunday - timedelta(days=6), sunday, "last_week")
    if week.start < data.start:
        raise DateRangeError(
            f"The data ({data.start}..{data.end}) does not contain a complete Mon-Sun week.")
    return week


def validate_range(start: str | date, end: str | date, data: Period, label: str = "") -> Period:
    """Check the range is valid and fully covered by the data."""
    s, e = parse_date(start), parse_date(end)
    if s > e:
        raise DateRangeError(f"Start {s} is after end {e}.")
    if e < data.start or s > data.end:
        raise DateRangeError(
            f"No data for {s}..{e}: this client's data covers {data.start}..{data.end}.")
    if s < data.start or e > data.end:
        raise DateRangeError(
            f"{s}..{e} is only partly covered: data covers {data.start}..{data.end}. "
            f"Ask for a range inside it so periods are not compared on missing days.")
    return Period(s, e, label)


# Named periods the model can ask for instead of computing dates.
NAMED_PERIODS = {
    "last_week": "Latest complete Mon-Sun week in the data",
    "week_before_last": "The Mon-Sun week before last_week",
    "last_7_days": "The 7 days ending on the data's last date",
    "previous_7_days": "The 7 days before last_7_days",
    "last_28_days": "The 28 days ending on the data's last date",
    "previous_28_days": "The 28 days before last_28_days",
    "last_month": "Latest complete calendar month in the data",
    "all_data": "The full data range",
}


def resolve_named_period(name: str, data: Period) -> Period:
    key = name.strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {"previous_week": "week_before_last", "prior_week": "week_before_last",
               "the_week_before": "week_before_last", "full_range": "all_data"}
    key = aliases.get(key, key)
    if key == "last_week":
        p = last_complete_week(data)
    elif key == "week_before_last":
        p = previous_period(last_complete_week(data))
    elif key in ("last_7_days", "last_28_days"):
        n = 7 if "7" in key else 28
        p = Period(data.end - timedelta(days=n - 1), data.end)
    elif key in ("previous_7_days", "previous_28_days"):
        n = 7 if "7" in key else 28
        p = previous_period(Period(data.end - timedelta(days=n - 1), data.end))
    elif key == "last_month":
        ends_on_month_end = (data.end + timedelta(days=1)).day == 1
        end = data.end if ends_on_month_end else data.end.replace(day=1) - timedelta(days=1)
        p = Period(end.replace(day=1), end)
    elif key == "all_data":
        p = data
    else:
        raise DateRangeError(
            f"Unknown period {name!r}. Use one of {', '.join(NAMED_PERIODS)} or explicit dates.")
    return validate_range(p.start, p.end, data, label=key)


def week_calendar(p: Period) -> list[dict]:
    """Each day of a period with its weekday so Tuesday maps to a real date."""
    return [{"date": (p.start + timedelta(days=i)).isoformat(),
             "weekday": WEEKDAYS[(p.start + timedelta(days=i)).weekday()]}
            for i in range(p.days)]


def utc_to_local(ts_utc: str, tz_name: str) -> datetime:
    """Turn a UTC timestamp into the account's local time."""
    ts = ts_utc.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(ZoneInfo(tz_name))


def utc_to_local_date(ts_utc: str, tz_name: str) -> date:
    return utc_to_local(ts_utc, tz_name).date()
