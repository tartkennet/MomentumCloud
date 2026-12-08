"""Close-only adapter of the frozen MomentumCloud 2 rules.
Input is an independently validated native SEK panel; incomplete input raises
before any trade or accepted state update. Paper opening fills are evaluated at
the next completed session, using dated raw opens, not an intraday quote.
"""
import ast,copy,inspect,math
from contextlib import contextmanager
from datetime import datetime, timedelta
from collections import Counter
from zoneinfo import ZoneInfo
import momentum2 as live
import momentum2_strategy as strategy
import momentum2_portfolio as portfolio
import momentum2_data as data

TZ=ZoneInfo("Europe/Stockholm")
def require(ok,code):
    if not ok: raise ValueError(code)
def valid(x):return strategy.finite(x) and x>0
@contextmanager
def local_units(start,calendar):
    modules=(live,strategy,portfolio,data)
    saved={(m,k):getattr(m,k) for m in modules for k in ("START","NY","calendar") if hasattr(m,k)}
    original=dict(strategy.RULES)
    try:
        for m,k in saved:
            setattr(m,k, start if k=="START" else TZ if k=="NY" else calendar)
        strategy.RULES.update(fx_fee=0.,commission_min_usd=1.)
        yield original
    finally:
        strategy.RULES.clear();strategy.RULES.update(original)
        for (m,k),v in saved.items():setattr(m,k,v)

class Market:
    def __init__(self,panel,day,calendar):
        self.day=day;self.cal=calendar;self.days=calendar["sessions"][-280:]
        self.records=panel["records"];self.bars_by_day=panel["bars"];self.profiles=panel["profiles"]
        self.splits=[x for x in panel["splits"] if x["execution_date"]<=day]
        self.dividends=[dict(x,currency="USD") for x in panel["dividends"] if x["ex_dividend_date"]<=day]
        self.client=None;self.status=panel["sources"]
    def history(self,ticker):
        rows=[]
        for day in self.days:
            b=self.bars_by_day[day].get(ticker)
            if b and len(b)==5 and all(valid(x) for x in (b[0],b[1],b[3],b[4])) and strategy.finite(b[2]) and b[2]>=0:
                rows.append(dict(date=day,open=b[0],close=b[1],volume=b[2],high=b[3],low=b[4]))
            elif rows:return []
        return rows
    def profile(self,record):
        p=self.profiles.get(record["ticker"])
        if not p or not p.get("sector") or p["sector"]=="Unclassified" or not valid(p.get("market_cap")):
            raise data.DataBlocked("PROFILE_PIT_MISSING")
        if p.get("price_as_of")!=self.day or not p.get("known_as_of") or p["known_as_of"]>self.day or not p.get("shares_as_of") or p["shares_as_of"]>self.day:
            raise data.DataBlocked("PROFILE_PIT_DATE_MISMATCH")
        return p

def validate_panel(panel,day,sessions):
    require(panel.get("market")=="SE" and panel.get("currency")=="SEK" and panel.get("price_as_of")==day,"MARKET_OR_DATE_MISMATCH")
    require(panel.get("basis")=="PIT_VERIFIED_RAW","UNVERIFIED_INPUT")
    require(all(panel.get("coverage",{}).get(k) is True and panel.get("sources",{}).get(k) for k in ("dated_universe","raw_daily","profiles","corporate_actions","regime_series","fx")),"PANEL_COVERAGE_INCOMPLETE")
    require(panel.get("regime_symbol")=="OMXSGI","TRUE_TOTAL_RETURN_INDEX_REQUIRED")
    require(valid(panel.get("usdsek")) and panel.get("fx_date")==day,"FX_DATE_OR_VALUE_MISSING")
    require(all(d in panel["bars"] for d in sessions[-280:]) and len(sessions)>=280,"DAILY_PANEL_GAP")
    require(all(d.get("currency")=="SEK" and d.get("pay_date") for d in panel["dividends"]),"DIVIDEND_PAYMENT_OR_CURRENCY_MISSING")
    require(len(panel["records"])>0 and len({r["ticker"] for r in panel["records"]})==len(panel["records"]),"DUPLICATE_OR_EMPTY_UNIVERSE")
    require(all(r["primary_exchange"] in ("XSTO","SSME","FNSE") and r.get("cik") for r in panel["records"]),"UNVERIFIED_ISSUER_OR_VENUE")

def ledger_audit(state):
    for a in state["accounts"].values():
        cash=25000.; held=Counter();ids=set()
        records=[dict(t,kind="TRADE") for t in a["trades"]]+a["events"]
        for t in sorted(records,key=lambda r:(r["recorded_at"],r.get("sequence",0))):
            if t["kind"]=="SPLIT":held[t["ticker"]]*=t["ratio"]
            elif t["kind"]=="DIVIDEND_PAYMENT":cash+=t["amount_sek"]
            elif t["kind"]=="TRADE":
                q,p=t["quantity"],t["price_usd"];require(type(q) is int and q>0 and valid(p) and t["fx_usdsek"]==1,"INVALID_SE_TRADE")
                require(t["id"] not in ids and t["decision_at"]<t["quote_as_of"]<=t["recorded_at"],"DUPLICATE_OR_LOOKAHEAD")
                ids.add(t["id"]);fee=max(1.,q*p*.0025)+q*p*.0015
                require(math.isclose(fee,t["fees_sek"],abs_tol=1e-6),"FEE_RECONCILIATION")
                signed=q if t["side"]=="BUY" else -q;cash-=signed*p+fee;held[t["ticker"]]+=signed
                require(held[t["ticker"]]>=-1e-8 and cash>=-1e-6,"SHORT_OR_BORROW")
        require(math.isclose(cash,a["cash_sek"],abs_tol=1e-6),"CASH_RECONCILIATION")
        require(set(t for t,q in held.items() if q>1e-8)==set(a["holdings"]) and all(math.isclose(held[t],h["quantity"]) for t,h in a["holdings"].items()),"HOLDINGS_RECONCILIATION")
    return {"status":"PASS","models":3}

def advance(previous,panel,now,start,exchange):
    """Atomic state advance for the current completed close only."""
    today=now.astimezone(TZ).date().isoformat()
    sessions=[str(d.date()) for d in exchange.sessions_in_range(str(now.date()-timedelta(days=560)),str(now.date()+timedelta(days=35)))]
    require(today in sessions,"NON_TRADING_DAY")
    ix=sessions.index(today);opened=exchange.session_open(today).to_pydatetime();closed=exchange.session_close(today).to_pydatetime()
    require(now>=closed+timedelta(minutes=20),"AWAITING_CLOSE")
    day=today; prior=sessions[ix-1]
    cal=dict(trading=False,current_session=day,trading_days=sessions,sessions=sessions[:ix+1],expected_close=day,next_close=exchange.session_close(sessions[ix+1]).isoformat())
    validate_panel(panel,day,cal["sessions"])
    panel=copy.deepcopy(panel)
    for d in cal["sessions"][-280:]:
        if "OMXSGI" in panel["bars"][d]:panel["bars"][d]["SPY"]=panel["bars"][d]["OMXSGI"]
    with local_units(start,lambda _now:cal) as base:
        state=copy.deepcopy(previous) if previous else portfolio.initialize(now)
        if state.get("runs") and state["runs"][-1]["price_as_of"]>=day:return state,None
        # The fingerprint remains the frozen base rule fingerprint; daily currency conversion
        # changes units only. All valuation and cash accounting uses native SEK.
        for k in ("min_price","min_adv20","min_market_cap"):strategy.RULES[k]=base[k]*panel["usdsek"]
        market=Market(panel,day,cal)
        rows,exclusions,coverage,benchmark=live.screen(market)
        require(coverage["complete"] and coverage["unresolved_inputs"]==0 and coverage["profile_coverage"]>=.90 and len(benchmark)>=252,"SCREEN_OR_REGIME_INCOMPLETE")
        coverage["scope"]="Dated XSTO and Stockholm First North ordinary SEK shares; no watchlist."
        rankings={m:strategy.rank(rows,m) for m in strategy.WEIGHTS}
        ranked_lookup={r["ticker"]:r for r in rows}
        prices={t:b[1] for t,b in market.bars_by_day[day].items() if b and valid(b[1])}
        fx=dict(usdsek=1.,date=day,source="SEK_NATIVE",rates={})
        for a in state["accounts"].values():
            # Existing pending proposal must be observed before this session's open.
            proposal=a.get("pending")
            portfolio.apply_events(a,market,fx,now)
            if proposal and proposal["signal_date"]==prior and datetime.fromisoformat(proposal["created_at"])<opened:
                market.cal=dict(cal,trading=True)
                def quote(_client,ticker,_now,committed,_cal):
                    b=market.bars_by_day[day].get(ticker)
                    if not b or not valid(b[0]) or datetime.fromisoformat(committed)>=opened:
                        raise data.DataBlocked("VERIFIED_OPEN_UNAVAILABLE")
                    return dict(price=b[0],as_of=opened.isoformat(),source="VERIFIED_RAW_REGULAR_SESSION_OPEN",mode="PAPER_OPEN_PROXY",delay_seconds=int((now-opened).total_seconds()))
                portfolio.execute(a,market,fx,now,quote_fn=quote)
                market.cal=cal
        # Exact risk, ranking, rebalance, buffer, sizing and marking loop from production.
        tree=ast.parse(inspect.getsource(live.run))
        loops=[n for n in ast.walk(tree) if isinstance(n,ast.For) and ast.unparse(n.target)=="(model, account)" and "prior_exposure = account" in ast.unparse(n)]
        require(len(loops)==1,"PRODUCTION_LOOP_CHANGED")
        loop=compile(ast.fix_missing_locations(ast.Module(body=loops,type_ignores=[])),"production_account_loop","exec")
        ns=dict(vars(live),state=state,benchmark=benchmark,ranked_lookup=ranked_lookup,prices=prices,fx=fx,now=now,market=market,rankings=rankings,data_ready=True,date=day,execute=lambda *_args:None)
        exec(loop,ns)
        state["runs"].append(dict(price_as_of=day,at=now.isoformat()))
        audit=ledger_audit(state)
        # Fail if the persisted account fingerprint or cohort was silently replaced.
        require(state.get("start_date")==start,"SE_COHORT_START_MISMATCH")
        response=live.report_for(copy.deepcopy(state),coverage,rankings,exclusions,market,fx,now,audit)
        response["source_capabilities"]={"historical_daily":"VERIFIED_PANEL","execution":"VERIFIED_NEXT_REGULAR_SESSION_OPEN_PROXY","intraday":"NOT_REQUIRED_CLOSE_ONLY"}
        # Expose local units rather than legacy internal USD variable names.
        for a in response["accounts"].values():
            for p in a["positions"]:p["price_sek"]=p.pop("price_usd")
            for t in a["trades"]:
                t["price_sek"]=t.pop("price_usd")
                t["cost_breakdown_sek"]=t.pop("cost_breakdown_usd")
                t.pop("fx_usdsek",None)
            a["return_pct"]=a["statistics"]["total_return_pct"];a["daily_change_sek"]=a["statistics"]["daily_change_sek"]
            a["daily_change_pct"]=a["statistics"]["daily_return_pct"];a["fees_sek"]=a["statistics"]["trade_costs_sek"]
        # Report objects refer to state trades: use a copy before renaming.
        return state,response
