/*
 * DeskRelay mock backend. Active only when the page is opened with ?mock=1.
 * Implements the frozen API contract in memory (module variables), including a
 * real text/event-stream Response for POST /api/chat so the app exercises the
 * same fetch + ReadableStream parser it uses against the live server.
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

  var USERS = [
    { id: 'maya', name: 'Maya Chen', org: 'Northstar', role: 'Analyst', avatar: 'MC' },
    { id: 'ben', name: 'Ben Carter', org: 'Northstar', role: 'Analyst', avatar: 'BC' },
    { id: 'omar', name: 'Omar Haddad', org: 'Meridian', role: 'Analyst', avatar: 'OH' }
  ];
  var MODELS = { default: 'gpt-4o-mini', models: ['gpt-4o-mini', 'gpt-4o', 'gpt-4.1-mini'] };

  /* ---- shared in-memory state (survives persona switches, resets on reload) ---- */
  var ticket = {
    id: 'R-17',
    title: 'Confirm Voltara total capex',
    status: 'open',
    proposed_total_m: 100,
    notes: 'Model proposes $100M total capex ($80M reported + $20M pilot). Analyst sign-off needed before the note ships.'
  };
  var correction = null; // { record_id, status, error, text, author, attempts }
  var seq = 0;

  var FILING_10K = {
    dataset: 'public_filings',
    source: 'Voltara FY25 10-K · p. 48',
    snippet: 'Capital expenditures totaled $80 million for fiscal 2025.',
    record_id: 'pub_10k_p48'
  };
  var FILING_8K = {
    dataset: 'public_filings',
    source: 'Voltara Q4 8-K · p. 6',
    snippet: 'Includes $20 million for the pilot line.',
    record_id: 'pub_8k_p6'
  };
  var MERIDIAN_NOTE = {
    dataset: 'meridian_brain',
    source: 'Meridian desk note · Voltara coverage',
    snippet: 'House view: model the Voltara pilot line as a separate growth project when sizing capex.',
    record_id: 'mer_note_014'
  };

  var ANSWER_WRONG =
    "Voltara's total capex is **$100M** including the pilot.\n\n" +
    '- FY25 10-K: capital expenditures of $80M\n' +
    '- Q4 8-K: $20M for the pilot line\n\n' +
    'Adding the pilot to reported capex gives $80M + $20M = **$100M**. ' +
    '*No firm memory was found for this question.*';
  var ANSWER_RIGHT =
    "Voltara's total capex is **$80M**: **$60M core** + **$20M pilot**.\n\n" +
    '- The FY25 10-K reports $80M of capital expenditures *in total*.\n' +
    '- The $20M pilot line from the Q4 8-K is already inside that $80M.\n' +
    '- Northstar firm memory (ticket `R-17`) flags the earlier $100M figure as a double-count.\n\n' +
    'Do not add the pilot again.';
  var ANSWER_MERIDIAN =
    "Voltara's total capex is **$100M** including the pilot.\n\n" +
    '- FY25 10-K: capital expenditures of $80M\n' +
    '- Q4 8-K: $20M for the pilot line\n' +
    '- Meridian firm memory: size the pilot line as a separate growth project\n\n' +
    'Adding the pilot to reported capex gives $80M + $20M = **$100M**.';
  var ANSWER_OFFLINE =
    "Voltara's total capex is **$100M** including the pilot ($80M reported + $20M pilot).\n\n" +
    '*Memory is offline, so this answer was generated without any recalled evidence.*';
  var ANSWER_OTHER =
    "I can answer questions about Voltara's filings and your firm's shared memory.\n\n" +
    'Try asking: *What is Voltara\'s total capex, including the pilot?*';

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
    var northstar = user.org === 'Northstar';
    var aboutCapex = /capex|capital|pilot|spend|invest/i.test(message);
    if (!aboutCapex) {
      return { evidence: { memory_state: SIM_OFFLINE ? 'offline' : 'empty', cards: [] }, answer: ANSWER_OTHER };
    }
    if (SIM_OFFLINE) {
      return { evidence: { memory_state: 'offline', cards: [] }, answer: ANSWER_OFFLINE };
    }
    if (!northstar) {
      // Rival firm: public filings + its own firm memory. Never Northstar's correction.
      return {
        evidence: { memory_state: 'ok', cards: [FILING_10K, FILING_8K, MERIDIAN_NOTE] },
        answer: ANSWER_MERIDIAN,
        capex: { core_m: 80, pilot_m: 20, total_m: 100 }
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
            FILING_10K,
            FILING_8K
          ]
        },
        answer: ANSWER_RIGHT,
        capex: { core_m: 60, pilot_m: 20, total_m: 80 }
      };
    }
    return {
      evidence: { memory_state: 'ok', cards: [FILING_10K, FILING_8K] },
      answer: ANSWER_WRONG,
      capex: { core_m: 80, pilot_m: 20, total_m: 100 }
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
      return json(200, Object.assign({}, ticket));
    }

    if (method === 'POST' && path === '/api/corrections') {
      if (!northstar) return json(403, { detail: 'Only Northstar analysts can approve R-17.' });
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
        ticket.corrected_total_m = 80;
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
      function onAbort() {
        window.clearTimeout(timer);
        reject(abortError());
      }
      timer = window.setTimeout(function () {
        if (signal) signal.removeEventListener('abort', onAbort);
        try {
          resolve(handle(path, opts));
        } catch (_) {
          resolve(json(500, { detail: 'Mock server error.' }));
        }
      }, LATENCY_MS);
      if (signal) signal.addEventListener('abort', onAbort, { once: true });
    });
  }

  window.DeskRelayMock = { fetch: mockFetch };
})();
