"""Bounded, read-only entitlement and historical-data rescue. No trading or main writes."""
import argparse, json, os, re, time
from pathlib import Path
from datetime import datetime
import requests
from momentum2_data import Massive, DataBlocked
from momentum_core_data import read_json, atomic_json

ESMA='https://registers.esma.europa.eu/solr/esma_registers_firds_files/select'
SEC='https://data.sec.gov/api/xbrl/companyfacts/CIK0000320193.json'
NASDAQ='https://indexes.nasdaqomx.com/Index/History/OMXSGI'

def esma(day):
    p={'q':'*','fq':f'publication_date:[{day}T00:00:00Z TO {day}T23:59:59Z]','wt':'json','rows':0}
    try:
        r=requests.get(ESMA,params=p,timeout=(8,25));r.raise_for_status(); d=r.json()['response']
        return {'status':r.status_code,'published_files':d['numFound']}
    except requests.RequestException as e:return {'status':e.response.status_code if e.response is not None else type(e).__name__}
    except (ValueError,KeyError):return {'status':'UNEXPECTED_RESPONSE'}

def sec():
    try:
        r=requests.get(SEC,headers={'User-Agent':'MomentumCloud personal research contact research@momentum-cloud.vercel.app','Accept-Encoding':'gzip, deflate'},timeout=(8,30));r.raise_for_status()
        facts=r.json()['facts']['dei']['EntityCommonStockSharesOutstanding']['units']['shares']
        asof='2022-01-03'; valid=[f for f in facts if f.get('filed','9999')<=asof and f.get('end','9999')<=asof and f.get('val',0)>0]
        v=max(valid,key=lambda f:(f['end'],f['filed'])) if valid else None
        return {'status':r.status_code,'point_in_time_share_fact_exists':bool(v),'as_of':asof,'filed':v['filed'] if v else None,'period_end':v['end'] if v else None,'historical_fact_count':len(valid),'scope':'AAPL sample, not market-wide; actual filing date enforced'}
    except requests.RequestException as e:return {'status':e.response.status_code if e.response is not None else type(e).__name__}
    except (ValueError,KeyError):return {'status':'UNEXPECTED_RESPONSE'}

def nasdaq():
    try:
        r=requests.get(NASDAQ,timeout=(8,25));r.raise_for_status()
        return {'status':r.status_code,'index_name_present':'OMXSGI' in r.text,'historical_series_verified':False,'reason':'page is not a verified dated numerical series'}
    except requests.RequestException as e:return {'status':e.response.status_code if e.response is not None else type(e).__name__}

def main(root,out):
    root=Path(root);out=Path(out);out.mkdir(parents=True,exist_ok=True)
    results={'scope':'research only; no production mutation','run_at':datetime.now().astimezone().isoformat(),'source_probes':{},'rescue':{}}
    results['source_probes']['ESMA_2021_12_04']=esma('2021-12-04')
    results['source_probes']['ESMA_2022_01_08']=esma('2022-01-08')
    results['source_probes']['ESMA_2026_12_05']=esma('2026-12-05')
    results['source_probes']['SEC_AAPL']=sec()
    results['source_probes']['Nasdaq_OMXSGI']=nasdaq()
    client=Massive();source=results['source_probes']; rescue=results['rescue']
    try:
        v=client.get('/v2/aggs/grouped/locale/us/market/stocks/2022-01-03',{'adjusted':'false','include_otc':'false'})
        source['MASSIVE_OLD_RAW']={'status':'AVAILABLE','rows':len(v.get('results',[]))}
    except DataBlocked as e:source['MASSIVE_OLD_RAW']={'status':str(e)}
    # Use dated reference records, no market cap from the vendor endpoint: provider uses period-end not filing dates.
    raw=sorted(p.name[:10] for p in (root/'raw-v1').glob('*.json.gz'))
    refs=set(p.name[:10] for p in (root/'universe-v1').glob('*.json.gz'))
    missing=[d for d in raw if d not in refs]
    rescue['prior_raw_days']=len(raw);rescue['prior_reference_days']=len(refs);rescue['missing_reference_days']=len(missing)
    # Recover one full historical daily universe as a genuine checkpoint, not a sampled list.
    day=next((d for d in missing if d>='2024-01-01'),None)
    if day:
        try:
            records=client.pages('/v3/reference/tickers',{'market':'stocks','type':'CS','active':'true','date':day,'limit':1000,'sort':'ticker','order':'asc'})
            if len(records)<1000 or len({r.get('ticker') for r in records})!=len(records):raise DataBlocked('INCOMPLETE_OR_DUPLICATED_REFERENCE')
            p=out/'universe-v1'/(day+'.json.gz');atomic_json(p,{'date':day,'basis':'PIT_REFERENCE_V1','records':records})
            rescue['recovered_day']=day;rescue['recovered_records']=len(records);rescue['recovered_eligible_exchange_records']=sum(r.get('primary_exchange') in ('XNYS','XNAS','XASE') for r in records);rescue['reference_days_after_recovery']=len(refs)+1
        except DataBlocked as e:rescue['reference_probe_status']=str(e)
    rescue['api_calls']=client.calls
    results['five_year_status']='DATA_BLOCKED'
    results['remaining']=['US five-year raw price depth and filed-date historical profiles','Swedish historical listing universe, delisted price and action history, dated share counts and sector mapping','Verified benchmark series']
    (out.parent/'research-data-rescue-aggregate.json').write_text(json.dumps(results,indent=2));print('DATA_RESCUE_AGGREGATE',json.dumps(results),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--cache',required=True);p.add_argument('--out',required=True);a=p.parse_args();main(a.cache,a.out)
