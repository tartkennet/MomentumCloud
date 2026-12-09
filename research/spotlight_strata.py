"""Four bounded, public XSAT price-history requests and two venue interface checks."""
import json
import re
import statistics
import subprocess
import tempfile
from datetime import date, timedelta
from decimal import Decimal
from html import unescape
from urllib.parse import urlencode, urljoin, urlparse, parse_qs
from urllib.request import urlopen

from spotlight_sample import PAGE, TableRows, fred


def render(url):
    with tempfile.TemporaryDirectory() as profile:
        run = subprocess.run(["google-chrome","--headless","--disable-gpu","--user-data-dir="+profile,
                              "--virtual-time-budget=9000","--dump-dom",url],capture_output=True,check=True,timeout=35)
        return run.stdout.decode()


def public_links(html):
    return [unescape(h) for h in re.findall(r'href="([^"]+)"',html)]


def polar_ref():
    html = render("https://spotlightstockmarket.se/en/companies/irtrade?InstrumentId=XSAT0000303561")
    for href in public_links(html):
        query = parse_qs(urlparse(href).query)
        if "search-share-prices" in href and "companyAndMdaInsRefs" in query:
            return query["companyAndMdaInsRefs"][0]
    # Published form includes historical companies in the list of available options.
    listing = render(PAGE)
    options = re.findall(r'<option[^>]*value="(\d+)"[^>]*>\s*PolarCool AB\s*</option>',listing,re.I)
    if len(set(options)) != 1:
        raise ValueError("PUBLIC_HISTORY_ID_UNRESOLVED")
    return options[0]


def sample(ref,ticker,start,end):
    if ref is None:
        ref = polar_ref()
    day = date.fromisoformat(start)
    stop = date.fromisoformat(end)
    # The selected intervals contain no Swedish full-day weekday exchange holidays.
    days = []
    while day <= stop:
        if day.weekday() < 5:
            days.append(day.isoformat())
        day += timedelta(days=1)
    fmt = lambda d: date.fromisoformat(d).strftime("%m/%d/%Y")
    url = PAGE + "?" + urlencode(dict(companyAndMdaInsRefs=ref,startDate=fmt(start),endDate=fmt(end),resultType=0,isAdjusted="False"))
    p=TableRows();p.feed(render(url))
    if {k:v for k,v,checked in p.controls if checked} != {"isAdjusted":"False","resultType":"0"}:
        raise ValueError("RAW_SELECTION_NOT_CONFIRMED")
    header=["Short name","Date","Quantity","Close","High","Low","Volume","Turnover"]
    if not any([s.rstrip("↕") for s in r]==header for r in p.rows):
        raise ValueError("DAILY_SCHEMA_UNAVAILABLE")
    observations={}
    for r in p.rows:
        if len(r)==8 and r[0]==ticker and r[1] in days:
            if r[1] in observations: raise ValueError("DUPLICATE_DAY")
            nums=[Decimal(v.replace(" ","").replace(",",".")) for v in r[2:]]
            n,c,h,l,v,t=nums
            if not all(x.is_finite() for x in nums) or not (n>0 and 0<l<=c<=h and v>0 and t>0):
                continue
            observations[r[1]]=float(t)
    longest=current=0
    for d in days:
        current=current+1 if d in observations else 0
        longest=max(longest,current)
    return dict(ref=ref,start=start,end=end,expected=len(days),valid=len(observations),longest=longest,
                missing=[d for d in days if d not in observations], median_turnover_sek=statistics.median(observations.values()) if observations else None,
                fields=["count","close","high","low","share_volume","turnover"],official_open_days=0,settlement_days=0)


def interface(url):
    html=render(url)
    links=[urljoin(url,h) for h in public_links(html)]
    files=[h for h in links if re.search(r'\.csv(?:\.gz|\.zip)?(?:$|\?)|\.zip(?:$|\?)',h,re.I) and urlparse(h).hostname==urlparse(url).hostname]
    print("interface",json.dumps(dict(host=urlparse(url).hostname,csv_or_zip_links=len(set(files)),example=files[:1],
                                      download_buttons=len(re.findall(r'download=',html,re.I)))),flush=True)
    if files:
        with urlopen(files[0],timeout=10) as response:
            prefix=response.read(2048)
            if b'\x00' not in prefix:
                print("file_header",prefix.splitlines()[0][:600].decode(errors="replace"),flush=True)


if __name__=="__main__":
    for ref,ticker,start,end in [("9100","APRTEC","2026-11-02","2026-12-08"),("9112","SVEA","2026-11-02","2026-12-08"),
                                  ("1580","MODI","2025-09-15","2025-10-03"),(None,"POLAR","2026-09-28","2026-10-19")]:
        try: print(ticker,json.dumps(sample(ref,ticker,start,end)),flush=True)
        except Exception as exc: print(ticker,type(exc).__name__,str(exc)[:130],flush=True)
    for url in ["https://spotlightstockmarket.com/market-overview/aktier/foerdroejd-marknadsdata/","https://tradereports.nasdaq.com/shares/trade-reports/post-trade"]:
        try: interface(url)
        except Exception as exc: print("interface_error",type(exc).__name__,flush=True)
    print("fred",fred(),flush=True)
