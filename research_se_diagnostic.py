"""Isolated partial-sample Swedish research. Never imports or writes a live ledger."""
import contextlib, io, json, math, os, bisect
from pathlib import Path
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import pandas as pd
import exchange_calendars as xcals
import requests
import xml.etree.ElementTree as ET
import research_exact_replay as e
import momentum2 as live
import momentum2_strategy as strategy
import momentum2_portfolio as portfolio
import momentum2_data as data

root=Path(os.environ['RUNNER_TEMP'])
ex=xcals.get_calendar('XSTO',start='2020-12-01',end='2026-12-15')
days=[e.daystr(d) for d in ex.sessions_in_range('2020-12-01','2026-11-30')]
last_month={d[:7]:d for d in days}
dayindex={d:i for i,d in enumerate(days)}
start='2021-12-07'; end=days[-1]
bars={d:{} for d in days}; anchors={}; splits=[]; dividends=[]; rejects=Counter()
meta=e.load(root/'identity'/'mapping.json')
manifest=e.load(root/'quotes'/'quote_manifest.json')
group=defaultdict(list)
for r in manifest: group[r['isin']].append(r)
for isin, rs in group.items():
    candidates=[]
    for r in rs:
        if not r.get('file') or r.get('ticker_multiple_isins')!=1:continue
        symbol=r['symbol']
        a=[x for x in meta['anchors'][isin] if x['symbol'].strip().replace(' ','-').replace('.','-')+'.ST'==symbol]
        if not a:continue
        f=pd.read_csv(root/'quotes'/'quotes'/r['file'],index_col='date')
        f.index=f.index.astype(str).str[:10]
        if f.empty or not f.index.is_unique or f.index[-1]!=end or f.index[0] not in dayindex:continue
        if list(f.index)!=days[dayindex[f.index[0]]:]:continue
        required=['Open','High','Low','Close','Volume']
        if not all(c in f for c in required) or not all(math.isfinite(float(v)) for v in f[required].to_numpy().ravel()):continue
        if (f[required[:4]]<=0).any().any() or (f.Volume<0).any():continue
        rat=f.get('Stock Splits',pd.Series(0.,index=f.index)).fillna(0).replace(0,1)
        if (rat<=0).any():continue
        factor=rat.iloc[::-1].cumprod().iloc[::-1]/rat
        raw=f.copy();raw[required[:4]]=f[required[:4]].mul(factor,axis=0);raw.Volume=f.Volume/factor
        checks=[(last_month[x['month']],x['close']) for x in a if x.get('close') and x['month'] in last_month and last_month[x['month']] in f.index]
        if not checks or any(abs(raw.loc[d,'Close']/v-1)>=.005 for d,v in checks):continue
        candidates.append((r,a,raw,rat,factor))
    if len(candidates)!=1:
        rejects['NO_UNIQUE_CONTINUOUS_ANCHORED_RAW_RECONSTRUCTION']+=1;continue
    r,a,f,rat,factor=candidates[0];t=isin
    anchors[t]=sorted([(last_month[x['month']],(pd.Timestamp(last_month[x['month']])+pd.Timedelta(days=30)).date().isoformat(),x) for x in a if x['month'] in last_month and e.valid(x.get('shares_listed')) and x.get('sector') and x['sector'] not in ('nan','Unclassified')],key=lambda x:x[0])
    for d,row in f.iterrows():
        bars[d][t]=[float(row.Open),float(row.Close),float(row.Volume),float(row.High),float(row.Low)]
        if rat[d]!=1:splits.append(dict(ticker=t,execution_date=d,split_to=float(rat[d]),split_from=1.))
        div=float(row.get('Dividends',0))
        if e.valid(div):dividends.append(dict(ticker=t,ex_dividend_date=d,cash_amount=float(div*factor[d]),currency='USD',pay_date=None))
print('SE_SAMPLE',len(anchors),dict(rejects),flush=True)
e.require(len(anchors)>=30,'DIAGNOSTIC_SAMPLE_TOO_SMALL')
index=e.load(root/'benchmark'/'OMXSGI.json')['levels']
for d in days:
    e.require(e.valid(index.get(d)),'OMXSGI_MISSING:'+d); p=index[d];bars[d]['SPY']=[p,p,0.,p,p]
snap={}
for p in sorted((root/'esma').glob('*.json.gz')):
    j=e.load(p);snap[j['published_date']]=j['records']
e.require(bool(snap),'NO_HISTORICAL_SNAPSHOTS')
sdates=sorted(snap)
fx_url='https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.xml'
res=requests.get(fx_url,timeout=(10,60));res.raise_for_status()
rates={}
for node in ET.fromstring(res.content).iter():
    if 'time' not in node.attrib:continue
    r={x.attrib.get('currency'):float(x.attrib['rate']) for x in node if 'rate' in x.attrib}
    if 'USD' in r and 'SEK' in r:rates[node.attrib['time']]=r['SEK']/r['USD']
fdates=sorted(rates)
smap=defaultdict(list)
for z in splits:smap[z['ticker']].append(z)
def cal(now):
    d=now.astimezone(strategy.NY).date().isoformat();i=dayindex[d]
    op=ex.session_open(d).to_pydatetime(); cl=ex.session_close(d).to_pydatetime()
    cutoff=i if now>=cl+timedelta(minutes=15) else i-1
    return dict(trading=op<=now<cl,current_session=d,trading_days=days,sessions=days[:cutoff+1],expected_close=days[cutoff])
class Market:
    def __init__(self,d,now):
        self.day=d;self.days=days[max(0,dayindex[d]-279):dayindex[d]+1];self.cal=cal(now);self.client=None
        self.bars_by_day=bars;self.splits=[x for x in splits if x['execution_date']<=self.cal['current_session']]
        self.dividends=[x for x in dividends if x['ex_dividend_date']<=self.cal['current_session']]
        prior=[x for x in sdates if x<=d]
        records={}
        if prior:
            for x in snap[prior[-1]]:
                if x['currency']=='SEK' and x['issuer_lei'] and (not x['first_trade'] or x['first_trade'][:10]<=d) and (not x['termination'] or x['termination'][:10]>d):
                    records[x['isin']]=x
        self.reference_count=len(records)
        self.records=[dict(ticker=t,name=x.get('name') or t,cik=x['issuer_lei'],active=True,primary_exchange=x['mic']) for t,x in records.items() if t in anchors and t in bars[d]]
    def history(self,t):
        out=[]
        for d in self.days:
            b=bars[d].get(t)
            if b:out.append(dict(date=d,open=b[0],close=b[1],volume=b[2],high=b[3],low=b[4]))
            elif out:return []
        return out
    def profile(self,r):
        t=r['ticker'];d=self.day
        aa=[a for a in anchors[t] if a[1]<=d and (pd.Timestamp(d)-pd.Timestamp(a[0])).days<=120]
        if not aa:raise data.DataBlocked('PROFILE_PIT_MISSING')
        date,known,a=aa[-1];shares=a['shares_listed']
        for z in smap[t]:
            if date<z['execution_date']<=d:shares*=z['split_to']/z['split_from']
        return dict(market_cap=shares*bars[d][t][1],sector=a['sector'],market_cap_basis='DATED_LISTING_SHARES_ESTIMATE',shares_as_of=date,known_as_of=known,price_as_of=d)
def fx(d):
    i=bisect.bisect_right(fdates,d)-1;e.require(i>=0 and (pd.Timestamp(d)-pd.Timestamp(fdates[i])).days<=5,'FX_MISSING:'+d)
    return dict(date=d,usdsek=1.,source='SEK_NATIVE',rates={}),rates[fdates[i]]
loop=e.production_loop();counts=[];reason_counts=Counter()
with e.historical_units('SE',start,cal) as base:
    state=portfolio.initialize(datetime.fromisoformat(start).replace(tzinfo=timezone.utc))
    for d in days[dayindex[start]:]:
        prev=days[dayindex[d]-1];opened=ex.session_open(d).to_pydatetime()
        now=ex.session_close(d).to_pydatetime()+timedelta(minutes=20)
        market=Market(d,now);f,rate=fx(d)
        # Match Swedish close-only adapter: application sees a prior committed
        # proposal and today's observed regular-session opening proxy at close.
        for k in ('min_price','min_adv20','min_market_cap'):strategy.RULES[k]=base[k]*rate
        for account in state['accounts'].values():
            proposal=account.get("pending")
            portfolio.apply_events(account,market,f,now)
            if proposal and proposal["signal_date"]==prev and datetime.fromisoformat(proposal["created_at"])<opened:
                market.cal=dict(cal(now),trading=True)
                def quote_fn(client,ticker,when,committed,calendar):
                    b=bars[d].get(ticker)
                    if not b or not e.valid(b[0]):raise data.DataBlocked('HISTORICAL_OPEN_MISSING')
                    e.require(datetime.fromisoformat(committed)<opened,'LOOKAHEAD')
                    return dict(price=b[0],as_of=opened.isoformat(),source='RECONSTRUCTED_YAHOO_OPEN_SIMULATION',mode='OPEN_PROXY',delay_seconds=int((now-opened).total_seconds()))
                portfolio.execute(account,market,f,now,quote_fn=quote_fn)
                market.cal=cal(now)
        with contextlib.redirect_stdout(io.StringIO()):
            rows,excluded,coverage,benchmark=live.screen(market)
        e.require(len(benchmark)>=252,'REGIME_WARMUP_MISSING:'+d)
        counts.append([market.reference_count,coverage['total'],coverage['qualified'],coverage['unresolved_inputs']]);reason_counts.update(coverage['reasons'])
        rankings={m:strategy.rank(rows,m) for m in strategy.WEIGHTS}
        prices={t:b[1] for t,b in bars[d].items()}
        ns=dict(vars(live),state=state,benchmark=benchmark,ranked_lookup={r['ticker']:r for r in rows},prices=prices,fx=f,now=now,market=market,rankings=rankings,data_ready=True,date=d,execute=lambda *_args:None)
        exec(loop,ns)
        if len(counts)%100==0:print('SE_DIAGNOSTIC_PROGRESS',d,len(counts),counts[-1],flush=True)
    now=ex.session_close(end).to_pydatetime()+timedelta(minutes=15);lastfx,_=fx(end)
    results={}
    for m,a in state['accounts'].items():
        portfolio.mark(a,end,{t:b[1] for t,b in bars[end].items()},lastfx,now)
        cash=strategy.INITIAL_SEK;qty=Counter()
        for x in sorted([dict(t,kind='TRADE') for t in a['trades']]+a['events'],key=lambda x:(x['recorded_at'],x.get('sequence',0))):
            if x['kind']=='SPLIT':qty[x['ticker']]*=x['ratio']
            elif x['kind']=='DIVIDEND_PAYMENT':cash+=x['amount_sek']
            elif x['kind']=='TRADE':
                e.require(x['decision_at']<x['quote_as_of']<=x['recorded_at'],'LOOKAHEAD_LEDGER')
                q=x['quantity']*(1 if x['side']=='BUY' else -1);qty[x['ticker']]+=q;cash-=q*x['price_usd']+x['fees_sek']
                e.require(cash>=-1e-6 and qty[x['ticker']]>=-1e-8,'CASH_OR_SHORT')
        e.require(math.isclose(cash,a['cash_sek'],abs_tol=1e-5),'CASH_RECONCILIATION')
        e.require(set(t for t,q in qty.items() if q>1e-8)==set(a['holdings']) and all(math.isclose(qty[t],h['quantity']) for t,h in a['holdings'].items()),'HOLDING_RECONCILIATION')
        results[m]=dict(stats=portfolio.statistics_for(a),trades=len(a['trades']),holdings=len(a['holdings']),cash_sek=a['cash_sek'],nav_sek=a['equity'][-1]['nav_sek'],unpaid_dividend_claims_sek=sum(x['amount_usd'] for x in a['receivables']))
report=dict(status='PARTIAL_SAMPLE_REPLAY_NOT_VERIFIED_FULL_MARKET',market='SE',from_day=start,to_day=end,models=results,screen_sessions=len(counts),sample_isins=len(anchors),exclusion_counts=dict(rejects),reference_range=[min(x[0] for x in counts),max(x[0] for x in counts)],sample_range=[min(x[1] for x in counts),max(x[1] for x in counts)],qualified_range=[min(x[2] for x in counts),max(x[2] for x in counts)],screen_exclusion_events=dict(reason_counts),omxsgi_return_pct=100*(index[end]/index[start]-1),source_hashes=e.provenance(),production_mutated=False,broker_orders_enabled=False,limitations=['Survivorship and coverage bias: continuous anchored histories through end date selected; delistings and gaps excluded','Annual observed regulatory references; incomplete intra-year changes','Dated share-count listing cap estimates; 30-day assumed publication lag, 120-day maximum age','Yahoo reconstruction checked at available anchors, not independently verified daily opens','Dividend payment dates unavailable: claims valued but not reinvested','ECB previous available fix for thresholds only; all account cash SEK','Not a verified five-year full-market replay or live paper orders'])
Path('research-se-diagnostic-result.json').write_text(json.dumps(report,indent=2,allow_nan=False))
print('SE_DIAGNOSTIC_RESULT',json.dumps(report,allow_nan=False),flush=True)
