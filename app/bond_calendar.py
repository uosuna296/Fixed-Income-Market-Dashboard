"""SIFMA US bond market calendar.

Business days follow SIFMA's recommended US bond market schedule (via the
pandas_market_calendars "SIFMAUS" calendar), so bond holidays such as Columbus
Day and Veterans Day count as closed even though stock markets are open.

    from bond_calendar import is_business_day, previous_business_day, closed_reason
"""
import re
from datetime import date, timedelta
from functools import lru_cache

import pandas as pd

try:
    import pandas_market_calendars as mcal
    _CAL = mcal.get_calendar("SIFMAUS")
except ImportError:  # library not installed: fall back to plain weekdays, loudly
    _CAL = None
    import warnings
    warnings.warn("pandas_market_calendars is not installed, so plain weekdays are used and SIFMA bond "
                  "holidays are NOT excluded. Fix: pip install pandas_market_calendars", stacklevel=2)

CALENDAR_OK = _CAL is not None

_START = "1999-01-01"
_END = (date.today() + timedelta(days=3 * 365)).isoformat()
_NAME_FIXES = {"New Years Day US": "New Year's Day", "July 4th": "Independence Day",
               "Dr. Martin Luther King Jr. Day": "Martin Luther King Jr. Day"}


def _as_date(d):
    return pd.Timestamp(d).date()


@lru_cache(maxsize=1)
def _business_days():
    if _CAL is None:
        return pd.bdate_range(_START, _END)
    days = _CAL.valid_days(_START, _END)
    return pd.DatetimeIndex(days.tz_localize(None) if days.tz is not None else days).normalize()


@lru_cache(maxsize=1)
def _day_set():
    return set(_business_days().date)


@lru_cache(maxsize=1)
def holidays():
    """{date: holiday name} for weekdays the bond market is closed."""
    if _CAL is None:
        return {}
    names = {}
    try:
        regular = _CAL.regular_holidays.holidays(_START, _END, return_name=True)
        for d, name in regular.items():
            name = re.sub(r"\s*Starting at \d+", "", str(name)).strip()
            names[d.date()] = _NAME_FIXES.get(name, name)
    except Exception:
        pass
    open_days = _day_set()
    for d in pd.bdate_range(_START, _END).date:  # anything else closed on a weekday
        if d not in open_days and d not in names:
            names[d] = "SIFMA market closure"
    return {d: n for d, n in names.items() if d not in open_days and d.weekday() < 5}


def business_days(start, end):
    """SIFMA business days between start and end (inclusive), as a DatetimeIndex."""
    days = _business_days()
    return days[(days >= pd.Timestamp(start)) & (days <= pd.Timestamp(end))]


def is_business_day(d):
    return _as_date(d) in _day_set()


def previous_business_day(d=None, inclusive=True):
    """The business day on or before d (or strictly before, if inclusive=False). Default: today."""
    d = _as_date(d or date.today())
    if not inclusive:
        d -= timedelta(days=1)
    while d not in _day_set():
        d -= timedelta(days=1)
    return d


def next_business_day(d, inclusive=False):
    d = _as_date(d)
    if not inclusive:
        d += timedelta(days=1)
    while d not in _day_set():
        d += timedelta(days=1)
    return d


def closed_reason(d):
    """Why the bond market is closed on d ('Saturday', 'Christmas'...), or None if it's open."""
    d = _as_date(d)
    if is_business_day(d):
        return None
    if d.weekday() >= 5:
        return d.strftime("%A")
    return holidays().get(d, "SIFMA market holiday")


def dated_folder(root, d):
    """root/YYYY/MM for the given date (created if needed)."""
    d = _as_date(d)
    folder = root / f"{d:%Y}" / f"{d:%m}"
    folder.mkdir(parents=True, exist_ok=True)
    return folder
