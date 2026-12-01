"""Three append-only SEK paper books. Decisions precede every executable quote."""
from __future__ import annotations

import copy
import math
import statistics
from collections import defaultdict
from datetime import datetime, timezone

from momentum2_strategy import INITIAL_SEK, START, VERSION, RULES, NY, costs, digest, fingerprint, finite, quantities, select
from momentum2_data import DataBlocked, execution_quote


def initialize(now):
    account = lambda model:dict(model=model,cash_sek=INITIAL_SEK,holdings={},trades=[],equity=[],
                               pending=None,decisions=[],attempts=[],events=[],receivables=[],
                               decision_month=None,processed_through=None,cooldown={},exposure=1.)
    return dict(schema_version=2,version=VERSION,model_fingerprint=fingerprint(),start_date=START,
                initial_sek=INITIAL_SEK,created_at=now.isoformat(),live_approved=False,broker_orders_enabled=False,
                accounts={model:account(model) for model in ("A","B","C")},runs=[],evaluation={},
                benchmarks={},previous_state_sha256=None,archive=None)


def audit(state):
    if (state["version"]!=VERSION or state["model_fingerprint"]!=fingerprint() or state["initial_sek"]!=INITIAL_SEK
            or state["start_date"]!=START or state["live_approved"] is not False or state["broker_orders_enabled"] is not False):
        raise ValueError("COHORT_IDENTITY_MISMATCH")
    for model, account in state["accounts"].items():
        # Reconstruct in timestamp order, since splits can occur between trades.
        cash = INITIAL_SEK
        held = defaultdict(float)
        records = [dict(t,kind="TRADE") for t in account["trades"]]+account["events"]
        for row in sorted(records,key=lambda r:(r["recorded_at"],r.get("sequence",0))):
            if row["kind"]=="SPLIT":
                held[row["ticker"]] *= row["ratio"]
            elif row["kind"]=="DIVIDEND_PAYMENT":
                cash += row["amount_sek"]
            elif row["kind"]=="TRADE":
                quantity, price, fx = row["quantity"], row["price_usd"], row["fx_usdsek"]
                if not (type(quantity) is int and quantity>0 and finite(price) and price>0 and finite(fx) and fx>0):
                    raise ValueError("INVALID_PAPER_TRADE")
                if row["session"]<START or not row["decision_at"]<row["quote_as_of"]<=row["recorded_at"]:
                    raise ValueError("LOOKAHEAD_OR_PRESTART_TRADE")
                charge = max(1.,quantity*price*.0025)+quantity*price*.004
                if not math.isclose(charge*fx,row["fees_sek"],abs_tol=1e-6):
                    raise ValueError("FEE_RECONCILIATION")
                if row["side"]=="BUY":
                    cash -= quantity*price*fx+row["fees_sek"]
                    held[row["ticker"]] += quantity
                else:
                    if held[row["ticker"]]+1e-8<quantity:
                        raise ValueError("PAPER_SHORT_POSITION")
                    cash += quantity*price*fx-row["fees_sek"]
                    held[row["ticker"]] -= quantity
                if cash < -1e-6:
                    raise ValueError("PAPER_BORROWING")
        held = {t:q for t,q in held.items() if q>1e-8}
        if set(held)!=set(account["holdings"]) or any(not math.isclose(q,account["holdings"][t]["quantity"],abs_tol=1e-8) for t,q in held.items()):
            raise ValueError("HOLDINGS_RECONCILIATION")
        if not math.isclose(cash,account["cash_sek"],abs_tol=1e-6):
            raise ValueError("CASH_RECONCILIATION")
        ids = [t["id"] for t in account["trades"]]
        if len(ids)!=len(set(ids)):
            raise ValueError("DUPLICATE_TRANSACTION")
    return dict(status="PASS",models=3,live_approved=False,broker_orders_enabled=False)


def dated_fx(fx,day):
    rates=dict(fx.get("rates",{}))
    rates[fx["date"]]=fx["usdsek"]
    available=[d for d,v in rates.items() if d<=day and finite(v) and v>0]
    if not available:
        raise DataBlocked("VALUATION_FX_MISSING")
    selected=max(available)
    return dict(fx,date=selected,usdsek=rates[selected])


def entitled_quantity(account,market,ticker,ex_day):
    records=[dict(day=t["session"],phase=1,stamp=t["recorded_at"],quantity=t["quantity"] if t["side"]=="BUY" else -t["quantity"])
             for t in account["trades"] if t["ticker"]==ticker and t["session"]<ex_day]
    records += [dict(day=s["execution_date"],phase=0,stamp="",ratio=s["split_to"]/s["split_from"])
                for s in market.splits if s["ticker"]==ticker and START<=s["execution_date"]<=ex_day]
    quantity=0.
    for record in sorted(records,key=lambda r:(r["day"],r["phase"],r["stamp"])):
        quantity=quantity*record["ratio"] if record["phase"]==0 else quantity+record["quantity"]
    return quantity


def apply_events(account, market, fx, now):
    through = account["processed_through"] or START
    event_day=max(market.day,now.astimezone(NY).date().isoformat())
    for event in sorted(market.splits,key=lambda e:e["execution_date"]):
        day,ticker = event["execution_date"],event["ticker"]
        key = "SPLIT:"+str(event.get("id") or digest(event))
        if not START<=day<=event_day or day<through or any(x["id"]==key for x in account["events"]):
            continue
        if ticker not in account["holdings"]:
            continue
        holding = account["holdings"][ticker]
        factor = event["split_to"]/event["split_from"]
        holding["quantity"] *= factor
        holding["peak"] /= factor
        holding["cost_usd_per_share"] /= factor
        account["events"].append(dict(id=key,kind="SPLIT",ticker=ticker,ratio=factor,effective=day,recorded_at=now.isoformat(),sequence=-1))
    for event in sorted(market.dividends,key=lambda e:e["ex_dividend_date"]):
        day,ticker = event["ex_dividend_date"],event["ticker"]
        key = "DIVIDEND:"+str(event.get("id") or digest(event))
        if not START<=day<=event_day or day<through or any(x["id"]==key for x in account["events"]):
            continue
        # Reconstruct the ex-date opening position, including already sold shares.
        quantity=entitled_quantity(account,market,ticker,day)
        if quantity<=0:
            continue
        if event.get("currency","USD").upper()!="USD":
            raise DataBlocked("HELD_NON_USD_DIVIDEND")
        amount = quantity*event["cash_amount"]
        account["receivables"].append(dict(id=key,ticker=ticker,amount_usd=amount,pay_date=event.get("pay_date")))
        account["events"].append(dict(id=key,kind="DIVIDEND_CLAIM",ticker=ticker,amount_usd=amount,effective=day,recorded_at=now.isoformat(),sequence=-1))
    remaining = []
    for claim in account["receivables"]:
        if claim["pay_date"] and claim["pay_date"]<=now.astimezone(NY).date().isoformat():
            amount = claim["amount_usd"]*fx["usdsek"]*(1-RULES["fx_fee"])
            account["cash_sek"] += amount
            account["events"].append(dict(id=claim["id"]+":PAY",kind="DIVIDEND_PAYMENT",ticker=claim["ticker"],
                amount_sek=amount,fx=fx["usdsek"],fx_date=fx["date"],effective=claim["pay_date"],
                fx_fee_sek=claim["amount_usd"]*fx["usdsek"]*RULES["fx_fee"],recorded_at=now.isoformat(),sequence=-1))
        else:
            remaining.append(claim)
    account["receivables"] = remaining
    account["processed_through"] = event_day


def value(account, prices, fx):
    absent = [ticker for ticker in account["holdings"] if not finite(prices.get(ticker)) or prices[ticker]<=0]
    if absent:
        raise DataBlocked("HELD_PRICE_MISSING:"+",".join(sorted(absent)))
    stock = sum(h["quantity"]*prices[ticker]*fx for ticker,h in account["holdings"].items())
    claims = sum(r["amount_usd"] for r in account["receivables"])*fx
    return dict(nav_sek=account["cash_sek"]+stock+claims,stock_sek=stock,claims_sek=claims,cash_sek=account["cash_sek"])


def commit(account, ranked, nav, fx, day, now, reason, forced=(), protective_only=False, trim_ratio=1.):
    month = max(START[:7],now.astimezone(NY).strftime("%Y-%m"))
    cooldown = {ticker for ticker,until in account["cooldown"].items() if until>=day}
    targets, skipped = select(ranked,account["holdings"],nav/fx["usdsek"],account["exposure"],cooldown|set(forced)) if not protective_only else ([],[])
    amounts,reserve = quantities(targets,nav/fx["usdsek"],account["exposure"])
    lookup = {r["ticker"]:r for r in targets}
    orders = []
    monthly = account["decision_month"]!=month
    sector_values=defaultdict(float)
    for ticker,holding in account["holdings"].items():
        if ticker in lookup:
            sector_values[holding["sector"]]+=holding["quantity"]*lookup[ticker]["price"]*fx["usdsek"]
    for ticker,holding in account["holdings"].items():
        quantity = math.floor(holding["quantity"]+1e-8)
        row = lookup.get(ticker)
        if ticker in forced or (not row and not protective_only):
            desired = 0
        elif trim_ratio<1:
            desired = max(1,math.ceil(quantity*trim_ratio))
        elif row and (holding["quantity"]*row["price"]*fx["usdsek"]>nav*.25 or
                      sector_values[holding["sector"]]>nav*RULES["max_sector_weight"]):
            desired = min(quantity,amounts.get(ticker,quantity))
        else:
            # Small rank/weight drift does not force the sale of winners.
            desired = quantity
        if quantity>desired:
            exit_reason=forced.get(ticker,reason) if isinstance(forced,dict) else reason
            if ticker not in forced and trim_ratio>=1 and row:
                if holding["quantity"]*row["price"]*fx["usdsek"]>nav*.25:
                    exit_reason="POSITION_CONCENTRATION_REBALANCE"
                elif sector_values[holding["sector"]]>nav*RULES["max_sector_weight"]:
                    exit_reason="SECTOR_CONCENTRATION_REBALANCE"
            orders.append(dict(ticker=ticker,side="SELL",quantity=quantity-desired,reason=exit_reason,
                               score=row["score"] if row else None))
    for row in targets:
        ticker = row["ticker"]
        held=account["holdings"].get(ticker,{}).get("quantity",0)
        quantity=max(0,amounts.get(ticker,0)-math.floor(held+1e-8))
        if quantity:
            orders.append(dict(ticker=ticker,side="BUY",quantity=quantity,limit=row["price"]*1.03,
                               reason=reason,score=row["score"],sector=row["sector"],cik=row["cik"]))
    if not orders:
        if monthly and len(account["holdings"])==10:
            account["decision_month"] = month
        return None
    proposal = dict(created_at=now.isoformat(),signal_date=day,reason=reason,month=month,model=account["model"],
                    orders=orders,target_tickers=[r["ticker"] for r in targets],skipped=skipped,
                    reserved_usd=reserve,fx=fx["usdsek"],fx_date=fx["date"],nav_sek=nav)
    proposal["id"] = digest(proposal)
    account["pending"] = proposal
    account["decisions"].append(copy.deepcopy(proposal))
    return proposal


def execute(account, market, fx, now, quote_fn=execution_quote):
    proposal = account.get("pending")
    if not proposal or now.astimezone(NY).date().isoformat()<START or not market.cal["trading"]:
        return
    if proposal["month"]!=now.astimezone(NY).strftime("%Y-%m"):
        account["attempts"].append(dict(at=now.isoformat(),status="EXPIRED_MONTH",decision=proposal["id"]))
        account["pending"] = None
        return
    received = {}
    errors = {}
    today=now.astimezone(NY).date().isoformat()
    changed={s["ticker"] for s in getattr(market,"splits",[]) if proposal["signal_date"]<s["execution_date"]<=today}
    for ticker in sorted({o["ticker"] for o in proposal["orders"]}):
        if ticker in changed:
            errors[ticker]="SPLIT_REQUIRES_NEW_POST_ACTION_CLOSE"
            continue
        try:
            fetch_at=max(now,datetime.now(timezone.utc)) if quote_fn is execution_quote else now
            received[ticker] = quote_fn(market.client,ticker,fetch_at,proposal["created_at"],market.cal)
        except DataBlocked as exc:
            errors[ticker] = str(exc)
    booked=datetime.now(timezone.utc)
    if booked<now:
        booked=now
    # Tests pass the replay clock explicitly. Live paths always recheck at recording time.
    if quote_fn is execution_quote:
        from momentum2_data import validate_quote, calendar
        for ticker,quote in received.items():
            try:
                validate_quote(quote,booked,proposal["created_at"],calendar(booked))
            except DataBlocked as exc:
                errors[ticker]=str(exc)
        now=booked
    if any(t["side"]=="SELL" and t["ticker"] in errors for t in proposal["orders"]):
        account["attempts"].append(dict(at=now.isoformat(),status="EXIT_QUOTE_BLOCKED",decision=proposal["id"],errors=errors))
        return
    pending = []
    for order in proposal["orders"]:
        ticker,quantity = order["ticker"],order["quantity"]
        transaction_id = digest(dict(decision=proposal["id"],ticker=ticker,side=order["side"],quantity=quantity))
        if any(t["id"]==transaction_id for t in account["trades"]):
            continue
        if ticker in errors:
            pending.append(order)
            continue
        quote = received[ticker]
        price,rate = quote["price"],fx["usdsek"]
        notional = quantity*price
        charges = costs(notional)
        fees = charges["total"]*rate
        if order["side"]=="BUY" and price<RULES["min_price"]:
            errors[ticker]="PRICE_UNDER_5_AT_EXECUTION"
            pending.append(order)
            continue
        if order["side"]=="BUY" and (price>order["limit"] or notional*rate+fees>account["cash_sek"]+1e-8):
            errors[ticker] = "LIMIT_OR_CASH_NOT_AVAILABLE"
            pending.append(order)
            continue
        if order["side"]=="SELL":
            holding = account["holdings"].get(ticker)
            if not holding or holding["quantity"]+1e-8<quantity:
                errors[ticker] = "CORPORATE_ACTION_CHANGED_QUANTITY"
                pending.append(order)
                continue
            account["cash_sek"] += notional*rate-fees
            original=holding["quantity"]
            holding["quantity"] -= quantity
            holding["cost_sek"] *= holding["quantity"]/original
            if holding["quantity"]<1e-8:
                del account["holdings"][ticker]
        else:
            account["cash_sek"] -= notional*rate+fees
            if ticker in account["holdings"]:
                holding=account["holdings"][ticker]
                if holding["cik"]!=order["cik"]:
                    raise ValueError("TOPUP_ISSUER_MISMATCH")
                old_quantity=holding["quantity"]
                holding["quantity"]+=quantity
                holding["cost_usd_per_share"]=(old_quantity*holding["cost_usd_per_share"]+notional)/holding["quantity"]
                holding["cost_sek"]+=notional*rate+fees
                holding["peak"]=max(holding["peak"],price)
            else:
                account["holdings"][ticker] = dict(quantity=quantity,first_session=now.astimezone(NY).date().isoformat(),
                    cost_sek=notional*rate+fees,cost_usd_per_share=price,peak=price,sector=order["sector"],cik=order["cik"])
        account["trades"].append(dict(id=transaction_id,sequence=len(account["trades"])+1,session=now.astimezone(NY).date().isoformat(),
            recorded_at=now.isoformat(),decision_at=proposal["created_at"],signal_date=proposal["signal_date"],
            quote_as_of=quote["as_of"],ticker=ticker,side=order["side"],quantity=quantity,price_usd=price,
            fx_usdsek=rate,fx_date=fx["date"],fx_source=fx["source"],fees_sek=fees,cost_breakdown_usd=charges,
            notional_sek=notional*rate,score=order["score"],reason=order["reason"],quote_source=quote["source"],
            price_mode=quote["mode"],quote_delay_seconds=quote["delay_seconds"],decision_id=proposal["id"],
            live_approved=False,broker_orders_enabled=False))
    account["attempts"].append(dict(at=now.isoformat(),decision=proposal["id"],status="PARTIAL" if pending else "FILLED",errors=errors))
    if pending:
        account["pending"] = dict(proposal,orders=pending)
    else:
        account["pending"] = None
        account["decision_month"] = proposal["month"]


def mark(account, day, prices, fx, now):
    if day<START:
        return
    if account["equity"] and account["equity"][-1]["date"]>=day:
        return
    # Fills observed after this close must not be valued backwards at that close.
    if any(t["session"]>day for t in account["trades"]) or any(e.get("effective","")>day for e in account["events"]):
        return
    fx=dated_fx(fx,day)
    valuation = value(account,prices,fx["usdsek"])
    from momentum2_data import calendar
    sessions=calendar(now)["sessions"]
    previous=account["equity"][-1]["date"] if account["equity"] else None
    gap=sum((previous<d<=day) if previous else (START<=d<=day) for d in sessions)>1
    account["equity"].append(dict(date=day,gap_before=gap,observed_at=now.isoformat(),fx=fx["usdsek"],fx_date=fx["date"],
        **valuation,fees_sek=sum(t["fees_sek"] for t in account["trades"])+sum(e.get("fx_fee_sek",0) for e in account["events"] if e["kind"]=="DIVIDEND_PAYMENT"),
        invested_pct=100*valuation["stock_sek"]/valuation["nav_sek"]))


def statistics_for(account):
    equity = account["equity"]
    trades = account["trades"]
    dividend_fx_fees=sum(e.get("fx_fee_sek",0) for e in account["events"] if e["kind"]=="DIVIDEND_PAYMENT")
    result = dict(total_return_pct=None,daily_change_sek=None,daily_return_pct=None,weekly_return_pct=None,monthly_return_pct=None,year_return_pct=None,
                  annualized_return_pct=None,max_drawdown_pct=None,sharpe=None,sortino=None,volatility_pct=None,
                  winning_trades_pct=None,average_win_sek=None,average_loss_sek=None,
                  trade_costs_sek=sum(t["fees_sek"] for t in trades)+dividend_fx_fees,
                  fx_costs_sek=sum(t["cost_breakdown_usd"]["fx"]*t["fx_usdsek"] for t in trades)+dividend_fx_fees,
                  turnover_pct=sum(t["notional_sek"] for t in trades)/INITIAL_SEK*100,sessions=len(equity),
                  closed_lots=0,rf_convention="ZERO_RF_EXPLICIT",sample_warning=None)
    if not equity:
        return result
    navs = [INITIAL_SEK]+[r["nav_sek"] for r in equity]
    returns = [b/a-1 for a,b in zip(navs,navs[1:])]
    result["total_return_pct"] = 100*(navs[-1]/INITIAL_SEK-1)
    contiguous=not any(r.get("gap_before") for r in equity)
    result["daily_return_pct"] = returns[-1]*100 if not equity[-1].get("gap_before") else None
    result["daily_change_sek"] = navs[-1]-navs[-2] if not equity[-1].get("gap_before") else None
    for label,count in (("weekly_return_pct",5),("monthly_return_pct",21),("year_return_pct",252)):
        if len(returns)>=count and not any(r.get("gap_before") for r in equity[-count:]):
            result[label] = 100*(navs[-1]/navs[-1-count]-1)
    peak,drawdown = INITIAL_SEK,0.
    for nav in navs:
        peak = max(peak,nav)
        drawdown = min(drawdown,nav/peak-1)
    result["max_drawdown_pct"] = 100*drawdown
    if len(returns)>=20 and contiguous:
        sigma = statistics.stdev(returns)
        downside = math.sqrt(sum(min(r,0.)**2 for r in returns)/len(returns))
        result["volatility_pct"] = sigma*math.sqrt(252)*100
        result["sharpe"] = statistics.fmean(returns)/sigma*math.sqrt(252) if sigma else None
        result["sortino"] = statistics.fmean(returns)/downside*math.sqrt(252) if downside else None
    else:
        result["sample_warning"] = "At least 20 observed daily returns required for risk ratios"
    if len(returns)>=252 and contiguous:
        result["annualized_return_pct"] = 100*((navs[-1]/INITIAL_SEK)**(252/len(returns))-1)
    lots = defaultdict(list)
    pnl = []
    lot_records=[dict(t,kind="TRADE") for t in trades]+[e for e in account["events"] if e["kind"]=="SPLIT"]
    for trade in sorted(lot_records,key=lambda r:(r["recorded_at"],r.get("sequence",0))):
        ticker = trade["ticker"]
        if trade["kind"]=="SPLIT":
            for lot in lots[ticker]:
                lot[0]*=trade["ratio"]
                lot[1]/=trade["ratio"]
            continue
        if trade["side"]=="BUY":
            lots[ticker].append([trade["quantity"],(trade["notional_sek"]+trade["fees_sek"])/trade["quantity"]])
        else:
            left = trade["quantity"]
            net = (trade["notional_sek"]-trade["fees_sek"])/trade["quantity"]
            while left and lots[ticker]:
                lot = lots[ticker][0]
                used = min(left,lot[0])
                pnl.append(used*(net-lot[1]))
                lot[0] -= used
                left -= used
                if lot[0]<=1e-8:
                    lots[ticker].pop(0)
    if pnl:
        wins,losses = [x for x in pnl if x>0],[x for x in pnl if x<0]
        result.update(closed_lots=len(pnl),winning_trades_pct=100*len(wins)/len(pnl),
                      average_win_sek=statistics.fmean(wins) if wins else None,
                      average_loss_sek=statistics.fmean(losses) if losses else None)
    if not contiguous:
        result.update(max_drawdown_pct=None,sample_warning="Missing observed sessions prevent a complete drawdown series and contiguous daily risk ratios.")
    return result
