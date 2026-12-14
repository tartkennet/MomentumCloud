"""Research-only, bounded Swedish candidate price recovery.
Uses the authenticated free ROIC API below 5/min, exact ESMA ISINs,
and encrypted incremental checkpoints. No trades or production input flags.
"""
import os, json, hashlib, tempfile, subprocess, time
from pathlib import Path
from datetime import date,timedelta
from collections import Counter
from urllib.parse import quote
from research_roic_se import (Client, TARGET, ASSET, SHA, MARKETS, map_catalog,
    valid_bars, compare_yahoo, log)
from cache_momentum_inputs import transfer

def load_archive(tmp,name,sha,root='reference'):
    enc=tmp/name
    subprocess.run(['gh','release','download','momentum2-paper-inputs-v1','--pattern',name,'--output',str(enc)],capture_output=True,check=True,timeout=180)
    if hashlib.sha256(enc.read_bytes()).hexdigest()!=sha:raise ValueError('ARCHIVE_HASH_MISMATCH')
    dest=tmp/root;dest.mkdir();transfer('unseal',dest,enc);return dest

def extra_matches(rows,reference,strict):
    """Exact ISIN but unresolved vendor venue: retain separate evidence only."""
    by={}
    for x in rows:
        if x.get('trading_currency')=='SEK' and x.get('type')=='stock' and x.get('status')=='listed' and x.get('isin') and x.get('id') and x.get('symbol'):
            by.setdefault(x['isin'],[]).append(x)
    result={}
    for r in reference:
        k=(r['isin'],r['mic'])
        if r.get('currency')=='SEK' and k not in strict and len(by.get(k[0],[]))==1:
            result[k]=by[k[0]][0]
    return result

def checkpoint(folder,tmp,summary,part):
    (folder/'manifest.json').write_text(json.dumps(summary,sort_keys=True,allow_nan=False))
    filename=f"roic_se_raw_{TARGET}_{os.environ['GITHUB_RUN_ID']}_{os.environ.get('GITHUB_RUN_ATTEMPT','1')}_{part:03}.sealed"
    sealed=tmp/filename;transfer('seal',folder,sealed)
    subprocess.run(['gh','release','upload','momentum2-paper-inputs-v1',str(sealed)],capture_output=True,check=True,timeout=180)
    log(status='PRIVATE_CHECKPOINT',asset=filename,sha256=hashlib.sha256(sealed.read_bytes()).hexdigest(),**summary)
    sealed.unlink()

def main():
    key=os.environ.get('ROIC_API_KEY','')
    if not key:log(status='KEY_NOT_CONFIGURED');return
    import exchange_calendars as xcals
    cal=xcals.get_calendar('XSTO')
    begin=str(date.fromisoformat(TARGET)-timedelta(days=550))
    sessions={str(x.date()) for x in cal.sessions_in_range(begin,TARGET)}
    with tempfile.TemporaryDirectory() as t:
        tmp=Path(t);reference=load_archive(tmp,ASSET,SHA);ref=json.loads((reference/'reference.json').read_text())
        c=Client(key)
        # One paginated catalogue request, same shared rate limit for all calls.
        code,p=c.get('tickers',listing_country_code='SE',type='stock',status='listed',limit=2000)
        if code!=200:log(status='CATALOG_HTTP_BLOCKED',http=code);return
        rows=p.get('data',[])
        for _ in range(4):
            nxt=p.get('next_page_url')
            if not nxt:break
            code,p=c.get(nxt)
            if code!=200:log(status='CATALOG_PAGE_BLOCKED',http=code);return
            rows+=p.get('data',[])
        if p.get('next_page_url'):log(status='CATALOG_PAGE_LIMIT');return
        strict,counts=map_catalog(rows,ref);extra=extra_matches(rows,ref,strict)
        todo=[(k,x,'EXACT_ISIN_MIC') for k,x in sorted(strict.items())]+[(k,x,'EXACT_ISIN_VENUE_UNRESOLVED') for k,x in sorted(extra.items())]
        log(status='COLLECTION_STARTED',target=TARGET,reference=len(ref),strict_matches=len(strict),venue_unresolved_limited=len(extra),catalog_rows=len(rows),identity=counts)
        if not todo:return
        # Retrieve the market-wide published split feed within the same free
        # rate limiter. The documented maximum page size here is 500, not 1000.
        split_code,split_page=c.get('stock-splits',**{'date.gte':begin,'date.lte':TARGET,'limit':500,'order':'asc'})
        split_rows=[];split_scanned=0;split_complete=False;wanted={x['symbol'] for _,x,_ in todo}
        for _ in range(40):
            if split_code!=200:break
            page_rows=split_page.get('data',[])
            if not isinstance(page_rows,list):break
            split_scanned+=len(page_rows)
            split_rows.extend(x for x in page_rows if x.get('symbol') in wanted)
            nxt=split_page.get('next_page_url')
            if not nxt:split_complete=True;break
            split_code,split_page=c.get(nxt)
        log(status='SPLIT_SOURCE_AUDIT',http=split_code,marketwide_rows_scanned=split_scanned,matched_ticker_events=len(split_rows),pagination_complete=split_complete)
        totals=Counter();part=0;fail_streak=0
        for offset in range(0,len(todo),50):
            part+=1;folder=tmp/f'chunk-{part:03}';folder.mkdir();audit=[];local=Counter()
            if part==1:
                (folder/'catalog.json').write_text(json.dumps(rows))
                (folder/'source_splits.json').write_text(json.dumps(dict(data=split_rows,marketwide_rows_scanned=split_scanned,pagination_complete=split_complete,http=split_code)))

            for k,x,identity in todo[offset:offset+50]:
                identifier=quote(x['id'],safe='')
                code,raw=c.get('stock-prices/'+identifier,**{'date.gte':begin,'date.lte':TARGET,'adjustment':'none','order':'asc','limit':1000})
                totals['attempted']+=1;local['attempted']+=1
                result={'isin':k[0],'mic':k[1],'source_mic':x.get('mic'),'id':x['id'],'identity':identity,'http':code}
                if code!=200:
                    result['reason']='HTTP_FAILURE'
                    totals[f'http_{code}']+=1;local[f'http_{code}']+=1
                    if code in (401,402,403,429,None):fail_streak+=1
                    else:fail_streak=0
                else:
                    fail_streak=0
                    bars,reason=valid_bars(raw,x['symbol'],TARGET,sessions)
                    result.update(reason=reason,rows=len(bars),first=min(bars,default=None),last=max(bars,default=None))
                    (folder/(k[0]+'_'+k[1]+'.json')).write_text(json.dumps(raw))
                    if bars:
                        span={d for d in sessions if min(bars)<=d<=TARGET}
                        result['gaps']=len(span-set(bars))
                        result['comparison']=compare_yahoo(bars,reference/(k[0]+'.csv'))
                        totals['valid_source_series']+=1;local['valid_source_series']+=1
                        totals['bar_rows']+=len(bars);local['bar_rows']+=len(bars)
                        if TARGET in bars:
                            totals['target_date_present']+=1;local['target_date_present']+=1
                        if result['gaps']==0 and len(bars)>=280 and identity=='EXACT_ISIN_MIC':
                            totals['strict_280_complete_candidate']+=1;local['strict_280_complete_candidate']+=1
                        for field in ('compared','close_match','ohlc_match','volume_match'):
                            val=result['comparison'].get(field,0)
                            totals[field]+=val;local[field]+=val
                    else:
                        totals[reason]+=1;local[reason]+=1
                audit.append(result)
                if fail_streak>=3:break
            (folder/'audit.json').write_text(json.dumps(audit))
            summary=dict(target=TARGET,part=part,source='ROIC_FREE_RAW_CANDIDATE',activity='RESEARCH_ONLY',reference=len(ref),strict_matches=len(strict),extra_issuer_venue_unresolved=len(extra),planned=len(todo),chunk=dict(local),cumulative=dict(totals),requests=c.requests,full_panel_verified=False)
            checkpoint(folder,tmp,summary,part)
            if fail_streak>=3:log(status='SOURCE_BLOCK_STOP',consecutive=fail_streak,cumulative=dict(totals));return
        log(status='RAW_COLLECTION_COMPLETE_NOT_STRATEGY_CERTIFIED',target=TARGET,planned=len(todo),cumulative=dict(totals),requests=c.requests,full_panel_verified=False)
if __name__=='__main__':main()
