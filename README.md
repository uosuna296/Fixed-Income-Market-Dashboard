# Fixed Income Market Dashboard

[![tests](https://github.com/uosuna296/Fixed-Income-Market-Dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/uosuna296/Fixed-Income-Market-Dashboard/actions/workflows/tests.yml)

An interactive, investment-committee-style market dashboard built in Python from FRED economic data: rates and the Treasury curve, inflation, credit spreads, the economy, market stress, and after-tax yield curves by state of residence.

![Market dashboard overview](app/docs/screenshots/overview.png)

## Any chart → a ready-to-present slide

Click a chart title (or ⤢ Expand) to open it on its own, then download it as a **PowerPoint slide** with a native, editable chart (right-click → Edit Data), a **PDF slide**, a **PNG**, or the underlying data as **CSV**, exactly as filtered on screen.

| Expanded chart with export options | The exported PowerPoint slide |
|---|---|
| ![Expanded chart with export buttons](app/docs/screenshots/export.png) | ![Exported PowerPoint slide](app/docs/screenshots/export_slide.png) |

## What it does

- **One-click slides** – export any chart or view as an editable PowerPoint slide or a PDF slide, branded and footnoted with source and as-of date; CSV and PNG too
- **Fully interactive** – every chart follows the chosen **as-of date**, **lookback** (YTD, 1Y, 3Y, 5Y, 10Y, Max) and **bands** (average, ±1 and ±2 standard deviations), with z-scores; one **Reset all** button
- **Typed dates on the bond calendar** – enter any date as MM/DD/YYYY; holidays and weekends snap to the prior SIFMA business day with the reason shown; ↑/↓ step one business day
- **Auto-scaling axes** – y-axes refit to the data in view as you change the lookback, zoom or pan
- **After-tax yield curves** – Treasury, corporate and municipal curves after federal, NIIT and state tax for 18 state/city presets (or any custom rate) and any federal rate you type in, with a single rich-to-cheap slider for muni valuation vs. history
- **Honest dates** – every chart and table row shows the date of its latest observation, with a "stale" flag when a series is behind its normal release cadence
- **Automated data pipeline** – ~45 FRED series stored in SQLite with incremental updates, refreshed Excel/CSV copies, and dated snapshots filed by SIFMA business day

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r app/requirements.txt
cp .env.example .env        # then paste your free FRED API key into .env
```

Get a key at https://fred.stlouisfed.org/docs/api/api_key.html

## Use

Double-click **Build Dashboard.command** (downloads what's new, then builds and opens the dashboard) or **Update Data.command** (downloads only). From Terminal in this folder:

```bash
python app/update_data.py       # first run downloads history since 2000; later runs fetch only what's new
python app/build_dashboard.py   # writes the dashboard (or says it is already up to date) and opens it
```

An update less than an hour old (or from earlier the same day on a market holiday) isn't repeated; add `--force` to check FRED anyway.

Everything is filed by **SIFMA US bond market business day** (bond holidays like Columbus Day and Veterans Day count as closed):

```
data/
├── market_data.db                         ← database behind the updates
├── Market Data.xlsx / Market Data.csv     ← full history, refreshed every update
└── archive/2026/12/Market Snapshot. 12.11.26.csv   ← dated end-of-day snapshot
output/
└── 2026/12/UO Capital. Fixed Income Market Dashboard. 12.11.26.html
```

## Methodology

- **Calendar-matched changes** – year-over-year, month-over-month and quarterly changes compare the same calendar periods, so a missing release (e.g. October 2025 CPI, never published because of the government shutdown) leaves a gap instead of comparing the wrong months.
- **Observed vs. modeled** – Treasury, TIPS, breakeven, credit-spread and economic series are observed FRED data. Municipal yields are *modeled* (ratio × Treasury, set by the valuation slider between illustrative historical levels), and corporate yields add one ICE BofA index spread to every tenor.
- **History is revised data** – past as-of views use today's revised values on each series' reference date, not point-in-time vintages (an ALFRED-based version is on the roadmap).
- **Business days** – as-of dates follow the SIFMA US bond market calendar; if `pandas_market_calendars` is missing, the scripts and the dashboard show a prominent warning.

## Tests

```bash
cd app
pip install pytest
npm ci        # optional: jsdom, for the browser checks of the page itself (needs Node)
pytest
```

The suite checks the calendar-matched transforms (including a missing release), unit conversions, storage and revisions, curve spreads, SIFMA holidays and download safety (API key never printed, incomplete or failed downloads change nothing). With Node and `npm ci`, it also runs the page's own script in a headless browser: the Summary page, chart windows, frozen table headers, same-day yield curves, gaps for missing releases, after-tax inputs and PowerPoint dates. It runs automatically on every push via GitHub Actions.

## Pages

| Rates & Curve | Inflation |
|---|---|
| ![Rates and curve page](app/docs/screenshots/rates.png) | ![Inflation page](app/docs/screenshots/inflation.png) |

![After-tax yield curves by state of residence](app/docs/screenshots/aftertax.png)

- **Summary** – the landing page: every series by group with level, changes, z-score and range; click a row to go to that chart on its page (Back returns to the list). Column labels stay visible while scrolling
- **Overview** – Treasury curve, 2s10s, and a market monitor table with 1W/1M/3M/YTD/1Y changes, z-scores and lookback ranges
- **Rates & Curve** – curve vs any compare date (with 1M–5Y shortcuts), curve change in bp, curve spreads with standard-deviation bands, series explorer
- **Inflation** – CPI and PCE (YoY), breakevens, 5y5y, TIPS real yields
- **Credit** – ICE BofA IG OAS by rating, BBB, high yield
- **Economy** – unemployment, payrolls, jobless claims, GDP, retail sales, industrial production
- **Markets & Stress** – VIX, financial conditions and stress indexes, dollar, oil, S&P 500
- **After-Tax Yields** – after-tax curves by state of residence, muni advantage vs. the best taxable alternative, taxable-equivalent yields

## Files

The project folder holds only what you use: the two `.command` launchers, `data/` and `output/`. All the code is in `app/`:

| File | Purpose |
|---|---|
| `app/bond_calendar.py` | SIFMA business-day calendar (pandas_market_calendars): holidays, prior business day, dated folders |
| `app/series.py` | The FRED series catalog: names, groups, display type, transforms |
| `app/update_data.py` | Pulls FRED data into a local SQLite database incrementally, refreshes the Excel/CSV copies, archives a dated snapshot |
| `app/build_dashboard.py` | Applies transforms, adds curve spreads, packs the data into the HTML dashboard |
| `app/tests/` | pytest suite (runs in GitHub Actions) |
| `app/dashboard_template.html` | Layout, styling, interactivity and slide export (Plotly.js, PptxGenJS, jsPDF) |

## Built with

Python · pandas · SQLite · pandas_market_calendars · FRED API · Plotly.js · PptxGenJS · jsPDF — developed with Claude Code as an AI pair programmer.

## About

Built by **Ulises Osuna** — Senior Analyst, Fixed Income Investments, focused on municipal and Treasury portfolios and on automating investment workflows with Python. This is a from-scratch rebuild of the kind of market dashboard used for investment committee discussions — including the ability to turn any chart into a ready-to-present PowerPoint or PDF slide in one click.

*Data: Federal Reserve Bank of St. Louis (FRED); ICE BofA data © ICE Data Indices, LLC and subject to its terms. The MIT license covers this software only, not third-party data, and the repository contains no downloaded data. Municipal yields are modeled from Treasuries; state tax rates are illustrative. UO Capital is a fictional firm. Independently developed; for demonstration only; not investment advice.*
