"""Build the interactive fixed income market dashboard from the stored FRED data.

    python app/update_data.py        # refresh data first
    python app/build_dashboard.py    # writes output/YYYY/MM/UO Capital. Fixed Income Market Dashboard. MM.DD.YY.html

The output is one self-contained HTML file (data included) that opens in any
browser. All controls - as-of date, lookback window, standard-deviation bands,
curve comparison dates and the after-tax inputs - run inside the page.
"""
import json
import re
import sqlite3
import sys
import webbrowser
from datetime import date
from pathlib import Path

import pandas as pd

from bond_calendar import CALENDAR_OK, business_days, dated_folder, holidays, previous_business_day
from series import CURVE, DERIVED_SPREADS, SERIES, START_DATE

APP = Path(__file__).resolve().parent           # the code lives in app/
BASE = APP.parent                                # the project folder: data/ and output/ sit here
DB_PATH = BASE / "data" / "market_data.db"
TEMPLATE = APP / "dashboard_template.html"
OUTPUT_ROOT = BASE / "output"
EPOCH = pd.Timestamp("1970-01-01")

# Top marginal state income tax rates (percent) used as presets on the After-Tax page.
# Illustrative only: verify current rates; every value can be overridden in the dashboard.
STATE_TAX = {
    "California": 13.3, "New York": 10.9, "New York City (NY + NYC)": 14.776,
    "New Jersey": 10.75, "Hawaii": 11.0, "District of Columbia": 10.75, "Oregon": 9.9,
    "Minnesota": 9.85, "Massachusetts (incl. 4% surtax)": 9.0, "Vermont": 8.75,
    "Connecticut": 6.99, "Illinois": 4.95, "Pennsylvania": 3.07,
    "Florida": 0.0, "Texas": 0.0, "Washington": 0.0, "Nevada": 0.0, "Tennessee": 0.0,
}
# Muni / Treasury yield ratios (%) by maturity: (rich, average, cheap) - roughly the 10th percentile,
# median and 90th percentile of the past 15+ years. Illustrative; FRED has no muni curve.
MUNI_RATIO_HISTORY = {1: (55, 68, 88), 2: (56, 69, 88), 3: (57, 70, 88), 5: (58, 72, 89), 7: (61, 76, 91),
                      10: (65, 82, 96), 20: (76, 90, 103), 30: (80, 94, 106)}


def load_raw(con):
    df = pd.read_sql("SELECT series_id, date, value FROM observations", con, parse_dates=["date"])
    return {sid: g.set_index("date")["value"].sort_index() for sid, g in df.groupby("series_id")}


def prior(s, offset):
    """The value at exactly `offset` earlier (by calendar date), or NaN if that release is missing."""
    return pd.Series(s.reindex(s.index - offset).values, index=s.index)


def transform(s, how):
    if how == "yoy":
        return ((s / prior(s, pd.DateOffset(years=1)) - 1) * 100).dropna()
    if how == "mom":
        return (s - prior(s, pd.DateOffset(months=1))).dropna()
    if how == "qoq_ann":
        return (((s / prior(s, pd.DateOffset(months=3))) ** 4 - 1) * 100).dropna()
    if how == "thousands":
        return s / 1000
    return s


def pack(s, name, group, kind, bar=False):
    s = s[s.index >= pd.Timestamp(START_DATE)].dropna()
    return {
        "n": name, "g": group, "k": kind, "bar": bar,
        "d": ((s.index - EPOCH).days).tolist(),          # dates as days since 1970 (compact)
        "v": [round(float(v), 4) for v in s.values],
    }


def build_payload(raw):
    series, missing = {}, []
    for sid, (name, group, kind, how) in SERIES.items():
        if sid not in raw or raw[sid].empty:
            missing.append(sid)
            continue
        packed = pack(transform(raw[sid], how), name, group, kind, bar=how in ("mom", "qoq_ann"))
        if not packed["d"]:          # e.g. too little history for a YoY change yet
            missing.append(sid)
            continue
        series[sid] = packed

    for sid, (name, long_leg, short_leg) in DERIVED_SPREADS.items():
        if long_leg in raw and short_leg in raw:
            packed = pack((raw[long_leg] - raw[short_leg]).dropna(), name, "Curve Spreads", "rate")
            if packed["d"]:          # legs with no overlapping dates give nothing to show
                series[sid] = packed

    if not series:
        raise ValueError("No usable observations in the database. Run `python app/update_data.py` "
                         "and check that it downloaded data without errors.")
    latest_date = previous_business_day((EPOCH + pd.Timedelta(days=max(d["d"][-1] for d in series.values()))).date())
    latest = (pd.Timestamp(latest_date) - EPOCH).days
    bdays = business_days(START_DATE, latest_date)
    closed = {(pd.Timestamp(d) - EPOCH).days: name for d, name in holidays().items()
              if pd.Timestamp(START_DATE) <= pd.Timestamp(d) <= pd.Timestamp(latest_date)}
    return {
        "series": series,
        "curve": [[label, years, sid] for label, years, sid in CURVE],
        "latest": latest,
        "bdays": ((bdays - EPOCH).days).tolist(),       # SIFMA business days for the as-of picker
        "holidays": closed,                              # weekday bond-market holidays, by name
        "built": date.today().isoformat(),
        "calendarOk": CALENDAR_OK,
        "stateTax": STATE_TAX,
        "muniHistory": MUNI_RATIO_HISTORY,
    }, missing


def page_html(payload):
    """The finished page: the template with the data embedded."""
    data_json = json.dumps(payload, separators=(",", ":")).replace("</", "<\\/")
    return TEMPLATE.read_text(encoding="utf-8").replace("__DASHBOARD_DATA__", data_json)


def same_page(a, b):
    """True when two built pages hold the same data and code (the build date aside)."""
    strip = lambda html: re.sub(r'"built":"\d{4}-\d\d-\d\d"', "", html)
    return strip(a) == strip(b)


def main():
    if not DB_PATH.exists():
        sys.exit("No data yet. Double-click Update Data.command (or run `python app/update_data.py`) first.")
    with sqlite3.connect(DB_PATH) as con:
        raw = load_raw(con)
    try:
        payload, missing = build_payload(raw)
    except ValueError as e:
        sys.exit(str(e))

    html = page_html(payload)
    as_of = (EPOCH + pd.Timedelta(days=payload["latest"])).date()
    output = dated_folder(OUTPUT_ROOT, as_of) / f"UO Capital. Fixed Income Market Dashboard. {as_of:%m.%d.%y}.html"
    if output.exists() and same_page(output.read_text(encoding="utf-8"), html):
        print(f"Already up to date: {output.relative_to(BASE)} has the same data (as of {as_of:%a %m/%d/%y}),\n"
              "so it was not rebuilt.")
    else:
        output.write_text(html, encoding="utf-8")
        print(f"Built {output.relative_to(BASE)}  ({len(payload['series'])} series, as of {as_of:%a %m/%d/%y}, "
              f"{output.stat().st_size / 1e6:.1f} MB)")
    if missing:
        print(f"Skipped (not downloaded yet, or too little history to show): {', '.join(missing)}")
    if "--no-open" not in sys.argv:
        webbrowser.open(output.as_uri())


if __name__ == "__main__":
    main()
