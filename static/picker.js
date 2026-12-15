/*
 * DeskRelay company picker: the ticker input in the chat header.
 *
 * The chosen ticker rides along with every chat request (app.js reads it through
 * window.deskrelayTicker()), so a question that names no company ("What was its capex
 * last year?") is answered about the company picked here. Any ticker EDGAR lists can be
 * typed; the datalist only offers presets.
 *
 *   window.deskrelayTicker()   -> the selected ticker ("NVDA"), or "" when none is
 *   window.deskrelayCompany()  -> { ticker, name, cik } once resolved, else null
 *   document "deskrelay:ticker" event (detail: { ticker, company }) on every change
 *
 * In mock mode (?mock=1) nothing is fetched: the label shows the ticker text only.
 */
(function () {
  'use strict';

  // 1-5 letters, optionally a share class (BRK.B, BRK-B); six characters at most,
  // which is what GET /api/company and the chat body accept.
  const SHAPE = /^(?=.{1,6}$)[A-Z]{1,5}(?:[.\-][A-Z])?$/;
  const DEBOUNCE_MS = 300;
  const MOCK = new URLSearchParams(window.location.search).get('mock') === '1' &&
    !!window.DeskRelayMock;

  const picker = document.getElementById('tickerPicker');
  const input = document.getElementById('tickerInput');
  const status = document.getElementById('tickerStatus');

  let selected = '';        // what the chat sends; '' sends no ticker
  let company = null;       // the resolved { ticker, name, cik } for `selected`
  let lookup = 0;           // bumped on every change, so a stale answer is dropped
  let timer = 0;
  const known = new Map();  // ticker -> a definite /api/company answer

  window.deskrelayTicker = function () { return selected; };
  window.deskrelayCompany = function () { return company; };

  if (!picker || !input || !status) return;  // no picker in this page: nothing is picked

  function show(state, text) {
    picker.dataset.state = state;
    status.textContent = text;
    status.title = text;
  }

  function select(ticker, resolved) {
    const next = resolved || null;
    if (ticker === selected && next === company) return;
    selected = ticker;
    company = next;
    document.dispatchEvent(new CustomEvent('deskrelay:ticker', {
      detail: { ticker: selected, company: company }
    }));
  }

  /** Show one /api/company answer. A ticker EDGAR does not list is not sent to chat. */
  function render(ticker, answer) {
    if (answer.found) {
      select(ticker, { ticker: ticker, name: answer.name, cik: answer.cik });
      show('ok', answer.name + ' · CIK ' + answer.cik);
    } else if (answer.unavailable) {
      select(ticker, null);  // still sent: the server decides, and says so in its card
      show('offline', ticker + ' · lookup unavailable');
    } else {
      select('', null);
      show('missing', 'not found');
    }
  }

  async function resolve(ticker, id) {
    let answer;
    try {
      const res = await window.fetch('/api/company?ticker=' + encodeURIComponent(ticker), {
        headers: { Accept: 'application/json' },
        credentials: 'same-origin',
        cache: 'no-store'
      });
      if (res.ok) answer = await res.json();
      else answer = { found: false, unavailable: res.status !== 422 };
    } catch (_) {
      answer = { found: false, unavailable: true };
    }
    if (!answer || typeof answer !== 'object') answer = { found: false, unavailable: true };
    if (answer.found && !(answer.name && answer.cik)) answer = { found: false, unavailable: true };
    if (!answer.unavailable) known.set(ticker, answer);
    if (id === lookup) render(ticker, answer);
  }

  /** Read the input: tidy it, validate it, then resolve it (now, or after a pause). */
  function update(now) {
    window.clearTimeout(timer);
    const id = ++lookup;
    const ticker = input.value.toUpperCase().replace(/[^A-Z.\-]/g, '').slice(0, 6);
    if (input.value !== ticker) {
      const caret = input.selectionStart;
      input.value = ticker;
      if (caret !== null && document.activeElement === input) {
        const at = Math.min(caret, ticker.length);
        input.setSelectionRange(at, at);
      }
    }
    if (!ticker) {
      select('', null);
      show('empty', 'no company selected');
      return;
    }
    if (!SHAPE.test(ticker)) {
      select('', null);
      show('invalid', 'not a ticker');
      return;
    }
    if (MOCK) {
      select(ticker, null);
      show('mock', ticker);
      return;
    }
    if (known.has(ticker)) {
      render(ticker, known.get(ticker));
      return;
    }
    select(ticker, null);
    show('pending', ticker + ' · looking up…');
    timer = window.setTimeout(function () { resolve(ticker, id); }, now ? 0 : DEBOUNCE_MS);
  }

  input.addEventListener('input', function () { update(false); });
  input.addEventListener('change', function () { update(true); });
  input.addEventListener('focus', function () { input.select(); });
  input.addEventListener('keydown', function (event) {
    if (event.key !== 'Enter') return;
    event.preventDefault();
    update(true);
    input.blur();
  });

  update(true);
})();
