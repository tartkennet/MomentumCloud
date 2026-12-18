'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const api=require('../api/roic-usa');
const sha='a'.repeat(40);
const manifest={run:12,attempt:1,source_commit:sha};
function make(){
 return {version:api.VERSION,mode:'PAPER_ONLY',broker_orders_enabled:false,initial_sek:25000,source_verified:true,feed:'SIP',screen_verified:true,as_of:'2027-01-05',cash_sek:22500,positions:[{ticker:'ABC',shares:2,cost_sek:2450,value_sek:2500,price_as_of:'2027-01-05'}],trades:[{ticker:'ABC',shares:2,gross_sek:2440,fee_sek:10,side:'BUY',day:'2027-01-05'}],history:[{day:'2027-01-05',nav_sek:25000,benchmark_return_pct:null}],journal_evidence:manifest,api_secret:'NOT_PUBLIC'};
}
const expectReject=patch=>assert.throws(()=>api.validate({...make(),...patch},manifest,'2027-01-05'));
test('valid paper-only journal balances and excludes metadata',()=>{
 const result=api.validate(make(),manifest,'2027-01-06');
 assert.equal(result.nav_sek,25000);assert.equal(result.positions[0].ticker,'ABC');
 assert.equal(result.api_secret,undefined);assert.equal(result.journal_evidence,undefined);
});
test('refuses other feed, wrong manifest and non-paper journal',()=>{
 expectReject({feed:'IEX'});expectReject({broker_orders_enabled:true});expectReject({source_verified:false});expectReject({screen_verified:false});expectReject({journal_evidence:{...manifest,attempt:2}});
});
test('refuses stale valuation, empty trades, fake dates, unbalanced value',()=>{
 expectReject({positions:[{...make().positions[0],price_as_of:'2027-01-04'}]});
 expectReject({trades:[]});expectReject({as_of:'2027-02-31'});
 expectReject({cash_sek:22490});expectReject({history:[{day:'2027-01-05',nav_sek:25000,benchmark_return_pct:NaN}]});
});
const engine=require('../research/roic-us-first-fill');
const crypto=require('node:crypto');
const {decryptEnvelope}=require('../api/momentum2');
function synthetic(){
 const rows=Array.from({length:10},(_,i)=>{
  const cik=String(i+1).padStart(10,'0'),period_end='2025-12-31',filed_day='2026-03-02';
  return {ticker:'Z'+i,cik,sic:String(30+i)+'00',verified:true,filed_day,period_end,
   filing:{verified:true,source:'SEC_EDGAR',form:'10-K',cik,accession:cik+'-26-000001',
     receipt_sha256:'a'.repeat(64),period_end,filed_day,accepted_at:'2026-03-02T18:00:00.000Z'},
   close_usd:50,adv20_usd:1e7,mcap_usd:2e9,roic:.2,leverage:.45,revenue_growth:.1,ebit_growth:.2,
   net_income:1e7,fcf:1e7,fcf_yield:.005};
 });
 return {version:api.VERSION,mode:'PAPER_ONLY',broker_orders_enabled:false,source_verified:true,rights_confirmed_for_private_derived_use:true,sip:true,all_universe_reconciled:true,signal_day:'2027-01-04',signal_frozen_at:'2027-01-04T22:00:01.000Z',fill_day:'2027-01-05',declared_universe_count:10,rows,fills:rows.map(r=>({ticker:r.ticker,day:'2027-01-05',verified:true,open_usd:52,close_usd:53})),signal_fx:10,open_fx:10,close_fx:10};
}
test('first synthetic paper fill round trips as private journal without real orders',()=>{
 const p=engine.createFirstJournal(synthetic(),manifest);
 assert.equal(p.trades.length,10); assert.equal(p.positions[0].shares,4);
 assert.ok(p.cash_sek>4000);
 const {publicKey,privateKey}=crypto.generateKeyPairSync('rsa',{modulusLength:2048});
 const sealed=engine.encryptJournal(p,publicKey);
 assert.deepEqual(decryptEnvelope(sealed,privateKey),p);
 assert.equal(api.validate(p,manifest,'2027-01-05').positions.length,10);
});
test('first fill rejects missing data, IEX, wrong calendar, late filing and duplicates',()=>{
 assert.throws(()=>engine.createFirstJournal({...synthetic(),sip:false},manifest),/UNVERIFIED/);
 assert.throws(()=>engine.createFirstJournal({...synthetic(),fill_day:'2027-01-06'},manifest),/UNVERIFIED/);
 const j=synthetic();j.fills.pop();
 assert.throws(()=>engine.createFirstJournal(j,manifest),/MISSING_SAME_SESSION_PRICE/);
 const late=synthetic();late.rows[0].filed_day='2027-01-04';
 assert.throws(()=>engine.createFirstJournal(late,manifest),/LATE/);
 const dup=synthetic();dup.rows[0].ticker=dup.rows[1].ticker;
 assert.throws(()=>engine.createFirstJournal(dup,manifest),/DUPLICATE/);
});

test('December pilot can start but rejects weekend fills and hindsight snapshots',()=>{
 const d={...synthetic(),signal_day:'2026-12-18',fill_day:'2026-12-21',signal_frozen_at:'2026-12-18T21:45:00.000Z'};
 d.fills=d.fills.map(f=>({...f,day:d.fill_day}));
 assert.equal(engine.createFirstJournal(d,manifest).trades[0].day,'2026-12-21');
 assert.throws(()=>engine.choose({...d,fill_day:'2026-12-19'}),/UNVERIFIED/);
 assert.throws(()=>engine.choose({...d,signal_frozen_at:'2026-12-21T14:30:00.000Z'}),/UNVERIFIED/);
 assert.equal(require('../lib/roic-launch-calendar').nextSession('2026-12-24'),'2026-12-28');
});
test('Sweden uses a different journal version and verified feed',()=>{
 const se={...make(),version:api.SE_VERSION,feed:'XSTO_VERIFIED'};
 assert.equal(api.validate(se,manifest,'2027-01-06','SE').version,api.SE_VERSION);
 assert.throws(()=>api.validate(se,manifest,'2027-01-06'),/INVALID/);
 assert.throws(()=>api.validate({...se,feed:'SIP'},manifest,'2027-01-06','SE'),/INVALID/);
});

test('formation validates fiscal period age on exact verified SEC filing, not filing age',()=>{
 const unverified=synthetic();delete unverified.rows[0].filing;
 assert.throws(()=>engine.choose(unverified),/MISSING_OR_LATE_SCREENING_INPUT/);
 const tooOld=synthetic();
 const born=new Date(Date.parse(tooOld.signal_day)-541*864e5).toISOString().slice(0,10);
 tooOld.rows[0].period_end=born;
 tooOld.rows[0].filing.period_end=born;
 assert.throws(()=>engine.choose(tooOld),/MISSING_OR_LATE_SCREENING_INPUT/);
 tooOld.rows[0].period_end=new Date(Date.parse(tooOld.signal_day)-540*864e5).toISOString().slice(0,10);
 tooOld.rows[0].filing.period_end=tooOld.rows[0].period_end;
 assert.equal(engine.choose(tooOld).length,10);
 for(const mutate of [
  d=>{d.rows[0].filing.cik=d.rows[1].cik;},
  d=>{d.rows[0].filing.form='10-K/A';},
  d=>{d.rows[0].filing.accepted_at='2027-01-04T20:01:00.000Z';},
  d=>{d.rows[0].period_end='2025-12-30';},
  d=>{d.rows[0].filing.receipt_sha256='x';},
 ]){const d=synthetic();mutate(d);assert.throws(()=>engine.choose(d),/MISSING_OR_LATE_SCREENING_INPUT/);}
});
function cheapEvidence(){
 const d=synthetic(),row=d.rows[0],receipt='b'.repeat(64),signal=d.signal_day;
 d.rows[0]={cik:row.cik,ticker:row.ticker,verified:true,economic_exclusion:{
  reason:'PRICE_BELOW_MINIMUM',signal_day:signal,ticker:row.ticker,
  evidence:{sip_receipt_sha256:receipt},
  input:{cik:row.cik,ticker:row.ticker,market:{verified:true,provider:'ALPACA',feed:'SIP',
    adjustment:'RAW',ticker:row.ticker,receipt_sha256:receipt,bars:[{day:signal,close_usd:4.99}]}}
 }};
 return d;
}
test('evidence-backed economic exclusion does not force full fundamentals',()=>{
 const d=cheapEvidence();
 assert.equal(engine.choose(d).length,9);
 assert.ok(!engine.choose(d).some(r=>r.ticker===d.rows[0].ticker));
});
test('economic exclusion rejects generic, incomplete, unverified, wrong-day and wrong-instrument proof',()=>{
 const unstructured=synthetic();
 unstructured.rows[0].excluded='PRICE_BELOW_MINIMUM';
 assert.throws(()=>engine.choose(unstructured),/UNKNOWN_EXCLUSION/);
 for(const mutate of [
  x=>{x.rows[0].economic_exclusion=null;},
  x=>{x.rows[0].economic_exclusion.input.ticker=x.rows[1].ticker;},
  x=>{x.rows[0].economic_exclusion.input.cik=x.rows[1].cik;},
  x=>{x.rows[0].economic_exclusion.input.market.ticker=x.rows[1].ticker;},
  x=>{x.rows[0].economic_exclusion.input.market.bars[0].day='2026-12-31';},
  x=>{x.rows[0].economic_exclusion.signal_day='2026-12-31';},
  x=>{x.rows[0].economic_exclusion.input.market.bars[0].close_usd=5;},
  x=>{x.rows[0].economic_exclusion.input.market.feed='IEX';},
  x=>{x.rows[0].economic_exclusion.input.market.verified=false;},
  x=>{x.rows[0].economic_exclusion.input.market.receipt_sha256='bad';},
  x=>{x.rows[0].economic_exclusion.evidence.sip_receipt_sha256='c'.repeat(64);},
  x=>{x.rows[0].economic_exclusion.reason='ADV20_BELOW_MINIMUM';},
  x=>{x.rows[0].excluded='FINANCIAL';},
 ]){const d=cheapEvidence();mutate(d);assert.throws(()=>engine.choose(d),/UNVERIFIED_ECONOMIC_EXCLUSION/);}
});
