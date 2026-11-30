import copy
import math
import unittest
import tempfile
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

from momentum2_strategy import INITIAL_SEK, START, WEIGHTS, metrics, rank, total_return, quantities, select, regime, costs
from momentum2_data import DataBlocked, calendar, validate_quote
from momentum2_portfolio import initialize, audit, commit, execute, statistics_for
from momentum2_replay import replay_verified_panels


def bars(count=270, growth=.002):
    start=datetime(2025,1,1)
    return [dict(date=(start+timedelta(days=i)).date().isoformat(),open=20*(1+growth)**i,
                 close=20*(1+growth)**i,volume=200000,high=21*(1+growth)**i,low=19*(1+growth)**i)
            for i in range(count)]


def rows():
    return [dict(ticker="T"+str(i),cik=str(i),sector="Sector "+str(i//3),price=20.,
                 r21=.05+i*.001,r63=.1+i*.001,r126=.2+i*.001,r252=.3+i*.001,
                 r126_skip21=.1+i*.001,r252_skip21=.2+i*.001) for i in range(14)]


class SignalTests(unittest.TestCase):
    def test_expired_share_metadata_fetches_a_new_dated_profile(self):
        from momentum2_data import Market
        from momentum_core_data import atomic_json
        with tempfile.TemporaryDirectory() as root:
            market=Market(root,datetime(2026,11,30,18,tzinfo=timezone.utc))
            market.day="2026-11-27"
            atomic_json(Path(root)/"momentum2-profiles"/"2026-11-01"/"TEST.json",
                dict(price_as_of="2026-11-01",shares_as_of="2026-11-01",weighted_shares_outstanding=1))
            market.client=SimpleNamespace(get=lambda path,params:dict(results=dict(
                ticker="TEST",cik="1",type="CS",market_cap=500000000,weighted_shares_outstanding=10000000)))
            profile=market.profile(dict(ticker="TEST",cik="1"))
            self.assertEqual(profile["shares_as_of"],"2026-11-27")
            self.assertEqual(profile["market_cap"],500000000)

    def test_idle_cash_can_top_up_whole_shares_and_ex_date_claim_precedes_sale(self):
        from momentum2_portfolio import apply_events
        now=datetime(2026,12,2,16,tzinfo=timezone.utc)
        state=initialize(now)
        account=state["accounts"]["A"]
        ranked=rank(rows(),"A")
        account["holdings"]={"T13":dict(quantity=1,first_session="2026-12-01",
            cost_sek=200,cost_usd_per_share=20,peak=20,sector=ranked[0]["sector"],cik=ranked[0]["cik"])}
        account["cash_sek"]=24800
        proposal=commit(account,ranked,25000,dict(usdsek=10,date="2026-12-02"),"2026-12-01",now,"CASH_REINVESTMENT")
        self.assertTrue(any(o["side"]=="BUY" and o["ticker"]=="T13" and o["quantity"]>=1 for o in proposal["orders"]))
        account["trades"]=[dict(ticker="T13",quantity=1,side="BUY",session="2026-12-01",recorded_at="2026-12-01T16:00:00+00:00")]
        market=SimpleNamespace(day="2026-12-01",splits=[],dividends=[dict(id="D",ticker="T13",
            ex_dividend_date="2026-12-02",cash_amount=1,currency="USD",pay_date="2026-12-10")])
        apply_events(account,market,dict(usdsek=10,date="2026-12-02"),now)
        self.assertEqual(account["receivables"][0]["amount_usd"],1)

    def test_sector_drift_is_reduced_even_when_each_winner_is_below_position_limit(self):
        now=datetime(2026,12,2,16,tzinfo=timezone.utc)
        account=initialize(now)["accounts"]["A"]
        for n in (9,10,11):
            account["holdings"]["T"+str(n)]=dict(quantity=10,sector="Sector 3",cik=str(n))
        proposal=commit(account,rank(rows(),"A"),10000,dict(usdsek=10,date="2026-12-01"),
                        "2026-12-01",now,"MONTHLY_REBALANCE")
        sells={o["ticker"]:o["quantity"] for o in proposal["orders"] if o["side"]=="SELL"}
        self.assertEqual(set(sells),{"T9","T10","T11"})
        self.assertTrue(all(o["reason"]=="SECTOR_CONCENTRATION_REBALANCE" for o in proposal["orders"] if o["side"]=="SELL"))
        remaining=sum((10-sells[t])*20*10 for t in sells)
        self.assertLessEqual(remaining,4000)

    def test_rebalance_dates_use_real_exchange_sessions(self):
        from momentum2 import next_rebalance
        now=datetime(2026,11,30,22,tzinfo=timezone.utc)
        account=initialize(now)["accounts"]["A"]
        self.assertEqual(next_rebalance(account,calendar(now),now),"2026-12-01")
        account["decision_month"]="2026-12"
        self.assertEqual(next_rebalance(account,calendar(now),now),"2027-01-04")

    def test_identification_uses_observation_day_not_an_older_signal_close(self):
        from momentum2 import evaluate
        now=datetime(2026,11,30,22,tzinfo=timezone.utc)
        state=initialize(now)
        ranked={m:rank([dict(r,r1=.01)],m) for m in WEIGHTS for r in [rows()[0]]}
        report=evaluate(state,[dict(rows()[0],r1=.01)],[],"2026-11-27",now,ranked)
        entry=state["evaluation"]["T0"]
        self.assertEqual(entry["first_identified"],"2026-11-30")
        self.assertEqual(entry["first_signal_as_of"],"2026-11-27")
        self.assertEqual(report["strongest_1m"][0]["first_observed_at"],now.isoformat())
        self.assertEqual(report["strongest_1m"][0]["first_top20_observed_at"]["A"],now.isoformat())

    def test_reused_share_count_respects_splits_and_never_crosses_issuers(self):
        from momentum2_data import Market
        from momentum_core_data import atomic_json
        with tempfile.TemporaryDirectory() as root:
            market=Market(root,datetime(2026,11,30,18,tzinfo=timezone.utc))
            market.day="2026-11-27"
            market.bars_by_day={market.day:{"TEST":[20,20,1000000]}}
            market.splits=[dict(ticker="TEST",execution_date="2026-11-25",split_to=2,split_from=1)]
            atomic_json(Path(root)/"momentum2-profiles"/"2026-11-24"/"TEST.json",
                dict(ticker="TEST",type="CS",cik="1",price_as_of="2026-11-24",
                     shares_as_of="2026-11-24",weighted_shares_outstanding=10000000))
            profile=market.profile(dict(ticker="TEST",cik="1"))
            self.assertEqual(profile["market_cap"],400000000)
            self.assertEqual(profile["effective_split_factor"],2)
            calls=[]
            def fresh(path,params):
                calls.append(path)
                return dict(results=dict(ticker="TEST",type="CS",cik="2",market_cap=600000000))
            market.client=SimpleNamespace(get=fresh)
            profile=market.profile(dict(ticker="TEST",cik="2"))
            self.assertEqual(profile["market_cap"],600000000)
            self.assertEqual(len(calls),1)

    def test_dividend_entitlement_uses_ex_date_shares_before_later_split(self):
        from momentum2_portfolio import apply_events
        now=datetime(2026,12,10,16,tzinfo=timezone.utc)
        account=initialize(now)["accounts"]["A"]
        account["holdings"]={"TEST":dict(quantity=10,first_session="2026-12-01",peak=20,cost_usd_per_share=20,cost_sek=2000)}
        account["trades"]=[dict(ticker="TEST",quantity=10,side="BUY",session="2026-12-01",recorded_at="2026-12-01T16:00:00+00:00")]
        market=SimpleNamespace(day="2026-12-09",
            splits=[dict(id="S",ticker="TEST",execution_date="2026-12-10",split_from=1,split_to=2)],
            dividends=[dict(id="D",ticker="TEST",ex_dividend_date="2026-12-08",cash_amount=1,currency="USD",pay_date="2026-12-10")])
        apply_events(account,market,dict(usdsek=10,date="2026-12-10"),now)
        claim=next(e for e in account["events"] if e["kind"]=="DIVIDEND_CLAIM")
        payment=next(e for e in account["events"] if e["kind"]=="DIVIDEND_PAYMENT")
        self.assertEqual(account["holdings"]["TEST"]["quantity"],20)
        self.assertEqual(claim["amount_usd"],10)
        self.assertEqual(payment["effective"],"2026-12-10")
        self.assertAlmostEqual(payment["amount_sek"],99.75)

    def test_historical_close_valuation_never_uses_a_later_currency_fix(self):
        from momentum2_portfolio import mark,dated_fx
        now=datetime(2026,12,2,16,tzinfo=timezone.utc)
        account=initialize(now)["accounts"]["A"]
        account["holdings"]={"TEST":dict(quantity=1)}
        account["cash_sek"]=24800
        fx=dict(usdsek=12,date="2026-12-02",rates={"2026-12-01":10,"2026-12-02":12})
        mark(account,"2026-12-01",{"TEST":20},fx,now)
        self.assertEqual(account["equity"][0]["fx"],10)
        self.assertEqual(account["equity"][0]["nav_sek"],25000)
        with self.assertRaises(DataBlocked):
            dated_fx(dict(usdsek=12,date="2026-12-02"),"2026-12-01")

    def test_private_report_encryption_round_trips_in_the_deployed_node_decoder(self):
        import json,os,subprocess
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from momentum2_private import seal_report
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        private=key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()).decode()
        public=key.public_key().public_bytes(serialization.Encoding.PEM,serialization.PublicFormat.SubjectPublicKeyInfo)
        value={"paper_only":True,"ticker":"ISOLATED_TEST","price":23.45}
        envelope=seal_report(value,public)
        self.assertNotIn("ISOLATED_TEST",json.dumps(envelope))
        script="let s='';process.stdin.on('data',x=>s+=x);process.stdin.on('end',()=>process.stdout.write(JSON.stringify(require('./api/momentum2').decryptEnvelope(JSON.parse(s)))));"
        answer=subprocess.check_output(["node","-e",script],input=json.dumps(envelope),text=True,
            env=dict(os.environ,MOMENTUM2_REPORT_PRIVATE_KEY=private))
        self.assertEqual(json.loads(answer),value)

    def test_production_verification_rejects_an_older_retry_of_the_same_run(self):
        from momentum2_verify_production import matches_observation
        report={"journal_evidence":{"run":"123","record":"123-1"}}
        self.assertTrue(matches_observation(report,"123","1"))
        self.assertFalse(matches_observation(report,"123","2"))
        self.assertFalse(matches_observation(report,"999","1"))
        self.assertFalse(matches_observation({"journal_evidence":{"run":"123"}},"123","1"))

    def test_exact_weights_and_young_ipo_normalization(self):
        young=bars(70)
        m=metrics(young,[],[],young[-1]["date"])
        r=rank([dict(ticker="Y",**m)],"A")[0]
        self.assertEqual(r["normalized_weights"],{"r21":.25/.60,"r63":.35/.60})
        self.assertIsNone(m["r252"])
        self.assertEqual(WEIGHTS["B"]["r21"],.4)
        self.assertEqual(WEIGHTS["C"],{"r126_skip21":.5,"r252_skip21":.5})
        with self.assertRaises(ValueError):
            metrics(young[:63],[],[],young[-1]["date"])

    def test_split_and_dividend_total_return_never_use_future_events(self):
        history=[dict(date="2026-01-01",close=100),dict(date="2026-01-02",close=49),dict(date="2026-01-03",close=50)]
        splits=[dict(execution_date="2026-01-02",split_from=1,split_to=2)]
        dividends=[dict(ex_dividend_date="2026-01-02",cash_amount=1,currency="USD"),
                   dict(ex_dividend_date="2026-01-03",cash_amount=100,currency="USD")]
        _,tr=total_return(history,splits,dividends,"2026-01-02")
        self.assertEqual(tr,[1,1])
        _,without=total_return(history,splits,[],"2026-01-02")
        self.assertAlmostEqual(without[-1],.98)

    def test_percentiles_use_the_full_passed_universe_and_ties_are_stable(self):
        ranked=rank(rows(),"A")
        self.assertEqual(len(ranked),14)
        self.assertEqual(ranked[0]["ticker"],"T13")
        self.assertAlmostEqual(ranked[0]["score"],100*13.5/14)
        tied=rank([dict(r,ticker=str(i),r21=0,r63=0,r126=0,r252=0) for i,r in enumerate(rows())],"A")
        self.assertTrue(all(r["score"]==50 for r in tied))
        self.assertIsNone(rank([dict(ticker="Y",r126_skip21=None,r252_skip21=None)],"C")[0]["score"])

    def test_rank_buffer_retains_winners_and_whole_lot_budget_never_borrows(self):
        ranked=rank(rows(),"A")
        chosen,skips=select(ranked,{"T0":{}},2500,1.)
        self.assertIn("T0",[r["ticker"] for r in chosen])
        self.assertEqual(len(chosen),10)
        q,reserved=quantities(chosen,2500,1.)
        self.assertTrue(all(type(x) is int and x>=1 for x in q.values()))
        self.assertLessEqual(reserved,2500)
        self.assertGreater(reserved,2000)
        for t,amount in q.items():
            self.assertLessEqual(amount*20.6,500)
        few,_=select([dict(r,price=600) for r in ranked],{},2500,1.)
        self.assertFalse(few)

    def test_gradual_regime_never_liquidates_on_one_bad_close(self):
        line=[100+i*.2 for i in range(260)]
        self.assertEqual(regime(line,1.)[0],1.)
        line[-1]=50
        self.assertEqual(regime(line,1.)[0],1.)
        falling=[150-i*.2 for i in range(260)]
        self.assertAlmostEqual(regime(falling,1.)[0],.85)
        self.assertAlmostEqual(regime(falling,.85)[0],.70)


class CalendarAndExecutionTests(unittest.TestCase):
    def test_start_date_dst_and_half_day(self):
        c=calendar(datetime.fromisoformat("2026-12-01T14:47:00+00:00"))
        self.assertTrue(c["trading"])
        self.assertEqual(c["regular_open"],"2026-12-01T14:30:00+00:00")
        half=calendar(datetime.fromisoformat("2026-11-27T18:05:00+00:00"))
        self.assertFalse(half["trading"])
        self.assertEqual(half["regular_close"],"2026-11-27T18:00:00+00:00")
        summer=calendar(datetime.fromisoformat("2027-07-06T14:00:00+00:00"))
        self.assertEqual(summer["regular_open"],"2027-07-06T13:30:00+00:00")

    def test_quote_rejects_stale_predecision_and_afterhours_prices(self):
        now=datetime.fromisoformat("2026-12-01T15:00:00+00:00")
        c=calendar(now)
        good=dict(price=20,as_of="2026-12-01T14:55:00+00:00")
        self.assertEqual(validate_quote(good,now,"2026-11-30T22:00:00+00:00",c)["delay_seconds"],300)
        for quote in (dict(good,as_of="2026-12-01T14:35:00+00:00"),dict(good,as_of="2026-11-30T15:00:00+00:00"),
                      dict(good,as_of="2026-12-01T15:01:00+00:00")):
            with self.assertRaises(DataBlocked):
                validate_quote(quote,now,"2026-11-30T22:00:00+00:00",c)
        with self.assertRaises(DataBlocked):
            validate_quote(good,now,"2026-12-01T14:56:00+00:00",c)

    def test_three_accounts_fill_after_start_and_retries_are_idempotent(self):
        planned=datetime.fromisoformat("2026-11-30T22:00:00+00:00")
        state=initialize(planned)
        fx=dict(usdsek=10.,date="2026-11-30",source="TEST")
        for model,account in state["accounts"].items():
            commit(account,rank(rows(),model),INITIAL_SEK,fx,"2026-11-30",planned,"INITIAL")
        when=datetime.fromisoformat("2026-12-01T15:00:00+00:00")
        market=SimpleNamespace(cal=calendar(when),client=None)
        calls=[]
        def quote(client,ticker,now,committed,c):
            calls.append(ticker)
            return dict(price=20.,as_of="2026-12-01T14:55:00+00:00",source="TEST",mode="TEST",
                        delay_seconds=300,observed_at=now.isoformat())
        with patch("momentum2_portfolio.datetime") as clock:
            clock.now.return_value=when
            clock.fromisoformat=datetime.fromisoformat
            for account in state["accounts"].values():
                execute(account,market,fx,when,quote_fn=quote)
                before=len(account["trades"])
                execute(account,market,fx,when,quote_fn=quote)
                self.assertEqual(len(account["trades"]),before)
                self.assertEqual(len(account["holdings"]),10)
                self.assertGreaterEqual(account["cash_sek"],0)
        self.assertEqual(audit(state)["status"],"PASS")
        self.assertIsNot(state["accounts"]["A"]["holdings"],state["accounts"]["B"]["holdings"])
        tampered=copy.deepcopy(state)
        tampered["accounts"]["A"]["cash_sek"]+=1
        with self.assertRaises(ValueError):
            audit(tampered)

    def test_blocked_quote_does_not_create_any_fill(self):
        when=datetime.fromisoformat("2026-12-01T15:00:00+00:00")
        s=initialize(when)
        a=s["accounts"]["A"]
        fx=dict(usdsek=10.,date="2026-11-30",source="TEST")
        commit(a,rank(rows(),"A"),INITIAL_SEK,fx,"2026-11-30",
               datetime.fromisoformat("2026-11-30T22:00:00+00:00"),"INITIAL")
        def missing(*args):
            raise DataBlocked("MASSIVE_HTTP_403")
        execute(a,SimpleNamespace(client=None,cal=calendar(when)),fx,when,quote_fn=missing)
        self.assertEqual(a["cash_sek"],25000)
        self.assertFalse(a["holdings"])
        self.assertFalse(a["trades"])
        self.assertIsNone(statistics_for(a)["sharpe"])
        self.assertEqual(a["attempts"][-1]["status"],"PARTIAL")

    def test_missing_valuation_sessions_do_not_become_daily_return_or_sharpe(self):
        account=initialize(datetime.fromisoformat("2026-12-01T14:00:00+00:00"))["accounts"]["A"]
        account["equity"]=[dict(date="2026-12-03",nav_sek=26000,gap_before=True)]
        summary=statistics_for(account)
        self.assertAlmostEqual(summary["total_return_pct"],4.)
        self.assertIsNone(summary["daily_return_pct"])
        self.assertIsNone(summary["sharpe"])
        self.assertIsNone(summary["weekly_return_pct"])
        self.assertIsNone(summary["max_drawdown_pct"])

    def test_protective_exit_can_be_planned_without_a_new_complete_universe(self):
        now=datetime.fromisoformat("2026-12-02T15:00:00+00:00")
        account=initialize(now)["accounts"]["A"]
        account["holdings"]={"HELD":dict(quantity=3,cost_sek=600,peak=20,cost_usd_per_share=20)}
        proposal=commit(account,[],25000,dict(usdsek=10,date="2026-12-01"),"2026-12-01",now,
                        "RISK_EXIT",{"HELD":"VOLATILITY_ATR"},protective_only=True)
        self.assertEqual(proposal["orders"],[dict(ticker="HELD",side="SELL",quantity=3,reason="VOLATILITY_ATR",score=None)])

    def test_backtest_rejects_current_metadata_as_historical_evidence(self):
        with self.assertRaises(ValueError):
            replay_verified_panels([dict(certified=True,dated_universe=True)],lambda *args,**kwargs:None)


if __name__=="__main__":
    unittest.main()
