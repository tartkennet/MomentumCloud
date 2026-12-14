import unittest
from sweden_regulatory import discover, fetch, URL
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO

class Response(BytesIO):
    status=200
    def __init__(self, data, url=URL, content_type='text/html'):
        super().__init__(data);self.url=url;self.headers={'Content-Type':content_type}
    def geturl(self):return self.url

class RegulatoryTests(unittest.TestCase):
    def test_missing_date_is_not_current_price(self):
        data=b'<a href="/NordicEquity-posttrade-2026-12-11.csv">old</a>'
        with TemporaryDirectory() as d:
            dest=Path(d)/'file.bin';r=fetch('2026-12-14',dest,lambda *a,**k:Response(data))
            self.assertEqual(r['status'],'DAILY_FILE_NOT_LINKED');self.assertEqual(r['available_link_dates'],['2026-12-11']);self.assertFalse(dest.exists())
    def test_only_exact_dated_public_daily_link(self):
        html='<a href="/NordicEquity-posttrade-2026-12-14T1800.csv">minute</a><a href="/NordicEquity-posttrade-2026-12-14.csv">day</a><a href="https://evil.example/posttrade-2026-12-14.csv">bad</a>'
        dates,dated,daily=discover(html,'2026-12-14')
        self.assertEqual(len(dated),2);self.assertEqual(len(daily),1)
        with TemporaryDirectory() as d:
            data=b'raw,not,certified\n';dest=Path(d)/'file.bin';answers=iter([Response(html.encode()),Response(data,daily[0],'text/csv')])
            r=fetch('2026-12-14',dest,lambda *a,**k:next(answers))
            self.assertEqual(r['status'],'DOWNLOADED_UNPARSED_POST_TRADE');self.assertEqual(r['completeness'],'NOT_VERIFIED');self.assertEqual(dest.read_bytes(),data)
    def test_reject_html_as_trade_file(self):
        html=b'<a href="/NordicEquity-posttrade-2026-12-14.csv">day</a>'
        with TemporaryDirectory() as d:
            dest=Path(d)/'file.bin';answers=iter([Response(html),Response(b'login page')]);r=fetch('2026-12-14',dest,lambda *a,**k:next(answers))
            self.assertEqual(r['status'],'REQUEST_FAILED');self.assertFalse(dest.exists())
