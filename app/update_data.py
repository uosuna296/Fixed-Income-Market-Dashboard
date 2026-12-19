"""Download and store FRED data for the market dashboard.

    python app/update_data.py           # first run downloads full history, later runs only what's new
    python app/update_data.py --full    # re-download everything
    python app/update_data.py --export  # only rebuild the Excel/CSV copies from stored data
    python app/update_data.py --force   # check FRED even if the data was updated moments ago

Needs a free FRED API key in a .env file next to this script:
    FRED_API_KEY=your_key_here

Data is stored in data/market_data.db (SQLite), one row per series per date, and
copied to "data/Market Data.xlsx" and "data/Market Data.csv" after every update so it
can be opened in Excel or Numbers. Each run also archives a dated snapshot of the
latest values, filed by SIFMA business day:
    data/archive/YYYY/MM/Market Snapshot. MM.DD.YY.csv
"""
import fcntl
import hashlib
import os
import re
import sqlite3
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

import warnings
warnings.filterwarnings("ignore", message="urllib3 v2 only supports OpenSSL")  # harmless on macOS's Python
import pandas as pd
import requests
from dotenv import load_dotenv

from bond_calendar import closed_reason, dated_folder, is_business_day, previous_business_day
from series import SERIES, START_DATE

BASE = Path(__file__).resolve().parent.parent   # the project folder (the code lives in app/)
DB_PATH = BASE / "data" / "market_data.db"
XLSX_PATH = BASE / "data" / "Market Data.xlsx"
CSV_PATH = BASE / "data" / "Market Data.csv"
ARCHIVE = BASE / "data" / "archive"
LOCK_PATH = BASE / "data" / ".update.lock"   # hidden; held while an update runs
API = "https://api.stlouisfed.org/fred"
REVISION_DAYS = 120  # re-pull recent history so revised data (payrolls, GDP...) gets updated
META_DAYS = 7        # series details (title, units, frequency) are re-fetched weekly, not every run
FRESH_MINUTES = 60   # an update this recent isn't repeated (nor one earlier today on a market holiday)


def connect(path=DB_PATH):
    path.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(path)
    con.executescript("""
        CREATE TABLE IF NOT EXISTS observations (
            series_id TEXT NOT NULL,
            date      TEXT NOT NULL,
            value     REAL NOT NULL,
            PRIMARY KEY (series_id, date)
        );
        CREATE TABLE IF NOT EXISTS series_meta (
            series_id    TEXT PRIMARY KEY,
            title        TEXT,
            units        TEXT,
            frequency    TEXT,
            fred_updated TEXT,
            pulled_at    TEXT
        );
        CREATE TABLE IF NOT EXISTS update_runs (
            finished_at  TEXT NOT NULL,     -- local time the update started, then when it finished
            complete     INTEGER NOT NULL DEFAULT 1   -- 0 until it ends with every series updated
        );
        CREATE TABLE IF NOT EXISTS published (
            id           INTEGER PRIMARY KEY CHECK (id = 1),
            fingerprint  TEXT                -- the data the Excel/CSV/archive files were last written from
        );
    """)
    if "complete" not in {row[1] for row in con.execute("PRAGMA table_info(update_runs)")}:
        con.execute("ALTER TABLE update_runs ADD COLUMN complete INTEGER NOT NULL DEFAULT 1")
    return con


@contextmanager
def update_lock(path=None):
    """One update at a time: a second launcher waits here for the first to finish, then usually
    finds the data fresh. Two overlapping runs could otherwise save an older download last."""
    path = path or LOCK_PATH
    path.parent.mkdir(exist_ok=True)
    with open(path, "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Another update is running; waiting for it to finish...")
            fcntl.flock(f, fcntl.LOCK_EX)
        yield


def redact(text, api_key):
    """Remove the API key from any text that might be printed."""
    return str(text).replace(api_key, "<FRED_API_KEY>") if api_key else str(text)


class RateLimit:
    """At most `calls` requests in any `per` seconds, shared by all download threads. FRED allows
    120 a minute; staying at 100 leaves room for other runs."""
    def __init__(self, calls=100, per=60.0):
        self.calls, self.per, self.sent, self.lock = calls, per, deque(), threading.Lock()

    def wait(self):
        while True:
            with self.lock:
                now = time.monotonic()
                while self.sent and now - self.sent[0] >= self.per:
                    self.sent.popleft()
                if len(self.sent) < self.calls:
                    self.sent.append(now)
                    return
                pause = self.per - (now - self.sent[0])
            time.sleep(pause)


LIMIT = RateLimit()
RETRY_WAITS = (5, 10, 20, 30, 30)   # seconds; FRED's limit resets within a minute


def fred_get(endpoint, api_key, **params):
    """GET a FRED endpoint. Errors never include the request URL, which carries the API key."""
    params.update(api_key=api_key, file_type="json")
    for attempt in range(len(RETRY_WAITS) + 1):
        LIMIT.wait()
        try:
            r = requests.get(f"{API}/{endpoint}", params=params, timeout=30)
        except requests.RequestException as e:
            raise RuntimeError(f"could not reach FRED ({type(e).__name__})") from None
        if r.status_code == 429:  # rate limited (e.g. another run just used the budget): wait, retry
            if attempt == len(RETRY_WAITS):
                break
            time.sleep(RETRY_WAITS[attempt])
            continue
        if r.status_code == 400:
            try:
                message = r.json().get("error_message", "bad request")
            except ValueError:
                message = "bad request"
            raise ValueError(redact(message, api_key))
        if not r.ok:
            raise RuntimeError(f"FRED returned HTTP {r.status_code} for {endpoint}")
        try:
            return r.json()
        except ValueError:
            raise RuntimeError(f"FRED sent an unreadable response for {endpoint}") from None
    raise RuntimeError("FRED kept rate-limiting the request; try again in a minute.")


def parse_observations(payload):
    """FRED marks missing values with '.', which are skipped."""
    return [(o["date"], float(o["value"])) for o in payload.get("observations", [])
            if o["value"] not in (".", "")]


def last_date(con, series_id):
    row = con.execute("SELECT MAX(date) FROM observations WHERE series_id = ?", (series_id,)).fetchone()
    return row[0]


def store(con, series_id, rows, meta=None, replace_from=None):
    """Upsert rows. With replace_from, the stored rows from that date on are first removed so the
    fetched window replaces them exactly: an observation FRED has withdrawn (or revised to '.')
    disappears instead of surviving forever. Delete and insert share one transaction."""
    with con:
        if replace_from is not None:
            con.execute("DELETE FROM observations WHERE series_id = ? AND date >= ?", (series_id, replace_from))
        con.executemany("INSERT OR REPLACE INTO observations VALUES (?, ?, ?)",
                        [(series_id, d, v) for d, v in rows])
        if meta:
            con.execute("INSERT OR REPLACE INTO series_meta VALUES (?, ?, ?, ?, ?, ?)",
                        (series_id, meta.get("title"), meta.get("units"), meta.get("frequency_short"),
                         meta.get("last_updated"), date.today().isoformat()))


def stored_meta(con, series_id):
    """The stored series details if fetched within META_DAYS (only the frequency is needed here)."""
    row = con.execute("SELECT frequency, pulled_at FROM series_meta WHERE series_id = ?", (series_id,)).fetchone()
    if row and row[0] and row[1] and (date.today() - date.fromisoformat(row[1])).days < META_DAYS:
        return {"frequency_short": row[0]}
    return None


def last_run(con):
    """When the latest update finished, if it completed. A later attempt that failed or stopped
    partway (even a forced one) means the data isn't known to be fresh, so it returns None."""
    row = con.execute("SELECT finished_at, complete FROM update_runs ORDER BY rowid DESC LIMIT 1").fetchone()
    return datetime.fromisoformat(row[0]) if row and row[1] else None


def start_run(con):
    """Record an attempt as incomplete before anything is downloaded; finish_run marks it done."""
    with con:
        return con.execute("INSERT INTO update_runs VALUES (?, 0)",
                           (datetime.now().isoformat(timespec="seconds"),)).lastrowid


def finish_run(con, run_id):
    with con:
        con.execute("UPDATE update_runs SET finished_at = ?, complete = 1 WHERE rowid = ?",
                    (datetime.now().isoformat(timespec="seconds"), run_id))


def recently_updated(con, now=None):
    """The last complete update's time if it makes a new one pointless: under FRESH_MINUTES ago, or
    earlier today when today isn't a SIFMA business day (no new market data comes out)."""
    now, last = now or datetime.now(), last_run(con)
    if last is None:
        return None
    if now - last < timedelta(minutes=FRESH_MINUTES) or (last.date() == now.date() and not is_business_day(now.date())):
        return last
    return None


def update_series(con, series_id, api_key, full=False):
    """Download one series and store it (plan, fetch and save in one go)."""
    return save_series(con, series_id, fetch_series(series_id, api_key, *plan_series(con, series_id, full)))


def plan_series(con, series_id, full=False):
    """What to ask FRED for, from the stored data (database reads stay on the main thread)."""
    # Series details rarely change, so a recent stored copy saves a request per series
    cached = None if full else stored_meta(con, series_id)
    latest = None if full else last_date(con, series_id)
    return cached, latest


def fetch_series(series_id, api_key, cached, latest):
    """The network part only (safe to run several at once): series details unless cached, then
    the observations, checked for completeness before anything is stored."""
    meta = cached or fred_get("series", api_key, series_id=series_id)["seriess"][0]
    # Weekly, monthly and quarterly series are small and get revised far back (CPI's seasonal
    # factors are revised five years back every February), so they are always re-downloaded in
    # full; otherwise a YoY change could divide a revised value by an out-of-date one a year
    # earlier. Daily market series only re-pull the recent revision window.
    daily = meta.get("frequency_short", "D") == "D"
    start = START_DATE if latest is None or not daily else \
        (date.fromisoformat(latest) - timedelta(days=REVISION_DAYS)).isoformat()
    payload = fred_get("series/observations", api_key, series_id=series_id, observation_start=start)
    observations = payload.get("observations") if isinstance(payload, dict) else None
    count = payload.get("count") if isinstance(payload, dict) else None
    # FRED always reports how many observations match (a real integer; True/False don't count).
    # A response without the list or the count, or with fewer observations than the count, is
    # malformed or cut off: using it to reconcile would delete every newer cached value, so the
    # series fails and nothing is changed.
    if not isinstance(observations, list) or type(count) is not int or len(observations) != count:
        got = len(observations) if isinstance(observations, list) else "no"
        raise RuntimeError(f"incomplete or malformed response from FRED ({got} observations, "
                           f"count {count}); nothing was changed")
    # The window always covers data FRED has published before (it starts before the latest stored
    # date, or at the start of the history), so an empty answer is a FRED glitch, not "no news".
    # Likewise a window of nothing but missing-value markers: reconciling it would delete the
    # stored values it covers.
    rows = parse_observations(payload)
    if not rows:
        raise RuntimeError("FRED returned no observations; nothing was changed")
    return {"meta": None if cached else meta, "start": start, "observations": observations, "rows": rows}


def save_series(con, series_id, fetched):
    # Reconcile only the dates FRED actually returned (first observation, '.' markers included), and
    # only once the request has succeeded. Some series are rolling windows (FRED keeps ~10 years of
    # SP500), so deleting from `start` would erase older history that can never be re-fetched; an
    # empty response clears nothing, so a FRED hiccup can't wipe the cache either.
    first = min((o["date"] for o in fetched["observations"]), default=None)
    store(con, series_id, fetched["rows"], fetched["meta"],
          replace_from=max(fetched["start"], first) if first else None)
    return len(fetched["rows"]), last_date(con, series_id)


def fingerprint(con):
    """A checksum of everything the Excel/CSV/archive files show (every observation, the series
    details, and the catalog's names, groups and order), to tell whether they need rewriting."""
    h = hashlib.sha256(repr(list(SERIES.items())).encode())
    for row in con.execute("SELECT series_id, date, value FROM observations ORDER BY series_id, date"):
        h.update(repr(row).encode())
    for row in con.execute("SELECT series_id, title, units, frequency, fred_updated FROM series_meta "
                           "ORDER BY series_id"):
        h.update(repr(row).encode())
    return h.hexdigest()


def published_fingerprint(con):
    row = con.execute("SELECT fingerprint FROM published WHERE id = 1").fetchone()
    return row[0] if row else None


def needs_publish(con, fp):
    """Whether the Excel/CSV copies or the latest archive snapshot are missing or show other data."""
    snapshot = snapshot_path(con)
    return (fp != published_fingerprint(con) or not XLSX_PATH.exists() or not CSV_PATH.exists()
            or (snapshot is not None and not snapshot.exists()))


def publish(con, fp):
    """Write the Excel/CSV copies and the dated archive, then remember which data they show. The
    old record is cleared first, so if anything fails partway the next run writes them all again."""
    with con:
        con.execute("DELETE FROM published")
    export(con)
    archive_snapshot(con)
    with con:
        con.execute("INSERT OR REPLACE INTO published VALUES (1, ?)", (fp,))


@contextmanager
def replacing(path):
    """Write to a hidden temporary file beside `path` and swap it in only when complete, so an
    interrupted write never leaves a half-written file behind."""
    tmp = path.with_name(f".{path.name}.tmp{path.suffix}")
    try:
        yield tmp
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def raw_name(sid):
    """Name for the raw value as stored (no transformation): 'CPI YoY' -> 'CPI',
    'Initial Jobless Claims (K)' -> 'Initial Jobless Claims'. Units come from FRED's metadata."""
    name, _, _, how = SERIES[sid]
    return re.sub(r" (YoY|\([^)]*\))$", "", name) if how else name


# ---------- Excel / CSV copies ----------
def export(con):
    """Write the stored data to Excel (a sheet per group) and CSV (one wide sheet). Raw values as
    published by FRED; price indexes stay as index levels (the dashboard converts them to YoY)."""
    obs = pd.read_sql("SELECT series_id, date, value FROM observations", con, parse_dates=["date"])
    if obs.empty:
        print("Nothing to export yet.")
        return
    meta = pd.read_sql("SELECT * FROM series_meta", con).set_index("series_id")
    wide = obs.pivot(index="date", columns="series_id", values="value").sort_index()
    order = [sid for sid in SERIES if sid in wide.columns]
    wide = wide[order]
    names = {sid: raw_name(sid) for sid in order}

    with replacing(CSV_PATH) as tmp:
        wide.rename_axis("Date").to_csv(tmp, date_format="%Y-%m-%d", float_format="%.4f")

    info = pd.DataFrame({
        "FRED ID": order,
        "Name": [names[s] for s in order],
        "Group": [SERIES[s][1] for s in order],
        "FRED title": [meta.at[s, "title"] if s in meta.index else "" for s in order],
        "Units": [meta.at[s, "units"] if s in meta.index else "" for s in order],
        "Frequency": [meta.at[s, "frequency"] if s in meta.index else "" for s in order],
        "First date": [wide[s].first_valid_index().date() for s in order],
        "Last date": [wide[s].last_valid_index().date() for s in order],
        "Observations": [int(wide[s].count()) for s in order],
        "FRED updated": [meta.at[s, "fred_updated"] if s in meta.index else "" for s in order],
    })
    with replacing(XLSX_PATH) as tmp:
        with pd.ExcelWriter(tmp, engine="openpyxl", datetime_format="yyyy-mm-dd", date_format="yyyy-mm-dd") as xl:
            info.to_excel(xl, sheet_name="Series Info", index=False)
            style_sheet(xl.sheets["Series Info"], [10, 34, 20, 60, 34, 10, 12, 12, 13, 24])
            for group in dict.fromkeys(SERIES[s][1] for s in order):
                cols = [s for s in order if SERIES[s][1] == group]
                sheet = wide[cols].dropna(how="all").rename(columns=names).rename_axis("Date")
                sheet.to_excel(xl, sheet_name=group.replace("&", "and")[:31])
                style_sheet(xl.sheets[group.replace("&", "and")[:31]], [12] + [16] * len(cols))
    print(f"Saved {XLSX_PATH.relative_to(BASE)} and {CSV_PATH.relative_to(BASE)}")


def style_sheet(ws, widths):
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="0B2545")
    ws.freeze_panes = "B2"


# ---------- Dated archive (SIFMA business days) ----------
def snapshot_date(con):
    """The most recent SIFMA business day with Treasury data (None before any data is stored)."""
    latest = con.execute("SELECT MAX(date) FROM observations WHERE series_id = 'DGS10'").fetchone()[0] \
        or con.execute("SELECT MAX(date) FROM observations").fetchone()[0]
    return previous_business_day(latest) if latest else None


def snapshot_path(con, make_folder=False):
    as_of = snapshot_date(con)
    if as_of is None:
        return None
    folder = dated_folder(ARCHIVE, as_of) if make_folder else ARCHIVE / f"{as_of:%Y}" / f"{as_of:%m}"
    return folder / f"Market Snapshot. {as_of:%m.%d.%y}.csv"


def archive_snapshot(con):
    """Save the latest value of every series as of the most recent SIFMA business day with
    Treasury data, to data/archive/YYYY/MM/Market Snapshot. MM.DD.YY.csv."""
    as_of = snapshot_date(con)
    if as_of is None:
        return
    snap = pd.read_sql("""
        SELECT o.series_id, o.date, o.value FROM observations o
        JOIN (SELECT series_id, MAX(date) AS d FROM observations WHERE date <= ? GROUP BY series_id) m
          ON o.series_id = m.series_id AND o.date = m.d""", con, params=(as_of.isoformat(),))
    order = {sid: i for i, sid in enumerate(SERIES)}
    snap = snap[snap.series_id.isin(order)].sort_values("series_id", key=lambda c: c.map(order))
    units = dict(con.execute("SELECT series_id, units FROM series_meta").fetchall())
    out = pd.DataFrame({        # raw values as stored, so raw names and FRED's units (not the dashboard's)
        "As of": as_of.isoformat(),
        "FRED ID": snap.series_id,
        "Name": snap.series_id.map(raw_name),
        "Group": snap.series_id.map(lambda s: SERIES[s][1]),
        "Units": snap.series_id.map(lambda s: units.get(s) or ""),
        "Observation date": snap.date,
        "Value": snap.value.round(4),
    })
    path = snapshot_path(con, make_folder=True)
    with replacing(path) as tmp:
        out.to_csv(tmp, index=False)
    print(f"Archived {path.relative_to(BASE)}  (as of {as_of:%a %m/%d/%y}, latest SIFMA business day with data)")


def main():
    with update_lock():
        run()


def run():
    if "--export" in sys.argv:
        con = connect()
        publish(con, fingerprint(con))
        return
    load_dotenv(BASE / ".env")
    api_key = os.getenv("FRED_API_KEY", "").strip()
    if not re.fullmatch(r"[a-z0-9]{32}", api_key):
        sys.exit("No valid FRED API key found in .env.\n"
                 "Open it with:  open -e .env\n"
                 "and make it one line:  FRED_API_KEY=<your 32-character key>  (no quotes or spaces), then save.")

    full = "--full" in sys.argv
    con = connect()
    last = None if full or "--force" in sys.argv else recently_updated(con)
    if last and needs_publish(con, fingerprint(con)):     # e.g. a file was deleted: rewrite, no download
        publish(con, fingerprint(con))
    if last:
        when = f"{last:%I:%M %p}".lstrip("0")
        minutes = int((datetime.now() - last).total_seconds() // 60)
        print(f"Already up to date: the data was updated at {when} today ({minutes} min ago), so FRED wasn't checked again.\n"
              "To check anyway, run in Terminal from this folder:  .venv/bin/python app/update_data.py --force")
        return
    today = date.today()
    if not is_business_day(today):
        print(f"Note: today is {closed_reason(today)}, not a SIFMA business day. "
              f"Updating anyway to pick up revisions; the archive is filed under the last business day.\n")
    print(f"Updating {len(SERIES)} FRED series into {DB_PATH.relative_to(BASE)}"
          f"{' (full history)' if full else ''}...\n")
    before = fingerprint(con)
    run_id = start_run(con)
    failed = []
    # Downloads run 4 at a time (at most 84 requests in a run, under FRED's 120 a minute; rate
    # limiting is retried); each result is checked and saved here, one series at a time, in order.
    plans = {sid: plan_series(con, sid, full) for sid in SERIES}
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {sid: pool.submit(fetch_series, sid, api_key, *plans[sid]) for sid in SERIES}
        for i, (sid, (name, *_)) in enumerate(SERIES.items(), 1):
            try:
                n, latest = save_series(con, sid, jobs[sid].result())
                print(f"  [{i:2}/{len(SERIES)}] {sid:<14} {name:<36} {n:>6,} obs  latest {latest}")
            except Exception as e:  # keep going so one bad series doesn't stop the update
                failed.append(sid)
                print(f"  [{i:2}/{len(SERIES)}] {sid:<14} FAILED: {redact(e, api_key)}")

    if len(failed) == len(SERIES):
        # Nothing refreshed (no internet, FRED down, key rejected): stop with an error so the build
        # step doesn't publish the old data as if it were current. Stored data is untouched.
        sys.exit("\nEvery series failed to update, so nothing was refreshed and the dashboard was not rebuilt.\n"
                 "Check your internet connection and FRED key, then try again.")
    total = con.execute("SELECT COUNT(*) FROM observations").fetchone()[0]
    after = fingerprint(con)
    changed = after != before
    print(f"\nDone. {total:,} observations stored.")
    if not changed:
        print("No new data: FRED has nothing newer or revised since the last update." if not failed
              else "No new data from the series that did update.")
    if failed:
        print(f"WARNING: {len(failed)} series failed and keep their previous data: {', '.join(failed)}\n"
              "(run again later; FRED occasionally times out). The dashboard shows each one's latest date.")
    # Rewritten whenever they don't show the current data, including after an earlier run stopped
    # between saving new data and writing these files
    if needs_publish(con, after):
        publish(con, after)
    if not failed:                  # a partial update stays marked incomplete, so the next run tries again
        finish_run(con, run_id)


if __name__ == "__main__":
    main()
