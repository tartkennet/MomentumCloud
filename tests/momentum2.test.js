const test = require('node:test');
const assert = require('node:assert/strict');
const handler = require('../api/momentum2');
const initial = require('../public/data/momentum2.json');

test('only the registered SEK paper cohort is accepted', () => {
  assert.equal(handler.validate(initial), initial);
  assert.throws(() => handler.validate({...initial, broker_orders_enabled:true}));
  assert.throws(() => handler.validate({...initial, initial_sek:20000}));
  assert.throws(() => handler.validate({...initial, start_date:'2026-11-09'}));
});
test('delivery cannot silently upgrade a dated fallback to a current journal', async t => {
  t.mock.method(global,'fetch',async () => { throw new Error('offline'); });
  const response = {setHeader(){},status(code){this.code=code;return this;},json(body){this.body=body;return this;}};
  await handler({},response);
  assert.equal(response.code,503);
  assert.equal(response.body.delivery.verified,false);
  assert.equal(response.body.broker_orders_enabled,false);
  assert.deepEqual(response.body.accounts,{});
  assert.ok(response.body.errors.includes('CURRENT_JOURNAL_UNAVAILABLE'));
});
test('the run monitor treats a failed refresh as a missed deadline', () => {
  const now=Date.parse('2026-12-02T15:00:00Z');
  const stale=handler.timing({...initial,last_success_at:'2026-11-30T20:00:00Z'},now);
  assert.equal(stale.delayed,true);
  assert.ok(Date.parse(stale.next_attempt)>now);
  assert.equal(handler.timing({...initial,last_success_at:'2026-12-02T14:00:00Z'},now).delayed,false);
});

test('full-universe pages preserve metrics and bound the primary dashboard payload', () => {
  const common = Array.from({length: 1600}, (_, i) => ({ticker:'T'+i,r21:.1,r63:.2,price:20,name:'Example'}));
  const rows = common.map((r, i) => ({ticker:r.ticker,rank:i+1,score:99-i/20}));
  const report = {...initial,generated_at:'2026-11-30T20:00:00Z',universe_rows:common,
    rankings:{A:rows,B:rows,C:rows},delivery:{verified:true}};
  const light=handler.publicReport(report,{url:'/api/momentum2'});
  assert.equal(light.rankings.A.length,50);
  assert.equal(light.ranking_totals.A,1600);
  assert.equal(light.universe_rows.length,50);
  const page=handler.publicReport(report,{url:'/api/momentum2?model=A&offset=500&limit=10000'});
  assert.equal(page.rows.length,500);
  assert.equal(page.rows[0].ticker,'T500');
  assert.equal(page.rows[0].r63,.2);
  assert.equal(page.generation,report.generated_at);
});

test('verified journal resolves exact current ref and requires matching manifest', async t=>{
  const crypto=require('node:crypto'),zlib=require('node:zlib');
  const {publicKey,privateKey}=crypto.generateKeyPairSync('rsa',{modulusLength:2048});
  const old=process.env.MOMENTUM2_REPORT_PRIVATE_KEY;
  process.env.MOMENTUM2_REPORT_PRIVATE_KEY=privateKey.export({type:'pkcs8',format:'pem'}).toString();
  t.after(()=>{if(old===undefined)delete process.env.MOMENTUM2_REPORT_PRIVATE_KEY;else process.env.MOMENTUM2_REPORT_PRIVATE_KEY=old;});
  const manifest={run:'42',attempt:'1',source_commit:'a'.repeat(40)};
  const journal={...initial,journal_evidence:{...manifest,record:'42-1'}};
  const key=crypto.randomBytes(32),nonce=crypto.randomBytes(12),cipher=crypto.createCipheriv('aes-256-gcm',key,nonce);
  cipher.setAAD(Buffer.from('momentum2-private-v1'));
  const encrypted=Buffer.concat([cipher.update(zlib.gzipSync(JSON.stringify(journal))),cipher.final(),cipher.getAuthTag()]);
  const envelope={format:'M2E1',key:crypto.publicEncrypt({key:publicKey,oaepHash:'sha256',padding:crypto.constants.RSA_PKCS1_OAEP_PADDING},key).toString('base64'),nonce:nonce.toString('base64'),ciphertext:encrypted.toString('base64')};
  const sha='b'.repeat(40),seen=[];let mismatch=false;
  t.mock.method(global,'fetch',async url=>{
    seen.push(url);
    if(url.includes('/git/ref/heads/'))return {ok:true,json:async()=>({object:{sha}})};
    assert.ok(url.includes('/'+sha+'/'));
    return {ok:true,json:async()=>url.endsWith('manifest.json')?{...manifest,run:mismatch?'43':'42'}:envelope};
  });
  const result=()=>({setHeader(){},status(code){this.code=code;return this;},json(body){this.body=body;return this;}});
  let r=result();await handler({},r);assert.equal(r.code,200);assert.equal(r.body.delivery.commit,sha);assert.equal(r.body.journal_evidence.run,'42');assert.equal(seen.length,3);
  mismatch=true;r=result();await handler({},r);assert.equal(r.code,503);assert.equal(r.body.delivery.verified,false);assert.deepEqual(r.body.accounts,{});
});

test('temporary journal network or raw 503 failures are retried at the exact live commit', async t => {
  const {journalAtHead}=require('../lib/momentum-journal-delivery');
  const sha='c'.repeat(40), counts=new Map();
  t.mock.method(global,'fetch',async url=>{
    const count=(counts.get(url)||0)+1;counts.set(url,count);
    if(count===1) return {ok:false,status:503};
    if(url.includes('/git/ref/heads/'))return {ok:true,json:async()=>({object:{sha}})};
    assert.ok(url.includes('/'+sha+'/'));
    return {ok:true,json:async()=>({test:true})};
  });
  const r=await journalAtHead('momentum2-observed-snapshots','data.enc.json','manifest.json');
  assert.equal(r.sha,sha);
  assert.equal(counts.size,3);
  assert.ok([...counts.values()].every(n=>n===2));
});

test('live current branch endpoint fallback never returns a previous cached commit', async t=>{
  const {journalAtHead}=require('../lib/momentum-journal-delivery');
  const sha='d'.repeat(40);
  t.mock.method(global,'fetch',async url=>{
    if(url.includes('/git/ref/heads/'))return {ok:false,status:403};
    if(url.includes('/branches/'))return {ok:true,json:async()=>({commit:{sha}})};
    assert.ok(url.includes('/'+sha+'/'));
    return {ok:true,json:async()=>({})};
  });
  assert.equal((await journalAtHead('momentum2-observed-snapshots','data.enc.json','manifest.json')).sha,sha);
});

test('Friday verified close is not overdue before Monday free feed deadline',()=>{
 const data={last_success_at:'2026-12-12T11:38:17Z',valuation_update:{verified_close:'2026-12-11'},
   market_calendar:{expected_close:'2026-12-11',expected_close_available:'2026-12-12T05:05:00Z',next_close_available:'2026-12-15T05:05:00Z'}};
 assert.equal(handler.timing(data,Date.parse('2026-12-14T20:13:00Z')).delayed,false);
 assert.equal(handler.timing(data,Date.parse('2026-12-15T07:00:00Z')).delayed,true);
 const before={...data,valuation_update:{verified_close:'2026-12-10'}};
 assert.equal(handler.timing(before,Date.parse('2026-12-12T07:00:00Z')).delayed,true);
});

test('raw journal outages fall back only to the exact immutable GitHub contents revision', async t=>{
  const {journalAtHead}=require('../lib/momentum-journal-delivery');
  const sha='e'.repeat(40), fallback=[];
  t.mock.method(global,'fetch',async(url,options)=>{
    if(url.includes('/git/ref/heads/'))return {ok:true,json:async()=>({object:{sha}})};
    if(url.includes('raw.githubusercontent.com'))return {ok:false,status:503};
    assert.equal(new URL(url).searchParams.get('ref'),sha);
    assert.equal(options.headers.accept,'application/vnd.github.raw+json');
    fallback.push(url);return {ok:true,json:async()=>({})};
  });
  assert.equal((await journalAtHead('momentum2-observed-snapshots','data.enc.json','manifest.json')).sha,sha);
  assert.equal(fallback.length,2);
});
