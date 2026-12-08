"""Reconcile explicit plain split ratios and dates against archived price-vendor histories.
Name mapping + two sources is supporting evidence, NOT full corporate action coverage.
Special actions are deliberately not represented as a plain split.
"""
import os,json,re,math,subprocess,hashlib,datetime
from pathlib import Path
from collections import Counter,defaultdict
import pandas as pd
from cache_momentum_inputs import transfer
ROOT=Path(os.environ['RUNNER_TEMP']);OUT=ROOT/'se-action-reconcile';OUT.mkdir(exist_ok=True)
def unpack(asset,name):
 p=ROOT/asset;d=ROOT/name;d.mkdir(exist_ok=True)
 subprocess.run(['gh','release','download','momentum2-paper-inputs-v1','--pattern',asset,'--output',str(p)],check=True,timeout=180);transfer('unseal',d,p);return d

def main():
 tax=unpack('research_se_tax_actions_48179584481.sealed','tax-input');quotes=unpack('research_durable_48138557134_research-se-full-quote.sealed','quote-input')
 nested=list(quotes.rglob('se-full-quote.sealed'))
 if len(nested)!=1:raise ValueError('NESTED_QUOTE_ARCHIVE_NOT_UNIQUE')
 inner=ROOT/'quote-inner';inner.mkdir(exist_ok=True);transfer('unseal',inner,nested[0]);quotes=inner
 m=json.loads(next(tax.rglob('manifest.json')).read_text());qmanifest=json.loads(next(quotes.rglob('quote_manifest.json')).read_text());qdir=next(quotes.rglob('quote_manifest.json')).parent/'quotes'
 by_isin=defaultdict(list)
 for r in qmanifest:
  if r['status']=='DATED_ANCHOR_MATCH' and r.get('file'):by_isin[r['isin']].append(r)
 by_page=defaultdict(list)
 for isin,pair in m['matches'].items():by_page[pair['url']].append(isin)
 summary=Counter();report=[]
 for page in m['results']:
  if page['status']!='DATED_EVENT_TEXT':continue
  rows=json.loads(next(tax.rglob(page['key']+'.json')).read_text())['rows']
  for row in rows:
   text=' '.join(row);yr=re.search(r'\b(202[0-6])\b',text);ratio=re.search(r'\bS\s+(\d+)\s*:\s*(\d+)\b',text,re.I);date=re.fullmatch(r'\s*(\d{1,2})\s*/\s*(\d{1,2})\s*',row[-1])
   if re.search(r'inlösen|inlosen|avknopp|utdelning|nyemission|fusion|uppdelning|fondemission',text,re.I):
    summary['special_or_other_action_rows_needing_review']+=1;continue
   if not ratio or not yr or not date:continue
   try:day=datetime.date(int(yr[1]),int(date[2]),int(date[1])).isoformat();value=int(ratio[1])/int(ratio[2]);assert value>0 and value!=1
   except (ValueError,AssertionError,ZeroDivisionError):summary['unparsed_date_or_ratio']+=1;continue
   summary['explicit_plain_split_rows']+=1
   for isin in by_page[page['url']]:
    q=by_isin[isin]
    if len(q)!=1:summary['no_unique_dated_price_series']+=1;continue
    frame=pd.read_csv(qdir/q[0]['file']);frame['date']=pd.to_datetime(frame['date']).dt.strftime('%Y-%m-%d')
    if 'Stock Splits' not in frame or day<frame.date.min() or day>frame.date.max():summary['provider_date_or_split_field_unavailable']+=1;continue
    matching=frame[(frame.date==day)&frame['Stock Splits'].apply(lambda x:math.isclose(x,value,rel_tol=1e-8))]
    if len(matching)==1:status='EXACT_RATIO_AND_CALENDAR_DATE_MATCH'
    else:
     dates=(pd.to_datetime(frame.date)-pd.Timestamp(day)).abs().dt.days
     near=frame[(dates<=7)&frame['Stock Splits'].apply(lambda x:math.isclose(x,value,rel_tol=1e-8))]
     status='NEARBY_RATIO_DATE_NEEDS_REVIEW' if len(near) else 'NO_MATCHING_VENDOR_EVENT'
    summary[status]+=1;report.append(dict(isin=isin,symbol=q[0]['symbol'],source=page['url'],public_date=day,ratio=value,status=status))
 result={'status':'PARTIAL_INDEPENDENT_ACTION_RECONCILIATION','counts':dict(summary),'exact_distinct_isins':len({r['isin'] for r in report if r['status']=='EXACT_RATIO_AND_CALENDAR_DATE_MATCH'}),'limitations':['Tax source name match, independent exchange identity anchor and vendor event. Exact date+ratio agreement is evidence, not proof of complete events.','Ordinary dividends and pay dates remain unresolved. Rights, redemptions and mergers require distinct accounting treatment.']}
 (OUT/'manifest.json').write_text(json.dumps({'summary':result,'rows':report},ensure_ascii=False));print('ACTION_RECONCILE_AGGREGATE',json.dumps(result),flush=True)
 sealed=ROOT/('research_se_action_reconcile_'+os.environ['GITHUB_RUN_ID']+'.sealed');transfer('seal',OUT,sealed);subprocess.run(['gh','release','upload','momentum2-paper-inputs-v1',str(sealed)],check=True,timeout=180);print('ACTION_RECONCILE_ARCHIVED',hashlib.sha256(sealed.read_bytes()).hexdigest(),flush=True)
if __name__=='__main__':main()
