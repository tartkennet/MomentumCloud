import copy
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from momentum2_data import DataBlocked, calendar
from momentum2_valuation import refresh
from momentum2_watch import dispatch_due


class PortfolioValuationTests(unittest.TestCase):
    def setUp(self):
        self.trade = dict(ticker="TEST", side="BUY", quantity=2, price_usd=100,
                          notional_sek=2000, quote_as_of="2026-12-01T14:40:00+00:00",
                          session="2026-12-01")
        account = dict(cash_sek=22990, holdings={"TEST": dict(quantity=2, cost_sek=2010,
                       cost_usd_per_share=100)}, receivables=[], equity=[], trades=[self.trade], events=[])
        self.state = {"accounts": {m: copy.deepcopy(account) for m in "ABC"}}
        self.report = {"accounts": {m: dict(positions=[{"ticker": "TEST"}], statistics={}) for m in "ABC"}}
        self.market = SimpleNamespace(client=object(), splits=[], days=["2026-11-30"],
                                      bars_by_day={"2026-11-30": {"TEST": [90, 95]}})
        self.fx = dict(date="2026-12-01", usdsek=11, rates={"2026-11-30": 10})

    def test_intraday_fetches_one_quote_for_all_models_and_preserves_journal(self):
        clock = datetime.fromisoformat("2026-12-01T15:15:40+00:00")
        quote = dict(price=105, observed_at=clock.isoformat(), as_of="2026-12-01T15:15:30+00:00",
                     provisional=True, source="Finnhub quote")
        before = copy.deepcopy(self.state)
        with patch("momentum2_valuation.datetime", wraps=datetime) as stamp, \
             patch("momentum2_valuation.execution_quote", return_value=quote) as fetch:
            stamp.now.return_value = clock
            refresh(self.report, self.state, self.market, self.fx, {})
            refresh(self.report, self.state, self.market, self.fx, copy.deepcopy(self.report))
        fetch.assert_called_once()
        self.assertEqual(self.state, before)
        for book in self.report["accounts"].values():
            self.assertEqual(book["nav_sek"], 25300)
            self.assertEqual(book["positions"][0]["fx_effect_sek"], 210)

    def test_close_retries_and_uses_verified_daily_bar_after_midnight(self):
        self.market.raw = unittest.mock.Mock(side_effect=[DataBlocked("MASSIVE_HTTP_403"),
                                                          {"TEST": [100, 110]}])
        first = datetime.fromisoformat("2026-12-01T21:16:00+00:00")
        later = datetime.fromisoformat("2026-12-02T05:10:00+00:00")
        with patch("momentum2_valuation.datetime", wraps=datetime) as stamp:
            stamp.now.return_value = first
            refresh(self.report, self.state, self.market, self.fx, {})
            self.assertEqual(self.report["valuation_update"]["status"], "CLOSE_PENDING")
            self.assertTrue(dispatch_due(first, calendar(first), False, None, True))
            stamp.now.return_value = later
            refresh(self.report, self.state, self.market, self.fx, copy.deepcopy(self.report))
        self.assertEqual(self.report["valuation_update"]["verified_close"], "2026-12-01")
        self.assertEqual(self.report["accounts"]["A"]["nav_sek"], 25410)
