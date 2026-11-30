'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const SOURCE = 'https://raw.githubusercontent.com/tartkennet/MomentumCloud/refs/heads/momentum2-observed-snapshots/public/data/momentum2.json';
const VERSION = 'momentumcloud-2.0-20261201';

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
    if ([0, 6].includes(date.getUTCDay())) continue;
    for (const hour of [5, 6, 8, 10, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22]) {
      for (const minute of [7, 27, 47]) {
        const d = new Date(date); d.setUTCHours(hour, minute, 0, 0);
        if (+d > now) attempts.push(+d);
      }
    }
  }
  const scheduled = attempts.length ? new Date(Math.min(...attempts)).toISOString() : null;
  return {checked_at: new Date(now).toISOString(), next_attempt: scheduled,
    next_exchange_open: c.next_open || null, next_exchange_close: c.next_close || null,
    delayed: !Number.isFinite(age) || age < 0 || age > (now < Date.parse(c.next_open) ? 96 : 26) * 3600000,
    close_data_delayed: Boolean(Number.isFinite(nextClose) && now > nextClose + 10 * 3600000)};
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
    data = validate(await response.json());
    data.delivery = {verified: true, source: 'append_only_server_journal'};
    data.operations = timing(data);
    if (data.operations.delayed) data.errors = [...(data.errors || []), 'SCHEDULED_COLLECTION_OVERDUE'];
    return res.status(200).json(data);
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
    return res.status(503).json(data);
  }
};
module.exports.validate = validate;
module.exports.timing = timing;
