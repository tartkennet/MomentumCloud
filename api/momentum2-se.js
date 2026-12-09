'use strict';
const {decryptEnvelope}=require('./momentum2.js');
const ROOT='https://raw.githubusercontent.com/tartkennet/MomentumCloud/';
const REF='https://api.github.com/repos/tartkennet/MomentumCloud/git/ref/heads/momentum2-se-observed-snapshots';
const request=url=>fetch(url,{signal:AbortSignal.timeout(8000),headers:{'cache-control':'no-cache','user-agent':'MomentumCloud-owner-journal'}});
const VERSION='momentumcloud-2.0-se-20261208';
const researchEnvelope=require('../research/se-diagnostic.enc.json');
function research(){
  try{const x=decryptEnvelope(researchEnvelope);if(x.status!=='PARTIAL_SAMPLE_REPLAY_NOT_VERIFIED_FULL_MARKET'||x.market!=='SE'||x.production_mutated!==false||x.broker_orders_enabled!==false||!x.source_run||Object.keys(x.models||{}).sort().join()!=='A,B,C')return null;return x;}catch{return null;}
}
function validate(x){
  if(x.version!==VERSION||x.market!=='SE'||x.currency!=='SEK'||x.mode!=='PAPER_ONLY'||x.initial_sek!==25000||x.live_approved!==false||x.broker_orders_enabled!==false||Object.keys(x.accounts||{}).sort().join()!=='A,B,C'||!x.journal_evidence?.run)throw Error('INVALID_SE_COHORT');
  for(const a of Object.values(x.accounts))if(!Array.isArray(a.trades)||!Array.isArray(a.positions)||!Number.isFinite(a.cash_sek))throw Error('INVALID_SE_ACCOUNT');
  return x;
}
module.exports=async function(req,res){
  res.setHeader('Cache-Control','no-store');
  try{
    const head=await request(REF+'?at='+Date.now());
    if(!head.ok)throw Error('CURRENT_REF_UNAVAILABLE');
    const sha=(await head.json())?.object?.sha;
    if(!/^[a-f0-9]{40}$/.test(sha||''))throw Error('INVALID_CURRENT_REF');
    const [response,manifest]=await Promise.all([request(ROOT+sha+'/public/data/momentum2-se.enc.json'),request(ROOT+sha+'/sweden-manifest.json')]);
    if(!response.ok||!manifest.ok)throw Error('SOURCE_UNAVAILABLE');
    const x=validate(decryptEnvelope(await response.json())), m=await manifest.json();
    if(String(m.run)!==String(x.journal_evidence.run))throw Error('JOURNAL_MANIFEST_MISMATCH');
    return res.status(200).json({...x,research_diagnostic:research(),delivery:{verified:true,source:'independent_encrypted_server_journal',commit:sha}});

  }catch{return res.status(503).json({version:VERSION,market:'SE',status:'DELIVERY_BLOCKED',mode:'PAPER_ONLY',accounts:{},errors:['SWEDISH_JOURNAL_UNAVAILABLE']});}
};
module.exports.validate=validate;
