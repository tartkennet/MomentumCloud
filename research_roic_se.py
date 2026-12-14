"""Isolated candidate-source audit for ROIC AI's free tier.

No raw market data, key, or private portfolio goes to logs. Neither this
script nor its report advances production journals or certifies a signal.
"""
import csv, json, hashlib, math, os, subprocess, tempfile, time
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlencode, quote, urlparse, urljoin, parse_qs
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError

BASE='https://api.roic.ai/v3.0.0/'
MARKETS={'XSTO','SSME','FNSE'}
ASSET='sweden_quotes_2026-12-14_49385592256_1.sealed'
SHA='91fc243da8752641206584f78b3c39bba622af2892d218def546cfa0ad6e6db9'
TARGET='2026-12-14'
MAX_BODY=32*1024*1024

class RefuseRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

def checked_url(path, **params):
    url=urljoin(BASE,path)
    p=urlparse(url)
    if (p.scheme,p.netloc)!=('https','api.roic.ai') or not p.path.startswith('/v3.0.0/'):
        raise ValueError('OUTSIDE_APPROVED_API')
    if any(k.lower() in ('apikey','key','token','authorization') for k in parse_qs(p.query)):
        raise ValueError('CREDENTIAL_IN_URL')
    if params:
        url+=('&' if p.query else '?')+urlencode(params)
    return url

class Client:
    def __init__(self,key):
        self.key=key;self.last=0.;self.requests=0;self.opener=build_opener(RefuseRedirect())
    def get(self,path, **params):
        url=checked_url(path,**params)
        for attempt in range(2):
            # One sequential client, below free-plan 5 requests/minute.
            time.sleep(max(0,15.1-(time.monotonic()-self.last)))
            self.last=time.monotonic();self.requests+=1
            try:
                with self.opener.open(Request(url,headers={
                    'Authorization':'Bearer '+self.key,'Accept':'application/json',
                    'User-Agent':'MomentumCloud private data source audit/1.0'}),timeout=35) as r:
                    body=r.read(MAX_BODY+1)
                    if len(body)>MAX_BODY:raise ValueError('BODY_TOO_LARGE')
                    return r.status,json.loads(body)
            except HTTPError as e:
                if e.code==429 and attempt==0:
                    try: delay=int(e.headers.get('Retry-After','60'))
                    except ValueError:delay=60
                    if delay>120: return e.code,{}
                    time.sleep(max(15,delay));continue
                return e.code,{}
            except (URLError,TimeoutError,OSError,ValueError):
                return None,{}
        return None,{}

def numbers(x):
    return type(x) in (int,float) and math.isfinite(x)

def valid_bars(payload,symbol,day,expected):
    if payload.get('symbol')!=symbol or payload.get('currency')!='SEK':
        return {},'SYMBOL_OR_CURRENCY_MISMATCH'
    if payload.get('next_page_url'):return {},'PAGE_INCOMPLETE'
    raw=payload.get('data')
    if not isinstance(raw,list):return {},'BAD_DATA'
    bars={}
    for x in raw:
        d=x.get('date')
        if d not in expected or d>day or d in bars:return {},'DATE_OR_DUPLICATE_MISMATCH'
        try:o,h,l,c,v=[x[k] for k in ('open','high','low','close','volume')]
        except KeyError:return {},'MISSING_OHLCV'
        if not all(numbers(z) for z in (o,h,l,c,v)) or min(o,h,l,c)<=0 or v<0 or l>min(o,c) or h<max(o,c) or l>h:
            return {},'INVALID_OHLCV'
        bars[d]=x
    return bars,'SOURCE_ROWS_ONLY'

def map_catalog(rows,ref):
    """Exact ISIN, trading currency, and venue. No guessed ticker or class."""
    index={}
    for x in rows:
        if x.get('trading_currency')!='SEK' or x.get('mic') not in MARKETS or x.get('type')!='stock' or x.get('status')!='listed':continue
        k=(x.get('isin'),x.get('mic'))
        if k[0] and x.get('id') and x.get('symbol'):index.setdefault(k,[]).append(x)
    result={};counts=Counter()
    for x in ref:
        k=(x['isin'],x['mic'])
        if x.get('currency')!='SEK':continue
        match=index.get(k,[])
        if len(match)==1:result[k]=match[0];counts['exact_isin_venue']+=1
        elif len(match)>1:counts['ambiguous']+=1
        else:counts['unmatched']+=1
    return result,dict(counts)

def near(a,b):
    return abs(a-b)<=max(.01,abs(b)*.0001)

def compare_yahoo(bars,path):
    if not path.exists():return {'status':'NO_SAVED_COMPARATOR'}
    rows=list(csv.DictReader(path.open()))
    overlap=Counter();factor=1.
    for y in reversed(rows):
        d=y.get('date','')[:10]
        if d in bars:
            b=bars[d];overlap['compared']+=1
            try:
                close=float(y['Close'])*factor
                vol=float(y['Volume'])/factor
                if near(close,b['close']):overlap['close_match']+=1
                if all(near(float(y[k])*factor,b[k.lower()]) for k in ('Open','High','Low','Close')):overlap['ohlc_match']+=1
                if abs(vol-b['volume'])<=max(1.,b['volume']*.0001):overlap['volume_match']+=1
            except (TypeError,ValueError,KeyError,ZeroDivisionError):overlap['invalid_comparator']+=1
        try:
            split=float(y.get('Stock Splits') or 0)
            if math.isfinite(split) and split>0:factor*=split
        except (ValueError,TypeError):pass
    return dict(overlap,status='PROVISIONAL_CROSS_SOURCE_COMPARISON')

def log(**data):print('ROIC_AUDIT '+json.dumps(data,sort_keys=True),flush=True)

def main():
    key=os.environ.get('ROIC_API_KEY','')
    if not key:
        log(status='KEY_NOT_CONFIGURED');return
    import exchange_calendars as xcals
    from cache_momentum_inputs import transfer
    cal=xcals.get_calendar('XSTO')
    start=str(date.fromisoformat(TARGET)-timedelta(days=550))
    sessions={str(x.date()) for x in cal.sessions_in_range(start,TARGET)}
    c=Client(key)
    with tempfile.TemporaryDirectory() as tmp:
        tmp=Path(tmp);sealed=tmp/ASSET;reference=tmp/'reference';reference.mkdir()
        # Reuse exact source journal's encrypted ESMA/Yahoo evidence.
        subprocess.run(['gh','release','download','momentum2-paper-inputs-v1','--pattern',ASSET,'--output',str(sealed)],capture_output=True,check=True,timeout=180)
        if hashlib.sha256(sealed.read_bytes()).hexdigest()!=SHA:raise ValueError('ARCHIVE_HASH_MISMATCH')
        transfer('unseal',reference,sealed)
        ref=json.loads((reference/'reference.json').read_text())
        out=tmp/'candidate';out.mkdir()
        status,catalog=c.get('tickers',listing_country_code='SE',type='stock',status='listed',limit=2000)
        log(endpoint='catalog',http=status,rows=len(catalog.get('data',[])),pagination=bool(catalog.get('next_page_url')))
        if status!=200:return
        rows=catalog.get('data',[])
        for _ in range(3):
            nxt=catalog.get('next_page_url')
            if not nxt:break
            status,catalog=c.get(nxt)
            if status!=200:log(endpoint='catalog_next',http=status);return
            rows+=catalog.get('data',[])
        if catalog.get('next_page_url'):log(status='CATALOG_PAGINATION_INCOMPLETE');return
        by,counts=map_catalog(rows,ref)
        log(endpoint='identity',reference_records=len(ref),catalog_count=len(rows),catalog_venues=dict(Counter(x.get('mic') or 'MISSING' for x in rows)),**counts)
        (out/'catalog.json').write_text(json.dumps(rows))
        # Deterministic, non-performance-selected sample from both actual venues.
        sample=[]
        for mic in sorted(MARKETS):
            pool=sorted((k,x) for k,x in by.items() if k[1]==mic and (reference/(k[0]+'.csv')).exists())
            if pool:sample.extend([pool[0],pool[len(pool)//2]] if len(pool)>1 else pool)
        for i,(k,x) in enumerate(sample):
            identifier=quote(x['id'],safe='')
            status,raw=c.get('stock-prices/'+identifier,**{'date.gte':start,'date.lte':TARGET,'adjustment':'none','order':'asc','limit':1000})
            bars,reason=valid_bars(raw,x['symbol'],TARGET,sessions) if status==200 else ({},'HTTP_FAILURE')
            actual=set(bars)
            span={d for d in sessions if actual and min(actual)<=d<=TARGET}
            log(endpoint='raw_sample',sample=i+1,mic=k[1],http=status,reason=reason,rows=len(bars),first=min(bars,default=None),last=max(bars,default=None),target_close_present=TARGET in bars,internal_or_final_gap=len(span-actual),**compare_yahoo(bars,reference/(k[0]+'.csv')))
            if status==200:(out/f'{i}_raw.json').write_text(json.dumps(raw))
            if i==0:
                status,profile=c.get('company/profile/'+identifier)
                log(endpoint='profile_sample',http=status,nonempty_fields=sorted(k for k,v in profile.items() if v not in (None,'',[],{})))
                if status==200:(out/'profile.json').write_text(json.dumps(profile))
                status,splits=c.get('stock-splits',identifier=x['symbol'],**{'date.gte':start,'date.lte':TARGET,'limit':1000})
                log(endpoint='split_sample',http=status,rows=len(splits.get('data',[])),pagination=bool(splits.get('next_page_url')))
                if status==200:(out/'splits.json').write_text(json.dumps(splits))
                status,adjusted=c.get('stock-prices/'+identifier,**{'date.gte':start,'date.lte':TARGET,'adjustment':'total_return','order':'asc','limit':1000})
                log(endpoint='return_sample',http=status,rows=len(adjusted.get('data',[])),pagination=bool(adjusted.get('next_page_url')),scope='ADJUSTED_SERIES_NOT_DIVIDEND_PAYMENT_EVIDENCE')
                if status==200:(out/'adjusted.json').write_text(json.dumps(adjusted))
        receipt={'status':'SOURCE_AUDIT_ONLY','target':TARGET,'identity':counts,'samples':len(sample),'requests':c.requests,'full_panel_verified':False}
        (out/'receipt.json').write_text(json.dumps(receipt))
        # Licensed/private data only in authenticated encrypted archive.
        filename='roic_se_probe_'+os.environ['GITHUB_RUN_ID']+'_'+os.environ.get('GITHUB_RUN_ATTEMPT','1')+'.sealed'
        seal=tmp/filename;transfer('seal',out,seal)
        subprocess.run(['gh','release','upload','momentum2-paper-inputs-v1',str(seal)],capture_output=True,check=True,timeout=180)
        log(**receipt,artifact=filename,sha256=hashlib.sha256(seal.read_bytes()).hexdigest())

if __name__=='__main__':main()
