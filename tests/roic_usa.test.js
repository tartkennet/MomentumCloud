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
 const rows=Array.from({length:10},(_,i)=>({ticker:'Z'+i,sic:String(30+i)+'00',verified:true,filed_day:'2026-03-01',close_usd:50,adv20_usd:1e7,mcap_usd:2e9,roic:.2,leverage:.45,revenue_growth:.1,ebit_growth:.2,net_income:1e7,fcf:1e7,fcf_yield:.005}));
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

test('limited pilot is separately identified; never accepts a strict or mixed-market journal',()=>{
 const snap={...make(),version:api.PILOT_VERSION.US,market:'US',scope:'LIMITED_PILOT',eligible_tickers:['ABC'],full_market_screen_verified:false,feed:'CONSOLIDATED_VERIFIED',source_journal_sha256:'a'.repeat(64),prelock_sha256:'b'.repeat(64)};
 const m={version:snap.version,market:snap.market,source_journal_sha256:snap.source_journal_sha256,prelock_sha256:snap.prelock_sha256,as_of:snap.as_of};
 const result=api.validatePilot(snap,m,'2027-01-06');
 assert.equal(result.scope,'LIMITED_PILOT');assert.equal(result.cash_sek,22500);
 assert.equal(result.source_journal_sha256,undefined);assert.equal(result.full_market_screen_verified,false);
 assert.throws(()=>api.validate(snap,manifest,'2027-01-06'));
 assert.throws(()=>api.validatePilot({...snap,full_market_screen_verified:true},m,'2027-01-06'));
 assert.throws(()=>api.validatePilot(snap,{...m,source_journal_sha256:'c'.repeat(64)},'2027-01-06'));
 assert.throws(()=>api.validatePilot({...snap,trades:[{...snap.trades[0],shares:1}]},m,'2027-01-06'));
 assert.throws(()=>api.validatePilot(snap,m,'2027-01-06','SE'));
});
