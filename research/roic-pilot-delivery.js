'use strict';
// Owner-only export. Accept only independently verified, immutable pilot journals.
// Output is sealed with the established MomentumCloud owner public key; no raw provider fields.
const fs=require('node:fs'),crypto=require('node:crypto'),path=require('node:path');
const {validatePilot,PILOT_VERSION}=require('../api/roic-usa');
const {encryptJournal}=require('./roic-us-first-fill');
const sha=x=>crypto.createHash('sha256').update(x).digest('hex');
function load(filename,expected){
 const bytes=fs.readFileSync(filename),digest=sha(bytes);
 if(!/^[a-f0-9]{64}$/.test(expected)||expected!==digest)throw Error('SOURCE_HASH_MISMATCH');
 return {doc:JSON.parse(bytes),digest};
}
const n=x=>{if(x===null||x===undefined||typeof x==='boolean'||String(x).trim()===''||!Number.isFinite(Number(x)))throw Error('INVALID_NUMERIC_FIELD');return Number(x)};
const ensure=(test,code)=>{if(!test)throw Error(code)};
const close=(a,b)=>Math.abs(a-b)<0.05;
function base(market,as_of,eligible,source,prelock){
 return {version:PILOT_VERSION[market],market,scope:'LIMITED_PILOT',mode:'PAPER_ONLY',broker_orders_enabled:false,initial_sek:25000,source_verified:true,full_market_screen_verified:false,feed:market==='SE'?'XSTO_VERIFIED':'CONSOLIDATED_VERIFIED',as_of,eligible_tickers:eligible,source_journal_sha256:source,prelock_sha256:prelock};
}
function seInitial(initial){
 const j=initial.doc;
 ensure(j.status==='BOOKED'&&j.paper_only===true&&j.strict_full_rank===false&&j.initial_sek===25000&&j.positions.length===9&&j.benchmark.verified===true&&j.benchmark.date===j.session,'INVALID_SE_INITIAL');
 const r={...base('SE',j.session,j.positions.map(p=>p.ticker),initial.digest,j.prelock_sha256),cash_sek:n(j.cash_sek),positions:j.positions.map(p=>({ticker:p.ticker,shares:p.shares,cost_sek:n(p.total_cost),value_sek:n(p.marked_value),price_as_of:j.session})),trades:j.positions.map(p=>({ticker:p.ticker,shares:p.shares,gross_sek:n(p.official_close)*p.shares,fee_sek:n(p.total_cost)-n(p.official_close)*p.shares,side:'BUY',day:j.session})),history:[{day:j.session,nav_sek:n(j.nav_sek),benchmark_return_pct:0}]};
 ensure(close(25000-r.trades.reduce((s,t)=>s+t.gross_sek+t.fee_sek,0),r.cash_sek),'SE_CASH_MISMATCH');
 return r;
}
function seTopup(initial,topup){
 const prior=seInitial(initial),j=topup.doc;
 ensure(['TOPUP_BOOKED','NO_AFFORDABLE_SHARE'].includes(j.status)&&j.paper_only===true&&j.strict_full_rank===false&&j.predecessor_sha256===initial.digest&&j.session>prior.as_of&&j.benchmark.verified===true&&j.benchmark.date===j.session,'INVALID_SE_TOPUP');
 const trades=j.topup_transactions.map(p=>({ticker:p.ticker,shares:p.shares,gross_sek:n(p.official_close)*p.shares,fee_sek:n(p.total_cost)-n(p.official_close)*p.shares,side:'BUY',day:j.session}));
 ensure(close(prior.cash_sek-trades.reduce((s,t)=>s+t.gross_sek+t.fee_sek,0),n(j.cash_sek)),'TOPUP_CASH_MISMATCH');
 return {...prior,source_journal_sha256:topup.digest,as_of:j.session,cash_sek:n(j.cash_sek),trades:prior.trades.concat(trades),positions:j.positions.map(p=>({ticker:p.ticker,shares:p.shares,cost_sek:n(p.total_cost),value_sek:n(p.marked_value),price_as_of:j.session})),history:prior.history.concat({day:j.session,nav_sek:n(j.nav_sek),benchmark_return_pct:n(j.benchmark_return_pct)})};
}
function usInitialAndMark(initial,mark){
 const a=initial.doc,j=mark.doc;
 ensure(a.status==='PAPER_EXECUTED_LOCKED_COHORT'&&a.not_full_strict_roic===true&&a.real_order===false&&a.source_data_mature===true&&a.rows.length===10&&j.status==='PAPER_MARK_ONLY'&&j.not_full_strict_roic===true&&j.real_order===false&&j.start_journal.sha256===initial.digest&&j.locked_selection_sha256===a.lock_sha256&&j.previous_session===a.execution_session&&j.holdings.length===a.holdings_count,'INVALID_US_JOURNALS');
 const trades=a.rows.filter(p=>p.status==='FILLED_PAPER').map(p=>{const g=n(p.entry_reference_usd)*p.shares*n(a.fx.entry_SEK_per_USD);return {ticker:p.ticker,shares:p.shares,gross_sek:g,fee_sek:n(p.exact_cost_sek)-g,side:'BUY',day:a.execution_session}});
 const costs=new Map(a.rows.filter(p=>p.status==='FILLED_PAPER').map(p=>[p.ticker,p]));
 const positions=j.holdings.map(p=>{const original=costs.get(p.ticker);ensure(original&&original.shares===p.shares,'US_HOLDING_MISMATCH');return {ticker:p.ticker,shares:p.shares,cost_sek:n(original.exact_cost_sek),value_sek:n(p.exact_value_sek),price_as_of:j.valuation_session}});
 ensure(close(25000-trades.reduce((s,t)=>s+t.gross_sek+t.fee_sek,0),n(a.exact_cash_remaining_sek)),'US_CASH_MISMATCH');
 const receivable=n(j.exact_close_nav_sek)-n(j.exact_cash_remaining_sek)-positions.reduce((s,p)=>s+p.value_sek,0);
 ensure(Math.abs(receivable)<0.00001,'US_RECEIVABLE_REQUIRES_EXPLICIT_RECONCILIATION');
 return {...base('US',j.valuation_session,a.rows.map(p=>p.ticker),mark.digest,a.lock_sha256),cash_sek:n(j.exact_cash_remaining_sek),positions,trades,history:[{day:a.execution_session,nav_sek:n(j.exact_previous_nav_sek),benchmark_return_pct:n(a.benchmark.return_pct)},{day:j.valuation_session,nav_sek:n(j.exact_close_nav_sek),benchmark_return_pct:n(j.benchmark.cumulative_return_pct)}]};
}
function seal(row,destination){
 const manifest={version:row.version,market:row.market,as_of:row.as_of,source_journal_sha256:row.source_journal_sha256,prelock_sha256:row.prelock_sha256};
 validatePilot(row,manifest,new Date().toISOString().slice(0,10),row.market);
 const publicKey=fs.readFileSync(path.join(__dirname,'../momentum2-storage-public.pem'));
 const box=encryptJournal(row,publicKey);
 const slug=row.market==='SE'?'roic-sverige':'roic-usa';
 fs.mkdirSync(path.join(destination,'data'),{recursive:true,mode:0o700});
 fs.writeFileSync(path.join(destination,'data',slug+'.enc.json'),JSON.stringify(box)+'\n',{flag:'wx',mode:0o600});
 fs.writeFileSync(path.join(destination,slug+'-manifest.json'),JSON.stringify(manifest)+'\n',{flag:'wx',mode:0o600});
 // No provider data on stdout.
 console.log('Validated '+row.market+' '+row.as_of+' limited-pilot digest '+row.source_journal_sha256+' (encrypted export)');
}
if(require.main===module){
 const [market,out,a,ah,b,bh]=process.argv.slice(2);
 ensure(['SE','US'].includes(market)&&out&&a&&ah,'USAGE: market output source1 sha1 [source2 sha2]');
 const first=load(a,ah),second=b?load(b,bh):null;
 if(market==='US')ensure(second,'US_MARK_REQUIRED');
 seal(market==='SE'?(second?seTopup(first,second):seInitial(first)):usInitialAndMark(first,second),out);
}
module.exports={load,seInitial,seTopup,usInitialAndMark,seal};
