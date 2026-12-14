'use strict';
const {decryptEnvelope}=require('./momentum2.js');
const {journalAtHead,reason}=require('../lib/momentum-journal-delivery');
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
    const {sha,envelope,manifest:m}=await journalAtHead('momentum2-se-observed-snapshots','public/data/momentum2-se.enc.json','sweden-manifest.json');
    const x=validate(decryptEnvelope(envelope));
    if(String(m.run)!==String(x.journal_evidence.run)||(m.attempt!=null&&String(m.attempt)!==String(x.journal_evidence.attempt))||(m.source_commit!=null&&m.source_commit!==x.journal_evidence.source_commit))throw Error('JOURNAL_MANIFEST_MISMATCH');
    return res.status(200).json({...x,research_diagnostic:research(),delivery:{verified:true,source:'independent_encrypted_server_journal',commit:sha}});

  }catch(error){const cause=reason(error);console.warn("MOMENTUM2_SE_DELIVERY",cause);return res.status(503).json({version:VERSION,market:'SE',status:'DELIVERY_BLOCKED',mode:'PAPER_ONLY',accounts:{},delivery:{verified:false,source:'unavailable'},errors:['SWEDISH_JOURNAL_UNAVAILABLE',cause]});}
};
module.exports.validate=validate;
