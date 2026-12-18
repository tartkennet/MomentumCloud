"""Resolve two comparable year-end debt amounts from an exact SEC 10-K attachment.

This is a research-only converter. It never fetches remotely, ranks, or simulates.
The caller must separately obtain original accession/time from SEC submissions and
preserve independently reviewed presentation and lease-scope evidence.
"""
from collections import defaultdict
import datetime as dt
from decimal import Decimal, InvalidOperation
import hashlib
import io
from html.parser import HTMLParser
import re
from urllib.parse import urlparse
import xml.etree.ElementTree as ET
from zoneinfo import ZoneInfo

X = '{http://www.xbrl.org/2003/instance}'
XSI = '{http://www.w3.org/2001/XMLSchema-instance}'
D = ('http://xbrl.sec.gov/dei/', 'https://xbrl.sec.gov/dei/')
G = ('http://fasb.org/us-gaap/', 'https://fasb.org/us-gaap/')
USD = 'http://www.xbrl.org/2003/iso4217'
NY = ZoneInfo('America/New_York')
INCLUSIVE = {'DebtAndFinanceLeaseObligations','DebtAndCapitalLeaseObligations'}
LEASE_NAMES = {'FinanceLeaseLiability','FinanceLeaseLiabilityCurrent','FinanceLeaseLiabilityNoncurrent',
               'CapitalLeaseObligations','CapitalLeaseObligationsCurrent','CapitalLeaseObligationsNoncurrent'}
BLOCKED_DEBT_KINDS = ('OperatingLease','FutureMinimum','Undiscounted','FairValue','DebtIssuance',
                      'Unamortized','Maturities','InterestPayable','Unused')
SAFE_FILE = r'[A-Za-z0-9][A-Za-z0-9_.-]*_htm\.xml'
HASH = re.compile(r'[a-f0-9]{64}')
ACC = re.compile(r'\d{10}-\d{2}-\d{6}')
DATE = re.compile(r'\d{4}-\d{2}-\d{2}')
NS_SCHEME = {'http://www.sec.gov/CIK','https://www.sec.gov/CIK'}

class Unresolved(ValueError):
    """Missing or conflicting evidence must never imply zero or an exclusion."""

def day(t):
    if not isinstance(t,str) or not DATE.fullmatch(t): raise Unresolved('BAD_DATE')
    try:return dt.date.fromisoformat(t)
    except ValueError as exc:raise Unresolved('BAD_DATE') from exc

def observed_time(t):
    try:x=dt.datetime.fromisoformat(t)
    except (ValueError,TypeError) as exc:raise Unresolved('BAD_ACCEPTANCE_TIME') from exc
    if x.tzinfo is None:raise Unresolved('BAD_ACCEPTANCE_TIME')
    return x

def expanded(q):
    if not isinstance(q,str) or not q.startswith('{') or '}' not in q:raise Unresolved('BAD_CONCEPT')
    return q[1:].rsplit('}',1)

def secure_parse(raw):
    if not isinstance(raw,bytes) or not 1<=len(raw)<=30_000_000:raise Unresolved('XML_SIZE')
    # SEC extracted instances are UTF-8. Reject alternative encodings, DTD and entities before parsing.
    try:s=raw.decode('utf-8-sig')
    except UnicodeError as exc:raise Unresolved('UNEXPECTED_XML_ENCODING') from exc
    if '\x00' in s or re.search(r'<!\s*(DOCTYPE|ENTITY)',s,re.I):raise Unresolved('UNSAFE_XML')
    names={}
    try:
        for _,(p,u) in ET.iterparse(io.BytesIO(raw),events=('start-ns',)):
            if p in names and names[p]!=u:raise Unresolved('AMBIGUOUS_NAMESPACE')
            names[p]=u
        tree=ET.fromstring(raw)
    except ET.ParseError as exc:raise Unresolved('XML_PARSE') from exc
    if tree.tag!=X+'xbrl':raise Unresolved('NOT_EXTRACTED_INSTANCE')
    return tree,names


class RenderedTables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables=[];self.stack=[]
    def handle_starttag(self,t,a):
        if t=='table':self.stack.append(([],None,None))
        if not self.stack:return
        out,row,cell=self.stack[-1]
        if t=='tr':self.stack[-1]=(out,[],None)
        elif t in ('td','th') and row is not None:self.stack[-1]=(out,row,[])
    def handle_data(self,d):
        if self.stack and self.stack[-1][2] is not None:self.stack[-1][2].append(d)
    def handle_endtag(self,t):
        if not self.stack:return
        out,row,cell=self.stack[-1]
        if t in ('td','th') and row is not None and cell is not None:
            row.append(' '.join(''.join(cell).split()));self.stack[-1]=(out,row,None)
        elif t=='tr' and row is not None:
            out.append(row);self.stack[-1]=(out,None,None)
        elif t=='table':self.tables.append(self.stack.pop()[0])

class Statement:
    def __init__(self,raw,receipt,signal_day):
        if not isinstance(receipt,dict):raise Unresolved('RECEIPT')
        self.period=day(receipt.get('period_end'));self.prior=day(receipt.get('prior_end'))
        signed=day(receipt.get('filed_day')); signal=day(signal_day)
        accepted=observed_time(receipt.get('accepted_at')).astimezone(NY)
        if not 330 <= (self.period-self.prior).days <=400:raise Unresolved('INCOMPARABLE_PERIODS')
        if not self.period <= accepted.date() <= signed < signal or (signal-self.period).days>540:
            raise Unresolved('LATE_OR_STALE_REPORT')
        self.cik=receipt.get('cik','');self.accession=receipt.get('accession','')
        if not isinstance(self.cik,str) or not re.fullmatch(r'\d{10}',self.cik) or self.cik=='0000000000':
            raise Unresolved('CIK')
        if not isinstance(self.accession,str) or not ACC.fullmatch(self.accession) or receipt.get('form')!='10-K':
            raise Unresolved('NOT_ORIGINAL_10K')
        self.path=f'/Archives/edgar/data/{int(self.cik)}/{self.accession.replace("-","")}/'
        p=urlparse(receipt.get('instance_url',''))
        file=p.path.removeprefix(self.path) if p.path.startswith(self.path) else ''
        if p.scheme!='https' or p.netloc!='www.sec.gov' or p.query or p.fragment or not re.fullmatch(SAFE_FILE,file):
            raise Unresolved('NOT_SAME_ACCESSION_ATTACHMENT')
        digest=receipt.get('instance_sha256','')
        if not isinstance(digest,str) or not HASH.fullmatch(digest) or hashlib.sha256(raw).hexdigest()!=digest:
            raise Unresolved('ATTACHMENT_HASH_MISMATCH')
        self.digest=digest
        self.instance_url=receipt['instance_url']
        tree,names=secure_parse(raw)
        contexts={}; units={}; dei=defaultdict(set)
        for node in tree:
            if node.tag==X+'context':
                cid=node.get('id')
                if not cid or cid in contexts:raise Unresolved('DUPLICATE_CONTEXT_ID')
                if any(n.tag.rsplit('}',1)[-1] in ('segment','scenario','explicitMember','typedMember') for n in node.iter()):
                    contexts[cid]=None;continue
                entity=node.find(f'{X}entity/{X}identifier')
                if entity is None or entity.get('scheme') not in NS_SCHEME or not re.fullmatch(r'\d{1,10}',entity.text or '') or int(entity.text)!=int(self.cik):
                    contexts[cid]=None;continue
                instant=node.findtext(f'{X}period/{X}instant')
                contexts[cid]=instant or ''  # valid entity context; duration is not a balance
            elif node.tag==X+'unit':
                uid=node.get('id')
                if not uid or uid in units:raise Unresolved('DUPLICATE_UNIT_ID')
                m=node.findall(X+'measure')
                text=m[0].text or '' if len(m)==1 else ''
                ns,local=text.split(':',1) if ':' in text else ('',text)
                units[uid]=len(list(node))==1 and names.get(ns)==USD and local=='USD'
        self.facts=defaultdict(set)
        allowed_periods={self.period.isoformat(),self.prior.isoformat()}
        for n in tree:
            cid=n.get('contextRef')
            if cid not in contexts or contexts[cid] is None:continue
            ns,concept=expanded(n.tag)
            if ns.startswith(D) and concept in {'EntityCentralIndexKey','DocumentType','DocumentPeriodEndDate','AmendmentFlag'}:
                dei[concept].add((n.text or '').strip())
            instant=contexts[cid]
            if instant not in allowed_periods or not units.get(n.get('unitRef')) or n.get(XSI+'nil') in ('true','1'):
                continue
            if len(n):continue
            try:value=Decimal(n.text or '')
            except InvalidOperation:continue
            if value.is_finite():self.facts[(n.tag,instant)].add(value)
        if dei['DocumentType']!={'10-K'} or dei['DocumentPeriodEndDate']!={self.period.isoformat()} or dei['AmendmentFlag']!={'false'}:
            raise Unresolved('DOCUMENT_IDENTITY_OR_AMENDMENT')
        k=dei['EntityCentralIndexKey']
        if len(k)!=1 or not re.fullmatch(r'\d{1,10}',next(iter(k))) or int(next(iter(k)))!=int(self.cik):
            raise Unresolved('DOCUMENT_CIK_MISMATCH')
    def gaap(self, concepts, period):
        exact={}
        for tag,d in self.facts:
            ns,name=expanded(tag)
            if d==period and ns.startswith(G) and name in concepts:
                exact[tag]=self.single(tag,d)
        return exact
    def single(self,tag,period):
        vs=self.facts.get((tag,period),set())
        if len(vs)!=1:raise Unresolved('AMBIGUOUS_OR_MISSING_FACT:'+tag)
        v=next(iter(vs))
        if v<0 or v>Decimal('1000000000000000'):raise Unresolved('NEGATIVE_OR_IMPLAUSIBLE_DEBT')
        return v

    def explicit_zero(self,tag,period,plan,rendered_sources):
        if period!=self.prior.isoformat():
            raise Unresolved('ONLY_REVIEWED_COMPARATIVE_ZERO_SUPPORTED')
        candidates=[r for r in plan.get('explicit_zero_cells',[]) if r.get('tag')==tag and r.get('period')==period]
        if len(candidates)!=1:raise Unresolved('MISSING_OR_AMBIGUOUS_ZERO_CELL_EVIDENCE')
        proof=candidates[0]; url=proof.get('url',''); parsed=urlparse(url); raw=rendered_sources.get(url)
        fname=parsed.path.removeprefix(self.path) if parsed.path.startswith(self.path) else ''
        if parsed.scheme!='https' or parsed.netloc!='www.sec.gov' or parsed.query or parsed.fragment or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.htm',fname):
            raise Unresolved('ZERO_SOURCE_NOT_SAME_ACCESSION')
        sha=proof.get('sha256','')
        if not isinstance(raw,bytes) or not 1<=len(raw)<=30_000_000 or not isinstance(sha,str) or not HASH.fullmatch(sha) or hashlib.sha256(raw).hexdigest()!=sha:
            raise Unresolved('ZERO_SOURCE_HASH_MISMATCH')
        if proof.get('display_unit')!='USD' or (self.period.month,self.period.day)!=(self.prior.month,self.prior.day):
            raise Unresolved('ZERO_TABLE_UNIT_OR_PERIOD')
        label=proof.get('row_label')
        if not isinstance(label,str) or not label or len(label)>200:raise Unresolved('ZERO_ROW_LABEL')
        cross=self.single(tag,self.period.isoformat())
        if cross<=0:raise Unresolved('MISSING_NONZERO_COMPANION')
        pretty=self.period.strftime('%B')+' '+str(self.period.day)
        pretty=pretty.casefold()
        headers=[str(self.period.year),str(self.prior.year)]
        def clean_row(row):return [v for v in row if v not in ('',chr(36))]
        parser=RenderedTables()
        try:parser.feed(raw.decode('utf-8-sig'));parser.close()
        except (UnicodeError,ValueError) as e:raise Unresolved('ZERO_TABLE_PARSE') from e
        matched=[]
        for t in parser.tables:
            c=[clean_row(r) for r in t]
            for i,r in enumerate(c):
                if not r or r[0]!=label:continue
                previous=c[:i]
                if not any(z==headers for z in previous) or not any(pretty==v.rstrip(',').casefold() for z in previous for v in z):
                    continue
                matched.append(r)
        if len(matched)!=1 or len(matched[0])!=3:
            raise Unresolved('ZERO_ROW_NOT_UNIQUE_OR_WRONG_DATES')
        _,a,b=matched[0]
        if not re.fullmatch(r'\d+(?:,\d{3})*(?:\.\d+)?',a) or Decimal(a.replace(',',''))!=cross:
            raise Unresolved('ZERO_COMPANION_MISMATCH')
        if b not in {'—','–','-','0','0.0','0.00'}:
            raise Unresolved('NO_EXPLICIT_ZERO_CELL')
        return Decimal(0)

    def values(self,period,plan=None,rendered_sources=None):
        aggregate=self.gaap(INCLUSIVE,period)
        if aggregate and len(set(aggregate.values()))!=1:raise Unresolved('CONFLICTING_INCLUSIVE_TOTALS')
        if plan is None:
            if not aggregate:raise Unresolved('NO_EXPLICIT_INCLUSIVE_TOTAL')
            return next(iter(aggregate.values())),aggregate
        evidence=plan.get('reviewed_evidence',{})
        # At minimum bind the dated borrowing review and lease scope to a specific approved SEC original.
        for key in ('borrowing_reference','lease_reference'):
            p=urlparse(evidence.get(key,''))
            file=p.path.removeprefix(self.path) if p.path.startswith(self.path) else ''
            if p.scheme!='https' or p.netloc!='www.sec.gov' or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.htm',file):
                raise Unresolved('MISSING_ORIGINAL_SCOPE_REFERENCE')
        if evidence.get('carrying_value') is not True or evidence.get('borrowings_complete') is not True:
            raise Unresolved('BORROWING_SCOPE_NOT_REVIEWED')
        borrow=plan.get('borrowing_concepts')
        leases=plan.get('finance_lease_concepts',[])
        if not isinstance(borrow,list) or not borrow or not isinstance(leases,list):
            raise Unresolved('MISSING_COMPONENTS')
        tags=borrow+leases
        if len(set(tags))!=len(tags):raise Unresolved('DUPLICATE_COMPONENT')
        for tag in tags:
            _,name=expanded(tag)
            if any(w in name for w in BLOCKED_DEBT_KINDS) or name in INCLUSIVE:
                raise Unresolved('INVALID_COMPONENT_KIND')
        if evidence.get('aggregation')!='DISJOINT_COMPONENTS':raise Unresolved('OVERLAP_NOT_REVIEWED')
        financial=self.gaap(LEASE_NAMES,period)
        scope=evidence.get('finance_lease_scope')
        if scope=='ADD_SEPARATE_CARRYING_VALUE':
            mode=evidence.get('separate_leases_aggregation')
            if not leases or mode not in ('TOTAL','CURRENT_AND_NONCURRENT') or len(leases)!=(1 if mode=='TOTAL' else 2):
                raise Unresolved('LEASE_SPLIT_NOT_COMPLETE')
            names={expanded(tag)[1] for tag in leases}
            if mode=='TOTAL' and names&{'FinanceLeaseLiabilityCurrent','FinanceLeaseLiabilityNoncurrent',
                                       'CapitalLeaseObligationsCurrent','CapitalLeaseObligationsNoncurrent'}:
                raise Unresolved('LEASE_TOTAL_TYPE')
            if mode=='CURRENT_AND_NONCURRENT' and names&{'FinanceLeaseLiability','CapitalLeaseObligations'}:
                raise Unresolved('LEASE_OVERLAP')
        elif scope=='INCLUDED_IN_BORROWINGS':
            if leases:raise Unresolved('LEASE_DOUBLE_COUNT')
        elif scope=='EXPLICIT_NONE':
            if leases or any(financial.values()) or not evidence.get('explicit_absence_verified'):
                raise Unresolved('ZERO_LEASE_NOT_PROVEN')
        else:raise Unresolved('LEASE_SCOPE_UNRESOLVED')
        obs={}
        for tag in tags:
            if self.facts.get((tag,period)):
                obs[tag]=self.single(tag,period)
            elif any(zero.get('tag')==tag and zero.get('period')==period for zero in plan.get('explicit_zero_cells',[])):
                obs[tag]=self.explicit_zero(tag,period,plan,rendered_sources or {})
            else:
                obs[tag]=self.single(tag,period)
        total=sum(obs.values(),Decimal(0))
        if aggregate and next(iter(aggregate.values()))!=total:
            raise Unresolved('COMPONENTS_DISAGREE_WITH_INCLUSIVE_TOTAL')
        return total,obs
    def resolve(self,plan=None,rendered_sources=None):
        record={}
        for d in (self.period,self.prior):
            d=d.isoformat(); val,components=self.values(d,plan,rendered_sources)
            record[d]={'total_debt_usd':str(val),'facts_usd':{t:str(v) for t,v in components.items()}}
        return dict(accession=self.accession,cik=self.cik,attachment=self.instance_url,sha256=self.digest,years=record,
                    basis='REVIEWED_DISJOINT_COMPONENTS' if plan else 'EXPLICIT_US_GAAP_DEBT_INCLUDING_FINANCE_LEASE_TOTAL',
                    rendered_zero_proof=plan.get('explicit_zero_cells',[]) if plan else [])

