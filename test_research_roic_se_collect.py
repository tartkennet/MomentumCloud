import unittest
from research_roic_se_collect import extra_matches

class TestCollect(unittest.TestCase):
    def test_generic_venue_separate(self):
        ref=[dict(isin='I',mic='SSME',currency='SEK')]
        source=dict(isin='I',mic='XSTO',type='stock',status='listed',trading_currency='SEK',id='id',symbol='S:X')
        self.assertEqual(len(extra_matches([source],ref,{})),1)
        self.assertEqual(extra_matches([source,source],ref,{}),{})
        self.assertEqual(extra_matches([source],ref,{('I','SSME'):source}),{})
        self.assertEqual(extra_matches([dict(source,trading_currency='USD')],ref,{}),{})
