"""Versioned MomentumCloud 2.0 signals. No broker code or outcome-selected parameters."""
from __future__ import annotations

import copy
import hashlib
import json
import math
import statistics
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

VERSION = "momentumcloud-2.0-20261201"
START = "2026-12-01"
INITIAL_SEK = 25000.0
NY = ZoneInfo("America/New_York")
WEIGHTS = {
    "A": {"r21": .25, "r63": .35, "r126": .25, "r252": .15},
    "B": {"r21": .40, "r63": .40, "r126": .15, "r252": .05},
    "C": {"r126_skip21": .50, "r252_skip21": .50},
}
RULES = dict(min_price=5.0, min_market_cap=300_000_000.0, min_adv20=2_000_000.0,
             minimum_sessions=64, positions=10, rank_buffer=20, sector_slots=3,
             max_position_weight=.20, max_sector_weight=.40, atr_multiple=3.5,
             cooldown_sessions=5, execution_reserve=.0015, fx_fee=.0025,
             commission_rate=.0025, commission_min_usd=1.0, quote_max_age_seconds=1200)
EXCHANGES = {"XNAS", "XNYS", "XASE"}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def fingerprint():
    return digest(dict(version=VERSION, start=START, weights=WEIGHTS, rules=RULES))


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def costs(notional_usd):
    if not finite(notional_usd) or notional_usd < 0:
        raise ValueError("INVALID_NOTIONAL")
    if not notional_usd:
        return dict(commission=0., fx=0., execution=0., total=0.)
    commission = max(RULES["commission_min_usd"], notional_usd * RULES["commission_rate"])
    fx = notional_usd * RULES["fx_fee"]
    execution = notional_usd * RULES["execution_reserve"]
    return dict(commission=commission, fx=fx, execution=execution, total=commission+fx+execution)


def total_return(bars, splits, dividends, as_of):
    """Oldest first. Only events effective on/before each historical session enter returns."""
    rows = [b for b in bars if b["date"] <= as_of]
    if not rows or any(a["date"] >= b["date"] for a, b in zip(rows, rows[1:])):
        raise ValueError("UNORDERED_HISTORY")
    corporate = {}
    for split in splits:
        day = split["execution_date"]
        if day > as_of:
            continue
        ratio = split["split_to"] / split["split_from"]
        if not finite(ratio) or ratio <= 0:
            raise ValueError("INVALID_SPLIT")
        corporate[day] = corporate.get(day, 1.) * ratio
    cash = {}
    for dividend in dividends:
        if dividend.get("currency", "USD").upper() != "USD":
            raise ValueError("NON_USD_DIVIDEND_REQUIRES_DATED_CONVERSION")
        day = dividend["ex_dividend_date"]
        amount = dividend["cash_amount"]
        if day <= as_of:
            if not finite(amount) or amount < 0:
                raise ValueError("INVALID_DIVIDEND")
            cash[day] = cash.get(day, 0.) + amount
    values = [1.]
    for before, row in zip(rows, rows[1:]):
        p, old = row["close"], before["close"]
        if not finite(p) or not finite(old) or min(p, old) <= 0:
            raise ValueError("INVALID_CLOSE")
        factor = corporate.get(row["date"], 1.)
        values.append(values[-1] * (p + cash.get(row["date"], 0.)) * factor / old)
    return rows, values


def metrics(bars, splits, dividends, as_of, benchmark=None):
    rows, tr = total_return(bars, splits, dividends, as_of)
    if len(rows) < RULES["minimum_sessions"]:
        raise ValueError("HISTORY_UNDER_THREE_MONTHS")
    close = rows[-1]["close"]
    ret = [b/a-1 for a, b in zip(tr, tr[1:])]
    answer = {f"r{n}": tr[-1]/tr[-1-n]-1 if len(tr) > n else None for n in (1, 21, 63, 126, 252)}
    answer.update({f"r{n}_skip21": tr[-22]/tr[-1-n]-1 if len(tr) > n else None for n in (126, 252)})
    sigma = statistics.stdev(ret[-min(63, len(ret)):])
    peak = max(tr[-min(252, len(tr)):])
    sma50 = statistics.fmean(tr[-min(50, len(tr)):])
    sma200 = statistics.fmean(tr[-min(200, len(tr)):])
    drawdowns = [x/max(tr[:i+1])-1 for i, x in enumerate(tr)]
    recent_low = min(tr[-min(63, len(tr)):])
    dollar_volumes = [r["close"]*r["volume"] for r in rows[-25:]]
    vol5 = statistics.fmean(dollar_volumes[-5:])
    prior20 = statistics.fmean(dollar_volumes[:-5])
    ranges = []
    for i in range(max(1, len(rows)-14), len(rows)):
        row = rows[i]
        if all(finite(row.get(k)) and row[k] > 0 for k in ("high", "low")):
            ratio = math.prod(s["split_to"]/s["split_from"] for s in splits if s["execution_date"] == row["date"])
            previous = rows[i-1]["close"]/ratio
            subsequent=math.prod(s["split_to"]/s["split_from"] for s in splits if row["date"]<s["execution_date"]<=as_of)
            ranges.append(max(row["high"]-row["low"], abs(row["high"]-previous), abs(row["low"]-previous))/subsequent)
    atr = statistics.fmean(ranges) if len(ranges) == 14 else None
    distance = RULES["atr_multiple"]*(atr if atr else statistics.stdev(ret[-21:])*close)
    if not finite(distance) or distance <= 0:
        raise ValueError("VOLATILITY_NOT_MEASURABLE")
    trend_index=len(tr)-1
    while trend_index>=50 and tr[trend_index]>statistics.fmean(tr[trend_index-49:trend_index+1]) and tr[trend_index]/tr[trend_index-21]>1:
        trend_index-=1
    trend_start=rows[trend_index+1]["date"] if trend_index<len(tr)-1 else None
    relative = None
    if benchmark and len(benchmark) > 63:
        relative = (1+answer["r63"])/(benchmark[-1]/benchmark[-64])-1
    answer.update(price=close, history_sessions=len(rows), vol63=sigma*math.sqrt(252),
                  relative_strength_63=relative, trend_strength=tr[-1]/sma50-1,
                  trend_stability=sum(r>0 for r in ret[-63:])/min(63, len(ret)),
                  above_sma50=tr[-1]>sma50, above_sma200=tr[-1]>sma200,
                  sma50=sma50, sma200=sma200, drawdown_from_high=tr[-1]/peak-1,
                  recovery_from_low=tr[-1]/recent_low-1, worst_drawdown=min(drawdowns),
                  volume_ratio=vol5/prior20 if prior20>0 else None,
                  positive_trend_start=trend_start,trend_start_left_censored=bool(trend_start and trend_index<50),
                  atr14=atr, exit_distance=distance,
                  exit_method="ATR14_X3.5" if atr else "DAILY_STD21_X_PRICE_X3.5",
                  overextension_warning=bool(answer["r21"]>.40 or tr[-1]/sma50>1.30),
                  adv20=statistics.fmean(dollar_volumes[-20:]),
                  return_series63=ret[-63:])
    return answer


def percentile(values, value):
    return (sum(x < value for x in values) + .5*sum(x == value for x in values))/len(values)


def rank(rows, model):
    ranked = copy.deepcopy(rows)
    weights = WEIGHTS[model]
    columns = {key: sorted(r[key] for r in rows if finite(r.get(key))) for key in weights}
    for row in ranked:
        available = {key: weight for key, weight in weights.items() if finite(row.get(key))}
        total = sum(available.values())
        row["normalized_weights"] = {key: weight/total for key, weight in available.items()} if total else {}
        row["components"] = {key: percentile(columns[key], row[key]) for key in available}
        row["score"] = 100*sum(row["normalized_weights"][key]*row["components"][key] for key in available) if total else None
    ranked.sort(key=lambda r: (-(r["score"] if r["score"] is not None else -1), r["ticker"]))
    for i, row in enumerate(ranked):
        row["rank"] = i+1
    return ranked


def select(ranked, holdings, nav_usd, exposure, cooldown=()):
    """Membership can skip an unaffordable whole share, with explicit reasons."""
    valid = [r for r in ranked if finite(r.get("score")) and r.get("r63", 0) > 0 and r["ticker"] not in cooldown]
    by_ticker = {r["ticker"]: r for r in valid}
    retained = [by_ticker[t] for t in holdings if t in by_ticker and by_ticker[t]["rank"] <= RULES["rank_buffer"]]
    chosen, skipped = [], []
    sectors = Counter()
    issuers = set()
    budget = nav_usd*exposure
    minimum = 0.
    for row in sorted(retained, key=lambda r:r["rank"]) + valid:
        if any(x["ticker"] == row["ticker"] for x in chosen):
            continue
        reason = None
        capped = row["price"]*1.03
        need = capped + costs(capped)["total"]
        if row.get("cik") in issuers:
            reason = "DUPLICATE_ISSUER"
        elif sectors[row["sector"]] >= RULES["sector_slots"]:
            reason = "SECTOR_CAP"
        elif capped > nav_usd*RULES["max_position_weight"]:
            reason = "WHOLE_SHARE_POSITION_CAP"
        elif minimum+need > budget:
            reason = "WHOLE_SHARE_BUDGET"
        if reason:
            skipped.append(dict(ticker=row["ticker"], rank=row["rank"], reason=reason))
            continue
        chosen.append(row)
        minimum += need
        sectors[row["sector"]] += 1
        issuers.add(row.get("cik"))
        if len(chosen) == RULES["positions"]:
            break
    return chosen, skipped


def quantities(targets, nav_usd, exposure):
    if not targets:
        return {}, 0.
    caps = {r["ticker"]: r["price"]*1.03 for r in targets}
    quantities = {r["ticker"]: 1 for r in targets}
    sector = {r["ticker"]:r["sector"] for r in targets}
    def spent():
        return sum(q*caps[t]+costs(q*caps[t])["total"] for t,q in quantities.items())
    def valid(ticker):
        values = {t:q*caps[t] for t,q in quantities.items()}
        return (spent() <= nav_usd*exposure+1e-8 and values[ticker] <= nav_usd*RULES["max_position_weight"]+1e-8
                and sum(v for t,v in values.items() if sector[t] == sector[ticker]) <= nav_usd*RULES["max_sector_weight"]+1e-8)
    if spent() > nav_usd*exposure+1e-8 or any(not valid(t) for t in quantities):
        return {}, 0.
    while True:
        candidates = []
        for ticker in quantities:
            quantities[ticker] += 1
            if valid(ticker):
                candidates.append(ticker)
            quantities[ticker] -= 1
        if not candidates:
            break
        chosen = min(candidates, key=lambda t:(quantities[t]*caps[t], t))
        quantities[chosen] += 1
    return quantities, spent()


def regime(benchmark, previous=1.):
    """Gradual exposure change, with no one-day all-cash market switch."""
    if len(benchmark) < 205:
        return previous, "REGIME_HISTORY_UNAVAILABLE"
    below = all(benchmark[-i] < statistics.fmean(benchmark[-i-199:len(benchmark)-i+1]) for i in range(1, 6))
    drawdown = benchmark[-1]/max(benchmark[-252:])-1
    target = .70 if below and drawdown < -.10 else .85 if below else 1.
    exposure = max(previous-.15, min(previous+.15, target))
    return round(exposure, 4), "PERSISTENT_DOWNTREND_AND_DRAWDOWN" if target==.70 else "FIVE_CLOSES_BELOW_SMA200" if below else "NORMAL"
