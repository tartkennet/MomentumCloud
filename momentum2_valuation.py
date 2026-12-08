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


def refresh(report, state, market, fx, prior):
    now = datetime.now(timezone.utc)
    session = calendar(now)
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
        baseline = next((p["nav_sek"] for p in reversed(account["equity"]) if p["date"] < quote_day), INITIAL_SEK)
        display["statistics"].update(total_return_pct=100*(nav/INITIAL_SEK-1),
                                     daily_change_sek=nav-baseline, daily_return_pct=100*(nav/baseline-1))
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
    """Fetch only the holdings valuation inputs, without universe/profile screening."""
    market = Market(cache, now, budget_seconds=150)
    day = market.cal["expected_close"]
    report = copy.deepcopy(prior)
    report.update(market_calendar=market.cal, expected_price_as_of=day)
    if report.get("provisional_close",{}).get("price_as_of")!=day:
        report.pop("provisional_close",None)
    if not any(a["holdings"] for a in state["accounts"].values()):
        return report
    before = next((d for d in reversed(market.cal["sessions"]) if d < day), None)
    market.days = [before, day] if before else [day]
    try:
        if now < close_available(day):
            report["valuation_update"] = dict(prior.get("valuation_update", {}),
                status="CLOSE_PENDING", target_close=day, close_error=None)
            from momentum2_provisional import provisional_close
            report["provisional_close"]=provisional_close(market,state,cache,now)
            return report
        fx = fx_rates(cache, now)
        if before:
            try:
                market.bars_by_day[before] = market.raw(before)
            except DataBlocked:
                pass
        # Only needed for per-position daily comparisons. The accepted ledger
        # already supplies split-adjusted quantities through the marked session.
        market.splits = [dict(ticker=e["ticker"], execution_date=e["effective"])
                         for a in state["accounts"].values() for e in a["events"] if e["kind"]=="SPLIT"]
        candidate = copy.deepcopy(state)
        if any((a.get("processed_through") or "") < day for a in candidate["accounts"].values()):
            market.day = day
            market.now = datetime.fromisoformat(market.cal["expected_close_at"])
            market.actions("splits","execution_date")
            market.actions("dividends","ex_dividend_date")
            for account in candidate["accounts"].values():
                if (account.get("processed_through") or "") < day:
                    apply_events(account,market,dated_fx(fx,day),market.now)
        refresh(report, candidate, market, fx, prior)
        if report.get("valuation_update", {}).get("verified_close")==day:
            state["accounts"] = candidate["accounts"]
            report.pop("provisional_close",None)
    except DataBlocked as error:
        report["valuation_update"] = dict(prior.get("valuation_update", {}),
            status="CLOSE_PENDING", target_close=day, close_error=str(error))
    return report
