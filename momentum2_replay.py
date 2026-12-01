"""Point-in-time replay entry point and explicit input-coverage report."""
import argparse
from datetime import date
from pathlib import Path
import pandas as pd
import exchange_calendars as xcals

from momentum_core_data import read_json, atomic_json
from momentum2_strategy import VERSION, WEIGHTS, fingerprint


def coverage(root, output):
    root = Path(root)
    calendar = xcals.get_calendar("XNYS")
    sessions = calendar.sessions_in_range("2016-12-01","2026-11-30")
    month_ends = [s for i,s in enumerate(sessions) if i==len(sessions)-1 or sessions[i+1].month!=s.month]
    missing = []
    observed = {}
    for stamp in month_ends:
        day = stamp.date().isoformat()
        universe = root/"universe-v1"/(day+".json.gz")
        profiles = root/"momentum2-profiles"/day
        reasons = []
        if not universe.exists():
            reasons.append("DATED_UNIVERSE_MISSING")
        else:
            records = read_json(universe).get("records",[])
            eligible = [r for r in records if r.get("primary_exchange") in ("XNAS","XNYS","XASE") and r.get("type")=="CS"]
            absent = [r["ticker"] for r in eligible if not (profiles/(r["ticker"]+".json")).exists()]
            if absent:
                reasons.append("DATED_MARKET_CAP_OR_CLASSIFICATION_MISSING")
            elif any(read_json(profiles/(r["ticker"]+".json")).get("live_only") for r in eligible):
                reasons.append("LIVE_METADATA_NOT_CERTIFIED_HISTORICAL")
        if not (root/"raw-v1"/(day+".json.gz")).exists():
            reasons.append("RAW_SESSION_MISSING")
        if not (root/"momentum2-fx.json").exists():
            reasons.append("DATED_FX_PANEL_MISSING")
        if reasons:
            missing.append(dict(signal_date=day,reasons=reasons))
        else:
            observed[day] = True
    years = []
    for year in range(2016,2027):
        rows = [r for r in missing if r["signal_date"].startswith(str(year))]
        required = sum(s.year==year for s in month_ends)
        if required:
            years.append(dict(year=year,required_months=required,blocked_months=len(rows)))
    report = dict(version=VERSION,status="DATA_BLOCKED" if missing else "INPUT_REVIEW_REQUIRED",
        financial_go=False,live_approved=False,broker_orders_enabled=False,
        requested_start="2016-12-01",requested_end="2026-11-30",requested_years=10,
        models={model:dict(weights=weights,metrics=None,status="DATA_BLOCKED") for model,weights in WEIGHTS.items()},
        model_fingerprint=fingerprint(),input_coverage=years,blocked_signals=missing,
        walk_forward=[dict(train_start="2016-12-01",train_end=str(year-1)+"-12-31",
                           evaluation_start=str(year)+"-01-01",evaluation_end=min(str(year)+"-12-31","2026-11-30"),
                           status="DATA_BLOCKED",parameter_fit=False) for year in range(2022,2027)],
        limitations=["Current metadata is never substituted for historical market capitalization.",
                     "The existing free market-data entitlement supplies a rolling two-year window.",
                     "A complete delisted-inclusive universe, dated shares, dividends and total-return benchmarks is required.",
                     "Previously studied periods cannot be described as untouched out-of-sample.",
                     "No historical returns are reported for blocked cases."],
        datasets=dict(raw_sessions=len(list((root/"raw-v1").glob("*.json.gz"))),
                      dated_universes=len(list((root/"universe-v1").glob("*.json.gz"))),
                      dated_profiles=len(list((root/"momentum2-profiles").glob("*/*.json")))))
    atomic_json(output,report)
    print("MOMENTUM2_HISTORICAL_INPUTS",report["status"],report["datasets"],flush=True)
    return report


def replay_verified_panels(panels, simulator):
    """Call the same paper engine only after every historical dependency is certified."""
    required = ("dated_universe","dated_market_caps","delisted_coverage","corporate_actions",
                "raw_prices","dated_fx","total_return_indexes","publication_clock")
    if any(not panel.get("certified") or any(panel.get(k) is not True for k in required) for panel in panels):
        raise ValueError("BACKTEST_INPUTS_NOT_CERTIFIED")
    results = {}
    for model in WEIGHTS:
        # simulator implements precommitted next-observation executions.
        results[model] = simulator(model,panels,require_later_quote=True,costs_included=True)
    return results


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--cache",required=True)
    p.add_argument("--output",required=True)
    args=p.parse_args()
    coverage(args.cache,args.output)
