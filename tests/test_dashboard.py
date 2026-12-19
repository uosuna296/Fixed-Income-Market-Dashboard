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


def test_update_keeps_cached_data_when_fred_returns_nothing(tmp_path, monkeypatch):
    con = ud.connect(tmp_path / "test.db")
    ud.store(con, "DGS10", [("2026-01-02", 4.1)])
    monkeypatch.setattr(ud, "fred_get", lambda endpoint, *a, **k:
                        {"seriess": [{}]} if endpoint == "series" else {"observations": [], "count": 0})
    ud.update_series(con, "DGS10", "key", full=True)
    assert con.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1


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
                        else {"observations": [{"date": "2026-06-01", "value": "."}], "count": 1})
    n, latest = ud.update_series(con, "DGS10", "key")
    assert (n, latest) == (0, "2026-01-02")                  # not the withdrawn 2026-06-01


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
    monkeypatch.setattr(ud, "fred_get", fake_fred({"frequency_short": freq}, [], calls))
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


def run_main(tmp_path, monkeypatch, fail):
    db = tmp_path / "test.db"
    real_connect = ud.connect
    monkeypatch.setattr(ud, "connect", lambda path=db: real_connect(db))
    monkeypatch.setattr(ud, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setenv("FRED_API_KEY", KEY)
    monkeypatch.setattr(ud.time, "sleep", lambda s: None)
    monkeypatch.setattr(ud, "export", lambda con: None)
    monkeypatch.setattr(ud, "archive_snapshot", lambda con: None)
    monkeypatch.setattr(ud.sys, "argv", ["update_data.py"])

    def update(con, sid, api_key, full=False):
        if sid in fail:
            raise RuntimeError(f"boom for url?api_key={api_key}")
        return 0, None
    monkeypatch.setattr(ud, "update_series", update)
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
