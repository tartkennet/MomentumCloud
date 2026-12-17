"""Isolated preliminary Swedish fundamental replay. Source dates fixed before results."""
import os,sys,subprocess,concurrent.futures as cf,collections,datetime as dt,json,gzip,math,time,re,bisect,csv,io
from pathlib import Path
subprocess.run([sys.executable,'-m','pip','install','-q','yfinance','openpyxl','xlrd'],check=True)
import numpy as np,pandas as pd,requests,yfinance as yf,exchange_calendars as xc
from research_esma_snapshots import day_snapshot
from research_nasdaq_monthly import fetch
from collections import defaultdict,Counter
root=Path(os.environ['RUNNER_TEMP'])/'se-fundamental-replay';root.mkdir(exist_ok=True)
for d in ['esma','nasdaq']: (root/d).mkdir(exist_ok=True)
# Historical reports are independently dated. Do not select today’s surviving names.
ref_dates=['2025-01-04','2025-06-28','2025-12-27','2026-06-27']
report_months={'2024-12','2025-03','2025-09','2026-05'}
rows=json.loads(Path('research_nasdaq_sources.json').read_text())
months='January February March April May June July August September October November December'.split()
def month(a):
 m=re.search(r'('+'|'.join(months)+r') (\d{4})',a['title']);return f'{m[2]}-{months.index(m[1])+1:02d}'
rows=[a for a in rows if month(a) in report_months]
with cf.ThreadPoolExecutor(max_workers=2) as p:
 esma_jobs=[p.submit(day_snapshot,d,root/'esma') for d in ref_dates]
 nasdaq_jobs=[p.submit(fetch,a,root/'nasdaq') for a in rows]
 for f in cf.as_completed(esma_jobs+nasdaq_jobs):
  x=f.result();print('SOURCE',x.get('published_date'),x.get('month'),x.get('status'),x.get('ordinary_share_records'),flush=True)
refs={p.name[:10]:json.load(gzip.open(p,'rt'))['records'] for p in (root/'esma').glob('*.json.gz')}
if not refs:raise SystemExit('DATA_BLOCKED_ESMA')
all_refs={r['isin'] for ls in refs.values() for r in ls if r['currency']=='SEK'}
anchors=defaultdict(list)
for p in sorted((root/'nasdaq').glob('*/*.*')):
 date=next((x['date'] for x in rows if month(x)==p.stem and ('FIRST_NORTH' if 'first north' in x['title'].lower() else 'MAIN')==p.parent.name),None)
 if not date:continue
 book=pd.ExcelFile(p)
 for sheet in book.sheet_names:
  df=pd.read_excel(book,sheet_name=sheet,header=None,dtype=object)
  for i in range(min(25,len(df))):
   labels=[' '.join(str(x).strip().lower().split()) for x in df.iloc[i]]
   ii=next((j for j,x in enumerate(labels) if re.fullmatch(r'isin(?: code)?',x)),None)
   if ii is None:continue
   tj=next((j for j,x in enumerate(labels) if re.search(r'^(ticker|symbol|short name|order book name|orderbook name|orderbook|order book|instrument short name)(?: code)?$',x)),None)
   cj=next((j for j,x in enumerate(labels) if re.fullmatch(r'latest paid|last paid|close|closing price',x)),None)
   cur=next((j for j,x in enumerate(labels) if re.fullmatch(r'curr- ?ency|currency',x)),None)
   sec=next((j for j,x in enumerate(labels) if x=='super sector'),None);sh=next((j for j,x in enumerate(labels) if x=='no of shares listed'),None)
   if None in (tj,cj,cur,sec,sh):break
   for _,r in df.iloc[i+1:].iterrows():
    isin=str(r.iloc[ii]).strip();t=str(r.iloc[tj]).strip();sector=str(r.iloc[sec]).strip()
    if isin not in all_refs or str(r.iloc[cur]).strip()!='SEK' or t=='nan' or sector=='nan':continue
    try:close=float(r.iloc[cj]);shares=float(r.iloc[sh])
    except (ValueError,TypeError):continue
    if not (math.isfinite(close) and math.isfinite(shares) and close>0 and shares>0):continue
    anchors[isin].append(dict(symbol=t.replace(' ','-').replace('.','-')+'.ST',sector=sector,shares=shares,close=close,month=p.stem,published=date))
   break
print('ANCHOR_COUNT',len(anchors),sum(map(len,anchors.values())),flush=True)
# For each calendar period allow only prior dated membership and prior published exchange anchor.
signals=['2025-01-07','2025-07-01','2026-01-07','2026-07-01'];end='2026-12-16';cal=xc.get_calendar('XSTO');days=[d.strftime('%Y-%m-%d') for d in cal.sessions_in_range('2024-09-01',end)];di={d:i for i,d in enumerate(days)};signals=[next(x for x in days if x>=d) for d in signals]
lastmonth={d[:7]:d for d in days};s=requests.Session();s.headers['User-Agent']='MomentumCloud independent financial research (https://github.com/tartkennet/MomentumCloud)'
def get_series(name):
 r=s.get('https://fred.stlouisfed.org/graph/fredgraph.csv',params={'id':name,'cosd':'2024-09-01','coed':end},timeout=40);r.raise_for_status();return {x[0]:float(x[1]) for x in list(csv.reader(io.StringIO(r.text)))[1:] if x[1] not in ('.','')}
fx=get_series('DEXSDUS');index=get_series('NASDAQOMXSGI'); universe={};audit={};potential=defaultdict(dict)
for d in signals:
 a=Counter();audit[d]=a;prior=[x for x in refs if x<d and (dt.date.fromisoformat(d)-dt.date.fromisoformat(x)).days<=20]
 if not prior:print('SKIP_NO_DATED_REFERENCE',d,flush=True);continue
 # deduplicate same ISIN across venues, not multiple share classes
 rr={r['isin']:r for r in refs[max(prior)] if r['currency']=='SEK' and r.get('issuer_lei') and (not r.get('termination') or r['termination'][:10]>=d) and (not r.get('first_trade') or r['first_trade'][:10]<d)}
 a['reference']=len(rr);multi=Counter(x['issuer_lei'] for x in rr.values());rate=fx.get(d)
 if not rate:print('SKIP_NO_FX',d,flush=True);continue
 for isin,r in rr.items():
  if multi[r['issuer_lei']]>1:a['multi_class']+=1;continue
  aa=[x for x in anchors[isin] if x['published']<d and (dt.date.fromisoformat(d)-dt.date.fromisoformat(x['published'])).days<=125]
  if not aa:a['missing_dated_exchange_anchor']+=1;continue
  t=max(aa,key=lambda x:x['published']); sector=t['sector'].lower()
  if any(k in sector for k in ('financ','banks','insurance','real estate','investment')):a['financial_excluded']+=1;continue
  # Only an early prefilter for reducing requests: exact cap threshold checked using reconstructed prices.
  if t['close']*t['shares']<rate*4e8:a['very_small_anchor_cap']+=1;continue
  potential[isin][d]=(r,t);a['potential_price_requests']+=1
 print('PRE_PRICE',d,dict(a),flush=True)
# Keep historical ticker-to-ISIN mapping one-to-one. Source ticker changes are unresolved rather than guessed.
syms=defaultdict(set)
for isin,x in potential.items():
 for _,t in x.values():syms[t['symbol']].add(isin)
quote={};splits=defaultdict(list);divs=defaultdict(list)
for i in range(0,len(syms),25):
 ts=sorted(syms)[i:i+25]
 try:batch=yf.download(ts,start=days[0],end='2026-12-17',auto_adjust=False,actions=True,group_by='ticker',threads=3,progress=False,timeout=18)
 except Exception:continue
 for t in ts:
  if len(syms[t])!=1:continue
  isin=next(iter(syms[t]))
  try:f=batch[t].dropna(subset=['Close','Open','Volume']).copy()
  except Exception:continue
  if f.empty:continue
  f.index=pd.to_datetime(f.index).tz_localize(None);f.index=f.index.strftime('%Y-%m-%d');f=f[~f.index.duplicated(keep=False)].sort_index()
  sp=[(d,float(v)) for d,v in f.get('Stock Splits',pd.Series(dtype=float)).items() if v>0 and v!=1];factor=1.
  for d in reversed(f.index):
   for col in ('Close','Open','Dividends'):
    if col in f:f.loc[d,col]*=factor
   f.loc[d,'Volume']/=factor
   for x,ratio in sp:
    if x==d:factor*=ratio
  quote[t]=f;splits[t]=sp
  for d,v in f.get('Dividends',pd.Series(dtype=float)).items():
   if v>0:divs[d].append({'ticker':t,'pay_date':d,'cash_amount':float(v)})
 print('QUOTE_PROGRESS',min(i+25,len(syms)),len(syms),len(quote),flush=True)
qualified_price={};lei_needed=set()
for isin,byday in potential.items():
 for d,(r,t) in byday.items():
  a=audit[d];sym=t['symbol'];f=quote.get(sym);anchor_day=lastmonth.get(t['month']);rate=fx[d]
  if f is None or anchor_day not in f.index:a['missing_price_anchor']+=1;continue
  if abs(float(f.loc[anchor_day,'Close'])/t['close']-1)>.005:a['anchor_mismatch']+=1;continue
  hist=days[di[d]-19:di[d]+1]
  if len(hist)!=20 or any(x not in f.index for x in hist):a['missing_adv']+=1;continue
  px=float(f.loc[d,'Close']);adv=float((f.loc[hist,'Close']*f.loc[hist,'Volume']).mean())
  shares=t['shares']*math.prod(ratio for sd,ratio in splits[sym] if anchor_day<sd<=d);cap=shares*px
  if px<5*rate or adv<5e6*rate or cap<1e9*rate:a['price_liquidity_cap_excluded']+=1;continue
  if not (isin.startswith('SE') and r['issuer_lei']):a['non_swedish_domicile_proxy_excluded']+=1;continue
  qualified_price.setdefault(d,[]).append((isin,r,t,px,cap,adv));lei_needed.add(r['issuer_lei']);a['liquid_cap_eligible']+=1
 print('',end='')
for d,a in audit.items():print('PRICE_PANEL',d,dict(a),flush=True)
print('LEIS_NEEDED',len(lei_needed),flush=True)
if not lei_needed:raise SystemExit('DATA_BLOCKED_PRICE_SCREEN')
# Retrieve published ESEF annual report indexes. Only relevant issuers and filings known before signals.
def fetchindex(y):
 for i in range(2):
  try:
   r=s.get(f'https://filings.xbrl.org/indexes/filings-{y}.json',timeout=50);r.raise_for_status();xs=r.json()['data'];print('INDEX_YEAR',y,len(xs),flush=True);return xs
  except Exception:pass
 print('INDEX_MISSING',y,flush=True);return []
with cf.ThreadPoolExecutor(max_workers=3) as p:entries=[x for ls in p.map(fetchindex,[2023,2024,2025]) for x in ls]
by_lei=defaultdict(list)
for x in entries:
 a=x['attributes'];lei=a['fxo_id'].split('-')[0]
 if lei not in lei_needed or not a.get('published') or not a.get('json_url'):continue
 if a.get('error_count',0)>0:continue
 by_lei[lei].append(a)
needed={}
for d,ls in qualified_price.items():
 for _,r,_,_,_,_ in ls:
  l=[x for x in by_lei[r['issuer_lei']] if x['published'][:10]<d and 0<=(dt.date.fromisoformat(d)-dt.date.fromisoformat(x['period_end'])).days<=540]
  if l:
   # One latest report per issuer, prefer same publication earliest revision.
   a=max(l,key=lambda x:(x['period_end'],x['published'][:10],-len(x['fxo_id']),x['json_url']));needed[a['json_url']]=a
print('REPORTS_NEEDED',len(needed),flush=True)
def get_report(a):
 try:
  r=requests.get('https://filings.xbrl.org'+a['json_url'],headers=s.headers,timeout=40);r.raise_for_status();x=r.json();facts=x['facts'];ns=x['documentInfo']['namespaces'];return a,facts,ns
 except Exception:return a,None,None
reports=defaultdict(list)
with cf.ThreadPoolExecutor(max_workers=4) as p:
 for i,(a,f,n) in enumerate(p.map(get_report,needed.values())):
  if f:reports[a['fxo_id'].split('-')[0]].append((a,f,n))
  if (i+1)%10==0:print('REPORT_PROGRESS',i+1,len(needed),sum(map(len,reports.values())),flush=True)
print('REPORTS_FETCHED',sum(map(len,reports.values())),flush=True)
# IFRS facts must be dimensionless, consolidated and currency-consistent. No missing value set to zero.
def metrics(a,fs,ns,cap,bound=False):
 period=a['period_end'];values=defaultdict(set)
 for v in fs.values():
  z=v.get('dimensions',{});
  if set(z)-{'concept','entity','period','unit'}:continue
  concept=z.get('concept','');prefix,_,tag=concept.partition(':');uri=ns.get(prefix,'')
  if 'ifrs' not in uri.lower() or not tag or not z.get('period'):continue
  unit=z.get('unit','');up,_,u=unit.partition(':')
  if u!='SEK' or 'iso4217' not in ns.get(up,'').lower():continue
  p=z['period'];start,sep,stop=p.partition('/');date=(stop if sep else start)[:10]
  # xBRL-JSON intervals end at midnight following inclusive reported balance date
  try:
   if sep:
    date=(dt.date.fromisoformat(date)-dt.timedelta(days=1)).isoformat();length=(dt.date.fromisoformat(stop[:10])-dt.date.fromisoformat(start[:10])).days
    if not 330<=length<=400:continue
   else:date=(dt.date.fromisoformat(date)-dt.timedelta(days=1)).isoformat()
   val=float(v['value'])
   if math.isfinite(val):values[tag,date,bool(sep)].add(val)
  except Exception:continue
 def get(tags,date,annual):
  for t in tags:
   vs=values.get((t,date,annual),set())
   if len(vs)==1:return next(iter(vs))
  return None
 prevs={d for t,d,q in values if q and 330<=(dt.date.fromisoformat(period)-dt.date.fromisoformat(d)).days<=400}
 if not prevs:return None,'no_prior_annual_SEK_facts'
 prev=min(prevs,key=lambda d:abs((dt.date.fromisoformat(period)-dt.date.fromisoformat(d)).days-365))
 def debt(d):
  if bound:return get(['Liabilities'],d,False)
  total=get(['Borrowings'],d,False)
  if total is not None:return total
  c=get(['CurrentBorrowings'],d,False);n=get(['NoncurrentBorrowings'],d,False)
  if c is not None and n is not None:return c+n
  return None
 rev=get(['Revenue'],period,True);pr=get(['Revenue'],prev,True);op=get(['ProfitLossFromOperatingActivities'],period,True);po=get(['ProfitLossFromOperatingActivities'],prev,True);ni=get(['ProfitLoss'],period,True);cfo=get(['CashFlowsFromUsedInOperatingActivities'],period,True)
 capex=get(['PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities','PurchaseOfPropertyPlantAndEquipment'],period,True)
 eq=get(['Equity'],period,False);peq=get(['Equity'],prev,False);cash=get(['CashAndCashEquivalents'],period,False);pcash=get(['CashAndCashEquivalents'],prev,False);de,pe=debt(period),debt(prev)
 if None in (rev,pr,op,po,ni,cfo,capex,eq,peq,cash,pcash,de,pe):return None,'incomplete_IFRS_SEK_core_or_debt'
 if min(rev,pr,eq,peq)<=0 or min(de,pe,cash,pcash)<0 or capex<0:return None,'invalid_core'
 inv=(eq+de-cash+peq+pe-pcash)/2
 if inv<=0:return None,'invalid_invested_capital'
 return dict(rev_growth=rev/pr-1,op_growth=op/po-1 if po>0 else None,net_income=ni,fcf_yield=(cfo-capex)/cap,op=op,roic=op*.79/inv,leverage=de/eq),None
# Exact selection and daily account engine imported from copied frozen US implementation.
import research_fundamental_se_frozen as m
m.FX_COST=0;m.WHT=0
# Category mapping is deterministic from the observed Nasdaq super sector rather than US SIC.
sectors=sorted({t['sector'] for ls in qualified_price.values() for _,_,t,_,_,_ in ls});sector_map={x:1000+100*i for i,x in enumerate(sectors)}
allsyms=sorted(quote);ix={x:i for i,x in enumerate(allsyms)};bar=np.full((len(days),len(allsyms),3),np.nan)
for sym,f in quote.items():
 for d in f.index.intersection(days):bar[di[d],ix[sym],:]=[f.loc[d,'Open'],f.loc[d,'Close'],f.loc[d,'Volume']]
fxone={d:(1,1,d,d) for d in days}
for bound in (False,True):
 panels={}
 for d,ls in qualified_price.items():
  ac=Counter();out=[]
  for isin,r,t,price,cap,adv in ls:
   choices=[x for x in reports[r['issuer_lei']] if x[0]['published'][:10]<d and 0<=(dt.date.fromisoformat(d)-dt.date.fromisoformat(x[0]['period_end'])).days<=540]
   if not choices:ac['missing_dated_report']+=1;continue
   a,f,n=max(choices,key=lambda x:(x[0]['period_end'],x[0]['published']));res,err=metrics(a,f,n,cap,bound)
   if err:ac[err]+=1;continue
   res.update(ticker=t['symbol'],price=price,sic=sector_map[t['sector']]);out.append(res);ac['resolved_metrics']+=1
  if out:panels[d]=(out,dict(ac))
  print('FINANCIAL_PANEL',bound,d,dict(ac),'qualifies',m.select(out,'R',25000,1)[1],flush=True)
 if not panels:continue
 # Missing formation dates are never to be silently skipped. Run only a contiguous interval of available panels.
 available=[d for d in signals if d in panels and m.select(panels[d][0],'R',25000,1)[1]>0]
 for i,start in enumerate(signals):
  if start not in available:continue
  following=[d for d in signals[i+1:] if d not in available];stop=days[di[following[0]]-1] if following else end
  if di[stop]-di[start]<20 or start not in index or stop not in index:continue
  sub={d:v for d,v in panels.items() if start<=d<=stop}
  result=m.replay('R',start,stop,sub,days,di,ix,bar,splits,divs,fxone)
  ixret=(index[stop]/index[start]-1)*100
  print('SWEDEN_REPLAY',json.dumps({**{k:result[k] for k in ('start','end','sessions','nav','return_pct','max_drawdown_pct','trades','costs','cost_pct','turnover_pct','missing_count','fractional_split_estimates','selections')},'index_pct':ixret,'excess_pct':result['return_pct']-ixret,'bound':bound,'dividends_at_ex_date':True,'preliminary':True,'coverage':{d:v[1] for d,v in sub.items()}},allow_nan=False),flush=True)
  break
