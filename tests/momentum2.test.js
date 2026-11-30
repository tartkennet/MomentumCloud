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
  assert.ok(response.body.errors.includes('CURRENT_JOURNAL_UNAVAILABLE'));
});
test('the run monitor treats a failed refresh as a missed deadline', () => {
  const now=Date.parse('2026-12-02T15:00:00Z');
  const stale=handler.timing({...initial,last_success_at:'2026-11-30T20:00:00Z'},now);
  assert.equal(stale.delayed,true);
  assert.ok(Date.parse(stale.next_attempt)>now);
  assert.equal(handler.timing({...initial,last_success_at:'2026-12-02T14:00:00Z'},now).delayed,false);
});
