import gzip,json,os,tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from momentum2_profiles import sec_profile,Finnhub,load_bulk
from momentum2_data import execution_quote,DataBlocked,calendar
from momentum2_watch import dispatch_due

class AccelerationTests(unittest.TestCase):
    def test_bulk_shares_are_cik_bound_split_adjusted_and_dated(self):
        bulk={'observed_at':'2026-12-01T10:00:00+00:00','shares':{'0000000001':dict(end='2026-09-30',val=10000000,accn='A')},
              'sectors':{'0000000001':dict(sic='3674',filed='20260901')},'source_urls':['SEC']}
        market=SimpleNamespace(day='2026-11-30',splits=[dict(ticker='TEST',execution_date='2026-11-10',split_to=2,split_from=1)],bars_by_day={'2026-11-30':{'TEST':[100,100,100]}})
        record=dict(ticker='TEST',cik='1',type='CS')
        row=sec_profile(record,market,bulk)
        self.assertEqual(row['market_cap'],2000000000)
        self.assertEqual(row['shares_as_of'],'2026-09-30')
        self.assertEqual(row['sector'],'Technology')
        self.assertTrue(row['live_only'])
        self.assertIsNone(sec_profile(dict(record,cik='2'),market,bulk))
        market.bars_by_day[market.day]['TEST'][1]=15
        self.assertIsNone(sec_profile(record,market,bulk))
        bulk['shares']['0000000001']['end']='2026-12-02'
        self.assertIsNone(sec_profile(record,market,bulk))

    def test_finnhub_profile_uses_million_units_and_exact_ticker_currency(self):
        provider=Finnhub()
        provider.get=lambda *args:dict(ticker='TEST',currency='USD',marketCapitalization=1234,shareOutstanding=12.5)
        row=provider.profile(dict(ticker='TEST',cik='1'),SimpleNamespace(day='2026-11-30'),None)
        self.assertEqual(row['market_cap'],1234000000)
        self.assertEqual(row['weighted_shares_outstanding'],12500000)
        self.assertTrue(row['live_only'])
        with self.assertRaises(DataBlocked):provider.profile(dict(ticker='OTHER',cik='1'),SimpleNamespace(day='2026-11-30'),None)

    def test_finnhub_is_primary_and_yesterdays_quote_cannot_fill(self):
        now=datetime(2026,12,1,15,tzinfo=timezone.utc)
        cal=calendar(now)
        calls=[]
        source=SimpleNamespace(quote_cache={},get=lambda *args:(calls.append(args) or dict(c=20,t=int((now-timedelta(seconds=10)).timestamp()))))
        client=SimpleNamespace(finnhub=source,get=lambda *args:(_ for _ in ()).throw(DataBlocked('MASSIVE_HTTP_403')))
        with patch.dict(os.environ,{'FINNHUB_API_KEY':'ISOLATED_TEST'},clear=True):
            quote=execution_quote(client,'TEST',now,'2026-11-30T22:00:00+00:00',cal)
            self.assertEqual(quote['source'],'Finnhub quote')
            self.assertEqual(len(calls),1)
            source.quote_cache={}
            source.get=lambda *args:dict(c=20,t=int((now-timedelta(days=1)).timestamp()))
            with self.assertRaises(DataBlocked):execution_quote(client,'TEST',now,'2026-11-30T22:00:00+00:00',cal)

    def test_quote_arriving_during_a_slow_request_is_not_mistaken_for_future_data(self):
        now=datetime(2026,12,1,15,tzinfo=timezone.utc)
        source=SimpleNamespace(quote_cache={},get=lambda *args:dict(c=20,t=int((now+timedelta(seconds=2)).timestamp())))
        client=SimpleNamespace(finnhub=source)
        with patch.dict(os.environ,{"FINNHUB_API_KEY":"ISOLATED_TEST"},clear=True),patch("momentum2_data.time.monotonic",side_effect=[100.,103.]):
            quote=execution_quote(client,"TEST",now,"2026-12-01T14:00:00+00:00",calendar(now))
        self.assertEqual(quote["delay_seconds"],1.)

    def test_supervisor_resumes_incomplete_collection_but_waits_for_exchange_when_ready(self):
        now=datetime(2026,12,1,12,tzinfo=timezone.utc)
        self.assertTrue(dispatch_due(now,{'trading':False},False,None,False))
        self.assertFalse(dispatch_due(now,{'trading':False},False,None,True))
        self.assertFalse(dispatch_due(now,{'trading':True},True,None,True))
        self.assertTrue(dispatch_due(now,{'trading':True},False,now-timedelta(minutes=6),True))

    def test_first_basket_verification_requires_ten_real_dated_fills_in_every_model(self):
        from momentum2_verify_production import initial_baskets_complete
        trades=[dict(ticker="TEST"+str(i),side="BUY",session="2026-12-01",quantity=1,
            broker_orders_enabled=False,live_approved=False,decision_at="2026-12-01T12:00:00+00:00",
            quote_as_of="2026-12-01T14:40:00+00:00",recorded_at="2026-12-01T14:40:01+00:00") for i in range(10)]
        report=dict(accounting_audit={"status":"PASS"},accounts={m:dict(trades=trades[:]) for m in ("A","B","C")})
        self.assertTrue(initial_baskets_complete(report))
        report["accounts"]["C"]["trades"]=trades[:9]
        self.assertFalse(initial_baskets_complete(report))
        report["accounts"]["C"]["trades"]=trades[:9]+[dict(trades[9],session="2026-12-02")]
        self.assertFalse(initial_baskets_complete(report))
        self.assertFalse(initial_baskets_complete({}))

    def test_production_verifier_preserves_the_string_attempt_during_polling(self):
        import momentum2_verify_production as verify
        report=dict(journal_evidence={'record':'123-1'},live_approved=False,broker_orders_enabled=False,
            initial_sek=25000,start_date='2026-12-01',version='test',status='DATA_BLOCKED',accounts={})
        api=SimpleNamespace(status_code=200,json=lambda:report)
        page=SimpleNamespace(status_code=200,text='/momentum2.js')
        with tempfile.TemporaryDirectory() as root,patch.dict(os.environ,{'GITHUB_RUN_ID':'123','GITHUB_RUN_ATTEMPT':'1'}),\
             patch.object(verify,'owner_ci_access',return_value='TEST'),patch.object(verify.requests,'get',side_effect=[api,page]),\
             patch.object(verify,'Path',side_effect=lambda name:Path(root)/name),patch.dict(__import__('sys').modules,{'playwright.sync_api':None}):
            verify.main()
            result=json.loads((Path(root)/'momentum2_production_checks/result.json').read_text())
            self.assertEqual(result['expected_record'],'123-1')

if __name__=='__main__':unittest.main()
