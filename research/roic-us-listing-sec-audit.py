"""Read-only public-source identity audits for the ROIC pilot, not a screener.
No provider credentials, price feeds, orders, ranking, or journal output.
"""
import argparse
import collections
import concurrent.futures
import csv
import datetime as dt
import hashlib
import io
import json
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile
from zoneinfo import ZoneInfo

UA = 'MomentumCloud personal research (https://github.com/tartkennet/MomentumCloud)'
SEC = 'https://www.sec.gov'
API = 'https://data.sec.gov'
NASDAQ = 'https://www.nasdaqtrader.com/dynamic/symdir/'
ZIPDIR = SEC + '/files/dera/data/financial-statement-notes-data-sets/'
CAL = ZoneInfo('America/New_York')
LOCK = threading.Lock()
NEXT = 0.0
LIMIT = 30_000_000

def get(url, range_header=None):
    """Two attempts total for transient failures; no retry on HTTP denials."""
    global NEXT
    headers = {'User-Agent': UA, 'Accept-Encoding': 'identity'}
    if range_header:
        headers['Range'] = range_header
    for attempt in range(2):
        with LOCK:
            wait = max(0, NEXT-time.monotonic())
            if wait:
                time.sleep(wait)
            NEXT = time.monotonic()+.5
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers),timeout=14) as res:
                if range_header and res.status != 206:
                    raise ValueError('RANGE_NOT_HONORED')
                b = res.read(LIMIT+1)
                if len(b)>LIMIT:
                    raise ValueError('BOUNDED_RESPONSE_LIMIT')
                return b,res.headers.get('Content-Range')
        except urllib.error.HTTPError as ex:
            if ex.code not in {429,500,502,503,504} or attempt:
                raise
            delay=ex.headers.get('Retry-After','')
            if ex.code==429 and (not delay.isdigit() or int(delay)>15):
                raise
            time.sleep(max(2,int(delay)) if delay.isdigit() else 2)
        except (urllib.error.URLError,TimeoutError):
            if attempt: raise
            time.sleep(2)

def readjson(url):
    return json.loads(get(url)[0])

def tickerkey(s):
    # No issuer identity inference: joins are accepted only when one CIK follows normalization.
    return re.sub(r'[./ $-]','',s.upper())

def classify(title):
    suffix = title.upper().rsplit(' - ',1)[-1]
    if re.search(r'\b(?:WARRANTS?|RIGHTS?|PREFERRED|DEPOSITARY|DEPOSITORY|ADR|ADS|UNITS?|BONDS?|DEBT)\b|\bLINKED NOTES?\b',suffix):
        return 'OTHER_EXPLICIT'
    if re.search(r'\b(?:COMMON|ORDINARY) (?:STOCK|SHARES?)\b',suffix):
        return 'COMMON_OR_ORDINARY_EXPLICIT'
    return 'UNRESOLVED_TITLE'

def directory(raw,name):
    text=raw.decode('utf-8-sig').splitlines()
    stamp=re.fullmatch(r'File Creation Time: (\d{10}:\d{2})',text[-1].split('|')[0])
    if not stamp: raise ValueError('MISSING_CREATION_TIMESTAMP')
    stamp=dt.datetime.strptime(stamp[1],'%m%d%Y%H:%M').replace(tzinfo=CAL)
    venues={'nasdaqlisted':'Nasdaq','otherlisted':'NYSE'}
    out=[]
    for r in csv.DictReader(text[:-1],delimiter='|'):
        if r['Test Issue']!='N' or r['ETF']!='N' or (name=='otherlisted' and r['Exchange']!='N'): continue
        s=r.get('Symbol') or r.get('NASDAQ Symbol') or r.get('ACT Symbol')
        if not s: raise ValueError('LISTING_SYMBOL_ABSENT')
        out.append((s,venues[name],classify(r['Security Name'])))
    return stamp,out

class RangeZip(io.RawIOBase):
    """Pull central-directory tail and selected member blocks, not entire archives."""
    def __init__(self,url):
        self.url=url
        b,cr=get(url,'bytes=-131072')
        m=re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)',cr or '')
        if not m or len(b)!=int(m[2])-int(m[1])+1: raise ValueError('INVALID_RANGE')
        self.size=int(m[3]); self.pos=0; self.segments=[(int(m[1]),b)]
    def seekable(self): return True
    def readable(self): return True
    def tell(self): return self.pos
    def seek(self,offset,whence=0):
        self.pos=(0 if whence==0 else self.pos if whence==1 else self.size)+offset
        if self.pos<0: raise ValueError('NEGATIVE_SEEK')
        return self.pos
    def read(self,n=-1):
        p=self.pos; count=max(0,self.size-p) if n<0 else max(0,min(n,self.size-p))
        if not count:return b''
        for start,segment in self.segments:
            if start<=p and p+count<=start+len(segment):
                self.pos+=count;return segment[p-start:p-start+count]
        q=min(self.size,p+max(count,2**18))
        b,cr=get(self.url,f'bytes={p}-{q-1}')
        if cr!=f'bytes {p}-{q-1}/{self.size}' or len(b)!=q-p: raise ValueError('INVALID_RANGE')
        self.segments.append((p,b));self.pos+=count;return b[:count]

def master_index(raw,eligible_ciks,asof):
    out=[]
    for ln in raw.decode('latin-1').splitlines():
        p=ln.split('|')
        if len(p)!=5 or not p[0].isdigit() or p[2]!='10-K' or int(p[0]) not in eligible_ciks:continue
        d=dt.date.fromisoformat(p[3])
        if d>asof:continue
        acc=p[4].rsplit('/',1)[1].removesuffix('.txt')
        if not re.fullmatch(r'\d{10}-\d{2}-\d{6}',acc): raise ValueError('INVALID_ACCESSION')
        out.append((d,int(p[0]),acc))
    if len(set(out))!=len(out):raise ValueError('DUPLICATE_ACCESSION')
    return out

def month_accessions(url):
    with zipfile.ZipFile(RangeZip(url)) as z:
        with z.open(next(n for n in z.namelist() if n.rsplit('/',1)[-1].lower()=='sub.tsv')) as f:
            a=[]
            for r in csv.DictReader(io.TextIOWrapper(f,encoding='utf-8-sig'),delimiter='\t'):
                if r['form']=='10-K':a.append((r['adsh'],int(r['cik'])))
    return set(a)

D1={'DebtAndFinanceLeaseObligations','DebtAndCapitalLeaseObligations'}
DC={'DebtCurrent','LongTermDebtAndFinanceLeaseObligationsCurrent','LongTermDebtAndCapitalLeaseObligationsCurrent','LongTermDebtCurrent','ShortTermDebt','ShortTermBorrowings'}
DN={'DebtNoncurrent','LongTermDebtAndFinanceLeaseObligationsNoncurrent','LongTermDebtAndCapitalLeaseObligationsNoncurrent','LongTermDebtNoncurrent'}
SHARES={'EntityCommonStockSharesOutstanding','CommonStockSharesOutstanding'}

def check_accession(row,cutoff):
    filed,cik,accession=row; c=f'CIK{cik:010d}'
    try:
        subs=readjson(f'{API}/submissions/{c}.json'); r=subs['filings']['recent']; idx=r['accessionNumber'].index(accession)
        acceptance=dt.datetime.fromisoformat(r['acceptanceDateTime'][idx].replace('Z','+00:00'))
        report=dt.date.fromisoformat(r['reportDate'][idx])
        if r['form'][idx]!='10-K' or r['filingDate'][idx]!=filed.isoformat() or not acceptance.tzinfo or acceptance>=cutoff:
            return 'REJECT_IDENTITY_OR_CUTOFF',False,False,False
        facts=readjson(f'{API}/api/xbrl/companyfacts/{c}.json')
        if int(facts['cik'])!=cik:return 'REJECT_WRONG_CIK',False,False,False
        facts=facts['facts']; exact=collections.defaultdict(list)
        for ns in ('us-gaap','dei'):
            for tag,g in facts.get(ns,{}).items():
                for unit,items in g['units'].items():
                    if unit not in ('USD','shares'):continue
                    for it in items:
                        if it.get('accn')==accession and it.get('form')=='10-K' and it.get('filed')==filed.isoformat() and it.get('end') and it.get('val') is not None:
                            exact[tag].append((unit,it))
        if not exact:return 'NO_EXACT_FACTS',False,False,False
        def usable_debt(e):
            present=set()
            for k,v in exact.items():
                points={x['val'] for u,x in v if u=='USD' and x['end']==e and not x.get('start')}
                if len(points)==1 and min(points)>=0:present.add(k)
            return bool(present&D1 or (present&DC and present&DN))
        prior=sorted({x['end'] for k,v in exact.items() for u,x in v if u=='USD' and 330<=(report-dt.date.fromisoformat(x['end'])).days<=400 and k in D1|DC|DN})
        current=usable_debt(report.isoformat())
        prior_ok=len(prior)==1 and usable_debt(prior[0])
        shares=any(x['val']>0 and report<=dt.date.fromisoformat(x['end'])<=filed for k in SHARES for u,x in exact.get(k,()) if u=='shares' and not x.get('start'))
        return 'EXACT_ACCESSION_JOIN',current,prior_ok,shares
    except urllib.error.HTTPError as e:return f'HTTP_{e.code}',False,False,False
    except (urllib.error.URLError,TimeoutError):return 'NETWORK',False,False,False
    except (ValueError,TypeError,KeyError):return 'DOCUMENT_SHAPE',False,False,False

def main(args):
    asof=dt.date.fromisoformat(args.asof)
    raw_sec=readjson(SEC+'/files/company_tickers_exchange.json')
    if raw_sec['fields']!=['cik','name','ticker','exchange']:raise ValueError('SEC_MAP_SCHEMA')
    fmap=collections.defaultdict(set)
    eligible=set()
    for c,_,t,e in raw_sec['data']:
        if e not in ('NYSE','Nasdaq'):continue
        fmap[e,tickerkey(t)].add(int(c));eligible.add(int(c))
    listing=[]
    for name in ('nasdaqlisted','otherlisted'):
        data=get(NASDAQ+name+'.txt')[0]; stamp,rows=directory(data,name);listing.extend(rows)
        print('DIRECTORY',name,stamp.isoformat(),hashlib.sha256(data).hexdigest(),
              dict(collections.Counter(r[2] for r in rows)),flush=True)
    by_cik=collections.defaultdict(set); full=collections.Counter()
    for s,venue,kind in listing:
        ciks=fmap[venue,tickerkey(s)]; full[kind,str(len(ciks))]+=1
        if kind=='COMMON_OR_ORDINARY_EXPLICIT' and len(ciks)==1:
            by_cik[next(iter(ciks))].add((s,venue))
    print('DIRECTORY_CIK_TITLE_TRIAGE',json.dumps({'match':[(k,n,v) for (k,n),v in sorted(full.items())],'possible_multiple_common_classes':sum(len(v)>1 for v in by_cik.values())}),flush=True)
    q=master_index(get(SEC+f'/Archives/edgar/full-index/{asof.year}/QTR{(asof.month+2)//3}/master.idx')[0],eligible,asof)
    print('RECENT_NYSE_NASDAQ_MAPPED_10K',dict(collections.Counter(d.strftime('%Y-%m') for d,_,_ in q)),flush=True)
    if args.monthly:
        for mo in args.monthly.split(','):
            pre={ (acc,c) for d,c,acc in q if d.strftime('%m')==mo }
            try:
                seen=month_accessions(ZIPDIR+f'{asof.year}_{mo}_notes.zip')
                print('MONTH_ORIGINAL_ACCESSIONS',mo,'indexed',len(pre),'matched',len(pre&seen),'not_matched',len(pre-seen),flush=True)
            except Exception as e:
                print('MONTH_AUDIT_FAILED',mo,type(e).__name__,getattr(e,'code',None),flush=True)
    latest=[x for x in sorted(q,reverse=True) if x[0].month==asof.month][:args.sample]
    cut=dt.datetime.combine(asof+dt.timedelta(days=1),dt.time(),tzinfo=CAL)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        out=list(pool.map(lambda row:check_accession(row,cut),latest))
    print('DECEMBER_EXACT_ACCESSION_AGGREGATE',len(latest),dict(collections.Counter(map(str,out))),flush=True)
    print('RESEARCH_AUDIT_NOT_A_UNIVERSE_OR_SIGNAL',flush=True)

def self_test():
    assert classify('Generic Company - Class A Common Stock')=='COMMON_OR_ORDINARY_EXPLICIT'
    assert classify('Generic Company - Units, each consisting of one Common Share')=='OTHER_EXPLICIT'
    assert classify('Common Names Inc.')=='UNRESOLVED_TITLE'
    assert classify('Generic Company - Series A Preferred Stock')=='OTHER_EXPLICIT'
    assert tickerkey('ABC.A')==tickerkey('ABC-A')
    nas=(b'Symbol|Security Name|Test Issue|ETF\nTEST|Test - Common Stock|Y|N\nA|ALPHA - Common Stock|N|N\nB|BETA ETF|N|Y\nFile Creation Time: 1218202606:00|||\n')
    t,r=directory(nas,'nasdaqlisted')
    assert t.isoformat()=='2026-12-18T06:00:00-05:00' and r==[('A','Nasdaq','COMMON_OR_ORDINARY_EXPLICIT')]
    base=b'1|A|10-K|2026-12-17|edgar/data/1/0000000001-26-000001.txt\n1|A|10-K/A|2026-12-17|edgar/data/1/0000000001-26-000002.txt\n1|A|10-K|2026-12-18|edgar/data/1/0000000001-26-000003.txt\n'
    assert len(master_index(base,{1},dt.date(2026,12,17)))==1
    print('SELF_TEST_OK')

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--asof',default='2026-12-17')
    p.add_argument('--monthly',default='')
    p.add_argument('--sample',type=int,choices=range(0,21),default=8)
    p.add_argument('--self-test',action='store_true')
    a=p.parse_args()
    if a.self_test:self_test()
    else:main(a)
