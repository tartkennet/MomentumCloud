'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const {evaluateEconomicPrefilter:gate,prior20,reportProvenance,evidenceDigest}=require('../research/roic-us-economic-prefilter');
const signal='2026-12-17';
const evidence='a'.repeat(64), accession='0000123456-26-000023';
function sample({close=50,volume=200000,shares=40000000}={}){
 const row={
  ticker:'EXM',cik:'0000123456',
  market:{verified:true,provider:'ALPACA',feed:'SIP',adjustment:'RAW',ticker:'EXM',receipt_sha256:evidence,
    bars:prior20(signal).map(day=>({day,close_usd:close,volume}))},
  filing:{verified:true,source:'SEC_EDGAR',form:'10-K',cik:'0000123456',
    acceptance:'',accepted_at:'2026-02-20T21:59:07.000Z',filed_day:'2026-02-20',period_end:'2025-12-31',
    accession,receipt_sha256:evidence,shares:{accession,day:'2026-02-12',count:shares,
      tag:'EntityCommonStockSharesOutstanding',consolidated_unambiguous:true,share_class_verified:true}},
  splits:{verified:true,ticker:'EXM',from_day:'2026-02-12',through_day:signal,receipt_sha256:evidence,events:[]},
 };
 return row;
}
test('verified calendar includes early close and excludes the Thanksgiving holiday',()=>{
 const s=prior20(signal);
 assert.equal(s.length,20);
 assert.equal(s[0],'2026-11-19');
 assert.equal(s[19],signal);
 assert(s.includes('2026-11-27'));
 assert(!s.includes('2026-11-26'));
 assert.equal(prior20('2026-12-19'),null);
 assert.equal(prior20('2028-01-03'),null);
});
test('confirmed raw signal price below $5 excludes without fabricating fundamentals',()=>{
 const row=sample({close:4.99});
 row.market.bars=[{day:signal,close_usd:4.99}];delete row.filing;delete row.splits;
 const r=gate(row,signal);
 assert.equal(r.reason,'PRICE_BELOW_MINIMUM');
 assert.equal(r.verified_value,4.99);
 assert.equal(r.evidence.sip_receipt_sha256,evidence);
 row.market.feed='IEX';assert.equal(gate(row,signal).status,'needs_evidence');
});
test('complete 20-day ADV is computed from raw close times volume, not VWAP',()=>{
 const row=sample({close:50,volume:95000});
 row.market.bars.forEach(r=>{r.vwap_usd=100;});
 assert.equal(gate(row,signal).reason,'ADV20_BELOW_MINIMUM');
 assert.equal(gate(row,signal).verified_value,4750000);
 row.market.bars.splice(0,1);
 assert.equal(gate(row,signal).status,'needs_evidence');
});
test('duplicate, malformed, missing, or foreign-date bars cannot create economic exclusion',()=>{
 const vals=[{day:signal,close_usd:4.99},{day:signal,close_usd:4.99,volume:100}];
 const row=sample();
 row.market.bars=vals;assert.equal(gate(row,signal).status,'needs_evidence');
 row.market.bars=[{day:'2026-12-21',close_usd:4.99}];assert.equal(gate(row,signal).status,'needs_evidence');
 row.market.bars=[{day:signal,close_usd:'4.99'}];assert.equal(gate(row,signal).status,'needs_evidence');
 row.market.bars=[{day:signal,close_usd:4.99,volume:-1}];assert.equal(gate(row,signal).status,'needs_evidence');
});
test('market cap uses exact 10-K accession, shares and split receipt',()=>{
 const row=sample({shares:15000000});
 const r=gate(row,signal);
 assert.equal(r.reason,'MARKET_CAP_BELOW_MINIMUM');
 assert.equal(r.verified_value,750000000);
 assert.equal(r.evidence.exact_accession,accession);
 row.splits.events.push({day:'2026-08-06',numerator:2,denominator:1});
 assert.equal(gate(row,signal).mcap_usd,1500000000);
 row.splits.events.push({day:'2026-02-18',numerator:2,denominator:1});
 assert.equal(gate(row,signal).status,'needs_evidence');
});
test('an exact filing must precede the signal, be original, and have fiscal period age <=540d',()=>{
 const row=sample({shares:5000000});
 const f=row.filing;
 f.filed_day=signal;f.accepted_at='2026-12-17T00:01:00.000Z';
 assert.equal(reportProvenance(f,row.cik,signal),false);
 assert.equal(gate(row,signal).status,'needs_evidence');
 f.filed_day='2026-02-20';f.accepted_at='2026-02-20T21:59:07.000Z';
 f.period_end='2025-04-30';
 assert.equal(gate(row,signal).status,'needs_evidence');
 f.period_end='2025-12-31';f.form='10-K/A';
 assert.equal(gate(row,signal).status,'needs_evidence');
 f.form='10-K';f.shares.accession='0000123456-25-000023';
 assert.equal(gate(row,signal).status,'needs_evidence');
});
test('equality passes the frozen thresholds but grants no portfolio entry',()=>{
 const row=sample({close:5,volume:1000000,shares:200000000});
 const r=gate(row,signal);
 assert.equal(r.status,'eligible_for_fundamentals');
 assert.equal(r.adv20_usd,5000000);
 assert.equal(r.mcap_usd,1000000000);
 assert.equal(r.close_usd,5);
 assert.equal(r.trades,undefined);
 assert.equal(evidenceDigest(row).length,64);
});
