/*
 * DeskRelay company picker: the ticker input in the chat header.
 *
 * The chosen ticker rides along with every chat request (app.js reads it through
 * window.deskrelayTicker()), so a question that names no company ("What was its capex
 * last year?") is answered about the company picked here. Any ticker EDGAR lists can be
 * typed; the list under the input only offers presets, and always shows every one of them
 * (a native datalist would filter them by what is already typed). The suggestion chips
 * under the chat ask about the picked company too.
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
  const MOCK = false;  // mock mode removed: real EDGAR data only

  // What the chips ask about a picked company; {name} is a preset's name, else the ticker.
  const SUGGESTIONS = [
    "What was {name}'s capex last fiscal year?",
    "What were {name}'s revenue and net income last fiscal year?",
    "Compare {name}'s revenue and cash"
  ];

  const picker = document.getElementById('tickerPicker');
  const combo = document.getElementById('tickerCombo');
  const input = document.getElementById('tickerInput');
  const toggle = document.getElementById('tickerToggle');
  const menu = document.getElementById('tickerMenu');
  const status = document.getElementById('tickerStatus');

  let selected = '';        // what the chat sends; '' sends no ticker
  let company = null;       // the resolved { ticker, name, cik } for `selected`
  let lookup = 0;           // bumped on every change, so a stale answer is dropped
  let timer = 0;
  let active = -1;          // the preset the arrow keys are on; -1 while typing
  const known = new Map();  // ticker -> a definite /api/company answer

  window.deskrelayTicker = function () { return selected; };
  window.deskrelayCompany = function () { return company; };

  // no picker in this page: nothing is picked
  if (!picker || !combo || !input || !toggle || !menu || !status) return;

  const options = Array.prototype.slice.call(menu.querySelectorAll('[role="option"]'));
  // The chips in the page are the demo story's own: kept for its company (the ticker the
  // page starts on) and while no company is picked.
  const storyTicker = input.defaultValue.toUpperCase();
  const chips = Array.prototype.slice.call(document.querySelectorAll('#chips .chip'));
  const storyPrompts = chips.map(function (chip) { return chip.getAttribute('data-prompt') || ''; });

  function preset(ticker) {
    return options.find(function (option) { return option.dataset.ticker === ticker; }) || null;
  }

  function show(state, text) {
    picker.dataset.state = state;
    status.textContent = text;
    status.title = text;
    // The chips follow a preset at once, and a typed ticker once its lookup has settled,
    // so they are not rewritten on every key.
    if (state !== 'pending' || preset(selected)) suggest();
  }

  /** Point the suggestion chips at the picked company. */
  function suggest() {
    const picked = preset(selected);
    const name = picked ? picked.dataset.name : selected;
    chips.forEach(function (chip, index) {
      const other = selected && selected !== storyTicker && SUGGESTIONS[index];
      const prompt = other ? other.replace('{name}', name) : storyPrompts[index];
      const label = chip.querySelector('span');
      chip.setAttribute('data-prompt', prompt);
      if (label) label.textContent = prompt;
    });
  }

  function select(ticker, resolved) {
    const next = resolved || null;
    if (ticker === selected && next === company) return;
    selected = ticker;
    company = next;
    options.forEach(function (option) {
      option.setAttribute('aria-selected', String(option.dataset.ticker === selected));
    });
    document.dispatchEvent(new CustomEvent('deskrelay:ticker', {
      detail: { ticker: selected, company: company }
    }));
  }

  /* ---- the preset list: every preset, whatever the input holds ---- */

  /** Move the keyboard highlight to preset `index`; -1 clears it. */
  function mark(index) {
    active = index;
    options.forEach(function (option, at) { option.classList.toggle('is-active', at === index); });
    if (index < 0) {
      input.removeAttribute('aria-activedescendant');
      return;
    }
    input.setAttribute('aria-activedescendant', options[index].id);
    options[index].scrollIntoView({ block: 'nearest' });
  }

  function setOpen(open) {
    menu.hidden = !open;
    input.setAttribute('aria-expanded', String(open));
    toggle.setAttribute('aria-expanded', String(open));
    if (!open) mark(-1);
  }

  /** Pick a preset: the same path as typing its ticker and pressing Enter. */
  function choose(option) {
    input.value = option.dataset.ticker;
    setOpen(false);
    update(true);
    input.blur();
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
        headers: { Accept: 'application/json', 'X-User': (document.querySelector('#personaMenu [aria-selected="true"]') || picker).getAttribute('data-user') || 'maya' },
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

  input.addEventListener('input', function () {
    mark(-1);  // typing takes over from the arrow keys: Enter now resolves the text
    update(false);
  });
  input.addEventListener('change', function () { update(true); });
  input.addEventListener('focus', function () {
    input.select();
    setOpen(true);
  });
  input.addEventListener('click', function () { setOpen(true); });  // focused, list closed
  toggle.addEventListener('click', function () {
    const open = menu.hidden;
    setOpen(open);
    // The chevron opens the list without raising a touch keyboard; it holds the focus
    // so the arrow keys and Escape still reach the list.
    if (open && !combo.contains(document.activeElement)) toggle.focus();
  });

  // Pressing on the list must not blur the input, or a half-typed ticker would be
  // looked up just before the preset replaces it.
  menu.addEventListener('mousedown', function (event) { event.preventDefault(); });
  menu.addEventListener('click', function (event) {
    const option = event.target.closest('[role="option"]');
    if (option) choose(option);
  });

  combo.addEventListener('keydown', function (event) {
    const step = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0;
    if (step) {
      event.preventDefault();
      setOpen(true);
      const from = active < 0 && step < 0 ? 0 : active;  // Up from nothing: the last preset
      mark((from + step + options.length) % options.length);
    } else if (event.key === 'Enter' && active >= 0) {
      event.preventDefault();
      choose(options[active]);
    } else if (event.key === 'Enter' && event.target === input) {
      event.preventDefault();  // free text: resolve whatever was typed, now
      setOpen(false);
      update(true);
      input.blur();
    } else if (event.key === 'Escape' || event.key === 'Tab') {
      setOpen(false);
    }
  });

  // The list closes when the pointer or the focus goes anywhere else.
  document.addEventListener('pointerdown', function (event) {
    if (!menu.hidden && !combo.contains(event.target)) setOpen(false);
  });
  combo.addEventListener('focusout', function (event) {
    if (event.relatedTarget && !combo.contains(event.relatedTarget)) setOpen(false);
  });

  update(true);
})();
