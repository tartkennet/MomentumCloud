"""Download and validate publicly published Nasdaq monthly historical reports.
These are dated monthly evidence, not daily point-in-time profiles. Do not forward-fill
as if known before the publication date and do not infer missing data as zero.
No portfolio changes, no subscription, no raw content in logs.
"""
import argparse, concurrent.futures, hashlib, io, json, re
from pathlib import Path
import pandas as pd
import requests

MONTHS='January February March April May June July August September October November December'.split()
def fetch(row,root):
    m=re.search(r'('+'|'.join(MONTHS)+r') (\d{4})',row['title']);month=f'{m[2]}-{MONTHS.index(m[1])+1:02d}'
    venue='FIRST_NORTH' if 'first north' in row['title'].lower() else 'MAIN'
    result={'month':month,'published_date':row['date'],'venue':venue,'source':row['url']}
    try:
        r=requests.get(row['url'],timeout=(8,25));r.raise_for_status();blob=r.content
        if blob[:4]==b'PK\x03\x04':ext='xlsx'
        elif blob[:8]==b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1':ext='xls'
        else: return dict(result,status='NOT_EXCEL',http=r.status_code)
        book=pd.ExcelFile(io.BytesIO(blob),engine='openpyxl' if ext=='xlsx' else 'xlrd')
        sheets=[]
        for name in book.sheet_names:
            df=pd.read_excel(book,sheet_name=name,header=None,dtype=object)
            head=' '.join(str(v) for v in df.head(30).fillna('').to_numpy().ravel()).lower()
            vals=df.fillna('').astype(str)
            isinmask=vals.apply(lambda c:c.str.fullmatch(r'SE\d{10}')).any(axis=1)
            sweden=('stockholm' in name.lower() or 'stockholm' in head or 'sweden' in head or int(isinmask.sum())>10)
            fields=[x for x,p in {'market_cap':r'market\s*(cap|value)|mcap','close':r'clos(e|ing)|last paid','isin':r'isin','sector':r'sector|industry|icb','volume':r'volume|turnover','symbol':r'ticker|symbol|short name'}.items() if re.search(p,head)]
            if sweden:sheets.append({'sheet':name,'rows':int(df.shape[0]),'swedish_isin_rows':int(isinmask.sum()),'fields':fields})
        p=root/venue/(month+'.'+ext);p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(blob)
        return dict(result,status='VERIFIED_WORKBOOK',sha256=hashlib.sha256(blob).hexdigest(),sheet_count=len(book.sheet_names),sweden_sheets=sheets,bytes=len(blob))
    except requests.RequestException as e:return dict(result,status='HTTP_'+str(e.response.status_code) if e.response is not None else type(e).__name__)
    except Exception as e:return dict(result,status='PARSE_'+type(e).__name__)

def main(root):
    root=Path(root);root.mkdir(parents=True,exist_ok=True)
    rows=json.loads(Path('research_nasdaq_sources.json').read_text());
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool: results=list(pool.map(lambda row:fetch(row,root),rows))
    good=[r for r in results if r['status']=='VERIFIED_WORKBOOK']; meta={'status':'PARTIAL_MONTHLY_HISTORY_NOT_DAILY_PIT','attempted':len(rows),'verified':len(good),'market_cap_workbooks':sum(any('market_cap' in s['fields'] for s in r['sweden_sheets']) for r in good),'coverage':{v:sorted(r['month'] for r in good if r['venue']==v) for v in ('MAIN','FIRST_NORTH')},'files':results}
    (root/'source_manifest.json').write_text(json.dumps(results,indent=2));Path('research-nasdaq-aggregate.json').write_text(json.dumps(meta,indent=2));print('NASDAQ_MONTHLY_AGGREGATE',json.dumps(meta),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--out',required=True);a=p.parse_args();main(a.out)
