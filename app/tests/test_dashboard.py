"""Tests for the dashboard's data transforms, storage and calendar. Run: pytest"""
from datetime import date

import pandas as pd
import pytest

import bond_calendar as cal
import build_dashboard as bd
import update_data as ud


def monthly(values, start="2024-01-01", skip=()):
    idx = [d for d in pd.date_range(start, periods=len(values) + len(skip), freq="MS") if str(d.date()) not in skip]
    return pd.Series(values[: len(idx)], index=idx, dtype=float)


# ---------- transforms ----------
def test_yoy_matches_calendar_months_when_a_release_is_missing():
    # 24 months of a steadily rising index, with October 2024 never published
    s = monthly([100 + i for i in range(23)], skip=("2024-10-01",))
    yoy = bd.transform(s, "yoy")
    sep_2025 = pd.Timestamp("2025-09-01")
    assert yoy[sep_2025] == pytest.approx((s[sep_2025] / s[pd.Timestamp("2024-09-01")] - 1) * 100)
    assert pd.Timestamp("2025-10-01") not in yoy.index      # no Oct 2024 base -> no value, not a wrong one


def test_mom_only_uses_the_prior_calendar_month():
    s = monthly([10, 20, 30, 40], skip=("2024-03-01",))      # Jan, Feb, Apr, May
    mom = bd.transform(s, "mom")
    assert mom[pd.Timestamp("2024-02-01")] == 10
    assert pd.Timestamp("2024-04-01") not in mom.index       # March missing: no fake 2-month change
    assert mom[pd.Timestamp("2024-05-01")] == 10


def test_qoq_annualized():
    s = pd.Series([100.0, 101.0], index=pd.to_datetime(["2025-01-01", "2025-04-01"]))
    assert bd.transform(s, "qoq_ann").iloc[0] == pytest.approx((1.01 ** 4 - 1) * 100)


def test_jobless_claims_shown_in_thousands():
    s = pd.Series([193000.0], index=pd.to_datetime(["2026-12-05"]))
    assert bd.transform(s, "thousands").iloc[0] == 193.0


def test_series_catalog_uses_known_transforms():
    known = {None, "yoy", "mom", "qoq_ann", "thousands"}
    assert all(how in known for *_, how in bd.SERIES.values())
    assert bd.SERIES["ICSA"][3] == "thousands"


# ---------- payload ----------
def test_payload_adds_curve_spreads_and_snaps_to_a_business_day():
    days = pd.bdate_range("2026-11-02", "2026-11-13")
    raw = {"DGS10": pd.Series(4.0, index=days), "DGS2": pd.Series(3.5, index=days)}
    payload, missing = bd.build_payload(raw)
    assert "T2S10S" in payload["series"]
    assert payload["series"]["T2S10S"]["v"][-1] == pytest.approx(0.5)
    latest = (bd.EPOCH + pd.Timedelta(days=payload["latest"])).date()
    assert cal.is_business_day(latest)
    assert latest != date(2026, 11, 11)                      # Veterans Day is never an as-of date
    assert "CPIAUCSL" in missing


# ---------- FRED parsing and storage ----------
def test_parse_observations_skips_missing_values():
    payload = {"observations": [{"date": "2026-01-01", "value": "4.1"}, {"date": "2026-01-02", "value": "."}]}
    assert ud.parse_observations(payload) == [("2026-01-01", 4.1)]


def test_store_is_idempotent_and_tracks_latest_date(tmp_path):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1), ("2026-01-05", 4.2)])
    ud.store(con, "DGS10", [("2026-01-05", 4.25)])          # revision replaces, doesn't duplicate
    assert con.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 2
    assert ud.last_date(con, "DGS10") == "2026-01-05"
    assert con.execute("SELECT value FROM observations WHERE date='2026-01-05'").fetchone()[0] == 4.25


# ---------- SIFMA calendar ----------
@pytest.mark.parametrize("day, reason", [("2026-11-11", "Veterans Day"), ("2026-10-12", "Columbus Day"),
                                         ("2026-12-25", "Christmas"), ("2026-12-12", "Saturday")])
def test_bond_market_closures(day, reason):
    assert cal.CALENDAR_OK, "pandas_market_calendars must be installed"
    assert not cal.is_business_day(day)
    assert reason in cal.closed_reason(day)


def test_previous_business_day_skips_holidays_and_weekends():
    assert cal.previous_business_day("2026-11-26") == date(2026, 11, 25)   # Thanksgiving
    assert cal.previous_business_day("2026-12-13") == date(2026, 12, 11)   # Sunday
    assert cal.previous_business_day("2026-12-11") == date(2026, 12, 11)   # open day itself


# ---------- review fixes ----------
def test_payload_skips_series_too_short_to_transform():
    days = pd.bdate_range("2026-11-02", "2026-11-13")
    raw = {"DGS10": pd.Series(4.0, index=days),
           "CPIAUCSL": monthly([300.0, 301.0], start="2026-09-01")}   # 2 months: no YoY possible yet
    payload, missing = bd.build_payload(raw)                         # used to raise IndexError
    assert "CPIAUCSL" not in payload["series"] and "CPIAUCSL" in missing


def test_payload_skips_spreads_whose_legs_never_overlap():
    raw = {"DGS10": pd.Series(4.0, index=pd.bdate_range("2026-11-02", "2026-11-06")),
           "DGS2": pd.Series(3.5, index=pd.bdate_range("2026-11-09", "2026-11-13"))}
    payload, _ = bd.build_payload(raw)
    assert "T2S10S" not in payload["series"]


def test_payload_with_no_usable_data_gives_a_clear_error():
    with pytest.raises(ValueError, match="No usable observations"):
        bd.build_payload({})


def test_raw_names_drop_transformation_labels():
    assert ud.raw_name("CPIAUCSL") == "CPI"
    assert ud.raw_name("PAYEMS") == "Nonfarm Payrolls"
    assert ud.raw_name("ICSA") == "Initial Jobless Claims"            # raw count, not thousands
    assert ud.raw_name("GDPC1") == "Real GDP"
    assert ud.raw_name("DCOILWTICO") == "WTI Crude Oil ($/bbl)"       # untransformed: unchanged


def test_snapshot_labels_raw_values_with_raw_names_and_units(tmp_path, monkeypatch):
    monkeypatch.setattr(ud, "BASE", tmp_path)
    monkeypatch.setattr(ud, "ARCHIVE", tmp_path / "archive")
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-12-11", 4.1)])
    ud.store(con, "CPIAUCSL", [("2026-11-01", 320.5)], {"units": "Index 1982-1984=100"})
    ud.archive_snapshot(con)
    snap = pd.read_csv(next((tmp_path / "archive").rglob("*.csv"))).set_index("FRED ID")
    assert snap.at["CPIAUCSL", "Name"] == "CPI"
    assert snap.at["CPIAUCSL", "Units"] == "Index 1982-1984=100"


def test_refresh_removes_observations_fred_withdrew(tmp_path):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1), ("2026-01-05", 4.2), ("2026-01-06", 4.3)])
    ud.store(con, "DGS10", [("2026-01-06", 4.35)], replace_from="2026-01-05")   # Jan 5 now '.'
    rows = con.execute("SELECT date, value FROM observations ORDER BY date").fetchall()
    assert rows == [("2026-01-02", 4.1), ("2026-01-06", 4.35)]                  # older history kept


@pytest.mark.parametrize("obs", [[], [{"date": "2026-01-02", "value": "."}]])   # nothing / only missing markers
def test_empty_answer_from_fred_is_a_failure_that_keeps_cached_data(tmp_path, monkeypatch, obs):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1)])
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k:
                        {"seriess": [{"title": "new"}]} if endpoint == "series"
                        else {"observations": obs, "count": len(obs)})
    with pytest.raises(RuntimeError, match="no observations"):     # not counted as a fresh update
        ud.update_series(con, "DGS10", "key", full=True)
    assert con.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1
    assert con.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0] == 0


def test_update_reconciles_the_fetched_window(tmp_path, monkeypatch):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1), ("2026-01-05", 4.2)])
    obs = [{"date": "2026-01-02", "value": "4.1"}, {"date": "2026-01-05", "value": "."}]
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k:
                        {"seriess": [{}]} if endpoint == "series" else {"observations": obs, "count": len(obs)})
    ud.update_series(con, "DGS10", "key", full=True)
    assert con.execute("SELECT date FROM observations").fetchall() == [("2026-01-02",)]


def test_full_refresh_keeps_history_older_than_fred_publishes(tmp_path, monkeypatch):
    # FRED keeps only a rolling ~10 years of SP500; older cached rows must survive a --full refresh
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "SP500", [("2010-01-04", 1132.99), ("2016-12-30", 2238.83)])
    obs = [{"date": "2016-12-29", "value": "2249.26"}, {"date": "2016-12-30", "value": "2238.83"}]
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k:
                        {"seriess": [{}]} if endpoint == "series" else {"observations": obs, "count": len(obs)})
    ud.update_series(con, "SP500", "key", full=True)
    dates = [d for (d,) in con.execute("SELECT date FROM observations ORDER BY date")]
    assert dates == ["2010-01-04", "2016-12-29", "2016-12-30"]


def test_update_reports_latest_date_after_withdrawals(tmp_path, monkeypatch):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1), ("2026-06-01", 4.2)])
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k: {"seriess": [{}]} if endpoint == "series"
                        else {"observations": [{"date": "2026-05-29", "value": "4.15"},
                                               {"date": "2026-06-01", "value": "."}], "count": 2})
    n, latest = ud.update_series(con, "DGS10", "key")
    assert (n, latest) == (1, "2026-05-29")                  # not the withdrawn 2026-06-01


# ---------- download safety ----------
KEY = "abcdef0123456789abcdef0123456789"


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body
        self.ok = status < 400

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


@pytest.mark.parametrize("failure", ["http500", "http403", "connection"])
def test_fred_errors_never_show_the_api_key(monkeypatch, failure):
    def fake_get(url, params, timeout):
        if failure == "connection":
            raise ud.requests.ConnectionError(f"failed for {url}?api_key={params['api_key']}")
        return FakeResponse(int(failure[4:]))
    monkeypatch.setattr(ud.requests, "get", fake_get)
    with pytest.raises(Exception) as err:
        ud.fred_get("series", KEY, series_id="DGS10")
    assert KEY not in str(err.value)
    assert ud.redact(f"url?api_key={KEY}", KEY) == "url?api_key=<FRED_API_KEY>"


def fake_fred(meta, obs, calls=None, count="len", body=None):
    def get(endpoint, api_key, **params):
        if calls is not None:
            calls.append(params)
        if endpoint == "series":
            return {"seriess": [meta]}
        if body is not None:
            return body
        out = {"observations": obs}
        if count is not None:
            out["count"] = len(obs) if count == "len" else count
        return out
    return get


@pytest.mark.parametrize("freq, full_history", [("M", True), ("Q", True), ("W", True), ("D", False)])
def test_low_frequency_series_always_redownload_full_history(tmp_path, monkeypatch, freq, full_history):
    # e.g. CPI's seasonal factors are revised years back; a 120-day window would leave the year-ago
    # value used by YoY on an older vintage
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "CPIAUCSL", [("2026-10-01", 320.0)])
    calls = []
    monkeypatch.setattr(ud, "fred_get", fake_fred({"frequency_short": freq},
                                                  [{"date": "2026-11-01", "value": "321.0"}], calls))
    ud.update_series(con, "CPIAUCSL", KEY)
    assert (calls[-1]["observation_start"] == ud.START_DATE) is full_history


@pytest.mark.parametrize("count, body", [(3, None),        # FRED says 3 match, sent 1
                                         (None, None),     # no count at all
                                         ("len", {}),      # no observations list either
                                         ("len", {"observations": "oops", "count": 1}),
                                         (True, None)])    # True is not a count
def test_incomplete_or_malformed_response_changes_nothing(tmp_path, monkeypatch, count, body):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1), ("2026-01-05", 4.2), ("2026-01-06", 4.3)])
    obs = [{"date": "2026-01-02", "value": "4.15"}]
    monkeypatch.setattr(ud, "fred_get", fake_fred({"title": "new"}, obs, count=count, body=body))
    with pytest.raises(RuntimeError, match="incomplete or malformed"):
        ud.update_series(con, "DGS10", KEY, full=True)
    assert con.execute("SELECT COUNT(*), MAX(value) FROM observations").fetchone() == (3, 4.3)
    assert con.execute("SELECT COUNT(*) FROM series_meta").fetchone()[0] == 0   # metadata untouched too


def run_main(tmp_path, monkeypatch, fail, export=lambda con: None, rows=()):
    db = tmp_path / "test.db"
    real_connect = ud.connect
    monkeypatch.setattr(ud, "connect", lambda path=db: real_connect(db))
    monkeypatch.setattr(ud, "LOCK_PATH", tmp_path / ".update.lock")
    for name in ("XLSX_PATH", "CSV_PATH"):
        (tmp_path / name).touch()
        monkeypatch.setattr(ud, name, tmp_path / name)
    monkeypatch.setattr(ud, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    monkeypatch.setattr(ud.time, "sleep", lambda s: None)
    monkeypatch.setattr(ud, "export", export)
    monkeypatch.setattr(ud, "ARCHIVE", tmp_path / "archive")
    monkeypatch.setattr(ud, "archive_snapshot",
                        lambda con: (ud.snapshot_path(con, make_folder=True) or tmp_path / "none").touch())
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py"])

    def fetch(sid, api_key, cached, latest):
        if sid in fail:
            raise RuntimeError(f"boom for url?api_key={api_key}")
        obs = [{"date": d, "value": str(v)} for d, v in rows]
        return {"meta": None, "start": "2026-01-01", "observations": obs, "rows": list(rows)}
    monkeypatch.setattr(ud, "fetch_series", fetch)
    ud.main()


def test_update_stops_with_an_error_when_every_series_fails(tmp_path, monkeypatch, capsys):
    with pytest.raises(SystemExit) as stop:                       # Build Dashboard won't publish old data
        run_main(tmp_path, monkeypatch, fail=set(ud.SERIES))
    assert stop.value.code not in (0, None)
    assert KEY not in capsys.readouterr().out


def test_update_carries_on_when_only_some_series_fail(tmp_path, monkeypatch, capsys):
    run_main(tmp_path, monkeypatch, fail={"DGS10"})
    out = capsys.readouterr().out
    assert "WARNING: 1 series failed" in out and KEY not in out


# ---------- the page itself, in a headless browser (jsdom) ----------
def test_dashboard_page_in_a_browser(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node") or not (Path(__file__).parents[1] / "node_modules" / "jsdom").exists():
        pytest.skip("needs Node and `npm ci` for the browser checks")
    days = pd.bdate_range("2024-01-02", "2026-12-18")
    raw = {sid: pd.Series([4.0 + i / 10] * len(days), index=days, dtype=float)
           for i, sid in enumerate(["DGS1MO", "DGS3MO", "DGS6MO", "DGS1", "DGS2", "DGS3", "DGS5", "DGS7", "DGS10", "DGS20"])}
    raw["DGS30"] = pd.Series(4.9, index=days[days <= "2025-06-30"], dtype=float)   # stopped publishing
    raw["DFF"] = pd.Series(4.3, index=pd.date_range("2024-01-01", "2026-12-18"), dtype=float)
    raw["CPIAUCSL"] = monthly([300 + i for i in range(35)], start="2024-01-01", skip=("2025-10-01",))
    payload, _ = bd.build_payload(raw)
    page = tmp_path / "dashboard.html"
    page.write_text(bd.page_html(payload), encoding="utf-8")
    subprocess.run(["node", Path(__file__).with_name("dashboard.cjs"), page], check=True)


# ---------- "already up to date" ----------
def test_same_page_ignores_only_the_build_date():
    page = '{"series":{"DGS10":1},"built":"2026-12-18"}'
    assert bd.same_page(page, page.replace("2026-12-18", "2026-12-19"))
    assert not bd.same_page(page, page.replace('"DGS10":1', '"DGS10":2'))


def test_fingerprint_changes_only_when_data_changes(tmp_path):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1)])
    first = ud.fingerprint(con)
    ud.store(con, "DGS10", [("2026-01-02", 4.1)])                 # same data again
    assert ud.fingerprint(con) == first
    ud.store(con, "DGS10", [("2026-01-02", 4.15)])                # a revision
    assert ud.fingerprint(con) != first


def test_update_says_when_there_is_no_new_data(tmp_path, monkeypatch, capsys):
    run_main(tmp_path, monkeypatch, fail=set())
    assert "No new data" in capsys.readouterr().out


# ---------- not repeating a fresh update ----------
def test_recent_update_is_not_repeated(tmp_path):
    from datetime import datetime
    con = ud.connect(tmp_path / "test.db")
    assert ud.recently_updated(con) is None                              # never updated
    with con:
        con.execute("INSERT INTO update_runs (finished_at) VALUES (?)", ("2026-12-17T09:00:00",))   # a Thursday
    assert ud.recently_updated(con, datetime(2026, 12, 17, 9, 30))       # 30 min later: skip
    assert ud.recently_updated(con, datetime(2026, 12, 17, 10, 30)) is None   # 90 min later, business day: check
    with con:
        con.execute("INSERT INTO update_runs (finished_at) VALUES (?)", ("2026-12-19T07:00:00",))   # a Saturday
    assert ud.recently_updated(con, datetime(2026, 12, 19, 18, 0))       # later the same weekend day: skip
    assert ud.recently_updated(con, datetime(2026, 12, 20, 9, 0)) is None     # next day: check


def test_second_run_skips_fred_unless_forced(tmp_path, monkeypatch, capsys):
    run_main(tmp_path, monkeypatch, fail=set())                          # complete run: recorded
    capsys.readouterr()
    monkeypatch.setattr(ud, "fetch_series", lambda *a, **k: pytest.fail("FRED should not be checked"))
    ud.main()
    assert "Already up to date" in capsys.readouterr().out
    calls = []
    monkeypatch.setattr(ud, "fetch_series", lambda sid, *a: calls.append(sid) or
                        {"meta": None, "start": "2026-01-01", "observations": [], "rows": []})
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py", "--force"])
    ud.main()
    assert len(calls) == len(ud.SERIES)


def test_partial_failure_is_not_recorded_as_an_update(tmp_path, monkeypatch):
    run_main(tmp_path, monkeypatch, fail={"DGS10"})
    assert ud.last_run(ud.connect(tmp_path / "test.db")) is None


def test_series_details_are_reused_for_a_week(tmp_path, monkeypatch):
    con = ud.connect(tmp_path / "test.db")
    calls = []
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k: calls.append(endpoint) or
                        ({"seriess": [{"frequency_short": "M", "title": "CPI"}]} if endpoint == "series"
                         else {"observations": [{"date": "2026-11-01", "value": "321.0"}], "count": 1}))
    ud.update_series(con, "CPIAUCSL", KEY)
    ud.update_series(con, "CPIAUCSL", KEY)
    assert calls == ["series", "series/observations", "series/observations"]   # details fetched once
    with con:
        con.execute("UPDATE series_meta SET pulled_at = '2000-01-01'")
    ud.update_series(con, "CPIAUCSL", KEY)
    assert calls[-2:] == ["series", "series/observations"]                     # stale: fetched again


def test_rate_limit_spaces_requests(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(ud.time, "monotonic", lambda: clock["t"])
    monkeypatch.setattr(ud.time, "sleep", lambda s: clock.__setitem__("t", clock["t"] + s))
    limit = ud.RateLimit(calls=3, per=60)
    for _ in range(3):
        limit.wait()
    assert clock["t"] == 0                                   # first 3 go straight out
    limit.wait()
    assert clock["t"] == 60                                  # the 4th waits for the window to clear


def test_rate_limited_request_is_retried(monkeypatch):
    answers = iter([FakeResponse(429), FakeResponse(429), FakeResponse(200, {"ok": 1})])
    monkeypatch.setattr(ud.requests, "get", lambda *a, **k: next(answers))
    monkeypatch.setattr(ud.time, "sleep", lambda s: None)
    assert ud.fred_get("series", KEY) == {"ok": 1}


def test_failed_run_after_a_success_is_not_treated_as_up_to_date(tmp_path, monkeypatch, capsys):
    run_main(tmp_path, monkeypatch, fail=set())                          # complete run at, say, 9:00
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py", "--force"])
    real_fetch = ud.fetch_series
    monkeypatch.setattr(ud, "fetch_series", lambda sid, *a: (_ for _ in ()).throw(RuntimeError("429"))
                        if sid == "DGS10" else real_fetch(sid, *a))
    ud.main()                                                            # forced run, DGS10 fails
    assert ud.last_run(ud.connect(tmp_path / "test.db")) is None
    capsys.readouterr()
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py"])
    ud.main()                                                            # ordinary run tries again
    assert "Already up to date" not in capsys.readouterr().out


def test_run_that_stops_partway_is_not_treated_as_up_to_date(tmp_path):
    con = ud.connect(tmp_path / "test.db")
    ud.finish_run(con, ud.start_run(con))
    assert ud.last_run(con)
    ud.start_run(con)                                                    # e.g. the window was closed
    assert ud.last_run(con) is None


def test_old_update_log_is_upgraded(tmp_path):
    import sqlite3
    db = tmp_path / "old.db"
    with sqlite3.connect(db) as old:
        old.execute("CREATE TABLE update_runs (finished_at TEXT NOT NULL)")
        old.execute("INSERT INTO update_runs VALUES ('2026-12-17T09:00:00')")
    assert ud.last_run(ud.connect(db)) is not None                       # earlier runs count as complete


def test_interrupted_export_is_redone_on_the_next_run(tmp_path, monkeypatch, capsys):
    def crash(con):
        raise OSError("disk full")
    with pytest.raises(OSError):                                         # new data saved, export fails
        run_main(tmp_path, monkeypatch, fail=set(), export=crash, rows=[("2026-01-02", 4.1)])
    exports = []
    run_main(tmp_path, monkeypatch, fail=set(), export=exports.append, rows=[("2026-01-02", 4.1)])
    assert "No new data" in capsys.readouterr().out and len(exports) == 1   # nothing new, still rewritten
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py", "--force"])
    ud.main()
    assert len(exports) == 1                                             # now current: not rewritten again


def test_fingerprint_sees_changed_series_details(tmp_path):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1)], meta={"title": "10Y", "units": "Percent"})
    first = ud.fingerprint(con)
    ud.store(con, "DGS10", [], meta={"title": "10Y", "units": "Percent, Not Seasonally Adjusted"})
    assert ud.fingerprint(con) != first


def test_interrupted_write_leaves_the_old_file(tmp_path):
    path = tmp_path / "Market Data.csv"
    path.write_text("old")
    with pytest.raises(OSError):
        with ud.replacing(path) as tmp:
            tmp.write_text("half")
            raise OSError("stopped")
    assert path.read_text() == "old" and list(tmp_path.iterdir()) == [path]
    with ud.replacing(path) as tmp:
        tmp.write_text("new")
    assert path.read_text() == "new" and list(tmp_path.iterdir()) == [path]


def test_second_update_waits_for_the_first(tmp_path, capsys):
    import threading
    lock, order = tmp_path / ".update.lock", []
    with ud.update_lock(lock):
        t = threading.Thread(target=lambda: [order.append("second") for _ in [ud.update_lock(lock).__enter__()]])
        t.start()
        t.join(0.3)
        assert t.is_alive() and order == []                              # blocked while the first runs
        order.append("first done")
    t.join(2)
    assert order == ["first done", "second"]
    assert "waiting for it to finish" in capsys.readouterr().out


def test_failed_publish_forgets_what_the_files_showed(tmp_path, monkeypatch):
    # published A; writing B fails after the CSV is replaced; if the data later goes back to A,
    # the files must still be rewritten
    con = ud.connect(tmp_path / "test.db")
    monkeypatch.setattr(ud, "export", lambda con: None)
    monkeypatch.setattr(ud, "archive_snapshot", lambda con: None)
    ud.publish(con, "A")
    monkeypatch.setattr(ud, "export", lambda con: (_ for _ in ()).throw(OSError("Excel write failed")))
    with pytest.raises(OSError):
        ud.publish(con, "B")
    assert ud.published_fingerprint(con) is None


@pytest.mark.parametrize("lost", ["csv", "xlsx", "snapshot"])
def test_deleted_file_is_rewritten_without_downloading_again(tmp_path, monkeypatch, capsys, lost):
    exports = []
    run_main(tmp_path, monkeypatch, fail=set(), export=exports.append, rows=[("2026-01-02", 4.1)])
    assert len(exports) == 1
    con = ud.connect(tmp_path / "test.db")
    {"csv": ud.CSV_PATH, "xlsx": ud.XLSX_PATH, "snapshot": ud.snapshot_path(con)}[lost].unlink()
    monkeypatch.setattr(ud, "fetch_series", lambda *a, **k: pytest.fail("FRED should not be checked"))
    ud.main()                                                            # within the hour
    assert len(exports) == 2 and "Already up to date" in capsys.readouterr().out
    assert ud.snapshot_path(con).exists()


def test_renamed_series_rewrites_the_files(tmp_path, monkeypatch):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1)])
    first = ud.fingerprint(con)
    monkeypatch.setitem(ud.SERIES, "DGS10", ("10Y Treasury (renamed)",) + ud.SERIES["DGS10"][1:])
    assert ud.fingerprint(con) != first                                  # same data, new label
