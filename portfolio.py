"""Parse a brokerage activity CSV and turn it into portfolio analytics.

Standard library only. Prices come from Yahoo Finance's public chart endpoint
and are cached under data/cache so repeated loads are instant.
"""
from __future__ import annotations

import csv
import io
import json
import math
import re
import time
import urllib.request
from bisect import bisect_left, bisect_right
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

CACHE_DIR = Path(__file__).resolve().parent / "data" / "cache"
BENCHMARK = "SPY"
CACHE_TTL = 15 * 60  # seconds
UA = "Mozilla/5.0 (X11; Linux x86_64) portfolio-dashboard/1.0"

# --- Robinhood transaction codes -------------------------------------------
EXTERNAL = {"ACH", "DCF", "RTP", "XENT", "XENT_CC", "WIRE", "DEP", "WDRL", "ACATI", "ACATO", "ICT"}
DIVIDEND = {"CDIV", "MDIV", "DIV", "QDIV"}
DIV_TAX = {"NRAT", "DTAX", "FTAX"}
FEES = {"GOLD", "AFEE", "DFEE", "MINT", "FEE", "TFEE", "MRGS"}
FEE_CREDITS = {"GMPC"}  # e.g. Gold plan credit: offsets fees
INTEREST = {"INT", "SLIP", "MINT_INT"}
BUY = {"BUY", "BTO"}
SELL = {"SELL", "STC"}
SHARES_IN = {"REC", "SXCH", "SOFF", "MRGR_IN"}
SPLITS = {"SPL", "SPR"}


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------
def _num(s: str | None) -> float | None:
    if s is None:
        return None
    s = s.strip()
    if not s:
        return None
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-")
    s = re.sub(r"[^0-9.]", "", s)
    if not s or s == ".":
        return None
    v = float(s)
    return -v if neg else v


def _date(s: str | None) -> date | None:
    if not s:
        return None
    s = s.strip()
    for fmt in ("%m/%d/%Y", "%Y-%m-%d", "%m/%d/%y", "%d-%b-%Y", "%Y/%m/%d", "%b %d, %Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _pick(header: list[str], *names: str) -> str | None:
    low = {h.lower().strip(): h for h in header if h}
    for n in names:
        if n in low:
            return low[n]
    for n in names:
        for k, h in low.items():
            if n in k:
                return h
    return None


def parse_csv(text: str) -> list[dict]:
    """Return a normalized, date-sorted list of events.

    Each event: {date, kind, ticker, qty, price, amount, name}
    kind ∈ buy, sell, deposit, dividend, divtax, fee, interest, shares_in, other
    Understands Robinhood exports natively and falls back to a generic
    date / ticker / action / quantity / price / amount layout.
    """
    text = text.lstrip("﻿")
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = reader.fieldnames or []
    c_date = _pick(header, "activity date", "trade date", "date", "run date", "transaction date")
    c_tick = _pick(header, "instrument", "symbol", "ticker")
    c_code = _pick(header, "trans code", "action", "type", "transaction type", "side")
    c_qty = _pick(header, "quantity", "shares", "qty")
    c_price = _pick(header, "price")
    c_amt = _pick(header, "amount", "total", "net amount", "value")
    c_desc = _pick(header, "description", "security description", "name")
    if not (c_date and c_code):
        raise ValueError("Could not find a date and transaction-type column in this CSV.")

    events: list[dict] = []
    for row in reader:
        d = _date(row.get(c_date))
        if not d:
            continue
        code_raw = (row.get(c_code) or "").strip()
        code = code_raw.upper()
        tick = (row.get(c_tick) or "").strip().upper() if c_tick else ""
        qty = _num(row.get(c_qty)) if c_qty else None
        price = _num(row.get(c_price)) if c_price else None
        amt = _num(row.get(c_amt)) if c_amt else None
        desc = (row.get(c_desc) or "").split("\n")[0].strip() if c_desc else ""

        kind = "other"
        if code in BUY or code.startswith("BUY") or code.startswith("BOUGHT") or "REINVEST" in code:
            kind = "buy"
        elif code in SELL or code.startswith("SELL") or code.startswith("SOLD"):
            kind = "sell"
        elif code in EXTERNAL or "TRANSFER" in code or "DEPOSIT" in code or "WITHDRAW" in code:
            kind = "deposit"
        elif code in DIVIDEND or "DIVIDEND" in code:
            kind = "dividend"
        elif code in DIV_TAX or "TAX" in code:
            kind = "divtax"
        elif code in FEE_CREDITS:
            kind = "feecredit"
        elif code in FEES or "FEE" in code:
            kind = "fee"
        elif code in INTEREST or "INTEREST" in code:
            kind = "interest"
        elif code in SHARES_IN:
            kind = "shares_in"
        elif code in SPLITS or "SPLIT" in code:
            continue  # handled from market split data

        if kind in ("buy", "sell"):
            if not tick or not qty:
                continue
            qty = abs(qty)
            if amt is None and price is not None:
                amt = qty * price * (-1 if kind == "buy" else 1)
            if amt is None:
                continue
            amt = -abs(amt) if kind == "buy" else abs(amt)
            if price is None:
                price = abs(amt) / qty
        elif kind == "shares_in":
            if not tick or not qty:
                continue
            amt = 0.0
        else:
            if amt is None:
                continue
            if kind == "fee":
                amt = -abs(amt)
            if kind == "divtax":
                amt = -abs(amt)
        if kind == "feecredit":
            kind, amt = "fee", abs(amt)
        cashback = kind == "deposit" and (code == "XENT_CC" or "cash back" in desc.lower())
        events.append(
            dict(date=d, kind=kind, ticker=tick, qty=qty or 0.0, price=price, amount=amt, name=desc,
                 cashback=cashback)
        )

    events.sort(key=lambda e: e["date"])
    if not events:
        raise ValueError("No usable transactions found in this CSV.")
    # Files without any deposits (e.g. a plain trade log): treat each buy as
    # newly contributed money and each sale as money taken out.
    if not any(e["kind"] == "deposit" for e in events):
        synth = []
        for e in events:
            if e["kind"] in ("buy", "sell"):
                synth.append(dict(date=e["date"], kind="deposit", ticker="", qty=0, price=None,
                                  amount=-e["amount"], name="(implied)"))
        events = sorted(events + synth, key=lambda e: e["date"])
    return events


# ---------------------------------------------------------------------------
# Prices
# ---------------------------------------------------------------------------
def _fetch_chart(ticker: str, start: date, force: bool = False) -> dict | None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{re.sub(r'[^A-Z0-9.^-]', '_', ticker)}.json"
    cached = None
    if path.exists():
        try:
            cached = json.loads(path.read_text())
        except Exception:
            cached = None
    if cached and not force and time.time() - cached.get("fetched", 0) < CACHE_TTL \
            and cached.get("start", "9999") <= start.isoformat():
        return cached

    p1 = int(datetime.combine(start - timedelta(days=10), datetime.min.time(), timezone.utc).timestamp())
    p2 = int(time.time()) + 86400
    sym = ticker.replace(".", "-")
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
           f"?period1={p1}&period2={p2}&interval=1d&events=split")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=15) as r:
            raw = json.load(r)
        res = raw["chart"]["result"][0]
        meta = res.get("meta", {})
        ts = res.get("timestamp") or []
        closes = res["indicators"]["quote"][0].get("close") or []
        gmt = meta.get("gmtoffset", -18000)
        series = []
        for t, c in zip(ts, closes):
            if c is None:
                continue
            series.append([datetime.fromtimestamp(t + gmt, timezone.utc).date().isoformat(), round(c, 4)])
        live = meta.get("regularMarketPrice")
        if live and series:
            mt = meta.get("regularMarketTime")
            if mt:
                live_day = datetime.fromtimestamp(mt + gmt, timezone.utc).date().isoformat()
                if live_day > series[-1][0]:
                    series.append([live_day, live])
                elif live_day == series[-1][0]:
                    series[-1][1] = live
        splits = []
        for s in (res.get("events", {}) or {}).get("splits", {}).values():
            if s.get("denominator"):
                splits.append([datetime.fromtimestamp(s["date"] + gmt, timezone.utc).date().isoformat(),
                               s["numerator"] / s["denominator"]])
        out = dict(
            fetched=time.time(), start=start.isoformat(), series=series, splits=sorted(splits),
            name=meta.get("longName") or meta.get("shortName") or ticker,
            type=meta.get("instrumentType", "EQUITY"),
        )
        path.write_text(json.dumps(out))
        return out
    except Exception:
        return cached  # stale cache beats nothing (offline mode)


def fetch_prices(tickers: list[str], start: date, force: bool = False) -> dict[str, dict]:
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(lambda t: _fetch_chart(t, start, force), tickers))
    return {t: r for t, r in zip(tickers, results) if r and r.get("series")}


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------
def _xirr(flows: list[tuple[date, float]]) -> float | None:
    if len(flows) < 2 or not any(a > 0 for _, a in flows) or not any(a < 0 for _, a in flows):
        return None
    t0 = flows[0][0]

    def npv(r):
        return sum(a / (1 + r) ** ((d - t0).days / 365.0) for d, a in flows)

    lo, hi = -0.99, 10.0
    flo, fhi = npv(lo), npv(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2
        fm = npv(mid)
        if abs(fm) < 1e-7:
            break
        if flo * fm < 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return mid


def _stats(returns: list[float]) -> dict:
    n = len(returns)
    if n < 2:
        return {}
    mean = sum(returns) / n
    var = sum((r - mean) ** 2 for r in returns) / (n - 1)
    sd = math.sqrt(var)
    vol = sd * math.sqrt(252)
    idx, peak, mdd = 1.0, 1.0, 0.0
    for r in returns:
        idx *= 1 + r
        peak = max(peak, idx)
        mdd = min(mdd, idx / peak - 1)
    total = idx - 1
    years = n / 252
    cagr = (idx ** (1 / years) - 1) if years >= 1 else None
    downside = [min(r, 0) for r in returns]
    dd_sd = math.sqrt(sum(r * r for r in downside) / n) * math.sqrt(252)
    ann_ret = mean * 252
    return dict(
        total=total, cagr=cagr, vol=vol, sharpe=(ann_ret / vol) if vol else None,
        sortino=(ann_ret / dd_sd) if dd_sd else None, maxdd=mdd,
        best=max(returns), worst=min(returns),
        winrate=sum(1 for r in returns if r > 0) / n,
    )


def analyze(events: list[dict], force_refresh: bool = False) -> dict:
    first = events[0]["date"]
    today = date.today()
    tickers = sorted({e["ticker"] for e in events if e["kind"] in ("buy", "sell", "shares_in")})
    prices = fetch_prices(tickers + [BENCHMARK], first, force_refresh)

    bench = prices.get(BENCHMARK)
    # Trading-day calendar: benchmark dates, else union of all dates, else weekdays.
    if bench:
        grid = [date.fromisoformat(d) for d, _ in bench["series"] if d >= first.isoformat()]
    else:
        ds = {d for p in prices.values() for d, _ in p["series"]}
        grid = sorted(date.fromisoformat(d) for d in ds if d >= first.isoformat())
    if not grid or grid[0] > first:
        grid = [first] + grid
    if grid[-1] < today and not bench:
        grid.append(today)

    # Price lookup: forward-filled close on/before day; falls back to last trade price.
    px_dates = {t: [date.fromisoformat(d) for d, _ in p["series"]] for t, p in prices.items()}
    px_vals = {t: [c for _, c in p["series"]] for t, p in prices.items()}
    last_trade_px: dict[str, float] = {}

    def price_on(t: str, d: date) -> float | None:
        if t in px_dates:
            i = bisect_right(px_dates[t], d) - 1
            if i >= 0:
                return px_vals[t][i]
        return last_trade_px.get(t)

    splits = {t: [(date.fromisoformat(d), r) for d, r in p.get("splits", [])] for t, p in prices.items()}

    def adj(t: str, d: date) -> float:
        """Market closes are split-adjusted back in time, so express every share
        quantity in today's post-split units."""
        return math.prod(r for sd, r in splits.get(t, []) if sd > d)

    # Map every event to the first grid day on/after it.
    by_day: dict[int, list[dict]] = defaultdict(list)
    for e in events:
        i = min(bisect_left(grid, e["date"]), len(grid) - 1)
        by_day[i].append(e)

    shares: dict[str, float] = defaultdict(float)
    cost: dict[str, float] = defaultdict(float)  # average-cost basis
    realized: dict[str, float] = defaultdict(float)
    divs: dict[str, float] = defaultdict(float)
    cash = 0.0
    net_in = 0.0
    totals = defaultdict(float)
    monthly = defaultdict(lambda: defaultdict(float))
    xflows: list[tuple[date, float]] = []

    series_dates, s_value, s_invested, s_cash, s_bench_value = [], [], [], [], []
    by_holding: dict[str, list[float]] = defaultdict(list)
    twr_r: list[float] = []
    bench_r: list[float] = []
    bench_units = 0.0
    prev_v = None
    prev_b = None

    for i, d in enumerate(grid):
        flow = 0.0
        for e in by_day.get(i, []):
            k, t, a = e["kind"], e["ticker"], e["amount"]
            m = e["date"].strftime("%Y-%m")
            if k == "buy":
                q = e["qty"] * adj(t, e["date"])
                shares[t] += q
                cost[t] += -a
                cash += a
                last_trade_px[t] = -a / q if q else last_trade_px.get(t, 0)
                totals["bought"] += -a
            elif k == "sell":
                q = e["qty"] * adj(t, e["date"])
                if shares[t] > 1e-9:
                    frac = min(q / shares[t], 1.0)
                    basis = cost[t] * frac
                    realized[t] += a - basis
                    cost[t] -= basis
                shares[t] = max(shares[t] - q, 0.0)
                cash += a
                totals["sold"] += a
            elif k == "shares_in":
                shares[t] += e["qty"] * adj(t, e["date"])
            elif k == "deposit":
                cash += a
                net_in += a
                flow += a
                xflows.append((e["date"], -a))
                if e.get("cashback"):
                    totals["cashback"] += a
                monthly[m]["deposits" if a > 0 else "withdrawals"] += a
            elif k == "dividend":
                cash += a
                divs[t] += a
                totals["dividends"] += a
                monthly[m]["dividends"] += a
            elif k == "divtax":
                cash += a
                divs[t] += a
                totals["divtax"] += a
                monthly[m]["dividends"] += a
            elif k == "fee":
                cash += a
                totals["fees"] += a
            elif k == "interest":
                cash += a
                totals["interest"] += a
            else:
                cash += a
                totals["other"] += a

        hv = {t: q * (price_on(t, d) or 0.0) for t, q in shares.items() if q > 1e-9}
        v = sum(hv.values()) + cash
        series_dates.append(d.isoformat())
        s_value.append(round(v, 2))
        s_invested.append(round(net_in, 2))
        s_cash.append(round(cash, 2))
        for t in tickers:
            by_holding[t].append(round(hv.get(t, 0.0), 2))

        b = price_on(BENCHMARK, d) if bench else None
        if b:
            bench_units += flow / b
            s_bench_value.append(round(bench_units * b, 2))
        else:
            s_bench_value.append(None)

        if prev_v is not None and prev_v > 0:
            twr_r.append((v - flow) / prev_v - 1)
            bench_r.append((b / prev_b - 1) if (b and prev_b) else 0.0)
        elif prev_v is not None:
            twr_r.append(0.0)
            bench_r.append(0.0)
        prev_v, prev_b = v, b

    # Cumulative return indices & drawdowns
    twr_idx, bench_idx, dd = [0.0], [0.0], [0.0]
    a, bb, peak = 1.0, 1.0, 1.0
    for r, br in zip(twr_r, bench_r):
        a *= 1 + r
        bb *= 1 + br
        peak = max(peak, a)
        twr_idx.append(round(a - 1, 6))
        bench_idx.append(round(bb - 1, 6))
        dd.append(round(a / peak - 1, 6))

    # Monthly returns (time-weighted)
    mret: dict[str, float] = {}
    bret: dict[str, float] = {}
    for j, r in enumerate(twr_r, start=1):
        m = series_dates[j][:7]
        mret[m] = (1 + mret.get(m, 0.0)) * (1 + r) - 1
        bret[m] = (1 + bret.get(m, 0.0)) * (1 + bench_r[j - 1]) - 1

    last = grid[-1]
    prev_day = grid[-2] if len(grid) > 1 else last
    value = s_value[-1]
    xflows_full = sorted(xflows + [(last, value)])
    xirr = _xirr(xflows_full)

    holdings = []
    for t in tickers:
        q = shares.get(t, 0.0)
        p = price_on(t, last)
        pp = price_on(t, prev_day)
        info = prices.get(t, {})
        hv = q * (p or 0)
        row = dict(
            ticker=t, name=info.get("name") or t,
            type="ETF" if info.get("type") in ("ETF", "MUTUALFUND") else "Stock",
            shares=q, price=p, value=hv, cost=cost.get(t, 0.0) if q > 1e-9 else 0.0,
            avg_cost=(cost[t] / q) if q > 1e-9 else None,
            unrealized=(hv - cost[t]) if q > 1e-9 else 0.0,
            realized=realized.get(t, 0.0), dividends=divs.get(t, 0.0),
            day_change=(q * (p - pp)) if (p and pp) else 0.0,
            day_pct=((p / pp - 1) if (p and pp) else 0.0),
            open=q > 1e-9, stale=t not in prices,
        )
        row["total_pl"] = row["unrealized"] + row["realized"] + row["dividends"]
        row["unrealized_pct"] = (row["unrealized"] / row["cost"]) if row["cost"] else None
        spark = [c for dd_, c in info.get("series", [])][-90:]
        row["spark"] = spark
        holdings.append(row)

    open_h = [h for h in holdings if h["open"]]
    invested_value = sum(h["value"] for h in open_h)
    for h in holdings:
        h["weight"] = h["value"] / value if value else 0
    day_change = sum(h["day_change"] for h in open_h)

    port_stats = _stats(twr_r)
    bench_stats = _stats(bench_r)
    if len(twr_r) > 20:
        mp = sum(twr_r) / len(twr_r)
        mb = sum(bench_r) / len(bench_r)
        cov = sum((x - mp) * (y - mb) for x, y in zip(twr_r, bench_r)) / (len(twr_r) - 1)
        vb = sum((y - mb) ** 2 for y in bench_r) / (len(bench_r) - 1)
        port_stats["beta"] = cov / vb if vb else None
        sx = math.sqrt(sum((x - mp) ** 2 for x in twr_r))
        sy = math.sqrt(vb * (len(bench_r) - 1))
        port_stats["correlation"] = (cov * (len(twr_r) - 1)) / (sx * sy) if sx and sy else None
    bench_stats["beta"] = 1.0
    bench_stats["correlation"] = 1.0

    months = sorted(set(list(monthly) + list(mret)))
    return dict(
        generated=datetime.now().isoformat(timespec="seconds"),
        first_date=first.isoformat(),
        data_through=events[-1]["date"].isoformat(),
        as_of=last.isoformat(),
        benchmark=BENCHMARK,
        missing_prices=[t for t in tickers if t not in prices],
        summary=dict(
            value=value, cash=s_cash[-1], invested_value=invested_value, net_invested=net_in,
            total_gain=value - net_in, total_gain_pct=(value - net_in) / net_in if net_in else None,
            day_change=day_change, day_pct=(day_change / (value - day_change)) if value - day_change else 0,
            unrealized=sum(h["unrealized"] for h in open_h),
            realized=sum(realized.values()),
            dividends=totals["dividends"], divtax=totals["divtax"], fees=totals["fees"],
            interest=totals["interest"], cashback=totals["cashback"],
            twr=twr_idx[-1], bench_twr=bench_idx[-1], xirr=xirr,
            bench_value=s_bench_value[-1],
            positions=len(open_h),
        ),
        stats=dict(portfolio=port_stats, benchmark=bench_stats),
        series=dict(
            dates=series_dates, value=s_value, invested=s_invested, cash=s_cash,
            bench_value=s_bench_value, twr=twr_idx, bench_twr=bench_idx, drawdown=dd,
            by_holding=by_holding,
        ),
        monthly=[dict(month=m, ret=mret.get(m), bench=bret.get(m),
                      deposits=monthly[m].get("deposits", 0.0) + monthly[m].get("withdrawals", 0.0),
                      dividends=monthly[m].get("dividends", 0.0)) for m in months],
        holdings=sorted(holdings, key=lambda h: (-h["open"], -h["value"], -h["total_pl"])),
    )
