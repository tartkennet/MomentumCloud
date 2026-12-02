"""Scheduled broad-universe screening, independent A/B/C paper accounts and daily reports."""
from __future__ import annotations

import argparse
import copy
import json
import math
import os
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from momentum_core_data import atomic_json, read_json
from momentum2_data import DataBlocked, Market, calendar, fx_rates, benchmark_indexes
from momentum2_strategy import VERSION, START, INITIAL_SEK, RULES, WEIGHTS, NY, digest, finite, metrics, rank, regime, total_return
from momentum2_portfolio import initialize, audit, apply_events, value, mark, commit, execute, statistics_for, dated_fx


def screen(market):
    groups = {}
    for kind in ("splits","dividends"):
        mapped = {}
        for event in getattr(market,kind):
            mapped.setdefault(event["ticker"],[]).append(event)
        groups[kind] = mapped
    spy_bars = market.history("SPY")
    _, benchmark = total_return(spy_bars,groups["splits"].get("SPY",[]),groups["dividends"].get("SPY",[]),market.day)
    rows,excluded = [],[]
    examined = 0
    profile_candidates = 0
    profile_resolved = 0
    profile_sources=Counter()
    for record in market.records:
        ticker = record["ticker"]
        examined += 1
        reason = None
        raw = market.bars_by_day[market.day].get(ticker)
        if not record.get("cik") or not record.get("active") or any(x in record.get("name","").upper() for x in ("ACQUISITION","BLANK CHECK"," SPAC")):
            reason = "INSTRUMENT_OR_ISSUER"
        elif not raw or not finite(raw[1]) or raw[1]<=0:
            reason = "CURRENT_SESSION_PRICE_MISSING"
        elif raw[1]<RULES["min_price"]:
            reason = "PRICE_UNDER_5_USD"
        else:
            history = market.history(ticker)
            if not history:
                reason = "INTERNAL_HISTORY_GAP"
            elif len(history)<RULES["minimum_sessions"]:
                reason = "HISTORY_UNDER_THREE_MONTHS"
            elif sum(b["close"]*b["volume"] for b in history[-20:])/20<RULES["min_adv20"]:
                reason = "ADV20_UNDER_2M_USD"
            else:
                profile_candidates += 1
                try:
                    profile = market.profile(record)
                    profile_resolved += 1
                    profile_sources[profile.get("metadata_source","MASSIVE_REFERENCE_CACHE")]+=1
                    cap = profile.get("market_cap")
                    if not finite(cap) or cap<=0:
                        reason = "MARKET_CAP_NOT_VERIFIABLE"
                    elif cap<RULES["min_market_cap"]:
                        reason = "MARKET_CAP_UNDER_300M_USD"
                    else:
                        m = metrics(history,groups["splits"].get(ticker,[]),groups["dividends"].get(ticker,[]),market.day,benchmark)
                        rows.append(dict(ticker=ticker,name=record.get("name",""),cik=str(record["cik"]).zfill(10),
                                         exchange=record["primary_exchange"],market_cap=cap,sector=profile["sector"],
                                         market_cap_basis=profile["market_cap_basis"],shares_as_of=profile["shares_as_of"],**m))
                except (DataBlocked,ValueError) as exc:
                    reason = str(exc)
        if reason:
            excluded.append(dict(ticker=ticker,reason=reason))
        if examined % 250 == 0:
            print("SCREEN_PROGRESS",examined,len(market.records),len(rows),profile_resolved,flush=True)
    by_issuer = {}
    for row in sorted(rows,key=lambda r:(-r["adv20"],r["ticker"])):
        if row["cik"] in by_issuer:
            excluded.append(dict(ticker=row["ticker"],reason="DUPLICATE_ISSUER_SHARE_CLASS"))
        else:
            by_issuer[row["cik"]] = row
    rows = list(by_issuer.values())
    unresolved=sum(r["reason"]=="INCREMENTAL_COLLECTION_BUDGET" or r["reason"].startswith(("MASSIVE_HTTP_","PROFILE_")) or
                   r["reason"] in ("CURRENT_SESSION_PRICE_MISSING","MARKET_CAP_NOT_VERIFIABLE","INTERNAL_HISTORY_GAP") for r in excluded)
    counts = dict(total=len(market.records),analyzed=examined-unresolved,inspected_records=examined,
                  unresolved_inputs=unresolved,qualified=len(rows),excluded=len(excluded),
                  reasons=dict(Counter(r["reason"] for r in excluded)),profile_candidates=profile_candidates,
                  profile_resolved=profile_resolved,profile_sources=dict(profile_sources),profile_coverage=profile_resolved/profile_candidates if profile_candidates else 0,
                  scope="All dated XNAS, XNYS and XASE common-stock reference records. No watchlist or ADV truncation.",
                  complete=not any(r["reason"]=="INCREMENTAL_COLLECTION_BUDGET" for r in excluded))
    if counts["qualified"]+counts["excluded"]!=counts["total"]:
        raise ValueError("UNIVERSE_ACCOUNTING_MISMATCH")
    return rows,excluded,counts,benchmark


def evaluate(state,rows,excluded,day,now,rankings):
    stored = state["evaluation"]
    lookup = {r["ticker"]:r for r in rows}
    reasons = {r["ticker"]:r["reason"] for r in excluded}
    ranked_names={model:{r["ticker"] for r in ranked[:20] if finite(r.get("score"))} for model,ranked in rankings.items()}
    for row in excluded:
        entry=stored.setdefault(row["ticker"],{})
        entry.setdefault("first_exclusion",dict(day=day,reason=row["reason"]))
        if entry.get("last_exclusion",{}).get("reason")!=row["reason"]:
            entry["last_exclusion"]=dict(day=day,reason=row["reason"])
    for row in rows:
        entry=stored.setdefault(row["ticker"],{})
        entry.setdefault("first_signal_as_of",entry.get("first_identified",day))
        entry.setdefault("first_observed_at",now.isoformat())
        entry["first_identified"]=datetime.fromisoformat(entry["first_observed_at"]).astimezone(NY).date().isoformat()
        entry["last_qualified"]=day
        for model,names in ranked_names.items():
            if row["ticker"] in names:
                key="first_top20_"+model
                if key not in entry:
                    entry[key]=day
                    entry["first_top20_observed_at_"+model]=now.isoformat()
                elif entry[key]==entry["first_signal_as_of"]:
                    entry.setdefault("first_top20_observed_at_"+model,entry["first_observed_at"])
    winners = sorted(rows,key=lambda r:(-r.get("r21",0),r["ticker"]))[:20]
    for row in winners:
        entry = stored[row["ticker"]]
        entry.setdefault("observations",[])
        if not any(o["day"]==day for o in entry["observations"]):
            entry["observations"].append(dict(day=day,return_1d=row["r1"],return_1m=row["r21"],return_3m=row["r63"],
                in_models=[m for m,a in state["accounts"].items() if row["ticker"] in a["holdings"]]))
    checks = []
    for ticker in ("ANF","FIGS","EPAM"):
        row = lookup.get(ticker)
        checks.append(dict(ticker=ticker,status="QUALIFIED" if row else "EXCLUDED",reason=reasons.get(ticker),
                           metrics={k:row.get(k) for k in ("r21","r63","r126","r252","relative_strength_63")} if row else None))
    early_sales = []
    for model,account in state["accounts"].items():
        for trade in account["trades"]:
            row = lookup.get(trade["ticker"])
            if trade["side"]=="SELL" and row and trade["session"]<day:
                early_sales.append(dict(model=model,ticker=trade["ticker"],sale_session=trade["session"],
                    reason=trade["reason"],subsequent_price_change_pct=100*(row["price"]/trade["price_usd"]-1),
                    observation_as_of=day,diagnostic_only=True))
    suggestions = []
    if counts := Counter(r["reason"] for r in excluded):
        if counts.get("INCREMENTAL_COLLECTION_BUDGET"):
            suggestions.append("Finish the resumable metadata collection before interpreting missing candidates.")
        if counts.get("INTERNAL_HISTORY_GAP"):
            suggestions.append("Review recorded history gaps separately from genuinely young listings.")
    if any(x["subsequent_price_change_pct"]>10 and x["reason"].startswith("VOLATILITY") for x in early_sales):
        suggestions.append("Validate ATR multipliers on a separate chronological holdout before changing exit rules.")
    return dict(as_of=day,strongest_day=[dict(ticker=r["ticker"],return_1d=r["r1"]) for r in sorted(rows,key=lambda x:-x["r1"])[:20]],
        strongest_1m=[dict(ticker=r["ticker"],return_1m=r["r21"],return_3m=r["r63"],
        first_identified=stored[r["ticker"]]["first_identified"],first_observed_at=stored[r["ticker"]]["first_observed_at"],trend_start=r.get("positive_trend_start"),
        trend_start_left_censored=r.get("trend_start_left_censored"),earlier_exclusion=stored[r["ticker"]].get("last_exclusion"),
        first_top20_signal_as_of={m:stored[r["ticker"]].get("first_top20_"+m) for m in WEIGHTS},
        first_top20_observed_at={m:stored[r["ticker"]].get("first_top20_observed_at_"+m) for m in WEIGHTS}) for r in winners],
        named_examples=checks,early_exit_followup=early_sales[-40:],suggestions=suggestions,
        parameter_changes_automatic=False,scope="Observed diagnostics only. No hindsight-selected parameter updates.")


def next_rebalance(account,cal,now):
    month=max(START[:7],now.astimezone(NY).strftime("%Y-%m"))
    if account["decision_month"]==month:
        first=datetime.fromisoformat(month+"-01")+timedelta(days=32)
        month=first.strftime("%Y-%m")
    return next((d for d in cal["trading_days"] if d.startswith(month)),None)


def report_for(state,screening,rankings,exclusions,market,fx,now,independent,errors=()):
    prices = {t:b[1] for t,b in market.bars_by_day[market.day].items() if b and finite(b[1])}
    close_fx=dated_fx(fx,market.day)
    company_names = {record["ticker"]: record.get("name") for record in market.records}
    accounts = {}
    for model,account in state["accounts"].items():
        pending_valuation=any(t["session"]>market.day for t in account["trades"]) or any(e.get("effective","")>market.day for e in account["events"])
        try:
            values = value(account,prices,close_fx["usdsek"])
            if pending_valuation:
                values.update(nav_sek=None,stock_sek=None,claims_sek=None)
        except DataBlocked:
            values = dict(nav_sek=None,stock_sek=None,claims_sek=None,cash_sek=account["cash_sek"])
        current_lookup = {r["ticker"]:r for r in rankings[model]}
        positions = []
        for ticker,holding in account["holdings"].items():
            price = prices.get(ticker)
            worth = holding["quantity"]*price*close_fx["usdsek"] if finite(price) and not pending_valuation else None
            row = current_lookup.get(ticker,{})
            positions.append(dict(ticker=ticker,name=company_names.get(ticker),quantity=holding["quantity"],sector=holding["sector"],
                value_sek=worth,cost_sek=holding["cost_sek"],return_pct=100*(worth/holding["cost_sek"]-1) if worth else None,
                score=row.get("score"),rank=row.get("rank"),exit_level=holding.get("exit_level"),
                price_usd=price,price_as_of=market.day,exit_method=row.get("exit_method")))
        account_stats = statistics_for(account)
        accounts[model] = dict(model=model,name={"A":"Balanserat momentum","B":"Offensivt momentum","C":"Klassiskt momentum"}[model],
            **values,valuation_pending=pending_valuation,positions=positions,trades=account["trades"],statistics=account_stats,curve=account["equity"],
            pending=account["pending"],last_attempt=account["attempts"][-1] if account["attempts"] else None,
            exposure_target=account["exposure"],cash_pct=100*account["cash_sek"]/values["nav_sek"] if values["nav_sek"] else None,
            next_rebalance=next_rebalance(account,market.cal,now),
            rebalance_rule="FIRST_REGULAR_SESSION_EACH_MONTH",regime_reason=account.get("regime_reason"),
            cash_reason="PRESTART" if now.astimezone(NY).date().isoformat()<START else
                "EXECUTION_DATA_BLOCKED" if account["attempts"] and account["attempts"][-1].get("errors") else
                "SCREENING_DATA_INCOMPLETE" if errors else
                "NO_POSITIVE_3M_CANDIDATES" if not any(r.get("r63",0)>0 for r in rankings[model]) else
                "PARTIALLY_INVESTED_OR_PENDING_WHOLE_SHARES")
    slim = lambda row:{k:v for k,v in row.items() if k!="return_series63"}
    compact = lambda row:{k:row[k] for k in ("ticker","score","rank","normalized_weights","components")}
    common = [slim(r) for r in rankings["A"]]
    for row in common:
        for key in ("score","rank","normalized_weights","components"):
            row.pop(key,None)
    return dict(schema_version=2,version=VERSION,start_date=START,initial_sek=INITIAL_SEK,
        mode="PAPER_ONLY",live_approved=False,broker_orders_enabled=False,
        generated_at=now.isoformat(),last_success_at=now.isoformat(),price_as_of=market.day,
        expected_price_as_of=market.cal["expected_close"],market_calendar=market.cal,
        status="DATA_BLOCKED" if errors else "PRESTART" if now.astimezone(NY).date().isoformat()<START else "PAPER_ACTIVE" if any(a["trades"] for a in accounts.values()) else "PAPER_WAITING_FOR_EXECUTION_DATA",
        ranking_verification=dict(verified=not errors,as_of=market.day,reason="COMPLETE_CURRENT_INPUTS" if not errors else "SCREENING_INPUTS_INCOMPLETE"),
        screening=screening,universe_rows=common,rankings={m:[compact(r) for r in rows] for m,rows in rankings.items()},
        top50={m:[slim(r) for r in rows[:50]] for m,rows in rankings.items()},exclusions=exclusions,
        accounts=accounts,primary_model="A",valuation_fx={k:v for k,v in close_fx.items() if k!="rates"},fx={k:v for k,v in fx.items() if k!="rates"},sources=market.status,
        source_capabilities=dict(historical_daily="VERIFIED",intraday="BLOCKED_MASSIVE_HTTP_403_NO_ALTERNATE_KEY"
            if not any(os.getenv(k) for k in ("FINNHUB_API_KEY","ALPACA_API_KEY")) else "FINNHUB_PRIMARY_VERIFY_EACH_EXECUTION",
            free_fallbacks=dict(finnhub_configured=bool(os.getenv("FINNHUB_API_KEY")),
                               alpaca_configured=bool(os.getenv("ALPACA_API_KEY") and os.getenv("ALPACA_SECRET_KEY")))),
        risk_rules=RULES,weights=WEIGHTS,benchmarks=state["benchmarks"],evaluation=state.get("evaluation_report",{}),
        accounting_audit=independent,model_fingerprint=state["model_fingerprint"],
        historical_backtest=state.get("historical_backtest",dict(status="DATA_BLOCKED",reason="No complete dated market-cap/universe/total-return-index panel has passed verification.")),
        archive=state.get("archive"),errors=list(errors),state_sha256=digest(state))


def run(args):
    now = datetime.now(timezone.utc)
    out = Path(args.output)
    out.mkdir(parents=True,exist_ok=True)
    previous = Path(args.previous)
    state_path = previous/"state.json"
    old = read_json(state_path) if state_path.exists() else None
    state = copy.deepcopy(old) if old else initialize(now)
    state["previous_state_sha256"] = digest(old) if old else None
    audit(state)
    atomic_json(out/"state.json",state)
    if args.valuation_only:
        from momentum2_valuation import close_report
        prior = read_json(previous/"report.json") if (previous/"report.json").exists() else read_json("public/data/momentum2.json")
        report = close_report(state,prior,args.cache,now)
        report["accounting_audit"] = audit(state)
        atomic_json(out/"state.json",state)
        atomic_json(out/"report.json",report)
        update = report.get("valuation_update",{})
        diagnostics = {k:v for k,v in update.items() if k!="quotes"}
        atomic_json(out/"diagnostics.json",diagnostics)
        print("MOMENTUM2_CLOSE",json.dumps(diagnostics),flush=True)
        return
    try:
        market = Market(args.cache,now,budget_seconds=args.budget).load()
        fx = fx_rates(args.cache,now)
        rows,exclusions,coverage,benchmark = screen(market)
        now=datetime.now(timezone.utc)
        market.cal=calendar(now)
        rankings = {model:rank(rows,model) for model in WEIGHTS}
        ranked_lookup = {r["ticker"]:r for r in rows}
        prices = {t:b[1] for t,b in market.bars_by_day[market.day].items() if b and finite(b[1])}
        data_ready = coverage["complete"] and coverage["profile_coverage"]>=.90 and market.day==market.cal["expected_close"]
        date = now.astimezone(NY).date().isoformat()
        for model,account in state["accounts"].items():
            prior_exposure=account["exposure"]
            exposure,regime_reason = regime(benchmark,prior_exposure)
            trim_ratio=exposure/prior_exposure if exposure<prior_exposure else 1.
            account["exposure"] = exposure
            account["regime_reason"] = regime_reason
            if date>=START:
                apply_events(account,market,fx,now)
                # A freshly completed close invalidates an unfilled older selection.
                if account.get("pending") and account["pending"]["signal_date"]<market.day:
                    account["attempts"].append(dict(at=now.isoformat(),status="REPLACED_BY_NEW_CLOSE",decision=account["pending"]["id"]))
                    account["pending"] = None
                if data_ready or (account.get("pending") and all(o["side"]=="SELL" for o in account["pending"]["orders"])):
                    execute(account,market,fx,now)
                forced = {}
                for ticker,holding in account["holdings"].items():
                    row = ranked_lookup.get(ticker)
                    if not row:
                        try:
                            row=metrics(market.history(ticker),[s for s in market.splits if s["ticker"]==ticker],
                                [d for d in market.dividends if d["ticker"]==ticker],market.day,benchmark)
                        except ValueError:
                            row=None
                    split_after_close=any(s["ticker"]==ticker and market.day<s["execution_date"]<=date for s in market.splits)
                    if row and market.day>=holding["first_session"] and not split_after_close:
                        holding["peak"] = max(holding["peak"],row["price"])
                        holding["exit_level"] = max(0.,holding["peak"]-row["exit_distance"])
                        if row["price"]<holding["exit_level"]:
                            forced[ticker] = "VOLATILITY_"+row["exit_method"]
                            days = market.cal["trading_days"]
                            i = days.index(market.day)
                            account["cooldown"][ticker] = days[min(i+RULES["cooldown_sessions"],len(days)-1)]
                nav = value(account,prices,fx["usdsek"])["nav_sek"]
                monthly = account["decision_month"]!=date[:7]
                spare = account["cash_sek"]>max(50.,nav*.02)
                if forced and not data_ready:
                    if account.get("pending"):
                        account["attempts"].append(dict(at=now.isoformat(),status="REPLACED_BY_PROTECTIVE_EXIT",decision=account["pending"]["id"]))
                    commit(account,rankings[model],nav,fx,market.day,now,"RISK_EXIT",forced,protective_only=True)
                elif data_ready and (not account.get("pending") or forced or trim_ratio<1) and (monthly or forced or trim_ratio<1 or len(account["holdings"])<10 or spare):
                    commit(account,rankings[model],nav,fx,market.day,now,
                           "MARKET_RISK_GRADUAL_REDUCTION" if trim_ratio<1 else "MONTHLY_REBALANCE" if monthly else "RISK_REPLACEMENT" if forced else "CASH_REINVESTMENT",
                           forced,trim_ratio=trim_ratio)
                mark(account,market.day,prices,fx,now)
            elif data_ready and not account.get("pending"):
                commit(account,rankings[model],INITIAL_SEK,fx,market.day,now,"INITIAL_PAPER_PORTFOLIO")
        # Index observations are kept separate from strategy holdings.
        if market.day>=START:
            close_fx=dated_fx(fx,market.day)
            levels = benchmark_indexes(market.client,args.cache,market.day)
            for label,point in levels.items():
                entry = state["benchmarks"].setdefault(label,dict(status="DATA_BLOCKED",curve=[]))
                if point["verified"]:
                    if not entry.get("anchor") and market.day==START:
                        entry["anchor"] = dict(level=point["level"],fx=close_fx["usdsek"],day=market.day)
                    anchor = entry.get("anchor")
                    entry["status"] = "VERIFIED" if anchor else "MISSING_SAME_START_DATE_ANCHOR"
                    if anchor and not any(r["date"]==market.day for r in entry["curve"]):
                        entry["curve"].append(dict(date=market.day,nav_sek=INITIAL_SEK*point["level"]/anchor["level"]*close_fx["usdsek"]/anchor["fx"]))
                else:
                    entry.update(status="DATA_BLOCKED",reason=point["reason"])
        else:
            state["benchmarks"] = {name:dict(status="AWAITING_START_DATE",curve=[]) for name in ("S&P 500 Total Return","Nasdaq 100 Total Return")}
        state["evaluation_report"] = evaluate(state,rows,exclusions,market.day,now,rankings)
        state["runs"].append(dict(at=now.isoformat(),price_as_of=market.day,
            counts={key:coverage[key] for key in ("total","analyzed","qualified","excluded","profile_resolved")},
            exclusion_digest=digest(exclusions),status="COMPLETE" if data_ready else "DATA_BLOCKED"))
        independent = audit(state)
        atomic_json(out/"state.json",state)
        report = report_for(state,coverage,rankings,exclusions,market,fx,now,independent,
                            [] if data_ready else ["SCREENING_INPUTS_INCOMPLETE"])
        from momentum2_valuation import refresh
        prior = read_json(previous/"report.json") if (previous/"report.json").exists() else {}
        refresh(report,state,market,fx,prior)
        atomic_json(out/"report.json",report)
        atomic_json(out/"diagnostics.json",dict(source_status=market.status,coverage=coverage,requests=market.client.calls))
        print("MOMENTUM2_RESULT",json.dumps(dict(status=report["status"],price_as_of=market.day,
            screening=coverage,accounting_audit=independent,holdings={k:len(a["holdings"]) for k,a in state["accounts"].items()})),flush=True)
    except Exception as exc:
        # Keep accepted trades immutable. A failed refresh never advances last_success_at.
        import re
        message=str(exc)
        code = message if isinstance(exc,(DataBlocked,ValueError)) and re.fullmatch(r"[A-Z0-9_:,.| -]+",message) else type(exc).__name__
        prior = read_json(previous/"report.json") if (previous/"report.json").exists() else read_json("public/data/momentum2.json")
        prior.update(status="DATA_BLOCKED",checked_at=now.isoformat(),errors=[code],collection_failed=True,
                     ranking_verification=dict(verified=False,as_of=prior.get("price_as_of"),reason=code),
                     expected_price_as_of=calendar(now)["expected_close"])
        atomic_json(out/"report.json",prior)
        atomic_json(out/"diagnostics.json",dict(status="DATA_BLOCKED",code=code))
        # Restore the entire accepted state if any part of this run failed.
        failed_state = copy.deepcopy(old) if old else initialize(now)
        failed_state["previous_state_sha256"] = digest(old) if old else None
        atomic_json(out/"state.json",failed_state)
        print("MOMENTUM2_DATA_BLOCKED",code,flush=True)
        if not isinstance(exc,(DataBlocked,ValueError)):
            raise


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    for name in ("cache","previous","output"):
        parser.add_argument("--"+name,required=True)
    parser.add_argument("--budget",type=int,default=2100)
    parser.add_argument("--valuation-only",action="store_true")
    run(parser.parse_args())
