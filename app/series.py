"""FRED series used by the market dashboard.

Each entry: FRED id -> (display name, group, kind, transform)

kind decides how values and changes are shown:
    rate   yields and spreads in percent; changes shown in basis points
    pct    other percentages (unemployment, inflation YoY); changes in percentage points
    level  prices and index levels; changes shown in percent
    index  diffusion or stress indexes; changes shown as plain differences
    count  counts in thousands (payrolls, claims); changes as plain differences

transform is applied when the dashboard is built (raw data stays untouched in the database):
    None       use as published
    yoy        year-over-year % change vs. the same calendar month a year earlier
    mom        change vs. the prior calendar month (payrolls, in thousands)
    qoq_ann    quarter-over-quarter annualized % change vs. the prior calendar quarter (real GDP)
    thousands  divide by 1,000 (FRED publishes jobless claims as a plain count)

Changes are always matched by calendar date, never by "n rows back", so a missing release
(e.g. October 2025 CPI, never published because of the government shutdown) leaves a gap
instead of silently comparing the wrong months.
"""

SERIES = {
    # ---- Treasury curve (daily, percent) ----
    "DGS1MO": ("1-Month Treasury", "Treasuries", "rate", None),
    "DGS3MO": ("3-Month Treasury", "Treasuries", "rate", None),
    "DGS6MO": ("6-Month Treasury", "Treasuries", "rate", None),
    "DGS1": ("1-Year Treasury", "Treasuries", "rate", None),
    "DGS2": ("2-Year Treasury", "Treasuries", "rate", None),
    "DGS3": ("3-Year Treasury", "Treasuries", "rate", None),
    "DGS5": ("5-Year Treasury", "Treasuries", "rate", None),
    "DGS7": ("7-Year Treasury", "Treasuries", "rate", None),
    "DGS10": ("10-Year Treasury", "Treasuries", "rate", None),
    "DGS20": ("20-Year Treasury", "Treasuries", "rate", None),
    "DGS30": ("30-Year Treasury", "Treasuries", "rate", None),

    # ---- Policy and funding rates ----
    "DFF": ("Fed Funds Effective", "Policy Rates", "rate", None),
    "SOFR": ("SOFR", "Policy Rates", "rate", None),
    "MORTGAGE30US": ("30-Year Mortgage Rate", "Policy Rates", "rate", None),

    # ---- Real yields and inflation expectations ----
    "DFII5": ("5-Year TIPS Real Yield", "Inflation Expectations", "rate", None),
    "DFII10": ("10-Year TIPS Real Yield", "Inflation Expectations", "rate", None),
    "DFII30": ("30-Year TIPS Real Yield", "Inflation Expectations", "rate", None),
    "T5YIE": ("5-Year Breakeven Inflation", "Inflation Expectations", "rate", None),
    "T10YIE": ("10-Year Breakeven Inflation", "Inflation Expectations", "rate", None),
    "T5YIFR": ("5y5y Forward Inflation", "Inflation Expectations", "rate", None),

    # ---- Credit spreads (ICE BofA option-adjusted spreads, percent) ----
    "BAMLC0A0CM": ("IG Corporate OAS", "Credit", "rate", None),
    "BAMLC0A1CAAA": ("AAA Corporate OAS", "Credit", "rate", None),
    "BAMLC0A2CAA": ("AA Corporate OAS", "Credit", "rate", None),
    "BAMLC0A3CA": ("A Corporate OAS", "Credit", "rate", None),
    "BAMLC0A4CBBB": ("BBB Corporate OAS", "Credit", "rate", None),
    "BAMLH0A0HYM2": ("High Yield OAS", "Credit", "rate", None),

    # ---- Inflation (monthly price indexes, shown as YoY) ----
    "CPIAUCSL": ("CPI YoY", "Inflation", "pct", "yoy"),
    "CPILFESL": ("Core CPI YoY", "Inflation", "pct", "yoy"),
    "PCEPI": ("PCE Price Index YoY", "Inflation", "pct", "yoy"),
    "PCEPILFE": ("Core PCE YoY", "Inflation", "pct", "yoy"),

    # ---- Growth and labor ----
    "UNRATE": ("Unemployment Rate", "Economy", "pct", None),
    "PAYEMS": ("Nonfarm Payrolls (MoM, K)", "Economy", "count", "mom"),
    "ICSA": ("Initial Jobless Claims (K)", "Economy", "count", "thousands"),
    "GDPC1": ("Real GDP (QoQ Annualized)", "Economy", "pct", "qoq_ann"),
    "RSAFS": ("Retail Sales YoY", "Economy", "pct", "yoy"),
    "INDPRO": ("Industrial Production YoY", "Economy", "pct", "yoy"),

    # ---- Markets and stress ----
    "VIXCLS": ("VIX", "Markets & Stress", "index", None),
    "NFCI": ("Chicago Fed Financial Conditions", "Markets & Stress", "index", None),
    "STLFSI4": ("St. Louis Fed Financial Stress", "Markets & Stress", "index", None),
    "DTWEXBGS": ("Broad Trade-Weighted Dollar", "Markets & Stress", "level", None),
    "DCOILWTICO": ("WTI Crude Oil ($/bbl)", "Markets & Stress", "level", None),
    "SP500": ("S&P 500", "Markets & Stress", "level", None),
}

# Spreads calculated from the Treasury curve: name -> (long leg, short leg)
DERIVED_SPREADS = {
    "T2S10S": ("2s10s Curve", "DGS10", "DGS2"),
    "T3M10Y": ("3m10y Curve", "DGS10", "DGS3MO"),
    "T5S30S": ("5s30s Curve", "DGS30", "DGS5"),
    "T2S5S": ("2s5s Curve", "DGS5", "DGS2"),
}

# Tenors (years) used for curve charts
CURVE = [("1M", 1 / 12, "DGS1MO"), ("3M", 0.25, "DGS3MO"), ("6M", 0.5, "DGS6MO"),
         ("1Y", 1, "DGS1"), ("2Y", 2, "DGS2"), ("3Y", 3, "DGS3"), ("5Y", 5, "DGS5"),
         ("7Y", 7, "DGS7"), ("10Y", 10, "DGS10"), ("20Y", 20, "DGS20"), ("30Y", 30, "DGS30")]

START_DATE = "2000-01-01"
