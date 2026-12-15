/*
 * DeskRelay mock backend. Active only when the page is opened with ?mock=1.
 * Implements the frozen API contract in memory (module variables), including a
 * real text/event-stream Response for POST /api/chat so the app exercises the
 * same fetch + ReadableStream parser it uses against the live server.
 *
 * The mock holds no figures of its own. Every number it shows comes from
 * /static/edgar_story.json, the browser copy of the cached SEC EDGAR facts that
 * `python -m deskrelay.edgar_seed` (and every seed) writes. Without that file the
 * mock says so instead of showing numbers.
 *
 * Optional extras for rehearsing edge states:
 *   ?mock=1&fail=1     first indexing attempt fails (shows Failed + Retry)
 *   ?mock=1&offline=1  memory reports offline
 */
(function () {
  'use strict';

  var qs = new URLSearchParams(window.location.search);
  if (qs.get('mock') !== '1') return;

  var SIM_FAIL = qs.get('fail') === '1';
  var SIM_OFFLINE = qs.get('offline') === '1';
  var LATENCY_MS = 120;
  var INDEX_MS = 3000;
  var TOKEN_MS = 26;
  var VISIBLE_TO = 'Northstar analysts';
  var STORY_URL = '/static/edgar_story.json';
  var NO_STORY =
    'Mock data is not generated yet. Run "python -m deskrelay.edgar_seed" once to cache the real SEC EDGAR facts.';
  var ANSWER_OFFLINE =
    "Memory is offline, so I cannot answer from the firm's memory right now. " +
    'No guidance, review code or ticket action is available until it is back.';

  var USERS = [
    { id: 'maya', name: 'Maya Chen', org: 'Northstar', role: 'Analyst', avatar: 'MC' },
    { id: 'ben', name: 'Ben Carter', org: 'Northstar', role: 'Analyst', avatar: 'BC' },
    { id: 'omar', name: 'Omar Haddad', org: 'Meridian', role: 'Analyst', avatar: 'OH' }
  ];
  var MODELS = { default: 'gpt-4o-mini', models: ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'] };

  /* ---- shared in-memory state (survives persona switches, resets on reload) ---- */
  var story = null; // the cached EDGAR story; everything below is built from it
  var ticket = null;
  var cards = null;
  var answers = null;
  var capex = null;
  var storyPattern = null;
  var correction = null; // { record_id, status, error, text, author, attempts }
  var seq = 0;

  function usd(millions) {
    return '$' + Number(millions).toLocaleString('en-US') + 'M';
  }

  function isStory(data) {
    if (!data || typeof data !== 'object') return false;
    var numbers = ['total_m', 'component_m', 'core_m', 'wrong_m'].every(function (key) {
      return typeof data[key] === 'number' && isFinite(data[key]);
    });
    var parts = [data.ticket, data.total, data.component].every(function (part) {
      return !!part && typeof part === 'object';
    });
    return numbers && parts;
  }

  function escapeRegExp(text) {
    return String(text).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  /* Build the ticket, the evidence cards and the scripted answers from the real facts. */
  function useStory(data) {
    story = data;
    var name = String(data.company || '');
    var fy = String(data.fiscal_label || '');
    var total = usd(data.total_m);
    var part = usd(data.component_m);
    var rest = usd(data.core_m);
    var wrong = usd(data.wrong_m);
    var prior = typeof data.prior_total_m === 'number' ? usd(data.prior_total_m) : '';
    var partLabel = String(data.component_label || 'first quarter');
    var restLabel = String(data.core_label || 'rest of year');

    storyPattern = new RegExp('\\b(' + escapeRegExp(name) + '|' + escapeRegExp(data.ticker || name) + ')\\b', 'i');
    ticket = {
      id: 'R-17',
      title: String(data.ticket.title || ''),
      status: 'open',
      proposed_total_m: data.wrong_m,
      notes: String(data.ticket.notes || ''),
      suggested_correction: String(data.correction_text || '')
    };
    capex = {
      // The filing's figures: the first quarter is one part of the fiscal-year total.
      right: {
        core_m: data.core_m, pilot_m: data.component_m, total_m: data.total_m,
        core_label: restLabel, pilot_label: partLabel
      },
      // The model draft's double count: the full year with the first quarter added again.
      wrong: {
        core_m: data.total_m, pilot_m: data.component_m, total_m: data.wrong_m,
        core_label: fy + ' total', pilot_label: partLabel + ' added again'
      }
    };
    cards = {
      annual: {
        dataset: 'public_filings',
        source: name + ' ' + fy + ' Form ' + String(data.total.form || '') + ' · ' + String(data.total.accession || ''),
        snippet: 'Capital expenditure for ' + fy + ' was ' + total + ' (' + String(data.concept || '') + ').',
        record_id: 'pub_annual'
      },
      quarter: {
        dataset: 'public_filings',
        source: name + ' ' + partLabel + ' Form ' + String(data.component.form || '') + ' · ' +
          String(data.component.accession || ''),
        snippet: 'First-quarter capital expenditure was ' + part + ', already inside the ' + fy + ' total.',
        record_id: 'pub_quarter'
      },
      meridian: {
        dataset: 'meridian_brain',
        source: 'Meridian note M-8 · ' + name + ' coverage',
        snippet: prior
          ? 'Filing check MRD-4471: capital expenditure was ' + prior + ' in the prior fiscal year and ' + total +
            ' in ' + fy + '.'
          : 'Filing check MRD-4471 confirmed the ' + fy + ' capital expenditure of ' + total + '.',
        record_id: 'mer_note_m8'
      }
    };
    answers = {
      wrong:
        name + "'s total " + fy + ' capex is **' + wrong + '**.\n\n' +
        '- ' + fy + ' Form 10-K: capital expenditure of ' + total + '\n' +
        '- ' + partLabel + ' Form 10-Q: ' + part + '\n\n' +
        'Adding the first quarter to the full-year figure gives ' + total + ' + ' + part + ' = **' + wrong + '**. ' +
        '*No firm memory was found for this question.*',
      right:
        name + "'s total " + fy + ' capex is **' + total + '**: **' + rest + ' ' + restLabel + '** + **' + part +
        ' ' + partLabel + '**.\n\n' +
        '- The ' + fy + ' Form 10-K reports ' + total + ' of capital expenditure *in total*.\n' +
        '- The ' + part + ' first quarter from the Form 10-Q is already inside that ' + total + '.\n' +
        '- Northstar firm memory (ticket `R-17`) flags the earlier ' + wrong + ' figure as a double-count.\n\n' +
        'Do not add the first quarter again.',
      meridian:
        name + "'s total " + fy + ' capex is **' + total + '**, first quarter included.\n\n' +
        '- ' + fy + ' Form 10-K: capital expenditure of ' + total + '\n' +
        '- ' + partLabel + ' Form 10-Q: ' + part + ', already inside the total\n' +
        (prior
          ? '- Meridian firm memory (note M-8): ' + prior + ' in the prior fiscal year'
          : '- Meridian firm memory (note M-8) tracks this figure'),
      other:
        'I can answer questions about ' + name + "'s capital expenditure and your firm's shared memory. " +
        'Mock mode holds only the cached ' + name + ' facts; live SEC EDGAR questions about other companies ' +
        'need the running server.\n\n' +
        'Try asking: *' + String(data.chip_question || '') + '*'
    };
  }

  // The page's own fetch: the app only routes its API calls through DeskRelayMock.fetch.
  var storyReady = window.fetch(STORY_URL, { cache: 'no-store' })
    .then(function (response) { return response.ok ? response.json() : null; })
    .then(function (data) { if (isStory(data)) useStory(data); })
    .catch(function () { /* no browser copy: the mock reports it instead of showing numbers */ });

  function json(status, body) {
    return new Response(JSON.stringify(body), {
      status: status,
      headers: { 'Content-Type': 'application/json' }
    });
  }

  function abortError() {
    return new DOMException('The operation was aborted.', 'AbortError');
  }

  function parseBody(raw) {
    if (typeof raw !== 'string') return null;
    try {
      var parsed = JSON.parse(raw);
      return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (_) {
      return null;
    }
  }

  function correctionPayload() {
    return { record_id: correction.record_id, status: correction.status, visible_to: VISIBLE_TO };
  }

  function startIndexing() {
    correction.status = 'indexing';
    correction.error = null;
    correction.attempts += 1;
    var attempt = correction.attempts;
    window.setTimeout(function () {
      if (!correction || correction.attempts !== attempt) return;
      if (SIM_OFFLINE) {
        correction.status = 'failed';
        correction.error = 'Memory is offline; the correction could not be indexed.';
      } else if (SIM_FAIL && attempt === 1) {
        correction.status = 'failed';
        correction.error = 'Simulated indexing failure (mock). Retry to index again.';
      } else {
        correction.status = 'remembered';
      }
    }, INDEX_MS);
  }

  /* ---- chat ---- */
  var MOCK_FOLLOWUPS = [
    "How does the firm's working capex figure compare with the public filing?",
    'What share of total capex is the pilot program?',
    'Which filing and fiscal period does the capex figure come from?'
  ];

  function buildScript(user, message) {
    var state = SIM_OFFLINE ? 'offline' : 'empty';
    if (!story) {
      return { evidence: { memory_state: state, cards: [] }, answer: NO_STORY };
    }
    var northstar = user.org === 'Northstar';
    var aboutCapex = /capex|capital|spend|invest|quarter/i.test(message);
    var otherCompany = !storyPattern.test(message) && /nvidia|nvda|apple|aapl/i.test(message);
    if (!aboutCapex || otherCompany) {
      return { evidence: { memory_state: state, cards: [] }, answer: answers.other };
    }
    if (SIM_OFFLINE) {
      // Like the server: with memory offline nothing is answered and no figure is shown.
      return { evidence: { memory_state: 'offline', cards: [] }, answer: ANSWER_OFFLINE };
    }
    if (!northstar) {
      // Rival firm: public filings + its own firm memory. Never Northstar's correction.
      return {
        evidence: { memory_state: 'ok', cards: [cards.annual, cards.quarter, cards.meridian] },
        answer: answers.meridian,
        capex: capex.right
      };
    }
    if (correction && correction.status === 'remembered') {
      return {
        evidence: {
          memory_state: 'ok',
          cards: [
            {
              dataset: 'northstar_brain',
              source: 'R-17 correction · ' + correction.author,
              snippet: correction.text,
              record_id: correction.record_id
            },
            cards.annual,
            cards.quarter
          ]
        },
        answer: answers.right,
        capex: capex.right
      };
    }
    return {
      evidence: { memory_state: 'ok', cards: [cards.annual, cards.quarter] },
      answer: answers.wrong,
      capex: capex.wrong
    };
  }

  function chat(user, body, signal) {
    var message = body && typeof body.message === 'string' ? body.message.trim() : '';
    if (!message) return json(422, { detail: 'message is required.' });

    var script = buildScript(user, message);
    var tokens = script.answer.match(/\S+\s*|\s+/g) || [];
    var encoder = new TextEncoder();
    var timers = [];
    var closed = false;
    var recallMs = 380;

    function clearTimers() {
      timers.forEach(function (id) { window.clearTimeout(id); });
      timers = [];
    }

    var stream = new ReadableStream({
      start: function (controller) {
        function send(event, data) {
          if (closed) return;
          // CRLF framing, like sse-starlette, so the client parser is exercised on the harder case.
          controller.enqueue(encoder.encode('event: ' + event + '\r\ndata: ' + JSON.stringify(data) + '\r\n\r\n'));
        }
        function onAbort() {
          if (closed) return;
          closed = true;
          clearTimers();
          controller.error(abortError());
        }
        if (signal) {
          if (signal.aborted) { onAbort(); return; }
          signal.addEventListener('abort', onAbort, { once: true });
        }

        var at = recallMs;
        timers.push(window.setTimeout(function () { send('evidence', script.evidence); }, at));
        tokens.forEach(function (tok) {
          at += TOKEN_MS;
          timers.push(window.setTimeout(function () { send('token', { t: tok }); }, at));
        });
        at += 60;
        var answerS = Number(((at - recallMs) / 1000).toFixed(2));
        // Mock mode suggests the same three follow-ups after every answer it can reach memory for.
        var followups = script.evidence.memory_state === 'offline' ? null : MOCK_FOLLOWUPS.slice();
        timers.push(window.setTimeout(function () {
          if (followups) send('followups', { items: followups });
          send('done', {
            answer: script.answer,
            timing: { recall_s: recallMs / 1000, answer_s: answerS },
            capex: script.capex,
            followups: followups || undefined
          });
          if (!closed) {
            closed = true;
            if (signal) signal.removeEventListener('abort', onAbort);
            controller.close();
          }
        }, at));
      },
      cancel: function () {
        closed = true;
        clearTimers();
      }
    });

    return new Response(stream, {
      status: 200,
      headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' }
    });
  }

  /* ---- router ---- */
  function handle(path, opts) {
    var method = String(opts.method || 'GET').toUpperCase();
    var userId = new Headers(opts.headers || {}).get('X-User');
    var user = USERS.filter(function (u) { return u.id === userId; })[0];
    if (!user) return json(401, { detail: 'Unknown or missing X-User.' });
    var northstar = user.org === 'Northstar';
    var match;

    if (method === 'GET' && path === '/api/health') {
      return json(200, { status: 'ok', memory: SIM_OFFLINE ? 'offline' : 'ok' });
    }
    if (method === 'GET' && path === '/api/users') return json(200, USERS);
    if (method === 'GET' && path === '/api/models') return json(200, MODELS);

    if (method === 'GET' && path === '/api/tickets/R-17') {
      if (!northstar) return json(403, { detail: 'R-17 is restricted to Northstar analysts.' });
      if (!ticket) return json(503, { detail: NO_STORY });
      return json(200, Object.assign({}, ticket));
    }

    if (method === 'POST' && path === '/api/corrections') {
      if (!northstar) return json(403, { detail: 'Only Northstar analysts can approve R-17.' });
      if (!ticket) return json(503, { detail: NO_STORY });
      var body = parseBody(opts.body);
      if (!body || body.ticket_id !== 'R-17') return json(404, { detail: 'Unknown ticket.' });
      var text = typeof body.text === 'string' ? body.text.trim() : '';
      if (!text) return json(422, { detail: 'Correction text is required.' });
      if (body.share !== 'org' && body.share !== 'private') {
        return json(422, { detail: 'share must be "org" or "private".' });
      }
      if (!correction) {
        seq += 1;
        correction = {
          record_id: 'rec_r17_' + String(1000 + seq),
          status: 'indexing',
          error: null,
          text: text,
          author: user.name,
          attempts: 0
        };
        ticket.status = 'approved';
        ticket.corrected_total_m = story.total_m;
        startIndexing();
      }
      // Idempotent: a repeat POST returns the existing record and never duplicates the ticket action.
      return json(202, correctionPayload());
    }

    match = /^\/api\/corrections\/([^/]+)\/retry$/.exec(path);
    if (match && method === 'POST') {
      if (!northstar) return json(403, { detail: 'Only Northstar analysts can retry R-17.' });
      if (!correction || correction.record_id !== decodeURIComponent(match[1])) {
        return json(404, { detail: 'Unknown correction record.' });
      }
      if (correction.status === 'failed') startIndexing();
      return json(202, correctionPayload());
    }

    match = /^\/api\/corrections\/([^/]+)$/.exec(path);
    if (match && method === 'GET') {
      if (!northstar) return json(403, { detail: 'This correction is restricted to Northstar analysts.' });
      if (!correction || correction.record_id !== decodeURIComponent(match[1])) {
        return json(404, { detail: 'Unknown correction record.' });
      }
      var out = { record_id: correction.record_id, status: correction.status };
      if (correction.error) out.error = correction.error;
      return json(200, out);
    }

    if (method === 'POST' && path === '/api/chat') {
      return chat(user, parseBody(opts.body), opts.signal);
    }

    return json(404, { detail: 'Not found.' });
  }

  function mockFetch(input, options) {
    var opts = options || {};
    var signal = opts.signal;
    var path;
    try {
      path = new URL(String(input), window.location.href).pathname;
    } catch (_) {
      path = String(input);
    }
    return new Promise(function (resolve, reject) {
      if (signal && signal.aborted) { reject(abortError()); return; }
      var timer = 0;
      var aborted = false;
      function onAbort() {
        aborted = true;
        window.clearTimeout(timer);
        reject(abortError());
      }
      if (signal) signal.addEventListener('abort', onAbort, { once: true });
      // Every request waits for the cached EDGAR facts to load (or to be found missing).
      storyReady.then(function () {
        if (aborted) return;
        timer = window.setTimeout(function () {
          if (signal) signal.removeEventListener('abort', onAbort);
          try {
            resolve(handle(path, opts));
          } catch (_) {
            resolve(json(500, { detail: 'Mock server error.' }));
          }
        }, LATENCY_MS);
      });
    });
  }

  window.DeskRelayMock = { fetch: mockFetch };
})();
