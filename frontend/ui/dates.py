"""Times as people read them, in the visitor's own time zone.

The backend sends and expects times with a time zone (ISO 8601). The browser reports its time zone to Streamlit
(st.context.timezone); FALLBACK_TIMEZONE is used when it does not. "Today" is worked out in that zone, so a visit
at 00:30 in Karachi belongs to the right day.
"""

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from ui.settings import get_settings

ONE_DAY = timedelta(days=1)


def browser_timezone() -> str | None:
    """The time zone name the browser reported, when there is one."""
    try:
        return st.context.timezone
    except Exception:  # no browser connected (for example a test run)
        return None


def clinic_zone() -> ZoneInfo:
    """The visitor's time zone, or the fallback when it is unknown or not a real zone name."""
    for name in (browser_timezone(), get_settings().fallback_timezone):
        if name:
            try:
                return ZoneInfo(name)
            except (ZoneInfoNotFoundError, ValueError):
                continue
    return ZoneInfo("UTC")


def parse_moment(value: str) -> datetime:
    """A backend time ("2026-12-16T05:30:00Z") as an aware datetime."""
    return datetime.fromisoformat(value)


def local_moment(value: str) -> datetime:
    return parse_moment(value).astimezone(clinic_zone())


def show_time(value: str) -> str:
    """Only the clock time: 10:30."""
    return local_moment(value).strftime("%H:%M")


def show_day(value: date) -> str:
    """A day: Wed 16 Dec 2026."""
    return value.strftime("%a %d %b %Y")


def show_moment(value: str) -> str:
    """Day and time: Wed 16 Dec 2026, 10:30."""
    moment = local_moment(value)
    return f"{show_day(moment.date())}, {moment.strftime('%H:%M')}"


def today() -> date:
    return datetime.now(clinic_zone()).date()


def at_local(day: date, clock: time) -> datetime:
    """A day and a clock time in the visitor's zone, as one aware moment."""
    return datetime.combine(day, clock, tzinfo=clinic_zone())


def day_bounds(day: date) -> tuple[str, str]:
    """The start of the day and the start of the next day, as backend times (start included, end excluded)."""
    start = at_local(day, time())
    return start.isoformat(), at_local(day + ONE_DAY, time()).isoformat()


def age_on(birth_date: str, on: date) -> int:
    """Age in whole years on a given day."""
    born = date.fromisoformat(birth_date)
    return on.year - born.year - ((on.month, on.day) < (born.month, born.day))
