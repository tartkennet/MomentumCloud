'use strict';
// Candidate gate for the frozen ROIC strict replay. Not imported by production.
// Only evidence-backed, unchanged economic exclusions; 'needs_evidence' is unresolved,
// and 'eligible_for_fundamentals' is not a buy recommendation or model qualification.
const crypto = require('node:crypto');
const thresholds = Object.freeze({ close_usd: 5, adv20_usd: 5e6, mcap_usd: 1e9 });
const dayMs = 864e5;
const firstVerifiedDate = '2026-11-19';
const lastVerifiedDate = '2027-12-31';
const holidays = new Set([
  '2026-11-26', '2026-12-25', '2027-01-01', '2027-01-18', '2027-02-15', '2027-03-26',
  '2027-05-31', '2027-06-18', '2027-07-05', '2027-09-06', '2027-11-25', '2027-12-24',
]);
const NY = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/New_York', dateStyle: 'short' });
const finite = v => typeof v === 'number' && Number.isFinite(v);
const pos = v => finite(v) && v > 0;
const validDate = d => typeof d === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(d) &&
  Number.isFinite(Date.parse(d)) && new Date(d).toISOString().slice(0, 10) === d;
const sha = h => typeof h === 'string' && /^[a-f0-9]{64}$/.test(h);
const tickerValid = t => typeof t === 'string' && /^[A-Z0-9][A-Z0-9.-]{0,11}$/.test(t);
const cikValid = cik => typeof cik === 'string' && /^\d{10}$/.test(cik) && cik !== '0000000000';
function evidenceDigest(value) {
  return crypto.createHash('sha256').update(JSON.stringify(value)).digest('hex');
}
function prior20(signalDay) {
  if (!validDate(signalDay) || signalDay < firstVerifiedDate || signalDay > lastVerifiedDate) return null;
  const sessions = [];
  for (let t = Date.parse(signalDay); t >= Date.parse(firstVerifiedDate) && sessions.length < 20; t -= dayMs) {
    const d = new Date(t);
    const day = d.toISOString().slice(0, 10);
    if (![0, 6].includes(d.getUTCDay()) && !holidays.has(day)) sessions.unshift(day);
  }
  return sessions.length === 20 && sessions[19] === signalDay ? sessions : null;
}
function reportProvenance(filing, cik, signalDay) {
  if (!validDate(signalDay) || !cikValid(cik) || filing?.verified !== true ||
      filing?.source !== 'SEC_EDGAR' || filing.form !== '10-K' ||
      filing.cik !== cik || !/^\d{10}-\d{2}-\d{6}$/.test(filing.accession || '') ||
      !sha(filing.receipt_sha256) || !validDate(filing.period_end) ||
      !validDate(filing.filed_day) || typeof filing.accepted_at !== 'string') return false;
  const accepted = Date.parse(filing.accepted_at);
  // A timezone-less clock or any unnormalized timestamp is not an immutable instant.
  if (!Number.isFinite(accepted) || new Date(accepted).toISOString() !== filing.accepted_at) return false;
  const acceptedDay = NY.format(new Date(accepted));
  const fiscalAge = (Date.parse(signalDay) - Date.parse(filing.period_end)) / dayMs;
  // EDGAR filingDate can be after the Eastern accepted day after the system cutoff.
  return filing.period_end <= acceptedDay && acceptedDay <= filing.filed_day &&
    filing.filed_day < signalDay && fiscalAge >= 0 && fiscalAge <= 540;
}
function rawBars(input, expectedDays) {
  const b = input.market;
  if (b?.verified !== true || b?.provider !== 'ALPACA' || b.feed !== 'SIP' ||
      b.adjustment !== 'RAW' || b.ticker !== input.ticker || !sha(b.receipt_sha256) ||
      !Array.isArray(b.bars) || b.bars.length > 20 || b.bars.length === 0) return null;
  const out = new Map();
  for (const row of b.bars) {
    if (!expectedDays.includes(row?.day) || out.has(row.day) ||
        !pos(row.close_usd) || (row.volume !== undefined && !Number.isSafeInteger(row.volume)) ||
        (row.volume !== undefined && row.volume <= 0)) return null;
    out.set(row.day, row);
  }
  return out;
}
function sharesMarketCap(input, day, close) {
  const filing = input.filing, share = filing?.shares, split = input.splits;
  if (!reportProvenance(filing, input.cik, day) || !validDate(share?.day) ||
      share.accession !== filing.accession || !['EntityCommonStockSharesOutstanding','CommonStockSharesOutstanding'].includes(share.tag) ||
      share.consolidated_unambiguous !== true || share.share_class_verified !== true ||
      !Number.isSafeInteger(share.count) || share.count <= 0 ||
      share.day < filing.period_end || share.day > filing.filed_day ||
      split?.verified !== true || split?.ticker !== input.ticker || !sha(split.receipt_sha256) ||
      !validDate(split.from_day) || !validDate(split.through_day) ||
      split.from_day > share.day || split.through_day !== day || !Array.isArray(split.events)) return null;
  let adj = share.count;
  const seen = new Set();
  for (const evt of split.events) {
    if (!validDate(evt?.day) || evt.day < split.from_day || evt.day > day ||
        !pos(evt.numerator) || !pos(evt.denominator) || seen.has(evt.day)) return null;
    seen.add(evt.day);
    // Original replay quarantines splits after the share fact and through filing.
    if (share.day < evt.day && evt.day <= filing.filed_day) return null;
    if (evt.day > filing.filed_day) adj *= evt.numerator/evt.denominator;
  }
  const cap=adj*close;
  return pos(cap) ? cap : null;
}
function evaluateEconomicPrefilter(input, signalDay) {
  const missing = (...gaps) => ({ status: 'needs_evidence', gaps });
  const sessions = prior20(signalDay);
  if (!sessions || !tickerValid(input?.ticker) || !cikValid(input?.cik)) return missing('verified_calendar_or_instrument');
  const bars = rawBars(input, sessions);
  const close=bars?.get(signalDay)?.close_usd;
  if (!pos(close)) return missing('verified_sip_signal_close');
  const reject = (reason, verified_value, field, evidence) => ({
    status: 'excluded', reason, verified_value, threshold: thresholds[field],
    signal_day: signalDay, ticker: input.ticker, evidence,
  });
  const market = { sip_receipt_sha256: input.market.receipt_sha256 };
  if (close < thresholds.close_usd) return reject('PRICE_BELOW_MINIMUM', close, 'close_usd', market);
  const cap=sharesMarketCap(input, signalDay, close);
  const capProof=cap === null ? null : {
    ...market, cik:input.cik, exact_accession:input.filing.accession,
    filing_receipt_sha256:input.filing.receipt_sha256, split_receipt_sha256:input.splits.receipt_sha256,
  };
  if (cap !== null && cap < thresholds.mcap_usd)
    return reject('MARKET_CAP_BELOW_MINIMUM', cap, 'mcap_usd', capProof);
  const window = sessions.map(d => bars.get(d));
  const full = window.every(r => Number.isSafeInteger(r?.volume) && r.volume > 0);
  const adv=full ? window.reduce((acc,r) => acc+r.close_usd*r.volume,0)/20 : null;
  if (adv !== null && finite(adv) && adv < thresholds.adv20_usd)
    return reject('ADV20_BELOW_MINIMUM', adv, 'adv20_usd', {
      ...market, first_session:sessions[0], last_session:sessions[19], session_count:20,
      basis:'MEAN_RAW_CLOSE_USD_TIMES_REPORTED_SHARE_VOLUME',
    });
  const gaps=[];
  if (!finite(adv)) gaps.push('verified_complete_20_sessions');
  if (cap === null) gaps.push('verified_exact_filing_share_count_and_splits');
  if (gaps.length) return missing(...gaps);
  return { status:'eligible_for_fundamentals', close_usd:close, adv20_usd:adv, mcap_usd:cap, evidence:capProof };
}
module.exports={evaluateEconomicPrefilter, prior20, reportProvenance, evidenceDigest, thresholds};
