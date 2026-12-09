import unittest
from datetime import datetime,timedelta,timezone
from momentum2_provisional import matched_regular_close,provisional_close
from unittest.mock import patch
from types import SimpleNamespace
from momentum2_data import DataBlocked
class ProvisionalClose(unittest.TestCase):
 def test_no_afterhours_stale_or_mismatched_prices(self):
  close=datetime(2026,12,8,21,tzinfo=timezone.utc);now=close+timedelta(minutes=30);day='2026-12-08'
  valid={'c':10.,'t':int(close.timestamp())}
  self.assertTrue(matched_regular_close('TEST',valid,10.,day,day,close,now)['provisional'])
  for q,p,d in [({**valid,'t':valid['t']+60},10.,day),({**valid,'t':valid['t']-3600},10.,day),(valid,10.5,day),(valid,10.,'2026-12-07')]:
   with self.assertRaises(DataBlocked):matched_regular_close('TEST',q,p,d,day,close,now)
 def test_partial_coverage_does_not_block_independent_complete_models(self):
  day='2026-12-09';close=datetime(2026,12,9,21,tzinfo=timezone.utc);now=close+timedelta(minutes=30)
  market=SimpleNamespace(cal={'expected_close':day,'expected_close_at':close.isoformat(),'sessions':['2026-12-08',day]})
  def account(t):return dict(holdings={t:{'quantity':2}},cash_sek=100,receivables=[],trades=[],equity=[{'date':'2026-12-08','nav_sek':250}],processed_through=day)
  state={'accounts':{'A':account('MISS'),'B':account('OK'),'C':account('OK')}}
  with patch('momentum2_provisional.fx_rates',return_value={'date':day,'usdsek':10}),patch('momentum2_provisional.source_quotes',return_value=({'OK':{'price':10}}, {'MISS':'YAHOO_DAILY_ROW_UNAVAILABLE'})):
   result=provisional_close(market,state,'unused',now)
  self.assertEqual(result['status'],'PROVISIONAL_CLOSE_PARTIAL')
  self.assertEqual(set(result['accounts']),{'B','C'})
  self.assertEqual(result['accounts']['B']['nav_sek'],300)
  self.assertFalse(result['booked'])
if __name__=='__main__':unittest.main()
