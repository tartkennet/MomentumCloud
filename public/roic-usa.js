'use strict';
const sweden=document.currentScript?.dataset.market==='se';
const config=sweden?{endpoint:'/api/roic-usa?market=se',version:'roic-se-strict-direct-v1'}:{endpoint:'/api/roic-usa',version:'roic-us-strict-direct-2027-v1'};
const money=new Intl.NumberFormat('sv-SE',{style:'currency',currency:'SEK',maximumFractionDigits:0});
const percent=new Intl.NumberFormat('sv-SE',{style:'percent',signDisplay:'exceptZero',maximumFractionDigits:2});
const nFmt=new Intl.NumberFormat('sv-SE');
const el=id=>document.getElementById(id);
function displayRows(id,rows){
 const target=el(id);target.replaceChildren();
 for(const cells of rows){
   const tr=document.createElement('tr');
   cells.forEach((value,i)=>{
     const td=document.createElement(i===0?'th':'td');
     if(i===0)td.scope='row';
     td.textContent=String(value??'Saknas');
     tr.append(td);
   });
   target.append(tr);
 }
 el(id+'-wrap').hidden=rows.length===0;el(id+'-empty').hidden=rows.length!==0;
}
async function render(){
 try{
  const request=await fetch(config.endpoint,{cache:'no-store',credentials:'same-origin'});
  const data=await request.json();
  if(data.status==='AWAITING_FIRST_SIGNAL')return;
  if(!request.ok||data.version!==config.version||data.mode!=='PAPER_ONLY'||data.broker_orders_enabled!==false||data.status!=='VERIFIED_JOURNAL')throw Error('Not verified');
  el('paper-status').textContent='Senast verifierad: '+data.as_of;
  el('paper-note').textContent='Simulerad handel. En äldre värdering är inte dagens kurs.';
  el('value').textContent=money.format(data.nav_sek);
  el('return').textContent=percent.format(data.nav_sek/data.initial_sek-1);
  displayRows('positions',data.positions.map(p=>[p.ticker,nFmt.format(p.shares),money.format(p.cost_sek),p.price_as_of,money.format(p.value_sek),p.cost_sek>0?percent.format(p.value_sek/p.cost_sek-1):'Saknas']));
  displayRows('trades',data.trades.slice().reverse().map(t=>[t.day,t.ticker,t.side==='BUY'?'Köp':'Sälj',nFmt.format(t.shares),money.format(t.gross_sek),money.format(t.fee_sek)]));
  displayRows('history',data.history.slice().reverse().map(h=>[h.day,money.format(h.nav_sek),percent.format(h.nav_sek/data.initial_sek-1),h.benchmark_return_pct===null?'Saknas':percent.format(h.benchmark_return_pct/100)]));
 }catch(e){
  el('paper-status').textContent='Ingen verifierad journal tillgänglig';
  el('paper-note').textContent='Inga siffror eller affärer visas utan verifierad journal. Det betyder inte att modellens avkastning är noll.';
 }
}
render();
