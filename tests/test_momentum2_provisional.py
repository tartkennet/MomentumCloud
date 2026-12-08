import unittest
from datetime import datetime,timedelta,timezone
from momentum2_provisional import matched_regular_close
from momentum2_data import DataBlocked
class ProvisionalClose(unittest.TestCase):
 def test_no_afterhours_stale_or_mismatched_prices(self):
  close=datetime(2026,12,8,21,tzinfo=timezone.utc);now=close+timedelta(minutes=30);day='2026-12-08'
  valid={'c':10.,'t':int(close.timestamp())}
  self.assertTrue(matched_regular_close('TEST',valid,10.,day,day,close,now)['provisional'])
  for q,p,d in [({**valid,'t':valid['t']+60},10.,day),({**valid,'t':valid['t']-3600},10.,day),(valid,10.5,day),(valid,10.,'2026-12-07')]:
   with self.assertRaises(DataBlocked):matched_regular_close('TEST',q,p,d,day,close,now)
if __name__=='__main__':unittest.main()
