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
