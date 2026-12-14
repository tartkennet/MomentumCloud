'use strict';
const el=id=>document.getElementById(id);
const money=x=>Number.isFinite(x)?new Intl.NumberFormat('sv-SE',{style:'currency',currency:'SEK',maximumFractionDigits:2}).format(x):'Ej verifierat';
const number=x=>Number.isFinite(x)?String(x):'Ej verifierat';
function p(parent,txt){let e=document.createElement('p');e.textContent=txt;parent.append(e);return e}
function title(parent,txt){let e=document.createElement('h2');e.textContent=txt;parent.append(e)}
let loading=false;
function clearSections(){for(const id of ['models','trades','coverage','ranking','comparison','sources'])el(id).replaceChildren();}
async function load(){
  if(loading)return;
  loading=true;
  try{
    const res=await fetch('/api/momentum2-se',{cache:'no-store'});const d=await res.json();
    if(!res.ok||d.market!=='SE'||d.version!=='momentumcloud-2.0-se-20261208'||!d.delivery?.verified)throw Error((d.errors||[]).join(' · ')||'Aktuell svensk serverjournal kan inte hämtas.');
    clearSections();
    el('status').textContent=d.status+' / PAPER ONLY';
    el('freshness').textContent='Start: '+d.start_date+' · Journal: '+d.generated_at+' · Avsedd kursdag: '+(d.expected_price_as_of||'saknas')+' · Verifierad kursdag: '+(d.price_as_of||'saknas');
    el('errors').textContent=(d.errors||[]).join(' · ');
    for(const [m,a] of Object.entries(d.accounts)){
      const c=document.createElement('article');c.className='card';title(c,'Modell '+m+(m==='A'?' · Huvudportfölj':''));
      p(c,'Värde: '+money(a.nav_sek));p(c,'Kassa: '+money(a.cash_sek));p(c,'Avkastning sedan start: '+number(a.return_pct)+' %');
      p(c,'Dagsförändring: '+money(a.daily_change_sek));p(c,'Kostnader: '+money(a.fees_sek));p(c,'Innehav: '+a.positions.length+' / 10');
      p(c,'Vikter: '+Object.values(d.weights[m]).map(x=>Math.round(x*100)+' %').join(' / '));p(c,'Bokförda paper-affärer: '+a.trades.length);p(c,'Riskexponering: '+number(a.exposure_target===undefined?null:a.exposure_target*100)+' %');
      for(const row of a.positions)p(c,row.ticker+' · '+row.quantity+' st · '+money(row.value_sek)+' · Score '+number(row.score)+' · Kursdag '+(row.price_as_of||'ej verifierad'));
      for(const row of (a.pending?.orders||[]))p(c,'PLANERAD (ej bokförd): '+row.side+' '+row.quantity+' '+row.ticker);
      for(const row of a.trades)p(el('trades'),m+' · '+row.side+' '+row.quantity+' '+row.ticker+' · '+money(row.price_sek));
      el('models').append(c);
    }
    const s=d.screening||{};
    p(el('coverage'),'Totalt: '+number(s.total)+' · Analyserat: '+number(s.analyzed)+' · Verifierat kvalificerat: '+number(s.qualified)+' · Olöst: '+number(s.unresolved_inputs));
    p(el('coverage'),'Referensdatum: '+(s.universe_as_of||'saknas'));
    p(el('coverage'),'Preliminära dagskurser: '+number(s.provisional_same_day_quotes)+' · Daterade identitetsankare: '+number(s.dated_identity_anchor_matched));p(el('coverage'),'Preliminärt kvalificerade estimat: '+number(s.provisional_eligible_estimates)+' (inte verifierade köp)');
    if(s.production_metrics_used)p(el('coverage'),'Samma produktionsmotor för momentum- och riskmått; osäkra underlag markeras separat.');
    if(s.provisional_filter_reasons){const details=document.createElement('details');const sum=document.createElement('summary');sum.textContent='Orsaker till preliminära exkluderingar';details.append(sum);for(const [reason,count] of Object.entries(s.provisional_filter_reasons))p(details,reason+': '+count);el('coverage').append(details);}
    if(d.ranking_verification?.verified){
      el('ranking').textContent='Verifierad rankning · '+d.price_as_of;
      for(const [m,rows] of Object.entries(d.top50||{})){
        title(el('ranking'),'Modell '+m);
        for(const row of rows.slice(0,10))p(el('ranking'),row.rank+'. '+row.ticker+' · '+number(row.score)+' · '+money(row.price));
      }
    }
    if(!d.ranking_verification?.verified&&Object.keys(d.provisional_rankings||{}).length){
      el('ranking').textContent=d.provisional_rankings_note||'PRELIMINÄR MOMENTUMDIAGNOSTIK – delurval, inte köpsignaler. Fullständiga krav på marknadsvärde, likviditet och prisverifiering återstår.';
      for(const [m,rows] of Object.entries(d.provisional_rankings)){
        title(el('ranking'),'Modell '+m);
        for(const row of rows.slice(0,5))p(el('ranking'),row.rank+'. '+row.ticker+' · '+number(row.score)+' · '+money(row.price)+' · '+row.price_as_of+(Number.isFinite(row.exit_distance)?' · preliminärt riskavstånd '+money(row.exit_distance):''));
      }
    }
    el('comparison').textContent='OMX Stockholm GI: ' +d.benchmark.status+'. Backtest: '+d.historical_backtest.status;
    const q=d.research_diagnostic;
    if(q?.status==='PARTIAL_SAMPLE_REPLAY_NOT_VERIFIED_FULL_MARKET'){
      const c=el('comparison');title(c,'Femårstest – ofullständigt forskningsurval');
      p(c,q.from_day+' – '+q.to_day+' · '+q.screen_sessions+' börsdagar · '+q.sample_isins+' historiska instrument');
      p(c,q.interpretation_sv);
      for(const [m,a] of Object.entries(q.models)){
        const fmt=x=>Number.isFinite(x)?x.toLocaleString('sv-SE',{maximumFractionDigits:2})+' %':'Ej beräknat';
        p(c,'Modell '+m+': '+money(a.nav_sek)+' · '+fmt(a.stats.total_return_pct)+' · Max nedgång '+fmt(a.stats.max_drawdown_pct)+' · '+a.trades+' simulerade affärer · kostnader '+money(a.stats.trade_costs_sek));
      }
      p(c,'OMX Stockholm GI: '+q.omxsgi_return_pct.toLocaleString('sv-SE',{maximumFractionDigits:2})+' % · forskningskörning '+q.source_run);
      p(c,'Daterat börsuniversum '+q.reference_range.join('–')+' · preliminärt kvalificerade i delurval '+q.qualified_range.join('–')+'. Inga historiska simuleringar är bokförda paper-affärer.');
    }
    for(const [k,v] of Object.entries(d.sources||{}))p(el('sources'),k+': '+v.status+(v.as_of?' · '+v.as_of:'')+(Number.isFinite(v.same_day_source_close)?' · '+v.same_day_source_close+' preliminära dagskurser':''));
  }catch(e){clearSections();el('status').textContent='DELIVERY BLOCKED / PAPER ONLY';el('freshness').textContent='Aktuell verifierad journal saknas. Automatiskt återförsök.';el('errors').textContent=e.message;}
  finally{loading=false;}
}
load();setInterval(load,90000);
