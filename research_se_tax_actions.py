"""Collect public issuer corporate-event disclosures, independently of market price vendor.
No guesses: only unique exact normalized issuer names are linked; text remains evidence,
not automatically executable split/dividend rows. No broker/journal writes.
"""
import hashlib,json,os,re,unicodedata,time,io,subprocess
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin,urlparse
from html.parser import HTMLParser
import pandas as pd
import requests
from cache_momentum_inputs import transfer
ROOT=Path(os.environ['RUNNER_TEMP']);OUT=ROOT/'se-tax-actions';OUT.mkdir(exist_ok=True)
START='https://www.skatteverket.se/aktiehistorik'
class Links(HTMLParser):
 def __init__(self):super().__init__();self.links=[];self.href=None;self.buf=[]
 def handle_starttag(self,tag,attrs):
  if tag=='a':self.href=dict(attrs).get('href');self.buf=[]
 def handle_data(self,data):
  if self.href:self.buf.append(data)
 def handle_endtag(self,tag):
  if tag=='a' and self.href:self.links.append((self.href,' '.join(''.join(self.buf).split())));self.href=None

def get(url):
 r=requests.get(url,timeout=(8,20));r.raise_for_status()
 if urlparse(r.url).hostname not in ('www.skatteverket.se','skatteverket.se'):raise ValueError('HOST_MISMATCH')
 return r

def links(url):
 r=get(url);p=Links();p.feed(r.text);return [(urljoin(r.url,h),t) for h,t in p.links if '/aktiehistorik/' in urljoin(r.url,h) and urlparse(urljoin(r.url,h)).hostname=='www.skatteverket.se']

def norm(s):
 s=unicodedata.normalize('NFKD',s.upper());s=''.join(c for c in s if not unicodedata.combining(c));s=re.sub(r'\b(PUBL|AKTIEBOLAGET|AKTIEBOLAG|AB|LTD|PLC|ASA|OYJ|SA|SE|INC)\b',' ',s);return ''.join(re.findall('[A-Z0-9]+',s))

def base(s):
 s=re.sub(r'\s+(?:SERIES?|CLASS|SERIE|AKTIE|SHARE|ORDINARY|COMMON|PREFERENCE)\b.*$','',s,flags=re.I)
 s=re.sub(r'\s+[ABCD]$','',s.strip(),flags=re.I);return norm(s)

def fetch(item):
 url,title=item;status={'url':url,'title':title};time.sleep(.12)
 try:
  r=get(url);payload=r.content;sha=hashlib.sha256(payload).hexdigest();tables=[]
  try:
   for t in pd.read_html(io.StringIO(r.text)):
    rows=[]
    for _,row in t.iterrows():
     values=[str(v) for v in row if pd.notna(v)]
     if values and any(re.search(r'\b202[0-6]\b',v) for v in values):rows.append(values)
    if rows:tables.extend(rows)
  except ValueError:pass
  key=hashlib.sha256(url.encode()).hexdigest()[:20]
  (OUT/(key+'.json')).write_text(json.dumps({'title':title,'source':r.url,'sha256':sha,'rows':tables},ensure_ascii=False))
  return dict(status,status='DATED_EVENT_TEXT' if tables else 'PAGE_WITHOUT_PARSED_RECENT_EVENT',rows=len(tables),hash=sha,key=key)
 except Exception as e:return dict(status,status=type(e).__name__)

def main():
 # Download prior verified exchange identity mapping, not today's unknown or future identifiers.
 d=ROOT/'action-identity';d.mkdir(exist_ok=True);p=ROOT/'action-identity.sealed'
 subprocess.run(['gh','release','download','momentum2-paper-inputs-v1','--pattern','sweden_identity_source_48137779748.sealed','--output',str(p)],check=True,timeout=120)
 transfer('unseal',d,p);mp=json.loads(next(d.rglob('mapping.json')).read_text());refs=mp['references']
 initial=links(START);sections={u for u,t in initial if re.fullmatch(r'[A-ZÅÄÖ0-9]\s*[–-]\s*[A-ZÅÄÖ0-9]',t,re.I)};alllinks=dict(initial)
 for section in sorted(sections):
  try:alllinks.update(links(section))
  except Exception as e:print('TAX_SECTION_FAILED',section,type(e).__name__,flush=True)
 # Company pages live one path below the alphabet index; don't read guide or section pages.
 companies={u:t for u,t in alllinks.items() if re.search(r'/aktiehistorik/[^/]+/[^/]+\.html$',urlparse(u).path) and t and len(t)<160}
 lookup=defaultdict(list)
 for u,t in companies.items():lookup[norm(t)].append((u,t))
 pairs={};byurl={}
 for isin,ref in refs.items():
  c=base(ref.get('name') or '')
  opts=lookup[c]
  if len(opts)==1:
   u,t=opts[0];pairs[isin]={'url':u,'name':t,'source_name':ref.get('name')};byurl[u]=t
 print('TAX_INDEX',len(sections),len(companies),'exact_name_matches',len(pairs),'unique_pages',len(byurl),flush=True)
 results=[]
 with ThreadPoolExecutor(max_workers=4) as ex:
  for i,result in enumerate(ex.map(fetch,sorted(byurl.items())),1):
   results.append(result)
   if i%50==0:print('TAX_PROGRESS',i,len(byurl),dict(Counter(x['status'] for x in results)),flush=True)
 report=dict(status='PUBLIC_ISSUER_EVENT_EVIDENCE_NOT_COMPLETE_ACTION_PANEL',sections=len(sections),index_companies=len(companies),reference_isins=len(refs),unique_name_matching_isins=len(pairs),pages_attempted=len(results),statuses=dict(Counter(r['status'] for r in results)),dated_text_rows=sum(r.get('rows',0) for r in results),limitations=['Unique normalized names are candidates for identity review, not ISIN proof.','Tax disclosures do not certify every ordinary dividend or actual payment date.','Free text is not an executable corporate action. No inference from absence of a parsed event.'])
 (OUT/'manifest.json').write_text(json.dumps({'summary':report,'matches':pairs,'results':results},ensure_ascii=False));print('TAX_AGGREGATE',json.dumps(report),flush=True)
 if not results:raise ValueError('NO_MATCHED_EVENT_PAGES')
 sealed=ROOT/('research_se_tax_actions_'+os.environ['GITHUB_RUN_ID']+'.sealed');transfer('seal',OUT,sealed)
 subprocess.run(['gh','release','upload','momentum2-paper-inputs-v1',str(sealed)],check=True,timeout=180);print('TAX_ARCHIVED',hashlib.sha256(sealed.read_bytes()).hexdigest(),flush=True)
if __name__=='__main__':main()
