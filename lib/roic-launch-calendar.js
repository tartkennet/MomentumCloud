'use strict';
// Initial US pilot may start mid-cycle. NYSE/Nasdaq US 2026–27 published holidays.
// Do not guess sessions for years beyond this verified calendar.
const firstSignal='2026-12-17', firstFill='2026-12-18';
const holidays=new Set([
 '2026-12-25','2027-01-01','2027-01-18','2027-02-15','2027-03-26','2027-05-31',
 '2027-06-18','2027-07-05','2027-09-06','2027-11-25','2027-12-24',
]);
const earlyCloses=new Set(['2026-12-24','2027-11-26']);
const date=t=>typeof t==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(t)&&Number.isFinite(Date.parse(t))&&new Date(t).toISOString().slice(0,10)===t;
function isSession(d){
 return date(d)&&d>=firstSignal&&d<='2027-12-31'&&![0,6].includes(new Date(d).getUTCDay())&&!holidays.has(d);
}
function nextSession(d){
 if(!isSession(d))return null;
 for(let t=Date.parse(d)+864e5;t<=Date.parse('2027-12-31');t+=864e5){
  const n=new Date(t).toISOString().slice(0,10);
  if(isSession(n)) return n;
 }
 return null;
}
const localNY=new Intl.DateTimeFormat('sv-SE',{timeZone:'America/New_York',dateStyle:'short',timeStyle:'medium',hourCycle:'h23'});
function isFrozenBeforeFill(doc){
 const {signal_day:signal,fill_day:fill,signal_frozen_at:frozen}=doc;
 if(!fill||fill!==nextSession(signal)||typeof frozen!=='string'||!Number.isFinite(Date.parse(frozen))||new Date(frozen).toISOString()!==frozen||frozen<'2026-12-17T21:37:21.000Z')return false;
 const local=localNY.format(new Date(frozen));
 return local>=signal+' '+(earlyCloses.has(signal)?'13:00:00':'16:00:00') && local<fill+' 09:30:00';
}
module.exports={firstFill,nextSession,isFrozenBeforeFill};
