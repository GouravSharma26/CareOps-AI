"""Reusable agency-local Monday 00:00 interval-splitting utilities with DST awareness."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class WeekIntervalSlice:
    """Portion of `[start_at, end_at)` falling inside one agency-local Mon–Sun week."""

    week_key: str
    week_start_utc: datetime
    week_end_utc: datetime
    slice_start_utc: datetime
    slice_end_utc: datetime
    minutes: int


def split_interval_by_agency_weeks(
    *,
    start_at: datetime,
    end_at: datetime,
    agency_timezone: str,
) -> list[WeekIntervalSlice]:
    """Split `[start_at, end_at)` across every agency-local Monday 00:00 boundary.

    Elapsed working minutes inside each calendar week are computed in UTC between
    the clipped endpoints, so DST spring-forward (167h week) and fall-back (169h week)
    transitions count actual physical minutes worked rather than wall-clock arithmetic.
    Raises `ZoneInfoNotFoundError` when `agency_timezone` is not a valid IANA zone.
    """
    tz = ZoneInfo(agency_timezone)
    cur_utc = start_at.astimezone(UTC)
    end_utc = end_at.astimezone(UTC)
    if end_utc <= cur_utc:
        return []

    slices: list[WeekIntervalSlice] = []
    while cur_utc < end_utc:
        local_cur = cur_utc.astimezone(tz)
        monday_date = local_cur.date() - timedelta(days=local_cur.weekday())
        next_monday_date = monday_date + timedelta(days=7)

        # Agency-local Monday 00:00 boundaries avoid 01:00–03:00 DST fold/gap ambiguity.
        week_start_utc = datetime(
            monday_date.year, monday_date.month, monday_date.day, 0, 0, 0, tzinfo=tz
        ).astimezone(UTC)
        week_end_utc = datetime(
            next_monday_date.year,
            next_monday_date.month,
            next_monday_date.day,
            0,
            0,
            0,
            tzinfo=tz,
        ).astimezone(UTC)

        slice_end_utc = min(end_utc, week_end_utc)
        elapsed_minutes = int((slice_end_utc - cur_utc).total_seconds() // 60)
        if slice_end_utc > cur_utc:
            slices.append(
                WeekIntervalSlice(
                    week_key=week_start_utc.isoformat(),
                    week_start_utc=week_start_utc,
                    week_end_utc=week_end_utc,
                    slice_start_utc=cur_utc,
                    slice_end_utc=slice_end_utc,
                    minutes=elapsed_minutes,
                )
            )
        cur_utc = slice_end_utc

    return slices


def compute_agency_week_bounds(
    *,
    reference_utc: datetime,
    agency_timezone: str,
) -> tuple[datetime, datetime]:
    """Return `[week_start_utc, week_end_utc)` for `reference_utc` in `agency_timezone`."""
    tz = ZoneInfo(agency_timezone)
    local_dt = reference_utc.astimezone(tz)
    monday_date = local_dt.date() - timedelta(days=local_dt.weekday())
    next_monday_date = monday_date + timedelta(days=7)
    week_start_utc = datetime(
        monday_date.year, monday_date.month, monday_date.day, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)
    week_end_utc = datetime(
        next_monday_date.year,
        next_monday_date.month,
        next_monday_date.day,
        0,
        0,
        0,
        tzinfo=tz,
    ).astimezone(UTC)
    return week_start_utc, week_end_utc


def compute_existing_minutes_by_week(
    *,
    spans: list[tuple[datetime, datetime, str]],
    agency_timezone: str,
) -> dict[str, int]:
    """Accumulate existing confirmed/completed minutes into each agency calendar week."""
    totals: dict[str, int] = {}
    for start_at, end_at, status in spans:
        if status not in ("confirmed", "completed"):
            continue
        for sl in split_interval_by_agency_weeks(
            start_at=start_at,
            end_at=end_at,
            agency_timezone=agency_timezone,
        ):
            totals[sl.week_key] = totals.get(sl.week_key, 0) + sl.minutes
    return totals
