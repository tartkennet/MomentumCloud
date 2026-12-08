"""Research-only adapter. Uses the production screen and account loop, not a second strategy.
Real historical inputs must explicitly be point-in-time. Opening auction simulation
is not an observed intraday fill. Never reads or writes production account state.
"""
import argparse, ast, gzip, hashlib, inspect, json, math, sys
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from collections import Counter
import pandas as pd
import exchange_calendars as xcals
import momentum2 as live
import momentum2_strategy as strategy
import momentum2_portfolio as portfolio
import momentum2_data as data

class Blocked(ValueError): pass

def require(ok, code):
    if not ok: raise Blocked(code)

def daystr(d): return d.date().isoformat()
def valid(x): return strategy.finite(x) and x>0

def load(path):
    return json.loads(gzip.open(path,'rt').read() if str(path).endswith('.gz') else Path(path).read_text())

def production_loop():
    """Compile the actual account loop from production run(), fail if its structure changes."""
    tree=ast.parse(inspect.getsource(live.run))
    candidates=[n for n in ast.walk(tree) if isinstance(n,ast.For) and ast.unparse(n.target)=='(model, account)' and 'prior_exposure = account' in ast.unparse(n)]
    require(len(candidates)==1,'PRODUCTION_ACCOUNT_LOOP_CHANGED')
    node=candidates[0]
    require(all(x in ast.unparse(node) for x in ('regime(', 'commit(', 'execute(', 'mark(', 'apply_events(')),'PRODUCTION_ACCOUNT_LOOP_CONTRACT_CHANGED')
    return compile(ast.fix_missing_locations(ast.Module(body=[node],type_ignores=[])),'production_account_loop','exec')

def provenance():
    return {m.__name__:hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in (live,strategy,portfolio,data)}

@contextmanager
def historical_units(country,start,calendar_fn,commission_min=None):
    """Only local units, calendar, cohort start and costs may differ. Restore globals."""
    orig_rules=dict(strategy.RULES)
    mods=(live,strategy,portfolio,data)
    saved={(m,k):getattr(m,k) for m in mods for k in ('START','NY','calendar') if hasattr(m,k)}
    try:
        for m in mods:
            if hasattr(m,'START'):m.START=start
            if hasattr(m,'NY'):m.NY=ZoneInfo('Europe/Stockholm' if country=='SE' else 'America/New_York')
            if hasattr(m,'calendar'):m.calendar=calendar_fn
        if country=='SE':
            strategy.RULES.update(fx_fee=0.,commission_min_usd=1. if commission_min is None else commission_min)
        elif commission_min is not None:strategy.RULES['commission_min_usd']=commission_min
        yield orig_rules
    finally:
        strategy.RULES.clear();strategy.RULES.update(orig_rules)
        for (m,k),v in saved.items():setattr(m,k,v)

class HistoricalMarket:
    def __init__(self,panel,day,days,cal):
        self.day=day;self.days=days[-280:];self.cal=cal;self.client=None
        # All currency fields are in the market's native units. Legacy names are internal only.
        self.records=panel['universe'][day];self.bars_by_day=panel['bars']
        self.profiles=panel['profiles'][day]
        cutoff=cal['current_session'] or day
        self.splits=[x for x in panel['splits'] if x['execution_date']<=cutoff]
        self.dividends=[dict(x,currency='USD') for x in panel['dividends'] if x['ex_dividend_date']<=cutoff]
        self.benchmark=panel['regime_symbol']
    def history(self,ticker):
        if ticker=='SPY':ticker=self.benchmark
        rows=[]
        for day in self.days:
            b=self.bars_by_day[day].get(ticker)
            if b and valid(b[0]) and valid(b[1]) and strategy.finite(b[2]) and b[2]>=0:
                rows.append(dict(date=day,open=b[0],close=b[1],volume=b[2],high=b[3] if len(b)>3 else None,low=b[4] if len(b)>4 else None))
            elif rows:return []
        return rows
    def profile(self,record):
        p=self.profiles.get(record['ticker'])
        if not p or not p.get('sector') or p.get('sector')=='Unclassified' or not valid(p.get('market_cap')):raise data.DataBlocked('PROFILE_PIT_MISSING')
        if p.get('price_as_of')!=self.day or not p.get('known_as_of') or p['known_as_of']>self.day or not p.get('shares_as_of') or p['shares_as_of']>self.day:raise data.DataBlocked('PROFILE_PIT_DATE_MISMATCH')
        return p

def replay(panel,begin,end,synthetic=False):
    country=panel['country']; require(country in ('SE','US'),'BAD_MARKET')
    require(panel.get('basis')==('SYNTHETIC' if synthetic else 'PIT_VERIFIED_RAW'),'UNVERIFIED_PANEL')
    require(all(panel.get('coverage',{}).get(k) is True for k in ('dated_universe','delisted','profiles','corporate_actions','raw_daily','regime_series','fx')),'PANEL_COVERAGE_INCOMPLETE')
    require(synthetic or all(panel.get('sources',{}).get(k) for k in panel['coverage']),'PANEL_PROVENANCE_MISSING')
    require(synthetic or panel.get('currency')==('SEK' if country=='SE' else 'USD'),'CURRENCY_MISMATCH')
    for dividend in panel['dividends']:
        require(dividend.get('currency')==panel.get('currency') and dividend.get('pay_date'),'DIVIDEND_PAYMENT_OR_CURRENCY_MISSING')
    exchange=xcals.get_calendar('XSTO' if country=='SE' else 'XNYS')
    sessions=exchange.sessions_in_range(pd.Timestamp(begin)-pd.Timedelta(days=550),pd.Timestamp(end))
    days=[daystr(d) for d in sessions]; labels=dict(zip(days,sessions))
    active=[d for d in days if begin<=d<=end]
    require(bool(active),'NO_TEST_SESSIONS')
    def calendar(now):
        day=now.astimezone(strategy.NY).date().isoformat();i=days.index(day)
        label=labels[day]; opened=exchange.session_open(label).to_pydatetime();closed=exchange.session_close(label).to_pydatetime()
        cutoff=i if now>=closed+timedelta(minutes=15) else i-1
        return dict(trading=opened<=now<closed,current_session=day,trading_days=days,sessions=days[:cutoff+1],expected_close=days[cutoff])
    def rate(day):
        f=panel['fx'].get(day);require(valid(f),'FX_MISSING:'+day)
        return dict(date=day,usdsek=1. if country=='SE' else f,source='HISTORICAL_NATIVE_UNIT',rates={}),f
    def close_prices(day):return {t:b[1] for t,b in panel['bars'][day].items() if b and valid(b[1])}
    loop=production_loop(); counts=[]; first=active[0]
    with historical_units(country,first,calendar) as base:
        state=portfolio.initialize(datetime.combine(datetime.fromisoformat(first).date(),datetime.min.time(),timezone.utc))
        for d in active:
            i=days.index(d); prev=days[i-1]; hist=days[max(0,i-280):i]
            require(len(hist)>=280 and all(x in panel['bars'] for x in hist+[d]),'DAILY_PRICE_PANEL_GAP:'+d)
            require(prev in panel['universe'] and prev in panel['profiles'],'DATED_REFERENCE_OR_PROFILE_GAP:'+prev)
            now=exchange.session_open(labels[d]).to_pydatetime()-timedelta(minutes=1)
            cal=calendar(now); market=HistoricalMarket(panel,prev,hist,cal)
            require(len(market.records)>0,'EMPTY_DATED_UNIVERSE:'+prev)
            require(len({r['ticker'] for r in market.records})==len(market.records),'DUPLICATE_REFERENCE_TICKER')
            fx,usdsek=rate(prev)
            for k in ('min_price','min_adv20','min_market_cap'):strategy.RULES[k]=base[k]*(usdsek if country=='SE' else 1.)
            # Alias Swedish regime symbol to production SPY identifier, including corporate events.
            if panel['regime_symbol']!='SPY':
                for events in (market.splits,market.dividends):
                    events.extend([dict(e,ticker='SPY') for e in events if e['ticker']==panel['regime_symbol']])
            rows,excluded,coverage,benchmark=live.screen(market)
            require(len(benchmark)>=252,'REGIME_WARMUP_MISSING:'+prev)
            require(coverage['unresolved_inputs']==0 and coverage['complete'] and coverage['profile_coverage']>=.90,'SCREEN_UNRESOLVED:'+prev+':'+json.dumps(coverage['reasons'],sort_keys=True))
            counts.append((coverage['total'],coverage['qualified']))
            prices=close_prices(prev); rankings={m:strategy.rank(rows,m) for m in strategy.WEIGHTS}
            ns=dict(vars(live),state=state,benchmark=benchmark,ranked_lookup={r['ticker']:r for r in rows},prices=prices,fx=fx,now=now,market=market,rankings=rankings,data_ready=True,date=d)
            exec(loop,ns)
            opened=exchange.session_open(labels[d]).to_pydatetime()
            market.cal=calendar(opened)
            def quote_fn(client,ticker,now,committed,cal):
                b=panel['bars'][d].get(ticker)
                if not b or not valid(b[0]):raise data.DataBlocked('HISTORICAL_OPEN_MISSING')
                require(datetime.fromisoformat(committed)<now,'LOOKAHEAD')
                return dict(price=b[0],as_of=now.isoformat(),source='HISTORICAL_OPEN_SIMULATION',mode='OPEN_PROXY',delay_seconds=0)
            for account in state['accounts'].values():portfolio.execute(account,market,fx,opened,quote_fn=quote_fn)
        # Mark last completed close, not the next session. Corporate actions already processed at open.
        now=exchange.session_close(labels[active[-1]]).to_pydatetime()+timedelta(minutes=15)
        end_fx,_=rate(active[-1]); prices=close_prices(active[-1]);results={}
        for m,a in state['accounts'].items():
            portfolio.mark(a,active[-1],prices,end_fx,now)
            # Independent ledger reconciliation with the actual recorded fees (market-specific).
            cash=strategy.INITIAL_SEK;qty=Counter()
            for x in sorted([dict(t,kind='TRADE') for t in a['trades']]+a['events'],key=lambda x:(x['recorded_at'],x.get('sequence',0))):
                if x['kind']=='SPLIT':qty[x['ticker']]*=x['ratio']
                elif x['kind']=='DIVIDEND_PAYMENT':cash+=x['amount_sek']
                elif x['kind']=='TRADE':
                    require(x['decision_at']<x['quote_as_of']<=x['recorded_at'],'LOOKAHEAD_LEDGER')
                    q=x['quantity']*(1 if x['side']=='BUY' else -1);qty[x['ticker']]+=q;cash-=q*x['price_usd']*x['fx_usdsek']+x['fees_sek']
                    require(cash>=-1e-6 and qty[x['ticker']]>=-1e-8,'CASH_OR_SHORT')
            require(math.isclose(cash,a['cash_sek'],abs_tol=1e-5),'CASH_RECONCILIATION')
            require(set(t for t,q in qty.items() if q>1e-8)==set(a['holdings']) and all(math.isclose(qty[t],h['quantity']) for t,h in a['holdings'].items()),'HOLDING_RECONCILIATION')
            results[m]=dict(stats=portfolio.statistics_for(a),trades=len(a['trades']),holdings=len(a['holdings']),cash_sek=a['cash_sek'],nav_sek=a['equity'][-1]['nav_sek'])
        return dict(status='SYNTHETIC_PASS' if synthetic else 'PIT_STRATEGY_REPLAY_OPEN_SIMULATION',market=country,from_day=first,to_day=active[-1],models=results,screen_sessions=len(counts),qualified_range=[min(x[1] for x in counts),max(x[1] for x in counts)],source_hashes=provenance(),production_mutated=False,broker_orders_enabled=False)

def fixture(country):
    ex=xcals.get_calendar('XSTO' if country=='SE' else 'XNYS'); days=[daystr(x) for x in ex.sessions_in_range('2024-06-01','2026-03-10')]; begin='2026-02-02';end='2026-02-06';factor=10 if country=='SE' else 1
    names=['T%02d'%i for i in range(15)]; records=[dict(ticker=t,name=t,cik=str(i+1),active=True,primary_exchange='XSTO' if country=='SE' else 'XNYS') for i,t in enumerate(names)]
    bars={}; profiles={}; universe={}; fx={}
    for j,d in enumerate(days):
        bars[d]={};profiles[d]={};universe[d]=records;fx[d]=10.
        for i,t in enumerate(names+['SPY']):
            p=float((10+i)*(1+.0005+i*.00012)**j*(1+.004*math.sin(j*.6+i))*factor)
            bars[d][t]=[p*.999,p,500000,p*1.01,p*.99]
            if t!='SPY':profiles[d][t]=dict(sector='SECTOR_'+str(i%5),market_cap=1e9*factor,market_cap_basis='SYNTHETIC',shares_as_of=d,price_as_of=d,known_as_of=d)
    return dict(country=country,currency='SEK' if country=='SE' else 'USD',basis='SYNTHETIC',coverage={k:True for k in ('dated_universe','delisted','profiles','corporate_actions','raw_daily','regime_series','fx')},bars=bars,universe=universe,profiles=profiles,fx=fx,splits=[],dividends=[],regime_symbol='SPY'),begin,end

def selftest():
    original=strategy.fingerprint(); results=[]
    for country in ('SE','US'):
        p,b,e=fixture(country);r=replay(p,b,e,True)
        require(all(a['trades']>0 and a['holdings']<=10 for a in r['models'].values()),'SYNTHETIC_NO_TRADES')
        results.append(r)
        p['coverage']['profiles']=False
        try:replay(p,b,e,True)
        except Blocked:pass
        else:raise AssertionError('missing profiles must block')
    require(strategy.fingerprint()==original,'RULES_NOT_RESTORED')
    return results

def inventory(root):
    root=Path(root);raw=sorted(p.name[:10] for p in (root/'raw-v1').glob('*.json.gz'));refs=sorted(p.name[:10] for p in (root/'universe-v1').glob('*.json.gz')); profiles=sorted(p.name for p in (root/'momentum2-profiles').glob('*') if p.is_dir());
    def summary(xs):return dict(count=len(xs),first=xs[0] if xs else None,last=xs[-1] if xs else None)
    return dict(status='DATA_BLOCKED',us_raw=summary(raw),us_dated_universe=summary(refs),us_profile_days=summary(profiles),us_dates_with_reference_and_profiles=len(set(raw)&set(refs)&set(profiles)),sweden_pit_panel='NOT_PRESENT',reason=['No verified five-year point-in-time Swedish universe, market caps/sectors, delisted instruments and full corporate actions with payment dates','US historical data must also pass dated profile/universe/benchmark coverage'],actual_five_year_return=None)

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--cache');p.add_argument('--panel');p.add_argument('--begin');p.add_argument('--end');p.add_argument('--output',default='research-exact-aggregate.json');a=p.parse_args()
    result=dict(source_hashes=provenance(),selftest=selftest(),coverage=inventory(a.cache or '.'))
    if a.panel:
        try:result['historical']=replay(load(a.panel),a.begin,a.end)
        except (Blocked,data.DataBlocked) as e:result['historical']=dict(status='DATA_BLOCKED',reason=str(e),actual_five_year_return=None)
    Path(a.output).write_text(json.dumps(result,indent=2,allow_nan=False));print('EXACT_RESEARCH_AGGREGATE',json.dumps(result,allow_nan=False),flush=True)
