'use strict';
const {generateKeyPairSync}=require('node:crypto');
module.exports=async function handler(req,res){
  res.setHeader('Cache-Control','no-store');
  if(process.env.MOMENTUM2_REPORT_PRIVATE_KEY)return res.status(404).json({error:'Setup finished'});
  const pair=generateKeyPairSync('rsa',{modulusLength:3072,
    publicKeyEncoding:{type:'spki',format:'pem'},privateKeyEncoding:{type:'pkcs8',format:'pem'}});
  return res.status(200).json(pair);
};
