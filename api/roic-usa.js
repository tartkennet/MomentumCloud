'use strict';
const {decryptEnvelope}=require('./momentum2');
const {journalAtHead,reason}=require('../lib/momentum-journal-delivery');
const VERSION='roic-us-strict-direct-2027-v1';
const {firstFill}=require('../lib/roic-launch-calendar');
const INITIAL=25000;
const SE_VERSION='roic-se-strict-direct-v1';
const PILOT_VERSION={US:'roic-us-limited-pilot-v1',SE:'roic-se-limited-pilot-v1'};
const digest=s=>typeof s==='string'&&/^[0-9a-f]{64}$/.test(s);
const matchDate=d=>typeof d==='string' && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0,10)===d;
const cash=x=>typeof x==='number' && Number.isFinite(x) && x>=0;
const signed=x=>typeof x==='number' && Number.isFinite(x);
const ticker=s=>typeof s==='string' && /^[A-Z0-9][A-Z0-9.-]{0,11}$/.test(s);
const positiveInt=n=>Number.isSafeInteger(n)&&n>0;
const identity={version:VERSION,mode:'PAPER_ONLY',broker_orders_enabled:false,initial_sek:INITIAL};
function validate(row,manifest,now=new Date().toISOString().slice(0,10),market='US'){
  const version=market==='SE'?SE_VERSION:VERSION;
  const feed=market==='SE'?'XSTO_VERIFIED':'SIP';
  if(!row||row.version!==version||row.mode!=='PAPER_ONLY'||row.broker_orders_enabled!==false||row.initial_sek!==INITIAL||
     row.source_verified!==true||row.feed!==feed||row.screen_verified!==true||
     !row.journal_evidence||!manifest||!/^\d+$/.test(String(manifest.run))||!/^\d+$/.test(String(manifest.attempt))||
     !/^[0-9a-f]{40}$/.test(manifest.source_commit||'')||
     String(row.journal_evidence.run)!==String(manifest.run)||String(row.journal_evidence.attempt)!==String(manifest.attempt)||
     row.journal_evidence.source_commit!==manifest.source_commit||!matchDate(row.as_of)||row.as_of<firstFill||row.as_of>now||
     !Array.isArray(row.positions)||row.positions.length>10||!Array.isArray(row.trades)||row.trades.length<1||row.trades.length>500||
     !Array.isArray(row.history)||row.history.length>2600||!row.history.length||!cash(row.cash_sek))throw Error('INVALID_ROIC_JOURNAL');
  return validateBalances(row,version);
}
function validateBalances(row,version){
  const positions=row.positions.map(p=>{
    if(!p||!ticker(p.ticker)||!positiveInt(p.shares)||!cash(p.cost_sek)||!cash(p.value_sek)||p.price_as_of!==row.as_of)throw Error('INVALID_ROIC_POSITION');
    return {ticker:p.ticker,shares:p.shares,cost_sek:p.cost_sek,value_sek:p.value_sek,price_as_of:p.price_as_of};
  });
  const trades=row.trades.map(t=>{
    if(!t||!ticker(t.ticker)||!positiveInt(t.shares)||!cash(t.gross_sek)||!cash(t.fee_sek)||
       !['BUY','SELL'].includes(t.side)||!matchDate(t.day)||t.day<firstFill||t.day>row.as_of)throw Error('INVALID_ROIC_TRADE');
    return {ticker:t.ticker,shares:t.shares,side:t.side,day:t.day,gross_sek:t.gross_sek,fee_sek:t.fee_sek};
  });
  if(new Set(positions.map(p=>p.ticker)).size!==positions.length)throw Error('DUPLICATE_ROIC_POSITION');
  const history=row.history.map((point,i)=>{
    if(!point||!matchDate(point.day)||point.day<firstFill||point.day>row.as_of||
       (i&&point.day<=row.history[i-1].day)||!cash(point.nav_sek)||
       (point.benchmark_return_pct!==null&&!signed(point.benchmark_return_pct)))throw Error('INVALID_ROIC_NAV');
    return {day:point.day,nav_sek:point.nav_sek,benchmark_return_pct:point.benchmark_return_pct};
  });
  const last=history.at(-1), holdings=positions.reduce((a,p)=>a+p.value_sek,0);
  // A journal can include a verified receivable only if it is included explicitly.
  const receivable=row.receivable_sek??0;
  if(!cash(receivable)||last.day!==row.as_of||Math.abs(last.nav_sek-(holdings+row.cash_sek+receivable))>.05)throw Error('NAV_DOES_NOT_BALANCE');
  return {...identity,version,status:'VERIFIED_JOURNAL',as_of:row.as_of,nav_sek:last.nav_sek,cash_sek:row.cash_sek,receivable_sek:receivable,positions,trades,history:history.slice(-366)};
}
// Distinct journal identity: never represent a limited cohort as a full-market screen.
function validatePilot(row,manifest,now=new Date().toISOString().slice(0,10),market='US'){
  const version=PILOT_VERSION[market], feed=market==='SE'?'XSTO_VERIFIED':'CONSOLIDATED_VERIFIED';
  if(!row||row.version!==version||row.market!==market||row.scope!=='LIMITED_PILOT'||
     row.mode!=='PAPER_ONLY'||row.broker_orders_enabled!==false||row.initial_sek!==INITIAL||
     row.source_verified!==true||row.full_market_screen_verified!==false||row.feed!==feed||
     !manifest||manifest.version!==version||manifest.market!==market||
     !digest(row.source_journal_sha256)||row.source_journal_sha256!==manifest.source_journal_sha256||
     !digest(row.prelock_sha256)||row.prelock_sha256!==manifest.prelock_sha256||
     row.as_of!==manifest.as_of||!matchDate(row.as_of)||row.as_of<firstFill||row.as_of>now||
     !Array.isArray(row.positions)||!row.positions.length||row.positions.length>10||
     !Array.isArray(row.trades)||row.trades.length<1||row.trades.length>500||
     !Array.isArray(row.history)||row.history.length>2600||!row.history.length||
     !cash(row.cash_sek))throw Error('INVALID_PILOT_JOURNAL');
  if(!Array.isArray(row.eligible_tickers)||!row.eligible_tickers.length||row.eligible_tickers.length>10||
     new Set(row.eligible_tickers).size!==row.eligible_tickers.length||!row.eligible_tickers.every(ticker))throw Error('INVALID_PILOT_UNIVERSE');
  const permitted=new Set(row.eligible_tickers);
  const data=validateBalances(row,version);
  if(data.trades.some(t=>!permitted.has(t.ticker))||data.positions.some(p=>!permitted.has(p.ticker)))throw Error('OUTSIDE_PILOT_LOCK');
  // A paper pilot is independently booked: aggregate trade quantities must equal holdings.
  const quantities=new Map();
  for(const t of data.trades){
    const q=(quantities.get(t.ticker)||0)+(t.side==='BUY'?t.shares:-t.shares);
    if(q<0)throw Error('INVALID_PILOT_QUANTITY');
    quantities.set(t.ticker,q);
  }
  for(const p of data.positions){
    if(['SPY','QQQ'].includes(p.ticker)||quantities.get(p.ticker)!==p.shares)throw Error('INVALID_PILOT_POSITION');
    quantities.delete(p.ticker);
  }
  if([...quantities.values()].some(q=>q!==0))throw Error('INVALID_PILOT_QUANTITY');
  return {...data,scope:'LIMITED_PILOT',full_market_screen_verified:false};
}
function journalHandler(market='US',pilot=false){
  const isSE=market==='SE';
  const viewIdentity={...identity,version:pilot?PILOT_VERSION[market]:isSE?SE_VERSION:VERSION,...(pilot?{scope:'LIMITED_PILOT',full_market_screen_verified:false}:{})};
  const slug=isSE?'roic-sverige':'roic-usa';
  return async function handler(req,res) {
  res.setHeader('Cache-Control','private, no-store');
  if(req.method&&req.method!=='GET')return res.status(405).json({status:'READ_ONLY'});
  try {
    const {envelope,manifest}=await journalAtHead(slug+(pilot?'-pilot-observed':'-paper-observed'),'data/'+slug+'.enc.json',slug+'-manifest.json');
    return res.status(200).json((pilot?validatePilot:validate)(decryptEnvelope(envelope),manifest,undefined,market));
  } catch(e) {
    const code=reason(e);
    if(code==='CURRENT_BRANCH_HTTP_404')return res.status(200).json({...viewIdentity,status:'AWAITING_FIRST_SIGNAL',as_of:null,nav_sek:null,positions:[],trades:[],history:[]});
    console.warn('ROIC_'+market+'_JOURNAL',code);
    return res.status(503).json({...viewIdentity,status:'NO_VERIFIED_JOURNAL',as_of:null,nav_sek:null,positions:[],trades:[],history:[]});
  }
  };
}
const usHandler=journalHandler();
const seHandler=journalHandler('SE');
const usPilot=journalHandler('US',true),sePilot=journalHandler('SE',true);
module.exports=(req,res)=>req.query?.pilot==='1'?(req.query?.market==='se'?sePilot(req,res):usPilot(req,res)):(req.query?.market==='se'?seHandler(req,res):usHandler(req,res));
module.exports.validatePilot=validatePilot;
module.exports.PILOT_VERSION=PILOT_VERSION;
module.exports.journalHandler=journalHandler;
module.exports.SE_VERSION=SE_VERSION;
module.exports.validate=validate;
module.exports.VERSION=VERSION;
