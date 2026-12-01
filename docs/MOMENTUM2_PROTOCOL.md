# MomentumCloud 2.0, registered 30 November 2026

The prospective cohort starts 1 December 2026. A, B and C each start with SEK25,000,
zero positions, zero transactions and no inherited return series. All orders are
simulated. Model A is primary. Existing account branches are archived before the
new journal is published.

## Universe and ranking

All dated active CS records on XNAS, XNYS and XASE are enumerated, with pagination.
The hard entry requirements are USD5, USD300m dated market capitalization,
USD2m ADV20 and 64 trustworthy observed sessions. SPAC/blank-check instruments,
duplicate issuer classes and unverifiable records have recorded exclusion reasons.
No ADV-count truncation or watchlist is used. ANF, FIGS and EPAM receive the same test.

A weights 21/63/126/252-session total returns by .25/.35/.25/.15.
B weights them .40/.40/.15/.05.
C weights 126-session and 252-session returns excluding the most recent 21
sessions by .50/.50. If at least one requested horizon is available, weights are
normalized. C cannot have a score before its first six-month horizon.
Each horizon uses a full verified-investable-universe midrank percentile.
Ties are deterministic by ticker. The supplementary trend, relative strength,
volume, drawdown, rebound, volatility and overextension fields are diagnostics.

Total returns incorporate split ratios and USD cash dividends only on their
effective session. Future corporate actions cannot enter earlier returns.
Non-USD dividends require a verified dated conversion and otherwise block that
instrument's calculation. No restated current financials are used historically.

## Portfolio and exits

Ten distinct issuers, about 10% each, whole shares, no leverage and no shorting.
At most three names per economic sector. Unknown classifications are displayed.
New purchases obey 20% position and 40% sector limits. The algorithm funds the
minimum ten-share basket before distributing spare capital to smaller positions.
An unaffordable name is skipped with a whole-share reason. Unfilled slots are cash.

Existing positive-three-month holdings can remain through rank20 at the monthly
review. Retained shares are not rescaled for small rank/weight differences.
A position grown beyond 25% may be trimmed for concentration control.

A closing observation below peak minus 3.5 ATR14 triggers a prospective exit.
If true OHLC is incomplete, the registered alternative is 3.5 times the 21-day
daily-return standard deviation times current price. Its distinct label is shown.
No profit target. A stopped name has a five-exchange-session cooldown.
Risk sales can be replaced between monthly reviews and spare cash is reconsidered.

Market exposure changes at most15 percentage points per daily completed-session
signal. Five closes below SMA200 imply85%; combined with a greater-than10% market
drawdown,70%; otherwise100%. A single weak day cannot liquidate the account.
This choice is a newly registered paper hypothesis, without a historical GO.

## Execution and accounting

Signals formed from a completed close can only fill at a later observed regular
session quote whose timestamp is after commitment. Minute bars must be completed,
unadjusted, positive-volume, same-session and at most20 minutes old. The model
records delayed execution as a paper assumption, with source/observation/decision
timestamps, shares, score, FX and fees. No close is retroactively traded.

Precommitted buy limits include3% headroom. Buy quantities are fixed at commitment.
Sell failures block contingent buys. Actual available SEK cash is checked per fill.
Transaction IDs bind decision, ticker, side and quantity, so retries cannot duplicate.
Exchange holidays, shortened sessions and independent US/EU DST use XNYS.

Every order reserves max(USD1,.25% notional) commission, .25% FX and .15% execution.
These are explicit existing-account cost assumptions, not a verified retail quote.
Cash remains SEK. Every equity mark and fill has a dated FX observation.
Distribution receivables and effective splits have event records.
Missing held prices, source failures and pending valuations are shown explicitly.

## Data and recovery

The existing Massive credential is the primary authorized daily data source.
Free Basic current-day and intraday requests were actually HTTP403 on30 November.
Historical daily, reference details and dividend endpoints were HTTP200.
Finnhub and Alpaca IEX API adapters are reserved for configured authorized free
credentials. Neither credential exists at registration. No paid service is enabled.
Nasdaq/Yahoo website scraping is not used as a source of unauthorized automated data.

ECB is the primary FX source. Frankfurter is a transport fallback relaying ECB,
not an independent fixing authority. All raw inputs are incrementally cached and
encrypted with the existing authenticated cache helper. Reusable company shares
may be carried at most7 calendar days and multiplied by a newly dated close, with
the estimate basis disclosed. All candidate profiles are attempted, and collection
budget gaps prevent entry. At least90% profile data resolution is required.

The server journal has compare-and-swap updates and immutable run records.
Legacy automatic schedules become manual archive workflows. New schedules run
without an open browser. Scheduled jobs are best effort and the app exposes
next attempts, last success, collection gaps and quote failures.

## Historical and prospective evaluation

Ten years are requested, with expanding training windows through2021 and
chronological yearly evaluation blocks2022–2026. The code audits all required
dated universes, capitalization and raw prices before replay.
Current market caps never substitute for historical caps. The free entitlement's
two-year window and incomplete vintage panels block a certified ten-year result.
Blocked periods have no return, drawdown or Sharpe fabricated for them.
Previously studied historical periods are development evidence, not untouched OOS.

S&P500 Total Return and Nasdaq100 Total Return require verified genuine index levels
and the exact cohort start-day anchor. SPY/QQQ are not silently relabelled as them.
SEK performance uses the same FX convention. Unavailable benchmarks are DATA BLOCKED.
Risk ratios require20 observed returns, annualization252. Sharpe/Sortino explicitly
use zero risk-free rate until an appropriate dated risk-free series is integrated.

Missed-winner and early-exit diagnostics are stored from actual observations.
No parameter is automatically changed based on these diagnostics.

Trend-start diagnostics use the start of the current run of closes above SMA50
with positive21-session return. Left-censored starts are explicitly labelled.
Identification and exclusion dates come from immutable stored screens.

Deployment pushes perform a short, fail-closed journal refresh. Scheduled runs retain the 2,100-second resumable collection budget. Sector concentration above the registered 40% limit is also reduced when a rebalance is constructed, even if each individual holding remains below 25%. Unclassified data and an incomplete reference scan never become certified full-universe ranks.

Licensed data are for the owner's personal use. Production and previews require Vercel Authentication. Public Git history stores only RSA-OAEP/AES-GCM encrypted account/report envelopes and aggregate verification evidence. Replay inputs and recoverable journals remain authenticated encrypted draft-release assets. No provider credential or deployment bypass is published in plaintext. CI screenshots use synthetic data; authenticated production screenshots remain owner-controlled.

Current metadata acceleration (2026-12-01): a versioned public SEC snapshot combines entity-level CommonStockSharesOutstanding frames with official filed SIC classifications. Share fact dates, accessions, actual retrieval time and split factors are retained. The data are live-only and cannot certify a historical market-cap panel. Facts older than 120 days, future facts, missing issuer matches and estimates near the 300m eligibility boundary require a vendor profile instead. Existing verified profiles retain priority. Finnhub profile2 fills remaining gaps at a shared conservative 48 requests/minute; its market capitalization and shares-outstanding fields are in millions. No paid endpoint is activated. Finnhub is the primary quote source when FINNHUB_API_KEY exists. Every fill still requires a same-session, post-decision, timestamp-validated quote.

A server-side session supervisor immediately resumes incomplete collection, avoids overlapping workers, polls during the actual exchange session and hands off before the Actions job time limit. This supplements cron; it does not depend on an open app.
