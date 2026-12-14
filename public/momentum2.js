'use strict';
const $=id=>document.getElementById(id);
const esc=value=>String(value??'—').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const number=(n,d=2)=>Number.isFinite(n)?new Intl.NumberFormat('sv-SE',{maximumFractionDigits:d,minimumFractionDigits:d}).format(n):'—';
const kr=n=>Number.isFinite(n)?number(n)+' kr':'—';
const pct=n=>Number.isFinite(n)?number(n)+' %':'—';
const time=value=>Number.isFinite(Date.parse(value))?new Intl.DateTimeFormat('sv-SE',{dateStyle:'short',timeStyle:'short',timeZone:'Europe/Stockholm'}).format(new Date(value)):'—';
const table=(heads,rows)=>rows.length?'<table><thead><tr>'+heads.map(h=>'<th scope="col">'+esc(h)+'</th>').join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join('')+'</tr>').join('')+'</tbody></table>':'<p class="caption">Inga observationer att visa.</p>';
function responsiveTable(heads, rows, extraClass=''){
  if(!rows.length)return table(heads,rows);
  return '<table class="responsive-table '+extraClass+'" role="table"><thead role="rowgroup"><tr role="row">'+
    heads.map(label=>'<th scope="col" role="columnheader">'+esc(label)+'</th>').join('')+
    '</tr></thead><tbody role="rowgroup">'+rows.map(row=>'<tr role="row">'+row.map((cell,index)=>
      '<td role="cell"><span class="mobile-label" aria-hidden="true">'+esc(heads[index])+'</span><span class="cell-value">'+cell+'</span></td>'
    ).join('')+'</tr>').join('')+'</tbody></table>';
}
const signed=(value,format)=>esc((value>0?'+':'')+format(value));
function performance(value, change){
  const direction=Number.isFinite(value)?(value>0?'gain':value<0?'loss':'neutral'):'neutral';
  return '<span class="holding-performance '+direction+'">'+signed(value,pct)+
    (Number.isFinite(change)?'<small>'+signed(change,kr)+'</small>':'')+'</span>';
}
const fact=(name,value)=>'<div><dt>'+esc(name)+'</dt><dd>'+esc(value)+'</dd></div>';
let data={accounts:{},top50:{},rankings:{},screening:{},errors:[]};
let allRanking={};
let rankingLoading=false;

function navigate(name){
  const valid=['overview','models','ranking','transactions','research','operations'];
  const selected=valid.includes(name)?name:'overview';
  for(const section of document.querySelectorAll('[data-panel]'))section.hidden=section.id!==selected;
  for(const link of document.querySelectorAll('nav [data-tab]')){
    if(link.dataset.tab===selected)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');
  }
}
function cards(items){
  return items.map(([name,value])=>'<article class="card"><p class="eyebrow">'+esc(name)+'</p><strong class="stat-number">'+esc(value)+'</strong></article>').join('');
}
function drawChart(){
  const colors=['#387da0','#548b71','#b77c38','#895f9e','#858d43'];
  const lines=Object.entries(data.accounts||{}).map(([m,a])=>{
    const rows=[...(a.curve||[])];
    if(a.valuation_point&&!rows.some(p=>p.date===a.valuation_point.date))rows.push(a.valuation_point);
    if(rows.length===1&&Number.isFinite(data.initial_sek))rows.unshift({date:'Start',nav_sek:data.initial_sek});
    return {name:'Modell '+m,rows};
  });
  lines.push(...Object.entries(data.benchmarks||{}).map(([name,b])=>({name,rows:b.status==='VERIFIED'?b.curve:[]})));
  const dates=[...new Set(lines.flatMap(l=>l.rows.map(r=>r.date)))].sort((a,b)=>a==='Start'?-1:b==='Start'?1:a.localeCompare(b));
  if(dates.length<2){$('chart').innerHTML='<p class="caption">Diagrammet börjar efter två observerade värderingar.</p>';$('legend').replaceChildren();return;}
  const values=lines.flatMap(l=>l.rows.map(r=>r.nav_sek)).filter(Number.isFinite);
  const low=Math.min(...values),high=Math.max(...values),span=high-low||1;
  const x=day=>40+dates.indexOf(day)/(dates.length-1)*940;
  const y=nav=>225-(nav-low)/span*180;
  $('chart').innerHTML='<svg role="img" aria-label="Observerat portföljvärde i SEK" viewBox="0 0 1020 280">'+
    '<text x="40" y="20" fill="currentColor">'+esc(kr(high))+'</text>'+
    lines.map((l,i)=>'<polyline fill="none" stroke="'+colors[i]+'" stroke-width="2.5" points="'+l.rows.filter(r=>Number.isFinite(r.nav_sek)).map(r=>x(r.date)+','+y(r.nav_sek)).join(' ')+'"/>').join('')+
    '<text x="40" y="265" fill="currentColor">'+esc(dates[0])+'</text><text x="870" y="265" fill="currentColor">'+esc(dates.at(-1))+'</text></svg>';
  $('legend').innerHTML='<div class="legend">'+lines.map((l,i)=>'<span style="--color:'+colors[i]+'">'+esc(l.name)+(l.rows.length?'':' · underlag saknas')+'</span>').join('')+'</div>';
}
function rankedRows(model){
  const common=new Map((data.universe_rows||[]).map(r=>[r.ticker,r]));
  return (data.rankings?.[model]||data.top50?.[model]||[]).map(r=>({...common.get(r.ticker),...r}));
}
async function fetchRanking(){
  if(data.delivery?.verified!==true){renderRanking();return;}
  const model=$('rank-model').value;
  if($('rank-count').value!=='all'){renderRanking();return;}
  if(allRanking[model]?.generation===data.generated_at){renderRanking();return;}
  if(rankingLoading)return;
  rankingLoading=true;
  $('rank-table').textContent='Hämtar den fullständiga rankningen…';
  try{
    const rows=[];
    let generation=null,total=1;
    while(rows.length<total){
      const response=await fetch('/api/momentum2?model='+model+'&offset='+rows.length+'&limit=500',{cache:'no-store'});
      const page=await response.json();
      if(!response.ok||page.delivery?.verified!==true||page.model!==model)throw new Error('Rankningen saknar verifierad leverans.');
      if(generation&&page.generation!==generation)throw new Error('Rankningen uppdaterades under hämtningen. En ny inläsning behövs.');
      generation=page.generation;total=page.total;
      if(!Array.isArray(page.rows)||(page.rows.length===0&&rows.length<total))throw new Error('Ofullständig rankning.');
      rows.push(...page.rows);
    }
    if(data.delivery?.verified!==true||data.generated_at!==generation)return;
    allRanking[model]={generation,rows};
    renderRanking();
  }catch(error){if(data.delivery?.verified===true)$('rank-table').textContent=error.message;}
  finally{rankingLoading=false;}
}
function renderRanking(){
  if(data.delivery?.verified!==true){
    $('rank-status').textContent='Verifierad journal saknas.';
    $('rank-table').replaceChildren();return;
  }
  const model=$('rank-model').value;
  const query=$('rank-search').value.trim().toUpperCase();
  const full=$('rank-count').value==='all'&&allRanking[model]?.generation===data.generated_at;
  let rows=(full?allRanking[model].rows:rankedRows(model)).filter(r=>!query||r.ticker.includes(query)||(r.name||'').toUpperCase().includes(query));
  if($('rank-count').value==='50')rows=rows.slice(0,50);
  $('rank-status').textContent=data.ranking_verification?.verified===true?
    'Verifierad screening. Rankningen är ett paper-underlag.':
    'Ofullständig screening: poängen gäller endast det verifierade delurvalet. Nya paper-köp är spärrade tills hela insamlingen och bolagstäckningen godkänts.';
  $('rank-table').innerHTML=responsiveTable(['Rank','Aktie','Poäng','1 mån','3 mån','6 mån','12 mån','Relativ styrka','Volatilitet','Volymkvot','Från topp','Sektor'],rows.map(r=>[
    esc(r.rank),'<strong>'+esc(r.ticker)+'</strong><small>'+esc(r.name)+'</small>',number(r.score),
    pct(r.r21*100),pct(r.r63*100),Number.isFinite(r.r126)?pct(r.r126*100):'—',Number.isFinite(r.r252)?pct(r.r252*100):'—',
    Number.isFinite(r.relative_strength_63)?pct(r.relative_strength_63*100):'—',pct(r.vol63*100),number(r.volume_ratio),pct(r.drawdown_from_high*100),
    esc(r.sector)+(r.overextension_warning?'<small>Förhöjd kortsiktig överhettning</small>':'')]));
}
function capitalPreview(){
  const capital=Number($('capital').value),fx=data.fx?.usdsek;
  const ranked=rankedRows('A');
  if(!Number.isFinite(capital)||capital<=0||!Number.isFinite(fx)||fx<=0){$('capital-preview').textContent='Inväntar verifierat urval och valutakurs.';return;}
  const sectors=new Map(),rows=[];
  for(const row of ranked){
    if(!Number.isFinite(row.score)||row.r63<=0||(sectors.get(row.sector)||0)>=3)continue;
    const p=row.price*fx*1.03;
    if(!Number.isFinite(p)||p<=0)continue;
    rows.push({ticker:row.ticker,quantity:1,price:p});
    sectors.set(row.sector,(sectors.get(row.sector)||0)+1);
    if(rows.length===10)break;
  }
  const reserve=r=>r.quantity*r.price+Math.max(fx,r.quantity*r.price*.0025)+r.quantity*r.price*.004;
  const minimum=rows.reduce((sum,r)=>sum+reserve(r),0);
  const budget=Math.max(capital,minimum);
  for(const row of rows)row.quantity=Math.max(1,Math.floor((budget/10-fx)/(row.price*1.0065)));
  let total=rows.reduce((sum,r)=>sum+reserve(r),0);
  while(total>budget+.001){
    const row=rows.filter(r=>r.quantity>1).sort((a,b)=>b.quantity*b.price-a.quantity*a.price)[0];
    if(!row)break;
    row.quantity=Math.max(1,row.quantity-Math.max(1,Math.ceil((total-budget)/(row.price*1.004))));
    total=rows.reduce((sum,r)=>sum+reserve(r),0);
  }
  const incomplete=data.ranking_verification?.verified!==true;
  $('capital-preview').innerHTML=(incomplete?'<p>Preliminärt delurval: hela screeningen återstår.</p>':'')+
    '<p>'+rows.length+' rankade positioner · minst en hel aktie per position: '+esc(kr(minimum))+
    ' · föreslagen köpreserv '+esc(kr(total))+' · kapitalunderskott '+esc(kr(Math.max(0,minimum-capital)))+
    ' · kvarvarande kassa '+esc(kr(Math.max(0,capital-total)))+'</p>'+
    table(['Aktie','Hela aktier','Köpreserv'],rows.map(r=>[esc(r.ticker),esc(r.quantity),esc(kr(reserve(r)))]))+
    '<p class="caption">Beloppen inkluderar courtage, valuta, exekveringskostnad och 3 procents kursmarginal. Ett underskott tar inte bort aktier ur denna kapitalplan. Kontonas faktiska affärer följer sin bokförda kassa och riskgränser.</p>';
}

function render(){
  const a=data.accounts?.A||{},s=a.statistics||{},c=data.screening||{};
  const marks=data.valuation_update||{};
  const provisional=data.provisional_close?.price_as_of===marks.target_close?data.provisional_close:null;
  const provisionalReady=['PROVISIONAL_CLOSE','PROVISIONAL_CLOSE_PARTIAL'].includes(provisional?.status)&&marks.status!=='CLOSE_VERIFIED';
  $('status').textContent=data.delivery?.verified?(marks.status==='CLOSE_VERIFIED'?'VÄRDERING · STÄNGNING VERIFIERAD':
    provisionalReady?'PRELIMINÄR STÄNGNING · EJ BOKFÖRD':marks.status==='CLOSE_PENDING'?'VÄRDERING · INVÄNTAR STÄNGNINGSKURSER':'PAPERPORTFÖLJ'):'VERIFIERAD JOURNAL SAKNAS';
  $('freshness').textContent=marks.status==='CLOSE_VERIFIED'
    ? 'Stängningsdatum '+marks.verified_close+' · hämtad '+time(marks.observed_at)
    : 'Senaste verifierade kursdag '+(marks.verified_close||'saknas')+(marks.target_close?' · inväntar '+marks.target_close:'')+(provisional?' · preliminär täckning '+provisional.covered+'/'+provisional.expected:'');
  $('error').textContent='Screening · '+(data.ranking_verification?.verified&&data.price_as_of===data.expected_price_as_of
    ? 'verifierad '+data.price_as_of : 'inväntar kompletta data för '+(data.expected_price_as_of||'senaste handelsdagen'))+
    (marks.close_error?' · Kurshämtningen försöker igen.':'');
  $('primary-metrics').innerHTML=cards([['Verifierat portföljvärde',kr(a.nav_sek)],['Sedan start (verifierat)',pct(s.total_return_pct)],['Dagsavkastning '+(marks.verified_close||'ej verifierad'),kr(s.daily_change_sek)+' · '+pct(s.daily_return_pct)],['Kassa',kr(a.cash_sek)]]);
  if(provisionalReady&&provisional.accounts?.A){const v=provisional.accounts.A;$('primary-metrics').innerHTML+=cards([['Preliminärt värde '+provisional.price_as_of,kr(v.nav_sek)],['Preliminär dagsförändring',kr(v.daily_change_sek)+' · '+pct(v.daily_return_pct)]]);}
  $('invested').textContent=(a.positions?.length||0)+' av 10 innehav · kassa '+pct(a.cash_pct);
  const delayed=p=>p.price_delayed||(
    p.price_source&&p.price_source!=='Massive daily close'&&Date.now()-Date.parse(p.price_as_of)>900000);
  const positions=v=>responsiveTable(['Bolag','Idag','Sedan köp','Antal','Kurs USD','Inköp USD','Värde','Valutapåverkan','Poäng','Exitnivå USD'],(v.positions||[]).map(p=>[
    '<strong class="holding-name">'+esc(p.name||p.ticker)+'</strong>'+(p.name&&p.name!==p.ticker?'<small>'+esc(p.ticker)+'</small>':''),
    performance(p.daily_return_pct,p.daily_change_sek),performance(p.return_pct),
    esc(p.quantity),number(p.price_usd)+'<small>'+esc(time(p.price_as_of))+(delayed(p)?' · fördröjd':'')+'</small>',
    number(p.purchase_price_usd),esc(kr(p.value_sek)),esc(kr(p.fx_effect_sek)),number(p.score),number(p.exit_level)]),'holdings-table');
  $('positions').innerHTML=positions(a);
  $('coverage').innerHTML=cards([['Totalt universum',number(c.total,0)],['Faktiskt analyserade',number(c.analyzed,0)],['Kvalificerade',number(c.qualified,0)],['Exkluderade',number(c.excluded,0)]]);
  $('scope').textContent=(c.scope||'Den första breda screeningen pågår. Saknade antal ersätts med streck.')+
    (Number.isFinite(c.unresolved_inputs)?' · '+c.unresolved_inputs+' poster har olösta datakrav. Verifierade bolagsprofiler '+number(c.profile_resolved,0)+' av '+number(c.profile_candidates,0)+'.':'');
  $('model-cards').innerHTML=Object.entries(data.accounts||{}).map(([m,v])=>'<article class="card"><p class="eyebrow">MODELL '+esc(m)+'</p><h2>'+esc(v.name)+'</h2><dl>'+
    fact('Portföljvärde',kr(v.nav_sek))+fact('Totalavkastning',pct(v.statistics?.total_return_pct))+fact('Kontantandel',pct(v.cash_pct))+
    fact('Verifierad dagsförändring '+(marks.verified_close||''),kr(v.statistics?.daily_change_sek)+' · '+pct(v.statistics?.daily_return_pct))+(provisionalReady&&provisional.accounts?.[m]?fact('Preliminärt värde '+provisional.price_as_of,kr(provisional.accounts[m].nav_sek))+fact('Preliminär dagsförändring',kr(provisional.accounts[m].daily_change_sek)+' · '+pct(provisional.accounts[m].daily_return_pct)):'')+
    fact('Marknadsregim',v.exposure_target===1?'RISK ON':'RISK OFF · gradvis exponering')+fact('Målexponering',pct(v.exposure_target*100))+fact('Bokförda köp och sälj',String(v.trades?.length||0))+
    '</dl><details><summary>Innehav</summary>'+positions(v)+'</details></article>').join('');
  $('benchmarks').innerHTML=Object.entries(data.benchmarks||{}).map(([name,b])=>'<p><strong>'+esc(name)+'</strong> · '+esc(b.status)+(b.reason?' · '+esc(b.reason):'')+'</p>').join('');
  const allTrades=Object.entries(data.accounts||{}).flatMap(([m,v])=>(v.trades||[]).map(t=>({...t,model:m}))).sort((a,b)=>b.recorded_at.localeCompare(a.recorded_at));
  $('trades').innerHTML=table(['Tid','Modell','Aktie','Sida','Antal','Kurs USD','USD/SEK','Kostnad SEK','Poäng','Skäl'],allTrades.map(t=>[esc(time(t.recorded_at)),esc(t.model),esc(t.ticker),esc(t.side),esc(t.quantity),number(t.price_usd),number(t.fx_usdsek,4),number(t.fees_sek),number(t.score),esc(t.reason)+'<small>Kurs från '+esc(time(t.quote_as_of))+' · '+esc(t.quote_source)+'</small>']));
  $('pending').innerHTML=Object.entries(data.accounts||{}).map(([m,v])=>'<details><summary>Modell '+esc(m)+' · '+(v.pending?.orders?.length||0)+' planerade affärer</summary>'+
    table(['Aktie','Sida','Antal','Skäl'],(v.pending?.orders||[]).map(o=>[esc(o.ticker),esc(o.side),esc(o.quantity),esc(o.reason)]))+
    '<p class="caption">'+esc(JSON.stringify(v.last_attempt||{}))+'</p></details>').join('');
  const metrics=[['Totalavkastning','total_return_pct',pct],['Dagsavkastning','daily_return_pct',pct],['5 sessioner','weekly_return_pct',pct],['21 sessioner','monthly_return_pct',pct],['252 sessioner','year_return_pct',pct],['Annualiserat','annualized_return_pct',pct],['Maximal nedgång','max_drawdown_pct',pct],['Sharpe, nollränta','sharpe',number],['Sortino, nollränta','sortino',number],['Volatilitet','volatility_pct',pct],['Vinnande stängda lotter','winning_trades_pct',pct],['Genomsnittlig vinst','average_win_sek',kr],['Genomsnittlig förlust','average_loss_sek',kr],['Handelsomsättning','turnover_pct',pct],['Totala handelskostnader','trade_costs_sek',kr],['Varav valutakostnader','fx_costs_sek',kr]];
  $('statistics').innerHTML=table(['Mått','A','B','C'],metrics.map(([label,key,format])=>[esc(label),...['A','B','C'].map(m=>esc(format(data.accounts?.[m]?.statistics?.[key])))]));
  const historical=data.historical_backtest||{};
  $('backtest').innerHTML='<p><strong>'+esc(historical.status||'DATA BLOCKED')+'</strong></p><p>'+esc(historical.reason||'Fullständiga historiska resultat kräver verifierade underlag för varje historiskt urval.')+'</p>'+
    '<ul>'+(historical.limitations||[]).map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>'+
    table(['År','Månadsurval','Blockerade'],(historical.input_coverage||[]).map(y=>[esc(y.year),esc(y.required_months),esc(y.blocked_months)]));
  const evaluation=data.evaluation||{};
  $('exclusions').innerHTML=table(['Orsak','Antal'],Object.entries(c.reasons||{}).sort((a,b)=>b[1]-a[1]).map(([name,count])=>[esc(name),esc(count)]));
  $('examples').innerHTML=table(['Aktie','Bedömning','Skäl'],(evaluation.named_examples||[]).map(r=>[esc(r.ticker),esc(r.status),esc(r.reason||'Samma urvalsregler som övriga universum')]));
  $('evaluation').innerHTML=table(['Aktie','1 mån','Trend från','Först identifierad','Tidigare spärr'],(evaluation.strongest_1m||[]).map(r=>[esc(r.ticker),esc(pct(r.return_1m*100)),esc(r.trend_start)+(r.trend_start_left_censored?' eller tidigare':''),esc(r.first_observed_at?time(r.first_observed_at):'Inväntar verifierad tidsstämpel'),esc(r.earlier_exclusion?.reason||'Ingen sparad spärr')]))+
    '<p>Förbättringar prövas historiskt före parameterändring.</p><ul>'+(evaluation.suggestions||[]).map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>'+
    table(['Modell','Såld aktie','Sedan försäljning'],(evaluation.early_exit_followup||[]).map(r=>[esc(r.model),esc(r.ticker),esc(pct(r.subsequent_price_change_pct))]));
  $('daily-report').innerHTML='<p>'+esc((a.positions?.length||0)+' innehav, '+(allTrades.filter(t=>t.session===data.price_as_of).length)+' affärer på kursdatumet och '+(c.qualified??'—')+' verifierade kandidater.')+'</p><p>Kassaskäl · '+esc(a.cash_reason||'Inväntar uppdatering')+'</p>';
  const op=data.operations||{};
  $('run-status').innerHTML=fact('Senast lyckade körning',time(data.last_success_at))+fact('Nästa planerade kursfönster',time(op.next_valuation))+fact('Nästa börsöppning',time(op.next_exchange_open))+
    fact('Nästa börsstängning',time(op.next_exchange_close))+fact('Nästa ombalansering',a.next_rebalance||(!a.trades?.length?data.start_date:'Inväntar journaluppdatering'))+fact('Bokföringskontroll',data.accounting_audit?.status||'Väntar')+fact('Källkörning',data.journal_evidence?.run||'Väntar');
  $('sources').innerHTML='<p>Historiska kurser · '+esc(data.source_capabilities?.historical_daily||'Inväntar kontroll')+'</p><p>Köp- och säljkurser · '+esc(data.source_capabilities?.intraday||'Inväntar kontroll')+'</p><p>Valutafix · '+esc(data.fx?.source||'—')+' · '+esc(data.fx?.date||'—')+'</p>'+
    table(['Källa','Status','Kursdatum'],(data.sources||[]).map(r=>[esc(r.source),esc(r.status),esc(r.as_of||r.available||'—')]));
  $('archives').innerHTML=(data.archive?.legacy_accounts||[]).map(a=>'<p><a href="'+esc(a.url)+'" target="_blank" rel="noopener noreferrer">'+esc(a.name)+'</a> · '+esc(a.commit.slice(0,8))+'</p>').join('')||'<p>Arkivet registreras vid den första produktionskörningen.</p>';
  renderRanking();drawChart();capitalPreview();
}
let journalLoading=false;
function unavailable(errors){
  data={accounts:{},top50:{},rankings:{},screening:{},errors:[]};allRanking={};
  $('status').textContent='DELIVERY BLOCKED · PAPER ONLY';
  $('freshness').textContent='Aktuell verifierad journal saknas. Automatiskt återförsök.';
  $('error').textContent=(errors||[]).filter(e=>typeof e==='string').join(' · ')||'Den aktuella journalen kunde inte hämtas.';
  for(const id of ['primary-metrics','positions','invested','coverage','scope','model-cards','benchmarks','trades','pending','statistics','backtest','exclusions','examples','evaluation','daily-report','run-status','sources','archives','chart','legend','capital-preview','rank-table'])$(id).replaceChildren();
  renderRanking();
}
async function load(){
  if(journalLoading)return;
  journalLoading=true;
  try{
    const response=await fetch('/api/momentum2',{cache:'no-store'});
    const result=await response.json();
    if(!response.ok||result.version!=='momentumcloud-2.0-20261201'||result.delivery?.verified!==true){
      unavailable(result.errors);return;
    }
    data=result;render();
  }catch{unavailable();}
  finally{journalLoading=false;}
}
for(const link of document.querySelectorAll('nav [data-tab]'))link.addEventListener('click',()=>navigate(link.dataset.tab));
window.addEventListener('hashchange',()=>navigate(location.hash.slice(1)));
for(const id of ['rank-model','rank-count'])$(id).addEventListener('change',fetchRanking);
$('rank-search').addEventListener('input',renderRanking);
$('capital-form').addEventListener('submit',e=>{e.preventDefault();capitalPreview();});
$('theme').addEventListener('click',()=>{const t=document.documentElement.dataset.theme==='dark'?'light':'dark';document.documentElement.dataset.theme=t;try{localStorage.setItem('momentum-theme',t);}catch{}});
try{document.documentElement.dataset.theme=localStorage.getItem('momentum-theme')||'light';}catch{}
navigate(location.hash.slice(1));load();setInterval(load,90000);
