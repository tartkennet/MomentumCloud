"""Frozen new fundamental research. No production imports, orders, or writes.
Candidate A = operating profitability/asset, FCF yield, growth; candidate R uses conservative ROIC proxy.
Rules frozen before first replay. Historical coverage audits cannot certify unknown rows.
"""
from pathlib import Path
from collections import defaultdict, Counter
import json,gzip,zipfile,math,datetime,bisect,csv,io
import numpy as np
ROOT=Path(__file__).parent
ARCH=Path('/workspace/scratch/48806f8b8f2c/historical_saved/MomentumCloud_Core_data_20261028.zip')
SIGNALS=['2024-01-02','2024-07-01','2025-01-02','2025-07-01','2026-01-02','2026-07-01']
INITIAL=25000.
FIRST_QUARTER="2023q1"
TRANSACTION=.0025; FX_COST=.0025; SLIP=.0005; WHT=.15
RULES={'A':'operating income / avg assets >= .08, liability/assets <= .75, FCF > 0, revenue and operating income growth > 0, net income > 0; score 40% profitability, 40% FCF yield, 20% revenue growth','R':'ROIC proxy >= .10, debt/equity <= 1.5, same FCF, income and growth gates; score identical'}
REVENUE=['RevenueFromContractWithCustomerExcludingAssessedTax','Revenues','SalesRevenueNet','RevenueFromContractWithCustomerIncludingAssessedTax']
CAPEX=['PaymentsToAcquirePropertyPlantAndEquipment','PaymentsToAcquireProductiveAssets','PaymentsToAcquirePropertyPlantAndEquipmentAndIntangibleAssets']
CASH=['CashAndCashEquivalentsAtCarryingValue']
EQUITY=['StockholdersEquity','StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest']
def load():
 with zipfile.ZipFile(ARCH) as z:
  refs={d:json.loads(gzip.decompress(z.read(f'cache/universe-v1/{d}.json.gz')))['records'] for d in SIGNALS}
  files={n.rsplit('/',1)[1][:10]:n for n in z.namelist() if '/raw-v1/' in n}
  calendar=json.loads(gzip.decompress(z.read(next(n for n in z.namelist() if '/calendar-v1/' in n))))['sessions']
  dates=sorted(d for d in files if '2023-12-01'<=d<='2026-09-01')
  assert dates==[d for d in calendar if dates[0]<=d<=dates[-1]]
  syms=sorted(set(['SPY']+[r['ticker'] for rows in refs.values() for r in rows]))
  ix={s:i for i,s in enumerate(syms)};di={d:i for i,d in enumerate(dates)}
  cache=ROOT/'raw_panel.npz'
  if cache.exists():
   x=np.load(cache);assert list(x['symbols'])==syms and list(x['dates'])==dates;bars=x['bars']
  else:
   bars=np.full((len(dates),len(syms),3),np.nan)
   for i,d in enumerate(dates):
    day=json.loads(gzip.decompress(z.read(files[d])))
    assert day['basis']=='RAW' and day['date']==d
    for s,b in day['bars'].items():
     if s in ix and len(b)==3 and all(isinstance(v,(int,float)) and math.isfinite(v) for v in b):bars[i,ix[s],:]=b
   np.savez(cache,bars=bars,dates=dates,symbols=syms)
  dv=json.loads(gzip.decompress(z.read(next(n for n in z.namelist() if '/dividends-' in n))))
  sp=json.loads(gzip.decompress(z.read(next(n for n in z.namelist() if '/splits-' in n))))
  splits=defaultdict(list);divs=defaultdict(list)
  for s in sp:
   if s['ticker'] in ix:splits[s['ticker']].append((s['execution_date'],float(s['split_to'])/float(s['split_from'])))
  for v in dv:
   if v['ticker'] in ix and v.get('currency')=='USD':divs[v['ex_dividend_date']].append(v)
  return refs,dates,di,ix,bars,splits,divs
def parseday(d):return datetime.date.fromisoformat(d) if '-' in d else datetime.date(int(d[:4]),int(d[4:6]),int(d[6:8]))
def compact(d):return d.replace('-','')
def load_reports():
 reports=defaultdict(list);stats=Counter()
 for file in sorted((ROOT/'sec_clean').glob('*.jsonl.gz')):
  if file.name[:6]<FIRST_QUARTER:continue
  with gzip.open(file,'rt') as f:
   for l in f:
    r=json.loads(l)
    if r['form']!='10-K' or not r.get('facts'):continue
    facts=defaultdict(set)
    for tag,date,q,u,v in r['facts']:
     if not math.isfinite(v):continue
     facts[tag,date,q,u].add(v)
    # retain only unambiguous consolidated tagged observations
    simple={k:next(iter(v)) for k,v in facts.items() if len(v)==1}
    stats['reports']+=1;stats['conflicting_facts']+=sum(len(v)>1 for v in facts.values())
    reports[int(r['cik'])].append((r,simple))
 for k in reports:reports[k].sort(key=lambda x:(x[0]['period'],x[0]['filed'],x[0]['accepted'],x[0]['adsh']),reverse=True)
 print('FILING_AUDIT',json.dumps({'issuers':len(reports),**stats}),flush=True)
 return reports
def val(facts,tags,d,q,u='USD'):
 for t in tags:
  k=(t,d,q,u)
  if k in facts:return facts[k]
 return None
def debt(f,d):
 v=val(f,['DebtAndFinanceLeaseObligations','DebtAndCapitalLeaseObligations'],d,0)
 if v is not None:return v
 cur=val(f,['DebtCurrent','LongTermDebtAndFinanceLeaseObligationsCurrent','LongTermDebtAndCapitalLeaseObligationsCurrent','LongTermDebtCurrent','ShortTermDebt','ShortTermBorrowings'],d,0)
 non=val(f,['DebtNoncurrent','LongTermDebtAndFinanceLeaseObligationsNoncurrent','LongTermDebtAndCapitalLeaseObligationsNoncurrent','LongTermDebtNoncurrent'],d,0)
 # Don't infer a missing balance to be zero. A consolidated long-term debt total alone is not total debt.
 if cur is not None and non is not None:return cur+non
 return None
def metrics(report,day,ticker,p,splits):
 r,f=report;d=r['period']; cut=compact(day)
 if r['filed']>=cut or r['accepted'][:10]>=day:return None,'future_filing'
 age=(parseday(day)-parseday(d)).days
 if not 0<=age<=540:return None,'stale_filing'
 # Fiscal prior year nearest to one year, only annual, matching 52/53-week calendars
 opts={k[1] for k in f if k[2]==4 and 330<=(parseday(d)-parseday(k[1])).days<=400}
 if not opts:return None,'missing_prior_period'
 prev=min(opts,key=lambda x:abs((parseday(d)-parseday(x)).days-365))
 rev=val(f,REVENUE,d,4);prior=val(f,REVENUE,prev,4)
 op=val(f,['OperatingIncomeLoss'],d,4);p_op=val(f,['OperatingIncomeLoss'],prev,4)
 ni=val(f,['NetIncomeLoss','ProfitLoss'],d,4)
 cfo=val(f,['NetCashProvidedByUsedInOperatingActivities'],d,4);capex=val(f,CAPEX,d,4)
 assets=val(f,['Assets'],d,0);prevassets=val(f,['Assets'],prev,0)
 liabilities=val(f,['Liabilities'],d,0)
 eq=val(f,EQUITY,d,0);peq=val(f,EQUITY,prev,0)
 cash=val(f,CASH,d,0);pcash=val(f,CASH,prev,0)
 td=debt(f,d);ptd=debt(f,prev)
 shares=[] 
 for (tag,dd,q,u),v in f.items():
  if q==0 and u=='shares' and tag in ('EntityCommonStockSharesOutstanding','CommonStockSharesOutstanding') and d<=dd<=r['filed'] and v>0:shares.append((dd,tag,v))
 if not shares:return None,'missing_shares'
 sd,tag,sh=max(shares,key=lambda x:(x[0],x[1]=='EntityCommonStockSharesOutstanding'))
 # Split-adjusted filings between share date and filing may already reflect split: exclude ambiguity.
 if any(sd<compact(x)<=r['filed'] for x,ratio in splits[ticker]):return None,'split_filing_ambiguity'
 for x,ratio in splits[ticker]:
  if r['filed']<compact(x)<=cut:sh*=ratio
 mcap=sh*p
 if any(v is None for v in (rev,prior,op,p_op,ni,cfo,capex,assets,prevassets,liabilities)):return None,'missing_core_financials'
 if min(rev,prior,assets,prevassets,sh)<=0 or capex<0 or liabilities<0:return None,'invalid_core_financials'
 roic=None;leverage=None
 if None not in (eq,peq,cash,pcash,td,ptd) and eq>0 and peq>0 and min(cash,pcash,td,ptd)>=0:
  inv1=eq+td-cash;inv0=peq+ptd-pcash
  if inv1>0 and inv0>0:roic=op*.79/((inv1+inv0)/2);leverage=td/eq
 return dict(rev_growth=rev/prior-1,op_growth=(op/p_op-1 if p_op>0 else None),op_assets=op/((assets+prevassets)/2),fcf_yield=(cfo-capex)/mcap,mcap=mcap,liab_assets=liabilities/assets,roic=roic,leverage=leverage,net_income=ni,op=op,filing=r['filed'],period=d,sic=r['sic'],accession=r['adsh'],shares=sh,share_fact_date=sd),None
def build_panels(refs,dates,di,ix,bars,splits):
 reports=load_reports();panels={}
 for day,rows in refs.items():
  audit=Counter();audit['total_reference']=len(rows)
  # Count common stock classes by CIK, exclude multiple eligible listings for issuer valuation
  eligible=[r for r in rows if r.get('active') and r.get('type')=='CS' and r.get('primary_exchange') in ('XNYS','XNAS') and str(r.get('cik','')).isdigit()]
  mult=Counter(int(r['cik']) for r in eligible)
  out=[];i=di[day]
  for r in eligible:
   t=r['ticker'];cik=int(r['cik']);j=ix[t]
   if mult[cik]>1:audit['multi_shareclass']+=1;continue
   p=float(bars[i,j,1]);hist=bars[i-19:i+1,j,:]
   if not math.isfinite(p) or len(hist)!=20 or not np.isfinite(hist[:,1:]).all():audit['missing_price_adv']+=1;continue
   adv=float(np.mean(hist[:,1]*hist[:,2]))
   if p<5 or adv<5_000_000:audit['price_or_liquidity_excluded']+=1;continue
   audit['liquid_single_issuer']+=1
   reps=[x for x in reports.get(cik,[]) if x[0]['filed']<compact(day) and x[0]['accepted'][:10]<day]
   if not reps:audit['missing_10k']+=1;continue
   rr=reps[0];sic=int(rr[0]['sic'])
   if 6000<=sic<7000:audit['financial_excluded']+=1;continue
   m,err=metrics(rr,day,t,p,splits)
   if err:audit[err]+=1;continue
   if m['mcap']<1e9:audit['cap_excluded']+=1;continue
   audit['core_financials_resolved']+=1
   if m['roic'] is not None:audit['roic_resolved']+=1
   m.update(ticker=t,price=p,cik=cik,adv20=adv,name=r['name'])
   out.append(m)
  print('PANEL',day,json.dumps(audit),flush=True);panels[day]=(out,dict(audit))
 return panels
def select(rows,variant,nav,fx,n=10):
 good=[]
 for r in rows:
  if r['op_growth'] is None or min(r['op_growth'],r['rev_growth'],r['net_income'],r['fcf_yield'],r['op'])<=0:continue
  if variant=='A' and not (r['op_assets']>=.08 and r['liab_assets']<=.75):continue
  if variant=='R' and not (r['roic'] is not None and r['roic']>=.10 and r['leverage']<=1.5):continue
  good.append(dict(r))
 k='op_assets' if variant=='A' else 'roic'
 for key,w in ((k,.4),('fcf_yield',.4),('rev_growth',.2)):
  sortedvals=sorted(x[key] for x in good)
  for row in good:
   v=row[key];row['score']=row.get('score',0)+w*(bisect.bisect_left(sortedvals,v)+bisect.bisect_right(sortedvals,v))/(2*len(sortedvals))
 chosen=[];sector=Counter()
 for r in sorted(good,key=lambda r:(-r['score'],r['ticker'])):
  industry=str(r['sic']).zfill(4)[:2]
  if sector[industry]>=2 or r['price']*fx>nav*.115:continue
  chosen.append(r);sector[industry]+=1
  if len(chosen)==n:break
 return chosen,len(good)
def fxload(dates):
 f=ROOT/'fx.json'
 if f.exists():vals=json.loads(f.read_text());source='ECB'
 elif (ROOT/'riksbank.raw').exists():
  data=json.loads((ROOT/'riksbank.raw').read_text());print('RIKSBANK_SAMPLE',str(data[:1])[:500]);vals={r['date'][:10]:float(r['value']) for r in data if r.get('value') is not None};source='Riksbanken'
 elif (ROOT/'fred.raw').exists():
  data=csv.DictReader(io.StringIO((ROOT/'fred.raw').read_text()));vals={list(r.values())[0]:float(r['DEXSDUS']) for r in data if r['DEXSDUS'] not in ('.','')};source='Federal Reserve/FRED DEXSDUS'
 else:raise ValueError('FX unavailable')
 ds=sorted(vals); assert min(vals.values())>5 and max(vals.values())<20
 result={};stale=[]
 for d in dates:
  i=bisect.bisect_right(ds,d)-1
  if i<0:continue
  j=bisect.bisect_left(ds,d)-1
  if j<0:continue
  result[d]=(vals[ds[j]],vals[ds[i]],ds[j],ds[i])
  if d!=ds[i]:stale.append((d,ds[i]))
 print('FX',source,'observations',len(vals),'filled prior holidays',stale[:20],len(stale),flush=True)
 return result,source
def replay(variant,start,end,panels,dates,di,ix,bars,splits,divs,fx,fee_mult=1,delay=1,n_select=10,exclude=(),mergers=None):
 positions={};cash=INITIAL;claims=[];last={};missing=[];fraction=[];trades=[];series=[];selections=[];fees=Counter();turnover=0;merger_events=[];mergers=mergers or {}
 start_i=di[start];end_i=di[end]
 def quote(day,t,col):
  v=float(bars[di[day],ix[t],col]);return v if math.isfinite(v) and v>0 else None
 def value(day,close=True):
  return cash+sum(q*(quote(day,t,1 if close else 0) or last.get(t,0))*fx[day][1 if close else 0] for t,q in positions.items())+sum(c[1]*fx[day][1 if close else 0] for c in claims)
 def trade(day,t,n):
  nonlocal cash,turnover
  if n==0:return True
  p=quote(day,t,0)
  if p is None:missing.append((day,t,'no_open_for_order'));return False
  rate=fx[day][0];v=abs(n)*p*rate
  commission=max(rate,v*TRANSACTION)*fee_mult;fxfee=v*FX_COST*fee_mult;slip=v*SLIP*fee_mult;cost=commission+fxfee+slip
  if n>0 and cash<v+cost:return False
  if n<0 and positions.get(t,0)<-n:return False
  cash+=-math.copysign(v,n)-cost;positions[t]=positions.get(t,0)+n;turnover+=v
  for k,c in [('commission',commission),('fx',fxfee),('slip',slip)]:fees[k]+=c
  trades.append(dict(date=day,ticker=t,qty=n,price=p,fx=rate,cost=cost))
  if not positions[t]:del positions[t]
  return True
 pending=None;execute_at=None
 for i in range(start_i,end_i+1):
  d=dates[i]
  for t,terms in mergers.get(d,{}).items():
   if t in positions:
    n=positions.pop(t);last.pop(t,None);gross=n*float(terms['cash_usd'])*fx[d][0];cost=gross*FX_COST*fee_mult;cash+=gross-cost;fees['fx_merger']+=cost;merger_events.append(dict(date=d,ticker=t,qty=n,cash_usd=terms['cash_usd'],gross_sek=gross,fx_cost=cost,other_consideration=terms['other_consideration'],source=terms['source']))
  for t in list(positions):
   for sd,ratio in splits.get(t,[]):
    if sd==d:
     exact=positions[t]*ratio;n=int(exact+1e-8)
     if abs(exact-n)>1e-6:
      p=quote(d,t,0);fraction.append((d,t,exact-n,p))
      if p:cash+=(exact-n)*p*fx[d][0]
      else:missing.append((d,t,'fractional_split_price_missing'))
     positions[t]=n
     if t in last:last[t]/=ratio
   if positions.get(t,0)==0:positions.pop(t,None)
  for v in divs.get(d,[]):
   t=v['ticker'];n=positions.get(t,0)
   if n:
    pay=v.get('pay_date')
    if not pay:missing.append((d,t,'missing_dividend_pay_date'));continue
    claims.append((pay,n*float(v['cash_amount'])*(1-WHT)))
  due=[c for c in claims if c[0]<=d];claims=[c for c in claims if c[0]>d]
  for _,usd in due:
   converted=usd*fx[d][0];cash+=converted*(1-FX_COST*fee_mult);fees['fx_dividend']+=converted*FX_COST*fee_mult
  if pending is not None and i>=execute_at:
   chosen,signal_nav=pending;targets={r['ticker'] for r in chosen};pending=None
   nav=value(d,False);slot=nav/max(1,len(chosen))
   # keep incumbents if within 20% of target, sell only non-qualifiers/large weight overshoot
   target={}
   for t in targets:
    p=quote(d,t,0)
    if p is None:missing.append((d,t,'selected_open_missing'));continue
    pp=p*fx[d][0]
    qty=max(0,int(slot/(pp*(1+TRANSACTION+FX_COST+SLIP))))
    old=positions.get(t,0)
    if old and .8*slot<=old*pp<=1.2*slot:qty=old
    if variant!='SPY' and pp>nav*.15:qty=0
    target[t]=qty
   for t in list(positions):
    q=positions[t]-target.get(t,0)
    if q>0:trade(d,t,-q)
   for r in chosen:
    t=r['ticker'];need=max(0,target.get(t,0)-positions.get(t,0))
    while need>0 and not trade(d,t,need):need-=1
  for t,n in positions.items():
   p=quote(d,t,1)
   if p is None:missing.append((d,t,'missing_close'))
   else:last[t]=p
  nav=value(d);series.append((d,nav))
  if d in panels:
   if variant=='SPY':chosen=[{'ticker':'SPY','price':quote(d,'SPY',1),'score':1}];qual=1
   else:chosen,qual=select([r for r in panels[d][0] if r['ticker'] not in exclude],variant,nav,fx[d][1],n=n_select)
   selections.append(dict(date=d,qualified=qual,chosen=[{k:r[k] for k in ('ticker','price','score')} for r in chosen]))
   pending=(chosen,nav);execute_at=i+delay
 peak=INITIAL;dd=0
 for d,v in series:peak=max(peak,v);dd=min(dd,v/peak-1)
 result=dict(status='PARTIAL_PRICE_OR_ACTION_GAPS' if missing or fraction else 'PROVISIONAL_INCOMPLETE_SCREENING',model=variant,start=start,end=end,sessions=len(series),nav=series[-1][1],return_pct=(series[-1][1]/INITIAL-1)*100,max_drawdown_pct=dd*100,trades=len(trades),trade_log=trades,costs=dict(fees),cost_pct=sum(fees.values())/INITIAL*100,turnover_pct=turnover/INITIAL*100,missing=missing,missing_count=len(missing),merger_events=merger_events,fractional_split_estimates=fraction,selections=selections,holdings=positions,series=series)
 return result
def main():
 refs,dates,di,ix,bars,splits,divs=load();panels=build_panels(refs,dates,di,ix,bars,splits)
 fx,source=fxload(dates)
 output={'rules':RULES,'fx_source':source,'initial_sek':INITIAL,'fee_assumption':'0.25% min USD1 + .25% FX + .05% slippage; 15% dividend WHT assumed','signal_dates':SIGNALS,'panels':{k:v[1] for k,v in panels.items()},'runs':[]}
 # Primary model A, ROIC strict R as predefined sensitivity; test starts fresh (holdout) and full path.
 for st,en in [('2024-01-02','2024-12-31'),('2025-01-02','2026-09-01'),('2024-01-02','2026-09-01')]:
  for v in ['A','R','SPY']:
   r=replay(v,st,en,panels,dates,di,ix,bars,splits,divs,fx);output['runs'].append(r)
   print('REPLAY',json.dumps({k:r[k] for k in ('status','model','start','end','sessions','return_pct','max_drawdown_pct','trades','cost_pct','turnover_pct','missing_count','fractional_split_estimates','selections')}),flush=True)
 (ROOT/'result.json').write_text(json.dumps(output,indent=2))
if __name__=='__main__':main()
