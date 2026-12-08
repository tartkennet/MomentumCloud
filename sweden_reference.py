"""Recover dated instrument-reference snapshots from public ESMA files.
Snapshots certify only the reported listing/identity data, not daily trading or market caps.
"""
import argparse, concurrent.futures, gzip, hashlib, json, os, re, tempfile, zipfile
from pathlib import Path
import xml.etree.ElementTree as ET
from urllib.parse import urlparse
import requests
API='https://registers.esma.europa.eu/solr/esma_registers_firds_files/select'
DAYS=['2021-12-04','2022-01-08','2023-01-07','2024-01-06','2025-01-04','2026-01-03','2026-12-05']
VENUES={'XSTO','SSME','FNSE'}
MAX_BYTES=128*1024*1024

def name(e):return e.tag.rsplit('}',1)[-1]
def child(e,n):return next((c for c in e if name(c)==n),None)
def val(e,n):
    if e is None:return None
    c=child(e,n);return c.text if c is not None else None

def records(file):
    with zipfile.ZipFile(file) as z:
        for member in z.infolist():
            if not member.filename.lower().endswith('.xml'):continue
            if member.file_size>2*1024**3:raise ValueError('XML_TOO_LARGE')
            with z.open(member) as f:
                for _,e in ET.iterparse(f,events=('end',)):
                    if name(e) not in ('RefData','FinInstrm','FinInstrmRefData'):continue
                    general=child(e,'FinInstrmGnlAttrbts'); venue=child(e,'TradgVnRltdAttrbts')
                    if general is None or venue is None:continue
                    mic=val(venue,'Id');cfi=val(general,'ClssfctnTp') or ''
                    if mic in VENUES and cfi.startswith('ES'):
                        yield {'isin':val(general,'Id'),'name':val(general,'FullNm'),'short_name':val(general,'ShrtNm'),'cfi':cfi,'currency':val(general,'NtnlCcy'),'issuer_lei':val(e,'Issr'),'mic':mic,'first_trade':val(venue,'FrstTradDt'),'termination':val(venue,'TermntnDt')}
                    e.clear()

def day_snapshot(day,out):
    result={'published_date':day}
    try:
        q={'q':'*','fq':f'publication_date:[{day}T00:00:00Z TO {day}T23:59:59Z]','wt':'json','rows':1000}
        r=requests.get(API,params=q,timeout=(8,30));r.raise_for_status();body=r.json()['response'];docs=body['docs']
        files=[x for x in docs if re.match(r'^FULL?INS_E_',x.get('file_name',''),re.I)]
        result.update(published_file_count=body['numFound'],equity_parts=len(files))
        if not files:return dict(result,status='NO_EQUITY_FULL_FILES',file_types=sorted({x.get('file_type','') for x in docs}))
        if body['numFound']!=len(docs) or len(files)>12:return dict(result,status='INCOMPLETE_OR_TOO_MANY_PARTS')
        found={};hashes={}
        for x in files:
            link=x['download_link'];u=urlparse(link)
            if u.hostname not in ('firds.esma.europa.eu','registers.esma.europa.eu'):return dict(result,status='UNEXPECTED_DOWNLOAD_HOST')
            if u.scheme=='http':link='https://'+link[len('http://'):]
            with tempfile.TemporaryFile() as f:
                h=hashlib.sha256();size=0
                with requests.get(link,stream=True,timeout=(8,60)) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(1024*1024):
                        size+=len(chunk)
                        if size>MAX_BYTES:raise ValueError('COMPRESSED_FILE_TOO_LARGE')
                        f.write(chunk);h.update(chunk)
                f.seek(0);hashes[x['file_name']]=h.hexdigest()
                for row in records(f):
                    if row['isin']:found[(row['isin'],row['mic'])]=row
        if len(found)<100:return dict(result,status='INSUFFICIENT_PARSED_SWEDISH_ORDINARY_SHARES',parsed=len(found),hashes=hashes)
        rows=list(found.values());p=out/(day+'.json.gz')
        with gzip.open(p,'wt') as f:json.dump({'source':'ESMA FIRDS full equity reference snapshot','published_date':day,'file_hashes':hashes,'records':rows},f)
        return dict(result,status='VERIFIED_DATED_REFERENCE_SNAPSHOT',ordinary_share_records=len(rows),by_mic={m:sum(x['mic']==m for x in rows) for m in VENUES},issuer_lei_available=sum(bool(x['issuer_lei']) for x in rows),first_trade_available=sum(bool(x['first_trade']) for x in rows),hashes=hashes)
    except requests.RequestException as e:return dict(result,status='HTTP_'+str(e.response.status_code) if e.response is not None else type(e).__name__)
    except (ValueError, KeyError, ET.ParseError, zipfile.BadZipFile) as e:return dict(result,status=type(e).__name__,reason=str(e)[:120])

def main(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:result=list(p.map(lambda d:day_snapshot(d,root),DAYS))
    good=[x for x in result if x['status']=='VERIFIED_DATED_REFERENCE_SNAPSHOT']; summary={'status':'PARTIAL_REFERENCE_ONLY','snapshots':len(good),'attempts':result}
    (root/'source_manifest.json').write_text(json.dumps(summary,indent=2));Path('research-esma-aggregate.json').write_text(json.dumps(summary,indent=2));print('ESMA_REFERENCE_AGGREGATE',json.dumps(summary),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args();main(a.out)

def delta_day(day,base):
    """Apply published dated equity deltas only when every file part is present.
    Retain prior snapshot as unverified on any unknown schema or transport failure."""
    result=dict(published_date=day)
    try:
        q={'q':'*','fq':f'publication_date:[{day}T00:00:00Z TO {day}T23:59:59Z]','wt':'json','rows':1000}
        r=requests.get(API,params=q,timeout=(8,30));r.raise_for_status();body=r.json()['response']
        docs=body['docs'];files=[x for x in docs if re.match(r'^DLTINS_(?:E_)?[0-9]{8}_',x.get('file_name',''),re.I)]
        result['parts']=len(files)
        if len(docs)!=body['numFound'] or not files:return dict(result,status='DELTA_NOT_VERIFIED')
        names=[re.search(r'_(\d+)of(\d+)\.zip$',x['file_name'],re.I) for x in files]
        if not all(names) or {int(n[1]) for n in names}!=set(range(1,int(names[0][2])+1)) or any(n[2]!=names[0][2] for n in names):
            return dict(result,status='DELTA_PARTS_INCOMPLETE')
        proposed=dict(base);counts={};unknown=0
        def descend(e,n):return next((c for c in e.iter() if name(c)==n),None)
        for obj in files:
            link=obj['download_link'];u=urlparse(link)
            if u.hostname not in ('firds.esma.europa.eu','registers.esma.europa.eu'):raise ValueError('UNEXPECTED_DOWNLOAD_HOST')
            if u.scheme=='http':link='https://'+link[len('http://'):]
            with tempfile.TemporaryFile() as f:
                size=0
                with requests.get(link,stream=True,timeout=(8,60)) as response:
                    response.raise_for_status()
                    for chunk in response.iter_content(1024*1024):
                        size+=len(chunk)
                        if size>MAX_BYTES:raise ValueError('COMPRESSED_FILE_TOO_LARGE')
                        f.write(chunk)
                f.seek(0)
                with zipfile.ZipFile(f) as z:
                    for m in z.infolist():
                        if not m.filename.lower().endswith('.xml'):continue
                        if m.file_size>2*1024**3:raise ValueError('XML_TOO_LARGE')
                        with z.open(m) as xml:
                            for _,e in ET.iterparse(xml,events=('end',)):
                                typ=name(e)
                                if typ not in ('NewRcrd','ModfdRcrd','TermntdRcrd','CancRcrd'):continue
                                general=descend(e,'FinInstrmGnlAttrbts'); venue=descend(e,'TradgVnRltdAttrbts')
                                isin=val(general,'Id') or val(e,'Id') or val(e,'ISIN')
                                mic=val(venue,'Id') or val(e,'MIC') or val(e,'TradgVn')
                                if not isin or not mic:
                                    unknown+=1;e.clear();continue
                                if mic not in VENUES:e.clear();continue
                                key=(isin,mic);cfi=val(general,'ClssfctnTp') or ''
                                counts[typ]=counts.get(typ,0)+1
                                if typ=='CancRcrd':proposed.pop(key,None)
                                elif typ=='TermntdRcrd':
                                    end=val(venue,'TermntnDt')
                                    if end and end[:10]>day:
                                        if key in proposed:proposed[key]=dict(proposed[key],termination=end)
                                    else:proposed.pop(key,None)
                                elif cfi.startswith('ES'):
                                    proposed[key]={'isin':isin,'mic':mic,'name':val(general,'FullNm'),'short_name':val(general,'ShrtNm'),'cfi':cfi,
                                        'currency':val(general,'NtnlCcy'),'issuer_lei':val(e,'Issr') or (descend(e,'Issr').text if descend(e,'Issr') is not None else None),'first_trade':val(venue,'FrstTradDt'),'termination':val(venue,'TermntnDt')}
                                elif not cfi:unknown+=1
                                else:proposed.pop(key,None)
                                e.clear()
        if unknown:return dict(result,status='DELTA_SCHEMA_UNRESOLVED',unknown_records=unknown,changes=counts)
        base.clear();base.update(proposed)
        return dict(result,status='VERIFIED_DATED_DELTA',changes=counts,records=len(base))
    except Exception as e:return dict(result,status=type(e).__name__)
