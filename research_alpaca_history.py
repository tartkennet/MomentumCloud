"""Read-only, no brokerage endpoints. Test historical free SIP entitlement."""
import json,os,math,hashlib,time
from pathlib import Path
import requests
out=Path(os.environ['RUNNER_TEMP'])/'alpaca-history';out.mkdir(exist_ok=True)
key=os.getenv('ALPACA_API_KEY') or os.getenv('APCA_API_KEY_ID')
secret=os.getenv('ALPACA_SECRET_KEY') or os.getenv('APCA_API_SECRET_KEY')
result={'status':'ALPACA_NOT_CONFIGURED','configured':bool(key and secret),'broker_orders_enabled':False,'data_only':True,'samples':{}}
if key and secret:
    session=requests.Session();session.headers.update({'APCA-API-KEY-ID':key,'APCA-API-SECRET-KEY':secret})
    url='https://data.alpaca.markets/v2/stocks/bars'
    symbols=['AAPL','TWTR','ATVI','FRC','MSFT','NVDA']
    for start,end in [('2020-12-01','2021-12-01'),('2022-01-03','2022-12-01'),('2024-01-02','2024-01-10')]:
        rows={};page=None;pages=0;error=None
        try:
            while True:
                params={'symbols':','.join(symbols),'timeframe':'1Day','start':start,'end':end,'adjustment':'raw','feed':'sip','limit':10000,'asof':start}
                if page:params['page_token']=page
                response=session.get(url,params=params,timeout=(8,30));pages+=1
                if response.status_code!=200:error='HTTP_'+str(response.status_code);break
                data=response.json()
                for t,bs in data.get('bars',{}).items():rows.setdefault(t,[]).extend(bs)
                page=data.get('next_page_token')
                if not page:break
                if pages>=20:error='PAGE_LIMIT';break
            counts={t:len(v) for t,v in rows.items()};valid=all(all(math.isfinite(b[k]) and b[k]>=0 for k in ('o','h','l','c','v')) and b['h']>=max(b['o'],b['l'],b['c']) and b['l']<=min(b['o'],b['c']) for v in rows.values() for b in v)
            if not error and rows and valid:
                payload=json.dumps(rows,allow_nan=False).encode();(out/(start+'.json')).write_bytes(payload)
                result['samples'][start]={'status':'HISTORICAL_SIP_RAW_AVAILABLE','rows':counts,'sha256':hashlib.sha256(payload).hexdigest(),'pages':pages}
            else:result['samples'][start]={'status':error or 'INVALID_OR_EMPTY','rows':counts,'pages':pages}
        except (requests.RequestException,ValueError,KeyError,TypeError) as e:result['samples'][start]={'status':type(e).__name__}
    result['status']='HISTORICAL_SIP_SAMPLE_AVAILABLE' if any(r['status']=='HISTORICAL_SIP_RAW_AVAILABLE' for r in result['samples'].values()) else 'HISTORICAL_SIP_UNAVAILABLE'
result['disclaimer']='Sample only; full dated list and coverage, identity, corporate actions and overlapping price cross checks still required.'
(out/'manifest.json').write_text(json.dumps(result,indent=2));Path('research-alpaca-aggregate.json').write_text(json.dumps(result,indent=2));print('ALPACA_HISTORY_AGGREGATE',json.dumps(result),flush=True)
