"""Current, documented company metadata: SEC bulk first, free Finnhub gaps second.

SEC snapshots are observed live, not certified historical market-cap panels.
All share counts retain their actual SEC fact date and accession number.
"""
from __future__ import annotations
import gzip,json,math,os,time
from datetime import datetime,timezone
from pathlib import Path
import requests
from momentum2_strategy import finite
from momentum2_data import DataBlocked


def load_bulk(now):
    paths=sorted(Path('data/sec').glob('*.json.gz'))
    for path in reversed(paths):
        data=json.loads(gzip.decompress(path.read_bytes()))
        observed=datetime.fromisoformat(data['observed_at'])
        age=(now-observed).total_seconds()
        if data.get('schema')==1 and data.get('live_only') is True and 0<=age<=7*86400:
            return data
    return None


def sic_sector(sic):
    from best_v2_sources import classify
    try:return classify({'sic_code':sic},require_description=False)['sector']
    except (ValueError,TypeError,RuntimeError):return 'Unclassified'


def sec_profile(record,market,bulk):
    if not bulk:return None
    cik=str(record.get('cik','')).zfill(10)
    fact=bulk['shares'].get(cik)
    industry=bulk['sectors'].get(cik)
    if not fact or not industry:return None
    end=fact['end']
    if not 0<=(datetime.fromisoformat(market.day)-datetime.fromisoformat(end)).days<=120:return None
    shares=fact['val']
    if not finite(shares) or shares<=0:return None
    factor=math.prod(s['split_to']/s['split_from'] for s in market.splits
        if s['ticker']==record['ticker'] and end<s['execution_date']<=market.day)
    cap=shares*factor*market.bars_by_day[market.day][record['ticker']][1]
    # Near the eligibility boundary, use a current vendor capitalization instead.
    if cap<=450_000_000:return None
    return dict(ticker=record['ticker'],cik=cik,type='CS',name=record.get('name'),
        market_cap=cap,weighted_shares_outstanding=shares,shares_as_of=end,
        price_as_of=market.day,observed_at=bulk['observed_at'],live_only=True,
        metadata_source='SEC_PUBLIC_BULK',sic_code=industry['sic'],sector=sic_sector(industry['sic']),
        sic_filing_date=industry['filed'],shares_accession=fact['accn'],effective_split_factor=factor,
        market_cap_basis='DATED_CLOSE_X_SEC_REPORTED_ENTITY_SHARES_SPLIT_ADJUSTED',
        source_urls=bulk['source_urls'])


class Finnhub:
    """One shared 48/minute limiter for profiles and execution quotes."""
    def __init__(self):
        self.key=os.getenv('FINNHUB_API_KEY')
        self.last=0.
        self.calls=0
        self.denied=False
        self.denied_paths=set()
        self.quote_cache={}
        self.session=requests.Session()

    def get(self,path,params):
        if not self.key:raise DataBlocked('FINNHUB_NOT_CONFIGURED')
        if self.denied or path in self.denied_paths:raise DataBlocked('FINNHUB_AUTHORIZATION_DENIED')
        for attempt in range(2):
            time.sleep(max(0,1.25-(time.monotonic()-self.last)))
            self.last=time.monotonic();self.calls+=1
            try:r=self.session.get('https://finnhub.io/api/v1'+path,params=dict(params,token=self.key),timeout=(5,15))
            except requests.RequestException:
                raise DataBlocked('FINNHUB_NETWORK_UNAVAILABLE') from None
            if r.status_code==429 and attempt==0:
                time.sleep(60);continue
            if r.status_code==401:self.denied=True
            if r.status_code==403:self.denied_paths.add(path)
            if r.status_code!=200:raise DataBlocked('FINNHUB_HTTP_'+str(r.status_code))
            try:data=r.json()
            except ValueError:raise DataBlocked('FINNHUB_INVALID_JSON') from None
            if not isinstance(data,dict) or data.get('error'):raise DataBlocked('FINNHUB_INVALID_RESPONSE')
            return data
        raise DataBlocked('FINNHUB_RATE_LIMIT')

    def profile(self,record,market,bulk):
        data=self.get('/stock/profile2',{'symbol':record['ticker']})
        if data.get('ticker')!=record['ticker'] or data.get('currency')!='USD':
            raise DataBlocked('PROFILE_FINNHUB_IDENTITY_OR_CURRENCY')
        cap=data.get('marketCapitalization')
        if not finite(cap) or cap<=0:raise DataBlocked('PROFILE_FINNHUB_CAP_MISSING')
        cik=str(record['cik']).zfill(10)
        sic=(bulk or {}).get('sectors',{}).get(cik,{}).get('sic')
        shares=data.get('shareOutstanding')
        now=datetime.now(timezone.utc)
        return dict(ticker=record['ticker'],cik=cik,type='CS',name=data.get('name'),
            market_cap=cap*1_000_000,weighted_shares_outstanding=shares*1_000_000 if finite(shares) and shares>0 else None,
            price_as_of=market.day,shares_as_of=now.date().isoformat(),observed_at=now.isoformat(),
            shares_date_basis='LIVE_PROVIDER_OBSERVATION_NOT_FILING_DATE',live_only=True,
            market_cap_basis='FINNHUB_CURRENT_COMPANY_PROFILE_MILLION_USD',metadata_source='FINNHUB_PROFILE2',
            sic_code=sic,sector=sic_sector(sic),finnhub_industry=data.get('finnhubIndustry'))
