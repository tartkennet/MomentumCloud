'use strict';
const {decryptEnvelope}=require('./momentum2.js');
const SOURCE='https://raw.githubusercontent.com/tartkennet/MomentumCloud/refs/heads/momentum2-se-observed-snapshots/public/data/momentum2-se.enc.json';
const VERSION='momentumcloud-2.0-se-20261208';
function validate(x){
  if(x.version!==VERSION||x.market!=='SE'||x.currency!=='SEK'||x.mode!=='PAPER_ONLY'||x.initial_sek!==25000||x.live_approved!==false||x.broker_orders_enabled!==false||Object.keys(x.accounts||{}).sort().join()!=='A,B,C'||!x.journal_evidence?.run)throw Error('INVALID_SE_COHORT');
  for(const a of Object.values(x.accounts))if(!Array.isArray(a.trades)||!Array.isArray(a.positions)||!Number.isFinite(a.cash_sek))throw Error('INVALID_SE_ACCOUNT');
  return x;
}
module.exports=async function(req,res){
  res.setHeader('Cache-Control','no-store');
  try{
    const response=await fetch(SOURCE+'?at='+Date.now(),{signal:AbortSignal.timeout(8000),headers:{'cache-control':'no-cache'}});
    if(!response.ok)throw Error('SOURCE_UNAVAILABLE');
    const x=validate(decryptEnvelope(await response.json()));
    return res.status(200).json({...x,delivery:{verified:true,source:'independent_encrypted_server_journal'}});
  }catch{return res.status(503).json({version:VERSION,market:'SE',status:'DELIVERY_BLOCKED',mode:'PAPER_ONLY',accounts:{},errors:['SWEDISH_JOURNAL_UNAVAILABLE']});}
};
module.exports.validate=validate;
