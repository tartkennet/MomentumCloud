"""Verify the close-only schedule keeps execution checks for genuinely pending paper orders."""
import unittest
from datetime import datetime, timezone, timedelta
from momentum2_watch import dispatch_due

class WatchCloseOnly(unittest.TestCase):
    def test_idle_only_when_no_pending_and_complete(self):
        now=datetime(2026,12,8,19,tzinfo=timezone.utc)
        cal={'trading':True,'regular_close':'2026-12-08T21:00:00+00:00'}
        last=now-timedelta(minutes=11)
        self.assertFalse(dispatch_due(now,cal,False,last,True,has_pending=False))
        self.assertTrue(dispatch_due(now,cal,False,last,True,has_pending=True))
        self.assertTrue(dispatch_due(now,cal,False,last,False,has_pending=False))
        self.assertFalse(dispatch_due(now,cal,True,last,True,has_pending=True))
    def test_close_retries_independent_of_pending(self):
        now=datetime(2026,12,8,21,30,tzinfo=timezone.utc)
        cal={'trading':False,'regular_close':'2026-12-08T21:00:00+00:00'}
        self.assertTrue(dispatch_due(now,cal,False,None,True,False,False))
        self.assertFalse(dispatch_due(now,cal,False,None,True,True,False))

if __name__=='__main__':unittest.main()
