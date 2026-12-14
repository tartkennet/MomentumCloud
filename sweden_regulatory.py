"""Public Nasdaq Nordic equity post-trade file discovery; no price certification.
The public feed is limited to 48 hours, so report missing dated links explicitly.
"""
import hashlib
import re
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

URL = 'https://tradereports.nasdaq.com/shares/trade-reports/post-trade'
HOSTS = {'tradereports.nasdaq.com', 'www.nasdaq.com'}
UA = 'MomentumCloud private source availability audit/1.0'
MAX_LIST_BYTES = 8*1024**2
MAX_FILE_BYTES = 200*1024**2

class Links(HTMLParser):
    def __init__(self):
        super().__init__(); self.links=[]
    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            href = dict(attrs).get('href')
            if href: self.links.append(href)

def permitted(url):
    p = urlparse(url)
    return p.scheme == 'https' and p.hostname in HOSTS and not p.username and not p.password

def discover(html, day):
    parser = Links(); parser.feed(html)
    links = sorted({urljoin(URL,h) for h in parser.links if 'posttrade' in h.lower() and permitted(urljoin(URL,h))})
    dates = sorted({m.group() for h in links for m in re.finditer(r'\b20\d{2}-\d{2}-\d{2}(?=T|\b)',h)})
    dated = [h for h in links if re.search(r'(?<!\d)'+re.escape(day)+r'(?!\d)',h)]
    daily = [h for h in dated if not re.search(re.escape(day)+r'T\d{2}:?\d{2}',h)]
    return dates, dated, daily

def fetch(day, dest, opener=urlopen):
    dest = Path(dest)
    result = {'date':day,'status':'REQUEST_FAILED','completeness':'NOT_VERIFIED','transport':'urllib'}
    try:
        with opener(Request(URL, headers={'User-Agent':UA,'Accept':'text/html'}), timeout=28) as r:
            if not permitted(r.geturl()): raise ValueError('UNAPPROVED_REDIRECT')
            result['http']=r.status
            raw=r.read(MAX_LIST_BYTES+1)
            if len(raw)>MAX_LIST_BYTES: raise ValueError('LIST_TOO_LARGE')
        dates, dated, daily = discover(raw.decode('utf-8',errors='replace'),day)
        result.update(status='DAILY_FILE_NOT_LINKED',available_link_dates=dates,dated_links=len(dated),minute_files=len(dated)-len(daily),daily_files=len(daily))
        if not daily: return result
        if len(daily)!=1:
            result['status']='AMBIGUOUS_DAILY_FILES'; return result
        # Download only the exact dated public file. Content remains unparsed and
        # must not be used to certify prices or trigger trades.
        tmp=dest.with_suffix('.part'); h=hashlib.sha256(); size=0
        try:
            with opener(Request(daily[0],headers={'User-Agent':UA,'Accept':'*/*'}),timeout=60) as r:
                if not permitted(r.geturl()): raise ValueError('UNAPPROVED_REDIRECT')
                if 'text/html' in r.headers.get('Content-Type','').lower(): raise ValueError('HTML_NOT_TRADE_FILE')
                with tmp.open('wb') as f:
                    while chunk:=r.read(1024*1024):
                        size+=len(chunk)
                        if size>MAX_FILE_BYTES: raise ValueError('DAILY_FILE_TOO_LARGE')
                        h.update(chunk);f.write(chunk)
            if size==0: raise ValueError('EMPTY_TRADE_FILE')
            tmp.replace(dest)
        finally:
            if tmp.exists():tmp.unlink()
        result.update(status='DOWNLOADED_UNPARSED_POST_TRADE',bytes=size,sha256=h.hexdigest())
    except Exception as e:
        result.update(status='REQUEST_FAILED',error_type=type(e).__name__)
        if getattr(e,'code',None):result['http']=e.code
    return result
