"""Observed portfolio marks. This module never places orders or changes the ledger."""
import copy
from datetime import datetime, time, timedelta, timezone

from momentum2_data import DataBlocked, Market, calendar, fx_rates
from momentum2_portfolio import apply_events, dated_fx, mark, statistics_for, value
from momentum2_strategy import INITIAL_SEK, NY, finite


def entry_fx(account, ticker, quantity):
    """Rebuild the remaining average-cost FX basis, excluding transaction fees."""
    events = [(t["session"], 1, t) for t in account["trades"] if t["ticker"] == ticker]
    events.extend((e["effective"], 0, e) for e in account["events"]
                  if e.get("kind") == "SPLIT" and e["ticker"] == ticker)
    units = usd = sek = 0.0
    for _, trade, row in sorted(events, key=lambda event: event[:2]):
        if not trade:
            units *= row["ratio"]
        elif row["side"] == "BUY":
            units += row["quantity"]
            usd += row["quantity"] * row["price_usd"]
            sek += row["notional_sek"]
        elif units >= row["quantity"] > 0:
            fraction = (units-row["quantity"])/units
            usd *= fraction
            sek *= fraction
            units -= row["quantity"]
        else:
            return None
    return sek/usd if usd > 0 and abs(units-quantity) < 1e-8 else None


def refresh(report, state, market, fx, prior, requested_day=None):
    now = datetime.now(timezone.utc)
    session = calendar(datetime.combine(datetime.fromisoformat(requested_day).date(),time(23),NY)) if requested_day else calendar(now)
    day = session["expected_close"]
    closed = datetime.fromisoformat(session["expected_close_at"])
    holdings = {ticker for account in state["accounts"].values() for ticker in account["holdings"]}
    if not holdings:
        return
    phase = "CLOSE_PENDING"
    close_error = None
    previous = prior.get("valuation_update", {})
    quotes = dict(previous.get("quotes", {}))
    if previous.get("verified_close") == day and holdings.issubset(quotes):
        phase = "CLOSE_VERIFIED"
    elif now >= close_available(day):
        try:
            bars = market.raw(day)
        except DataBlocked as error:
            close_error = str(error)
            bars = {}
        if all(t in bars and finite(bars[t][1]) and bars[t][1] > 0 for t in holdings):
            phase = "CLOSE_VERIFIED"
            quotes = {t: dict(price=bars[t][1], as_of=closed.isoformat(),
                              observed_at=now.isoformat(), source="Massive daily close",
                              provisional=False) for t in holdings}
        elif not close_error:
            close_error = "MISSING_HOLDING_CLOSES"
    # Keep the last accepted observation across transient errors and overnight.
    quotes = {t: q for t, q in quotes.items() if t in holdings}
    if not quotes:
        report["valuation_update"] = dict(status=phase, target_close=day, quotes={},
                                          close_error=close_error, covered=0, expected=len(holdings))
        return
    now = datetime.now(timezone.utc)
    observed_at = max(q["observed_at"] for q in quotes.values())
    report["valuation_update"] = dict(status=phase, target_close=day, quotes=quotes, observed_at=observed_at,
                                      covered=len(quotes), expected=len(holdings), close_error=close_error)
    if phase == "CLOSE_VERIFIED":
        report["valuation_update"]["verified_close"] = day
    elif previous.get("verified_close"):
        report["valuation_update"]["verified_close"] = previous["verified_close"]
    # A screening-only run must not discard the same-day read-only valuation.
    preliminary=prior.get("provisional_close",{})
    if phase!="CLOSE_VERIFIED" and preliminary.get("price_as_of")==day and preliminary.get("accounts"):
        if all({p["ticker"]:p["quantity"] for p in prior.get("accounts",{}).get(m,{}).get("positions",[])}==
               {t:h["quantity"] for t,h in a["holdings"].items()} and
               prior.get("accounts",{}).get(m,{}).get("cash_sek")==a["cash_sek"] and
               not any(t["recorded_at"]>preliminary.get("observed_at","") for t in a["trades"])
               for m,a in state["accounts"].items()):
            report["provisional_close"]=copy.deepcopy(preliminary)
    for model, account in state["accounts"].items():
        display = report["accounts"][model]
        names = account["holdings"]
        if not names or not names.keys() <= quotes.keys():
            continue
        quote_day = min(datetime.fromisoformat(quotes[t]["as_of"]).astimezone(NY).date().isoformat() for t in names)
        if any(t["session"] > quote_day for t in account["trades"]):
            continue
        if any(e.get("effective", "") > quote_day for e in account["events"]):
            continue
        if any(quotes[t]["as_of"] < max((x["quote_as_of"] for x in account["trades"]
                if x["ticker"] == t), default="") for t in names):
            continue
        rate = dated_fx(fx, quote_day)["usdsek"]
        prices = {t: quotes[t]["price"] for t in names}
        if phase == "CLOSE_VERIFIED":
            mark(account, quote_day, prices, fx, now)
            display.update(curve=account["equity"], statistics=statistics_for(account))
        display.update(value(account, prices, rate))
        nav = display["nav_sek"]
        display.update(valuation_pending=False, cash_pct=100 * account["cash_sek"] / nav,
                       valuation_as_of=min(quotes[t]["as_of"] for t in names))
        prior_session = next((d for d in reversed(session["sessions"]) if d < quote_day), None)
        baseline = next((p["nav_sek"] for p in reversed(account["equity"]) if p["date"]==prior_session), None)
        if quote_day == "2026-12-01" and baseline is None:baseline=INITIAL_SEK
        display["statistics"].update(total_return_pct=100*(nav/INITIAL_SEK-1),
                                     daily_change_sek=nav-baseline if baseline else None, daily_return_pct=100*(nav/baseline-1) if baseline else None)
        # The display point is separate from finalized equity and cannot overwrite it.
        display["valuation_point"] = dict(date=quote_day, nav_sek=nav)
        positions = {p["ticker"]: p for p in display["positions"]}
        for ticker, holding in names.items():
            quote = quotes[ticker]
            worth = holding["quantity"] * prices[ticker] * rate
            positions[ticker].update(price_usd=prices[ticker], price_as_of=quote["as_of"],
                price_source=quote["source"], price_delayed=quote["provisional"],
                purchase_price_usd=holding["cost_usd_per_share"], value_sek=worth, quantity=holding["quantity"],
                return_pct=100*(worth/holding["cost_sek"]-1), valuation_fx=rate)
            prior_day = next((d for d in reversed(market.days) if d < quote_day), None)
            prior_bar = market.bars_by_day.get(prior_day, {}).get(ticker)
            if prior_bar and finite(prior_bar[1]) and prior_bar[1] > 0 and not any(
                s["ticker"] == ticker and prior_day < s["execution_date"] <= quote_day for s in market.splits
            ):
                reference = prior_bar[1] * dated_fx(fx, prior_day)["usdsek"]
                positions[ticker].update(daily_change_sek=worth-holding["quantity"]*reference,
                                         daily_return_pct=100*(prices[ticker]*rate/reference-1))
            original_rate = entry_fx(account, ticker, holding["quantity"])
            if original_rate is not None:
                positions[ticker]["fx_effect_sek"] = holding["quantity"] * prices[ticker] * (rate-original_rate)


def close_available(day):
    """Massive Basic releases a session's daily bar after New York midnight."""
    return datetime.combine(datetime.fromisoformat(day).date() + timedelta(days=1), time(0, 5), NY)


def close_report(state, prior, cache, now):
    """Recover missing completed closes in order; never replay or invent fills."""
    market = Market(cache, now, budget_seconds=240)
    day = market.cal["expected_close"]
    report = copy.deepcopy(prior)
    report.update(market_calendar=market.cal, expected_price_as_of=day)
    if report.get("provisional_close",{}).get("price_as_of")!=day:
        report.pop("provisional_close",None)
    if not any(a["holdings"] for a in state["accounts"].values()):
        return report
    last=report.get("valuation_update",{}).get("verified_close")
    available=[d for d in market.cal["sessions"] if now>=close_available(d)]
    # Before the first accepted close, do not reach back before the cohort.
    targets=[d for d in available if d>last] if last else ([day] if day in available else [])
    try:
        fx=fx_rates(cache,now) if targets else None
        for target in targets:
            before=next((d for d in reversed(market.cal["sessions"]) if d<target),None)
            market.days=[before,target] if before else [target]
            if any(any(t["session"]>target for t in a["trades"]) or
                   any(e.get("effective","")>target for e in a["events"])
                   for a in state["accounts"].values()):
                raise DataBlocked("MISSED_CLOSE_REQUIRES_HISTORICAL_LEDGER_REPLAY")
            if before:
                try:market.bars_by_day[before]=market.raw(before)
                except DataBlocked:pass
            market.splits=[dict(ticker=e["ticker"],execution_date=e["effective"])
                           for a in state["accounts"].values() for e in a["events"] if e["kind"]=="SPLIT"]
            candidate=copy.deepcopy(state)
            market.day=target
            target_close=calendar(datetime.combine(datetime.fromisoformat(target).date(),time(23),NY))["expected_close_at"]
            market.now=datetime.fromisoformat(target_close)
            if any((a.get("processed_through") or "")<target for a in candidate["accounts"].values()):
                market.actions("splits","execution_date")
                market.actions("dividends","ex_dividend_date")
                for account in candidate["accounts"].values():
                    if (account.get("processed_through") or "")<target:
                        apply_events(account,market,dated_fx(fx,target),market.now)
            attempt=copy.deepcopy(report)
            refresh(attempt,candidate,market,fx,report,requested_day=target)
            if attempt.get("valuation_update",{}).get("verified_close")!=target:
                raise DataBlocked(attempt.get("valuation_update",{}).get("close_error") or "MISSING_HOLDING_CLOSES")
            state["accounts"]=candidate["accounts"]
            report=attempt
            report.pop("provisional_close",None)
        if now<close_available(day):
            report["valuation_update"]=dict(report.get("valuation_update",{}),status="CLOSE_PENDING",target_close=day,close_error=None)
            # Restore current session clock after historical recovery.
            market.day=day;market.now=now
            from momentum2_provisional import provisional_close
            report["provisional_close"]=provisional_close(market,state,cache,now)
    except DataBlocked as error:
        report["valuation_update"]=dict(report.get("valuation_update",{}),status="CLOSE_PENDING",target_close=day,close_error=str(error))
    return report
