"""Trade date, market session, and peak-hour bucket for an instant in time (SRS Section 8.2)."""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xcals

from ..config import SessionConfig
from ..enums import MarketSession
from ..models import Execution

PRE_OPEN = time(4, 0)
POST_CLOSE = time(20, 0)        # At or after this time an execution belongs to the next trade date
CALENDAR_START = "1999-01-01"   # Covers the earliest event in the catalogue
FULL_DAY, LAST_HOUR = 390, 60   # Minutes of a normal regular session, and of its last part
MINUTE = timedelta(minutes=1)


@lru_cache(maxsize=4)
def _calendar(name: str):
    return xcals.get_calendar(name, start=CALENDAR_START)


@lru_cache(maxsize=16)
def day_positions(minutes: int) -> tuple[int, ...]:
    """For each minute of a regular session of this length, the minute of a full day (0 to 389) that it is like. The hour before the close always counts as the
    last hour of a full day, so that a day that ends at 13:00 has a busy close as well."""
    return tuple(FULL_DAY - (minutes - m) if minutes - m <= LAST_HOUR else min(m, FULL_DAY - LAST_HOUR - 1) for m in range(minutes))


class SessionClock:
    def __init__(self, config: SessionConfig | None = None):
        self.config = config or SessionConfig()
        self.tz = ZoneInfo(self.config.timezone)
        self._cal = _calendar(self.config.calendar)
        self._hours: dict[date, tuple[datetime, datetime] | None] = {}
        self._limits: dict[tuple[date, str], tuple[datetime, datetime]] = {}

    def hours(self, day: date) -> tuple[datetime, datetime] | None:
        """Regular open and close in UTC, or None when the exchange is closed that day."""
        if day not in self._hours:
            stamp = day.isoformat()
            self._hours[day] = (
                (self._cal.session_open(stamp).to_pydatetime(), self._cal.session_close(stamp).to_pydatetime())
                if self._cal.is_session(stamp) else None
            )
        return self._hours[day]

    def position(self, instant: datetime) -> int | None:
        """The minute of a full trading day that this moment is like, for figures that depend on the time of day. None outside regular hours."""
        hours = self.hours(instant.astimezone(self.tz).date())
        if hours is None or not hours[0] <= instant < hours[1]:
            return None
        return day_positions((hours[1] - hours[0]) // MINUTE)[(instant - hours[0]) // MINUTE]

    def next_session(self, day: date) -> date:
        return self._cal.date_to_session((day + timedelta(days=1)).isoformat(), direction="next").date()

    def sessions_between(self, start: date, end: date) -> list[date]:
        return [s.date() for s in self._cal.sessions_in_range(start.isoformat(), end.isoformat())]

    def session_offset(self, day: date, count: int) -> date:
        """The session `count` sessions away from `day` (or from the next session if `day` is not one)."""
        base = self._cal.date_to_session(day.isoformat(), direction="next" if count >= 0 else "previous")
        return self._cal.session_offset(base, count).date()

    def classify(self, instant: datetime) -> tuple[date, MarketSession]:
        if instant.tzinfo is None:
            raise ValueError("SessionClock needs a timezone-aware datetime")
        local = instant.astimezone(self.tz)
        day, clock = local.date(), local.time()
        if clock >= POST_CLOSE:
            return self.next_session(day), MarketSession.OVERNIGHT
        hours = self.hours(day)
        if hours is None:                                   # Weekend or holiday
            return self.next_session(day), MarketSession.OVERNIGHT
        if clock < PRE_OPEN:
            return day, MarketSession.OVERNIGHT
        opened, closed = hours
        at = instant.astimezone(UTC)
        if at < opened:
            return day, MarketSession.PRE
        if at >= closed:
            return day, MarketSession.POST
        if at < opened + timedelta(minutes=self.config.opening_minutes):
            return day, MarketSession.REGULAR_OPENING
        if at >= closed - timedelta(minutes=self.config.closing_minutes):
            return day, MarketSession.REGULAR_CLOSING
        return day, MarketSession.REGULAR_MIDDAY

    def stamp(self, execution: Execution) -> Execution:
        day, session = self.classify(execution.executed_at)
        return execution.with_(trade_date=day, market_session=session)

    def peak_hours(self, year: int) -> dict[str, str]:
        """The peak hours in words, for explanations. UTC is given as well, because FIX messages use it and it moves with summer time."""
        opening, closing = self.config.opening_minutes, self.config.closing_minutes

        def windows(month: int, tz) -> str:
            opened, closed = self.hours(self.next_session(date(year, month, 14)))
            parts = (opened, opened + timedelta(minutes=opening)), (closed - timedelta(minutes=closing), closed)
            return " and ".join(f"{a.astimezone(tz):%H:%M} to {b.astimezone(tz):%H:%M}" for a, b in parts)
        return {"meaning": f"PEAK: the trade was entered in the first {opening} minutes after the regular open (REGULAR_OPENING) or in the last {closing} minutes "
                           "before the regular close (REGULAR_CLOSING). OFF_PEAK: entered at any other time, also before or after regular hours.",
                "on_a_normal_day": f"{windows(1, self.tz)}, time zone {self.config.timezone}",
                "in_utc": f"{windows(1, UTC)} in winter; {windows(7, UTC)} in summer. Times inside FIX messages are in UTC."}

    def session_limits(self, instant: datetime) -> tuple[datetime, datetime]:
        """Start (included) and end (not included) of the session around an instant, treating regular hours as one session."""
        day, session = self.classify(instant)
        key = (day, "REGULAR" if session.is_regular else session.value)
        if key not in self._limits:
            opened, closed = self.hours(day)
            pre_open, post_close = (datetime.combine(day, at, self.tz).astimezone(UTC) for at in (PRE_OPEN, POST_CLOSE))
            evening_before = datetime.combine(self.session_offset(day, -1), POST_CLOSE, self.tz).astimezone(UTC)
            self._limits[key] = {"REGULAR": (opened, closed), "PRE": (pre_open, opened), "POST": (closed, post_close),
                                 "OVERNIGHT": (evening_before, pre_open)}[key[1]]
        return self._limits[key]

    def same_session(self, a: datetime, b: datetime) -> bool:
        """True when both instants share a trade date and a session."""
        start, end = self.session_limits(b)
        return start <= a < end
