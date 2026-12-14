import unittest
from research_roic_se import checked_url, valid_bars, map_catalog
class TestROIC(unittest.TestCase):
    def test_no_secret_in_url(self):
        with self.assertRaises(ValueError):checked_url('https://evil.example/v3.0.0/x')
        with self.assertRaises(ValueError):checked_url('tickers?apikey=bad')
    def test_raw_fields(self):
        d='2026-12-14';row={'date':d,'open':10,'high':11,'low':9,'close':10,'volume':100}
        p={'symbol':'STO:X','currency':'SEK','data':[row]}
        self.assertEqual(len(valid_bars(p,'STO:X',d,{d})[0]),1)
        self.assertEqual(valid_bars(dict(p,currency='USD'),'STO:X',d,{d})[0],{})
        self.assertEqual(valid_bars(dict(p,data=[row,row]),'STO:X',d,{d})[0],{})
        self.assertEqual(valid_bars(dict(p,data=[dict(row,high=5)]),'STO:X',d,{d})[0],{})
    def test_exact_venue(self):
        ref=[dict(isin='I',mic='SSME',currency='SEK')]
        a=dict(isin='I',mic='XSTO',type='stock',status='listed',trading_currency='SEK',id='id',symbol='STO:X')
        self.assertEqual(map_catalog([a],ref)[1],{'unmatched':1})
        self.assertEqual(map_catalog([dict(a,mic='SSME')],ref)[1],{'exact_isin_venue':1})
        self.assertEqual(map_catalog([dict(a,mic='SSME')]*2,ref)[1],{'ambiguous':1})
