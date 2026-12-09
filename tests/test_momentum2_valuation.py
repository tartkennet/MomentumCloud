import copy
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from momentum2_data import DataBlocked, calendar
from momentum2_valuation import close_available, close_report, refresh
from momentum2_watch import overnight_target


class PortfolioValuationTests(unittest.TestCase):
    def setUp(self):
        self.trade = dict(ticker="TEST", side="BUY", quantity=2, price_usd=100,
                          notional_sek=2000, quote_as_of="2026-12-01T14:40:00+00:00",
                          session="2026-12-01", fees_sek=10, cost_breakdown_usd={"fx":.2},
                          fx_usdsek=10, recorded_at="2026-12-01T14:41:00+00:00")
        account = dict(cash_sek=22990, holdings={"TEST": dict(quantity=2, cost_sek=2010,
                       cost_usd_per_share=100)}, receivables=[], equity=[], trades=[self.trade],
                       events=[], processed_through="2026-12-01")
        self.state = {"accounts": {m: copy.deepcopy(account) for m in "ABC"}}
        self.report = {"accounts": {m: dict(positions=[{"ticker": "TEST"}], statistics={}) for m in "ABC"}}
        self.market = SimpleNamespace(client=object(), splits=[], days=["2026-11-30"],
                                      bars_by_day={"2026-11-30": {"TEST": [90, 95]}})
        self.fx = dict(date="2026-12-01", usdsek=11, rates={"2026-11-30": 10})

    def test_close_report_does_not_run_screening_or_change_accepted_trades(self):
        clock = datetime.fromisoformat("2026-12-02T05:10:00+00:00")
        self.market.cal = calendar(clock)
        self.market.raw = unittest.mock.Mock(return_value={"TEST": [100, 110]})
        self.report["errors"] = ["SCREENING_INPUTS_INCOMPLETE"]
        with patch("momentum2_valuation.datetime", wraps=datetime) as stamp, \
             patch("momentum2_valuation.Market", return_value=self.market), \
             patch("momentum2_valuation.fx_rates", return_value=self.fx):
            stamp.now.return_value = clock
            result = close_report(self.state,self.report,"unused",clock)
            result = close_report(self.state,result,"unused",clock)
        self.assertEqual(result["errors"], self.report["errors"])
        for model, book in result["accounts"].items():
            self.assertEqual(book["nav_sek"], 25410)
            self.assertEqual(len(book["curve"]), 1)
            self.assertEqual(self.state["accounts"][model]["trades"], [self.trade])

    def test_close_retries_and_uses_verified_daily_bar_after_midnight(self):
        self.market.raw = unittest.mock.Mock(side_effect=[DataBlocked("MASSIVE_HTTP_403"),
                                                          {"TEST": [100, 110]}])
        first = datetime.fromisoformat("2026-12-01T21:16:00+00:00")
        overnight = datetime.fromisoformat("2026-12-02T01:00:00+00:00")
        later = datetime.fromisoformat("2026-12-02T05:10:00+00:00")
        with patch("momentum2_valuation.datetime", wraps=datetime) as stamp:
            stamp.now.return_value = first
            refresh(self.report, self.state, self.market, self.fx, {})
            self.assertEqual(self.report["valuation_update"]["status"], "CLOSE_PENDING")
            self.market.raw.assert_not_called()
            self.assertEqual(overnight_target(overnight, calendar(overnight)),"2026-12-01")
            self.assertLess(overnight,close_available("2026-12-01"))
            stamp.now.return_value = later
            refresh(self.report, self.state, self.market, self.fx, copy.deepcopy(self.report))
            self.assertEqual(self.report["valuation_update"]["close_error"], "MASSIVE_HTTP_403")
            refresh(self.report, self.state, self.market, self.fx, copy.deepcopy(self.report))
        self.assertEqual(self.report["valuation_update"]["verified_close"], "2026-12-01")
        self.assertEqual(self.report["accounts"]["A"]["nav_sek"], 25410)

    def test_missing_completed_close_recovered_before_provisional(self):
        clock=datetime.fromisoformat("2026-12-03T22:00:00+00:00")
        self.market.cal=calendar(clock)
        self.market.raw=unittest.mock.Mock(return_value={"TEST":[100,110]})
        self.market.actions=unittest.mock.Mock()
        self.market.dividends=[]
        self.report["valuation_update"]={"verified_close":"2026-12-01","quotes":{}}
        for a in self.state["accounts"].values():
            a["processed_through"]="2026-12-02"
        with patch("momentum2_valuation.datetime",wraps=datetime) as stamp, \
             patch("momentum2_valuation.Market",return_value=self.market), \
             patch("momentum2_valuation.fx_rates",return_value=self.fx), \
             patch("momentum2_provisional.provisional_close",return_value={"price_as_of":"2026-12-03","status":"PROVISIONAL_CLOSE_BLOCKED"}):
            stamp.now.return_value=clock
            result=close_report(self.state,self.report,"unused",clock)
        self.assertEqual(result["valuation_update"]["verified_close"],"2026-12-02")
        self.assertEqual(result["valuation_update"]["target_close"],"2026-12-03")
        self.assertEqual(result["provisional_close"]["price_as_of"],"2026-12-03")
        self.assertEqual(self.state["accounts"]["A"]["equity"][-1]["date"],"2026-12-02")
        self.assertEqual(self.state["accounts"]["A"]["trades"],[self.trade])
