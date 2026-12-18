import hashlib
import unittest
from roic_original_debt import Statement, Unresolved

G='http://fasb.org/us-gaap/2026'
E='http://example.test/20261031'
BASE='https://www.sec.gov/Archives/edgar/data/123456/000012345626000001/'
DAYS=('2026-10-31','2025-10-31')
URL=BASE+'report_htm.xml'
Q=lambda tag:'{'+G+'}'+tag
EXT=lambda tag:'{'+E+'}'+tag
def debt_xml(facts=(),amendment='false',date='2026-10-31',typ='10-K',cik='0000123456'):
    context=''
    for i,d in enumerate(DAYS):
        context+=f'<context id="p{i}"><entity><identifier scheme="http://www.sec.gov/CIK">0000123456</identifier></entity><period><instant>{d}</instant></period></context>'
    context+='<context id="segment"><entity><identifier scheme="http://www.sec.gov/CIK">0000123456</identifier><segment><xbrldi:explicitMember dimension="e:Axis">e:Member</xbrldi:explicitMember></segment></entity><period><instant>2026-10-31</instant></period></context>'
    facts=''.join(f'<{tag} contextRef="{cid}" unitRef="{unit}" decimals="-3">{v}</{tag}>' for tag,cid,unit,v in facts)
    return (f'<xbrl xmlns="http://www.xbrl.org/2003/instance" xmlns:us-gaap="{G}" xmlns:e="{E}" xmlns:dei="http://xbrl.sec.gov/dei/2026" xmlns:xbrldi="http://xbrl.org/2006/xbrldi" xmlns:iso4217="http://www.xbrl.org/2003/iso4217">{context}<unit id="usd"><measure>iso4217:USD</measure></unit><unit id="eur"><measure>iso4217:EUR</measure></unit><dei:EntityCentralIndexKey contextRef="p0">{cik}</dei:EntityCentralIndexKey><dei:DocumentType contextRef="p0">{typ}</dei:DocumentType><dei:DocumentPeriodEndDate contextRef="p0">{date}</dei:DocumentPeriodEndDate><dei:AmendmentFlag contextRef="p0">{amendment}</dei:AmendmentFlag>{facts}</xbrl>').encode()

def receipt(raw):
    return {'cik':'0000123456','accession':'0000123456-26-000001','form':'10-K',
            'filed_day':'2026-12-17','accepted_at':'2026-12-17T20:01:00+00:00','period_end':DAYS[0],
            'prior_end':DAYS[1],'instance_url':URL,'instance_sha256':hashlib.sha256(raw).hexdigest()}
def stmt(facts=(),**kwargs):
    raw=debt_xml(facts,**kwargs)
    return Statement(raw,receipt(raw),'2026-12-18')
def comp():
    return [('us-gaap:'+tag,f'p{i}','usd',v) for tag,vals in [
        ('LongTermDebtCurrent',(10,8)),('LongTermDebtNoncurrent',(70,65)),
        ('FinanceLeaseLiabilityCurrent',(3,3)),('FinanceLeaseLiabilityNoncurrent',(5,6)),
        ('OperatingLeaseLiabilityCurrent',(777,777)),
    ] for i,v in enumerate(vals)]+[('e:SubsidiaryRevolver',f'p{i}','usd',v) for i,v in enumerate((16,18))]
def plan():
    return {'borrowing_concepts':[Q('LongTermDebtCurrent'),Q('LongTermDebtNoncurrent'),EXT('SubsidiaryRevolver')],
            'finance_lease_concepts':[Q('FinanceLeaseLiabilityCurrent'),Q('FinanceLeaseLiabilityNoncurrent')],
            'reviewed_evidence':{'borrowing_reference':BASE+'report.htm#debt','lease_reference':BASE+'report.htm#leases',
            'carrying_value':True,'borrowings_complete':True,'aggregation':'DISJOINT_COMPONENTS',
            'finance_lease_scope':'ADD_SEPARATE_CARRYING_VALUE','separate_leases_aggregation':'CURRENT_AND_NONCURRENT'}}
class TestEvidence(unittest.TestCase):
    def test_exact_consolidated_usd_ignores_segment_and_eur(self):
        tag='us-gaap:DebtAndFinanceLeaseObligations'
        r=stmt([(tag,'p0','usd',100),(tag,'p0','usd',100),(tag,'p1','usd',90),(tag,'p0','eur',4),(tag,'segment','usd',300)]).resolve()
        self.assertEqual([r['years'][d]['total_debt_usd'] for d in DAYS],['100','90'])
    def test_conflicting_duplicates_fail_closed(self):
        tag='us-gaap:DebtAndFinanceLeaseObligations'
        with self.assertRaisesRegex(Unresolved,'AMBIGUOUS_OR_MISSING_FACT'):
            stmt([(tag,'p0','usd',100),(tag,'p0','usd',101),(tag,'p1','usd',90)]).resolve()
    def test_original_attachment_identity_and_digest(self):
        raw=debt_xml()
        for key,val,err in [('instance_sha256','0'*64,'HASH'),('instance_url',BASE.replace('000012345626000001','000012345626000002')+'report_htm.xml','SAME_ACCESSION'),('accepted_at','2026-12-17T20:01:00','ACCEPTANCE')]:
            rec=receipt(raw);rec[key]=val
            with self.assertRaisesRegex(Unresolved,err):Statement(raw,rec,'2026-12-18')
        with self.assertRaisesRegex(Unresolved,'AMENDMENT'):stmt(amendment='true')
        with self.assertRaisesRegex(Unresolved,'LATE'):Statement(raw,receipt(raw),'2026-12-17')
    def test_separate_current_noncurrent_and_subsidiary_revolver_once(self):
        r=stmt(comp()).resolve(plan())
        self.assertEqual([r['years'][d]['total_debt_usd'] for d in DAYS],['104','100'])
        self.assertNotIn(Q('OperatingLeaseLiabilityCurrent'),r['years'][DAYS[0]]['facts_usd'])
    def test_missing_lease_cannot_be_zero_or_duplicate(self):
        p=plan(); del p['reviewed_evidence']['finance_lease_scope']
        with self.assertRaisesRegex(Unresolved,'LEASE_SCOPE'):stmt(comp()).resolve(p)
        p=plan();p['reviewed_evidence']['finance_lease_scope']='INCLUDED_IN_BORROWINGS'
        with self.assertRaisesRegex(Unresolved,'DOUBLE_COUNT'):stmt(comp()).resolve(p)
        p=plan();p['borrowing_concepts']+=[p['finance_lease_concepts'][0]]
        with self.assertRaisesRegex(Unresolved,'DUPLICATE_COMPONENT'):stmt(comp()).resolve(p)
        p=plan(); WithUnknown=[x for x in comp() if not (x[0]=='us-gaap:FinanceLeaseLiabilityNoncurrent' and x[1]=='p1')]
        with self.assertRaisesRegex(Unresolved,'AMBIGUOUS_OR_MISSING'):stmt(WithUnknown).resolve(p)
    def test_reported_inclusive_total_must_match_reviewed_sum(self):
        with self.assertRaisesRegex(Unresolved,'DISAGREE'):
            stmt(comp()+[('us-gaap:DebtAndFinanceLeaseObligations','p0','usd',105)]).resolve(plan())
    def test_component_check_point_in_time_and_operating_lease(self):
        p=plan();p['borrowing_concepts']+=[Q('OperatingLeaseLiabilityCurrent')]
        with self.assertRaisesRegex(Unresolved,'INVALID_COMPONENT'):stmt(comp()).resolve(p)
        p=plan();p['reviewed_evidence']['lease_reference']='https://www.sec.gov/archives/another/accession.htm'
        with self.assertRaisesRegex(Unresolved,'MISSING_ORIGINAL_SCOPE'):stmt(comp()).resolve(p)
    def test_comparative_nil_requires_hashed_same_accession_explicit_cell(self):
        missing=[x for x in comp() if not (x[0]=='us-gaap:LongTermDebtNoncurrent' and x[1]=='p1')]
        p=plan()
        url=BASE+'exhibit.htm'
        html='<table><tr><td>October 31,</td></tr><tr><td>2026</td><td>2025</td></tr><tr><td>Noncurrent term debt</td><td>70</td><td>—</td></tr></table>'.encode()
        z={'tag':Q('LongTermDebtNoncurrent'),'period':DAYS[1],'url':url,'sha256':hashlib.sha256(html).hexdigest(),
           'display_unit':'USD','row_label':'Noncurrent term debt'}
        p['explicit_zero_cells']=[z]
        out=stmt(missing).resolve(p,{url:html})
        self.assertEqual(out['years'][DAYS[1]]['total_debt_usd'],'35')
        self.assertEqual(out['years'][DAYS[1]]['facts_usd'][Q('LongTermDebtNoncurrent')],'0')
        with self.assertRaisesRegex(Unresolved,'ZERO_SOURCE_HASH_MISMATCH'):stmt(missing).resolve(p,{url:b'no'})
        wrong=html.replace(b'70',b'71')
        p['explicit_zero_cells']=[{**z,'sha256':hashlib.sha256(wrong).hexdigest()}]
        with self.assertRaisesRegex(Unresolved,'ZERO_COMPANION_MISMATCH'):stmt(missing).resolve(p,{url:wrong})
    def test_reject_unsafe_xml_even_when_hash_matches(self):
        raw=b'<!DOCTYPE test [<!ENTITY x SYSTEM "file:///tmp/should_not_open">]>'+debt_xml()
        with self.assertRaisesRegex(Unresolved,'UNSAFE_XML'):Statement(raw,receipt(raw),'2026-12-18')
if __name__=='__main__':unittest.main()
