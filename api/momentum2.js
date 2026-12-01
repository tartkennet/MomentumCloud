'use strict';
const fs = require('node:fs/promises');
const crypto=require('node:crypto');
const zlib=require('node:zlib');
const path = require('node:path');
const SOURCE = 'https://raw.githubusercontent.com/tartkennet/MomentumCloud/refs/heads/momentum2-observed-snapshots/public/data/momentum2.enc.json';
const VERSION = 'momentumcloud-2.0-20261201';

function decryptEnvelope(envelope,privateKey=process.env.MOMENTUM2_REPORT_PRIVATE_KEY){
  if(envelope.format!=='M2E1'||!privateKey)throw new Error('Owner decryption unavailable');
  const key=crypto.privateDecrypt({key:privateKey,oaepHash:'sha256',padding:crypto.constants.RSA_PKCS1_OAEP_PADDING},Buffer.from(envelope.key,'base64'));
  const payload=Buffer.from(envelope.ciphertext,'base64');
  const cipher=crypto.createDecipheriv('aes-256-gcm',key,Buffer.from(envelope.nonce,'base64'));
  cipher.setAAD(Buffer.from('momentum2-private-v1'));cipher.setAuthTag(payload.subarray(-16));
  const plain=Buffer.concat([cipher.update(payload.subarray(0,-16)),cipher.final()]);
  return JSON.parse(zlib.gunzipSync(plain).toString('utf8'));
}

function validate(data) {
  if (data.schema_version !== 2 || data.version !== VERSION || data.mode !== 'PAPER_ONLY' ||
      data.live_approved !== false || data.broker_orders_enabled !== false ||
      data.initial_sek !== 25000 || data.start_date !== '2026-12-01' ||
      !data.accounts || typeof data.accounts !== 'object' || Object.keys(data.accounts).sort().join() !== 'A,B,C') throw new Error('Invalid cohort identity');
  for (const [model, account] of Object.entries(data.accounts)) {
    if (!['A', 'B', 'C'].includes(model) || !Array.isArray(account.positions) || !Array.isArray(account.trades) ||
        account.positions.some(p => ['SPY', 'QQQ'].includes(p.ticker))) throw new Error('Invalid paper account');
  }
  return data;
}

function timing(data, now = Date.now()) {
  const age = now - Date.parse(data.last_success_at);
  const c = data.market_calendar || {};
  const nextClose = Date.parse(c.next_close);
  const attempts = [];
  for (let day = 0; day < 9; day++) {
    const date = new Date(now + day * 86400000);
    if (date.getUTCDay() === 0) continue;
    for (const hour of Array.from({length: 23}, (_, i) => i)) {
      for (const minute of [7, 27, 47]) {
        const d = new Date(date); d.setUTCHours(hour, minute, 0, 0);
        if (+d > now) attempts.push(+d);
      }
    }
  }
  const scheduled = attempts.length ? new Date(Math.min(...attempts)).toISOString() : null;
  const open = Date.parse(c.regular_open), close = Date.parse(c.regular_close);
  const quarter = (Math.floor(now / 900000) + 1) * 900000;
  const nextValuation = now >= open && now < close && quarter < close ? quarter :
    now >= open && data.valuation_update?.verified_close !== c.current_session && now < close + 3 * 3600000
      ? Math.max(close + 900000, quarter) : Date.parse(c.next_open);
  return {checked_at: new Date(now).toISOString(), next_attempt: scheduled,
    next_valuation: Number.isFinite(nextValuation) ? new Date(nextValuation).toISOString() : null,
    next_exchange_open: c.next_open || null, next_exchange_close: c.next_close || null,
    delayed: !Number.isFinite(age) || age < 0 || age > (now < Date.parse(c.next_open) ? 96 : 26) * 3600000,
    close_data_delayed: Boolean(Number.isFinite(nextClose) && now > nextClose + 10 * 3600000)};
}

function publicReport(data, req) {
  const params = new URL(req.url || '/', 'https://momentum.invalid').searchParams;
  const model = params.get('model');
  if (['A', 'B', 'C'].includes(model)) {
    const rawOffset = Number(params.get('offset') || 0);
    const offset = Number.isSafeInteger(rawOffset) && rawOffset >= 0 ? rawOffset : 0;
    const rawLimit = Number(params.get('limit') || 500);
    const limit = Number.isSafeInteger(rawLimit) ? Math.min(500, Math.max(1, rawLimit)) : 500;
    const common = new Map((data.universe_rows || []).map(r => [r.ticker, r]));
    const all = data.rankings?.[model] || [];
    return {version: data.version, mode: data.mode, generation: data.generated_at, model,
      total: all.length, offset, delivery: data.delivery, ranking_verification:data.ranking_verification||{verified:false},
      rows: all.slice(offset, offset + limit).map(r => ({...common.get(r.ticker), ...r}))};
  }
  const visible = new Set(Object.values(data.rankings || {}).flatMap(rows => rows.slice(0, 50).map(r => r.ticker)));
  const {universe_rows, rankings, exclusions, ...light} = data;
  const names = new Map((universe_rows || []).map(r => [r.ticker, r.name]));
  const accounts = Object.fromEntries(Object.entries(data.accounts || {}).map(([model, account]) => [
    model, {...account, positions: (account.positions || []).map(p => ({...p, name: p.name || names.get(p.ticker)}))}
  ]));
  return {...light, accounts, universe_rows: (universe_rows || []).filter(r => visible.has(r.ticker)),
    rankings: Object.fromEntries(Object.entries(rankings || {}).map(([m, rows]) => [m, rows.slice(0, 50)])),
    ranking_totals: Object.fromEntries(Object.entries(rankings || {}).map(([m, rows]) => [m, rows.length]))};
}

module.exports = async function handler(req, res) {
  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Cache-Control', 'no-store');
  let data;
  try {
    const response = await fetch(SOURCE + '?at=' + Date.now(), {
      signal: AbortSignal.timeout(8000), headers: {'cache-control': 'no-cache'}
    });
    if (!response.ok) throw new Error('Source unavailable');
    data = validate(decryptEnvelope(await response.json()));
    data.delivery = {verified: true, source: 'append_only_server_journal'};
    data.operations = timing(data);
    if (data.operations.delayed) data.errors = [...(data.errors || []), 'SCHEDULED_COLLECTION_OVERDUE'];
    return res.status(200).json(publicReport(data, req));
  } catch {
    try {
      data = validate(JSON.parse(await fs.readFile(path.join(process.cwd(), 'public/data/momentum2.json'), 'utf8')));
    } catch {
      return res.status(503).json({version: VERSION, mode: 'PAPER_ONLY', live_approved: false, broker_orders_enabled: false,
        accounts: {}, top50: {}, status: 'DELIVERY_BLOCKED', errors: ['JOURNAL_DELIVERY_UNAVAILABLE']});
    }
    data.delivery = {verified: false, source: 'dated_initial_cohort'};
    data.operations = timing(data);
    data.errors = [...(data.errors || []), 'CURRENT_JOURNAL_UNAVAILABLE'];
    return res.status(503).json(publicReport(data, req));
  }
};
module.exports.validate = validate;
module.exports.timing = timing;

module.exports.publicReport = publicReport;

module.exports.decryptEnvelope=decryptEnvelope;
