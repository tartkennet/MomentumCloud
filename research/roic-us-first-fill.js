'use strict';
// Local simulated first allocation. No internet calls, provider order credentials or production writes.
// Consume independently verified manifests. Unit tests use a wholly synthetic fixture, never app data.
const {VERSION,validate}=require('../api/roic-usa');
const crypto=require('node:crypto'),zlib=require('node:zlib');
const {isFrozenBeforeFill}=require('../lib/roic-launch-calendar');
const {evaluateEconomicPrefilter,reportProvenance}=require('./roic-us-economic-prefilter');
const START=25000;
const fields=['close_usd','adv20_usd','mcap_usd','roic','leverage','revenue_growth','ebit_growth','net_income','fcf','fcf_yield'];
const symbol=t=>typeof t==='string' && /^[A-Z0-9][A-Z0-9.-]{0,11}$/.test(t);
const finite=Number.isFinite;
const positive=x=>finite(x)&&x>0;
function ensure(x,message){if(!x)throw Error(message)}
const ECONOMIC_REASONS=new Set(['PRICE_BELOW_MINIMUM','ADV20_BELOW_MINIMUM','MARKET_CAP_BELOW_MINIMUM']);
function sameReceipt(expected,claimed){
  if(!claimed||typeof claimed!=='object'||Array.isArray(claimed))return false;
  const keys=Object.keys(expected);
  return Object.keys(claimed).length===keys.length&&keys.every(k=>Object.hasOwn(claimed,k)&&claimed[k]===expected[k]);
}
function verifiedEconomicExclusion(row,signal){
  const g=row.economic_exclusion;
  if(!g||!ECONOMIC_REASONS.has(g.reason)||g.signal_day!==signal||g.ticker!==row.ticker||
      !g.input||g.input.ticker!==row.ticker||g.input.cik!==row.cik)return false;
  // Do not trust caller-supplied flags or pre-computed threshold values. Recheck
  // the proved raw-SIP and, for market cap, dated SEC share and corporate-action inputs.
  // Independent source attestation and before-session lock remain upstream gates.
  const audit=evaluateEconomicPrefilter(g.input,signal);
  return audit.status==='excluded'&&audit.signal_day===signal&&audit.ticker===row.ticker&&
    audit.reason===g.reason&&sameReceipt(audit.evidence,g.evidence);
}
function choose(doc){
  ensure(doc?.version===VERSION&&doc.mode==='PAPER_ONLY'&&doc.broker_orders_enabled===false&&isFrozenBeforeFill(doc)&&doc.sip===true&&doc.rights_confirmed_for_private_derived_use===true&&doc.source_verified===true&&doc.all_universe_reconciled===true&&positive(doc.signal_fx),'UNVERIFIED_FORMATION');
  ensure(Array.isArray(doc.rows)&&Number.isSafeInteger(doc.declared_universe_count)&&doc.declared_universe_count>=10&&doc.declared_universe_count===doc.rows.length,'UNIVERSE_NOT_RECONCILED');
  const SIGNAL=doc.signal_day;
  let seen=new Set(), candidates=[];
  for(const r of doc.rows){
    ensure(r&&symbol(r.ticker)&&!seen.has(r.ticker)&&r.verified===true,'UNVERIFIED_OR_DUPLICATE_INSTRUMENT');
    seen.add(r.ticker);
    if(Object.hasOwn(r,'economic_exclusion')){
      ensure(!r.excluded&&verifiedEconomicExclusion(r,SIGNAL),'UNVERIFIED_ECONOMIC_EXCLUSION');
      continue;
    }
    if(r.excluded){
      ensure(['FINANCIAL','MULTIPLE_COMMON_CLASSES','WRONG_SECURITY_TYPE','WRONG_EXCHANGE'].includes(r.excluded),'UNKNOWN_EXCLUSION');
      continue;
    }
    ensure(/^\d{4}$/.test(r.sic||'')&&r.filing?.filed_day===r.filed_day&&r.filing?.period_end===r.period_end&&reportProvenance(r.filing,r.cik,SIGNAL)&&fields.every(f=>finite(r[f]))&&r.leverage>=0,'MISSING_OR_LATE_SCREENING_INPUT');
    if(r.close_usd>=5&&r.adv20_usd>=5e6&&r.mcap_usd>=1e9&&r.roic>=.10&&r.leverage<=1.5&&r.revenue_growth>0&&r.ebit_growth>0&&r.net_income>0&&r.fcf>0&&r.fcf_yield>0)candidates.push(r);
  }
  const metrics=[['roic',.4],['fcf_yield',.4],['revenue_growth',.2]];
  const sorted=metrics.map(([k])=>candidates.map(r=>r[k]).sort((a,b)=>a-b));
  const score=r=>metrics.reduce((v,[k,w],i)=>v+w*(sorted[i].filter(x=>x<r[k]).length+sorted[i].filter(x=>x<=r[k]).length)/(2*sorted[i].length),0);
  const ranked=candidates.map(r=>({...r,score:score(r)})).sort((a,b)=>b.score-a.score||(a.ticker<b.ticker?-1:1));
  const sectors=new Map(),out=[];
  for(const r of ranked){
    const sec=r.sic.slice(0,2);
    if((sectors.get(sec)||0)>=2||r.close_usd*doc.signal_fx>START*.115)continue;
    out.push(r);sectors.set(sec,(sectors.get(sec)||0)+1);
    if(out.length===10)break;
  }
  return out;
}
function createFirstJournal(doc,manifest){
  const ranked=choose(doc);
  const FILL=doc.fill_day;
  ensure(ranked.length>0&&positive(doc.open_fx)&&positive(doc.close_fx)&&Array.isArray(doc.fills),'NO_VERIFIED_FILLS');
  const map=new Map(doc.fills.map(f=>[f.ticker,f]));
  ensure(map.size===doc.fills.length,'DUPLICATE_FILL_INPUT');
  let cash=START;const positions=[],trades=[];
  const budget=START/10; // fixed slots; intentionally leaves cash if fewer than ten qualify
  for(const r of ranked){
    const f=map.get(r.ticker);
    ensure(f?.day===FILL&&f?.verified===true&&positive(f.open_usd)&&positive(f.close_usd),'MISSING_SAME_SESSION_PRICE');
    const p=f.open_usd*doc.open_fx;
    let q=Math.floor(budget/p);
    const fee=n=>Math.max(doc.open_fx,n*p*.0025)+n*p*(.0025+.0005);
    while(q>0&&(q*p+fee(q)>budget||q*p+fee(q)>cash))q--;
    if(!q)continue;
    const gross=q*p,cost=fee(q);cash-=gross+cost;
    positions.push({ticker:r.ticker,shares:q,cost_sek:gross+cost,value_sek:q*f.close_usd*doc.close_fx,price_as_of:FILL});
    trades.push({ticker:r.ticker,shares:q,side:'BUY',day:FILL,gross_sek:gross,fee_sek:cost});
  }
  ensure(trades.length>0,'NO_FINANCEABLE_ORDERS');
  const out={version:VERSION,mode:'PAPER_ONLY',broker_orders_enabled:false,initial_sek:START,source_verified:true,feed:'SIP',screen_verified:true,as_of:FILL,cash_sek:cash,positions,trades,history:[{day:FILL,nav_sek:cash+positions.reduce((a,p)=>a+p.value_sek,0),benchmark_return_pct:null}],journal_evidence:manifest};
  validate(out,manifest,FILL);
  return out;
}
function encryptJournal(data,publicKey){
  const key=crypto.randomBytes(32),nonce=crypto.randomBytes(12);
  const cipher=crypto.createCipheriv('aes-256-gcm',key,nonce);
  cipher.setAAD(Buffer.from('momentum2-private-v1'));
  const encrypted=Buffer.concat([cipher.update(zlib.gzipSync(Buffer.from(JSON.stringify(data)))),cipher.final(),cipher.getAuthTag()]);
  return {format:'M2E1',key:crypto.publicEncrypt({key:publicKey,oaepHash:'sha256',padding:crypto.constants.RSA_PKCS1_OAEP_PADDING},key).toString('base64'),nonce:nonce.toString('base64'),ciphertext:encrypted.toString('base64')};
}
module.exports={choose,createFirstJournal,encryptJournal};
