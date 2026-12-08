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
