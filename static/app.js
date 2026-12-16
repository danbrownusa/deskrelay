/*
 * DeskRelay front end — vanilla JS, no build step, no dependencies.
 *
 * Security: every piece of server- or user-supplied text is rendered with
 * textContent / createElement only (no HTML-string sinks), nothing is evaluated
 * dynamically, all handlers use addEventListener, and the page ships a strict CSP
 * (script-src 'self'; style-src 'self').
 */
(function () {
  'use strict';

  const query = new URLSearchParams(window.location.search);
  const MOCK = false;  // the ?mock=1 demo mode (fake data) is removed: real EDGAR data only

  const TICKET_ID = 'R-17';
  const TICKET_ORG = 'Northstar';
  const TICKET_TICKER = 'MSFT';  // the company ticket R-17 and the capex card are about
  const POLL_MS = 1500;
  const HEALTH_MS = 30000;
  const MAX_POLL_ERRORS = 8;
  // The correction draft starts empty: its text, with the real filing figures, comes from
  // the ticket's optional suggested_correction field (see loadTicket). No figure lives here.
  const DEFAULT_CORRECTION = '';
  const CORE_NAME = 'Rest of year';
  const PART_NAME = 'First quarter';
  const FALLBACK_USERS = [
    { id: 'maya', name: 'Maya Chen', org: 'Northstar', role: 'Analyst', avatar: 'MC' },
    { id: 'ben', name: 'Ben Carter', org: 'Northstar', role: 'Analyst', avatar: 'BC' },
    { id: 'omar', name: 'Omar Haddad', org: 'Meridian', role: 'Analyst', avatar: 'OH' }
  ];
  const KEY_PERSONA = 'deskrelay.persona';
  const KEY_RECORD = MOCK ? 'deskrelay.record.mock' : 'deskrelay.record';

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const ICONS = {
    spark: ['M12 3l2.1 6.3 6.4 2.2-6.4 2.2L12 20l-2.1-6.3-6.4-2.2 6.4-2.2z'],
    doc: ['M7 3h7l5 5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z', 'M14 3v5h5', 'M9 13h6M9 17h6'],
    firm: [
      'M9 11a3.5 3.5 0 1 0 0-7a3.5 3.5 0 0 0 0 7z',
      'M2.5 20a6.5 6.5 0 0 1 13 0',
      'M16 4.2a3.5 3.5 0 0 1 0 6.6',
      'M18 14.2a6.5 6.5 0 0 1 3.5 5.8'
    ],
    lock: ['M6 11h12a1 1 0 0 1 1 1v8a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-8a1 1 0 0 1 1-1z', 'M8 11V8a4 4 0 0 1 8 0v3'],
    check: ['M5 12.5l4.5 4.5L19 7.5'],
    alert: ['M12 4l9 16H3z', 'M12 10v4M12 17v.5'],
    expand: ['M14 4h6v6', 'M20 4l-7 7', 'M10 20H4v-6', 'M4 20l7-7']
  };
  const DONUT_R = 56;
  const DONUT_CENTER = 80;
  const DONUT_LEN = 2 * Math.PI * DONUT_R;

  const $ = {};
  const state = {
    users: FALLBACK_USERS.slice(),
    user: FALLBACK_USERS[0],
    model: '',
    sessionId: '',
    asked: [],
    streaming: false,
    abort: null,
    runId: 0,
    memoryOffline: false,
    currentEvidenceOffline: false,
    serverDown: false,
    ticket: null,
    ticketError: '',
    capex: null,
    draft: DEFAULT_CORRECTION,
    draftEdited: false,
    correction: { recordId: '', status: 'idle', error: '', visibleTo: '', busy: false }
  };
  let pollTimer = null;
  let pollInFlight = false;
  let pollErrors = 0;
  let memoryRowKey = null;
  let capexAside = null;  // the capex figures put aside while another company is picked

  /* ------------------------------------------------------------------ utils */

  function str(value) {
    return typeof value === 'string' ? value : '';
  }

  function num(value) {
    return typeof value === 'number' && isFinite(value) ? value : null;
  }

  function money(millions) {
    // Real filing figures run to six digits of $ millions: group them ("$12,345M").
    return '$' + (Math.round(millions * 10) / 10).toLocaleString('en-US') + 'M';
  }

  function errorText(err) {
    if (err instanceof TypeError) return 'Cannot reach the DeskRelay server.';
    const message = err && typeof err.message === 'string' ? err.message : '';
    return message || 'Something went wrong.';
  }

  /** Build an element. Text is always set via textContent / text nodes. */
  function el(tag, attrs) {
    const node = document.createElement(tag);
    if (attrs) {
      Object.keys(attrs).forEach(function (key) {
        const value = attrs[key];
        if (value === null || value === undefined || value === false) return;
        if (key === 'class') node.className = value;
        else if (key === 'text') node.textContent = String(value);
        else node.setAttribute(key, value === true ? '' : String(value));
      });
    }
    for (let i = 2; i < arguments.length; i += 1) {
      const child = arguments[i];
      if (child === null || child === undefined || child === false) continue;
      node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
    }
    return node;
  }

  function icon(name, extraClass) {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('aria-hidden', 'true');
    svg.setAttribute('class', 'icon' + (extraClass ? ' ' + extraClass : ''));
    (ICONS[name] || ICONS.doc).forEach(function (d) {
      const path = document.createElementNS(SVG_NS, 'path');
      path.setAttribute('d', d);
      svg.appendChild(path);
    });
    return svg;
  }

  function pill(cls, text, lead) {
    let leadNode;
    if (lead === 'spinner') leadNode = el('span', { class: 'spinner' });
    else if (lead === 'check' || lead === 'alert') leadNode = icon(lead, 'icon-xs');
    else leadNode = el('span', { class: 'dot' });
    return el('span', { class: 'pill ' + cls }, leadNode, el('span', { text: text }));
  }

  function storageGet(key) {
    try {
      return window.sessionStorage.getItem(key) || '';
    } catch (_) {
      return '';
    }
  }

  function storageSet(key, value) {
    try {
      if (value) window.sessionStorage.setItem(key, value);
      else window.sessionStorage.removeItem(key);
    } catch (_) {
      /* storage unavailable (private mode): state simply is not persisted */
    }
  }

  function newSessionId() {
    const c = window.crypto;
    if (c && typeof c.randomUUID === 'function') return c.randomUUID();
    if (c && typeof c.getRandomValues === 'function') {
      const b = c.getRandomValues(new Uint8Array(16));
      b[6] = (b[6] & 0x0f) | 0x40;
      b[8] = (b[8] & 0x3f) | 0x80;
      const h = Array.prototype.map.call(b, function (x) {
        return (x < 16 ? '0' : '') + x.toString(16);
      });
      return (
        h.slice(0, 4).join('') + '-' + h.slice(4, 6).join('') + '-' + h.slice(6, 8).join('') + '-' +
        h.slice(8, 10).join('') + '-' + h.slice(10).join('')
      );
    }
    return 'session-' + Date.now().toString(36) + '-' + Math.floor(performance.now() * 1000).toString(36);
  }

  function initials(name) {
    return name
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map(function (part) { return part.charAt(0).toUpperCase(); })
      .join('');
  }

  function titleCase(word) {
    return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
  }

  function canApprove(user) {
    return str(user && user.org).trim().toLowerCase() === TICKET_ORG.toLowerCase();
  }

  /**
   * Ticket R-17 and the capex card are about Microsoft: they show only while MSFT is the
   * picked company (static/picker.js), or while none is picked.
   */
  function isMsftContext() {
    const ticker = typeof window.deskrelayTicker === 'function' ? window.deskrelayTicker() : '';
    return !ticker || ticker === TICKET_TICKER;
  }

  /* -------------------------------------------------------------------- api */

  /** Every API call goes through here so the X-User header is always set. */
  function apiFetch(path, options) {
    const opts = Object.assign({ method: 'GET' }, options || {});
    const headers = Object.assign({ Accept: 'application/json' }, opts.headers || {});
    headers['X-User'] = state.user.id;
    if (opts.body !== undefined && opts.body !== null) headers['Content-Type'] = 'application/json';
    opts.headers = headers;
    opts.credentials = 'same-origin';
    opts.cache = 'no-store';
    return MOCK ? window.DeskRelayMock.fetch(path, opts) : window.fetch(path, opts);
  }

  /** Turn a non-2xx response into an Error carrying the server's {"detail"} text. */
  async function errorFromResponse(res) {
    let message = 'Request failed (' + res.status + ').';
    try {
      const body = await res.json();
      if (body && typeof body.detail === 'string' && body.detail) {
        message = body.detail;
      } else if (body && Array.isArray(body.detail)) {
        const parts = body.detail
          .map(function (item) { return item && typeof item.msg === 'string' ? item.msg : ''; })
          .filter(Boolean);
        if (parts.length) message = parts.join('; ');
      }
    } catch (_) {
      /* non-JSON error body: keep the generic message */
    }
    const err = new Error(message);
    err.status = res.status;
    return err;
  }

  async function apiJson(path, options) {
    const res = await apiFetch(path, options);
    if (!res.ok) throw await errorFromResponse(res);
    return res.json();
  }

  /* --------------------------------------------------------------- personas */

  function normalizeUser(raw) {
    if (!raw || typeof raw.id !== 'string' || !/^[\w.-]{1,64}$/.test(raw.id)) return null;
    const name = str(raw.name).trim() || raw.id;
    return {
      id: raw.id,
      name: name,
      org: str(raw.org).trim() || 'Unknown firm',
      role: str(raw.role).trim(),
      avatar: (str(raw.avatar).trim() || initials(name)).slice(0, 3)
    };
  }

  function avatarNode(user, extraClass) {
    const tone = Math.max(0, state.users.findIndex(function (u) { return u.id === user.id; })) % 4;
    return el('span', {
      class: 'avatar' + (extraClass ? ' ' + extraClass : ''),
      'data-tone': tone,
      'aria-hidden': 'true',
      text: user.avatar
    });
  }

  function orgLine(user) {
    return user.org + (user.role ? ' · ' + user.role : '');
  }

  function renderPersona() {
    const user = state.user;
    const tone = Math.max(0, state.users.findIndex(function (u) { return u.id === user.id; })) % 4;
    $.personaAvatar.textContent = user.avatar;
    $.personaAvatar.setAttribute('data-tone', tone);
    $.personaName.textContent = user.name;
    $.personaOrg.textContent = orgLine(user);

    const others = [];
    state.users.forEach(function (u) {
      if (u.org !== user.org && others.indexOf(u.org) === -1) others.push(u.org);
    });
    $.tenantText.textContent =
      'Tenant: ' + user.org + (others.length ? ' – isolated from ' + others.join(', ') : '');
  }

  function renderPersonaMenu() {
    $.personaMenu.replaceChildren();
    state.users.forEach(function (user) {
      const selected = user.id === state.user.id;
      const button = el(
        'button',
        { type: 'button', class: 'persona-item', role: 'option', 'aria-selected': selected ? 'true' : 'false', 'data-user': user.id },
        avatarNode(user),
        el('span', { class: 'persona-text' },
          el('span', { class: 'persona-name', text: user.name }),
          el('span', { class: 'persona-org', text: orgLine(user) })),
        selected ? icon('check', 'check') : null
      );
      $.personaMenu.appendChild(el('li', { role: 'presentation' }, button));
    });
  }

  function openPersonaMenu() {
    $.personaMenu.hidden = false;
    $.personaBtn.setAttribute('aria-expanded', 'true');
  }

  function closePersonaMenu() {
    $.personaMenu.hidden = true;
    $.personaBtn.setAttribute('aria-expanded', 'false');
  }

  function selectPersona(id) {
    closePersonaMenu();
    const next = state.users.find(function (u) { return u.id === id; });
    if (!next || next.id === state.user.id) return;
    state.user = next;
    storageSet(KEY_PERSONA, next.id);
    renderPersona();
    renderPersonaMenu();
    // A different analyst never sees the previous analyst's chat, evidence or ticket data.
    state.ticket = null;
    state.ticketError = '';
    state.draft = DEFAULT_CORRECTION;
    if (state.correction.status === 'idle') state.correction.error = '';
    resetConversation();
    renderTicket();
    loadTicket();
    refreshHealth();
    syncCorrection();
  }

  async function loadUsers(wanted) {
    try {
      const list = await apiJson('/api/users');
      const clean = Array.isArray(list) ? list.map(normalizeUser).filter(Boolean) : [];
      if (clean.length) state.users = clean;
    } catch (_) {
      /* keep the hardcoded fallback personas */
    }
    const current = state.user.id;
    state.user =
      state.users.find(function (u) { return u.id === wanted; }) ||
      state.users.find(function (u) { return u.id === current; }) ||
      state.users[0];
    renderPersona();
    renderPersonaMenu();
    renderTicket();
    if (!$.messages.querySelector('.msg')) $.messages.replaceChildren(buildWelcome());
  }

  /* ----------------------------------------------------------------- models */

  async function loadModels() {
    let models = [];
    let preferred = '';
    try {
      const data = await apiJson('/api/models');
      if (data && Array.isArray(data.models)) {
        models = data.models.filter(function (m) { return typeof m === 'string' && m; });
      }
      preferred = str(data && data.default);
    } catch (_) {
      /* fall through to "server default" */
    }
    if (preferred && models.indexOf(preferred) === -1) models.unshift(preferred);

    $.modelSelect.replaceChildren();
    if (!models.length) {
      $.modelSelect.appendChild(new Option('Server default', ''));
      $.modelSelect.disabled = true;
      state.model = '';
      return;
    }
    models.forEach(function (name) {
      $.modelSelect.appendChild(new Option(name, name));
    });
    state.model = models.indexOf(state.model) !== -1 ? state.model : preferred || models[0];
    $.modelSelect.value = state.model;
    $.modelSelect.disabled = false;
  }

  /* ----------------------------------------------------------------- health */

  function isMemoryOffline() {
    return state.memoryOffline;
  }

  function renderMemoryPills() {
    const offline = isMemoryOffline();
    let cls = 'pill-ok';
    let text = 'Memory online';
    if (state.serverDown) {
      cls = 'pill-failed';
      text = 'Server unreachable';
    } else if (offline) {
      cls = 'pill-offline';
      text = 'Memory offline';
    }
    $.memoryPill.className = 'pill ' + cls;
    $.memoryPillText.textContent = text;
    $.evidenceOffline.hidden = !state.currentEvidenceOffline;
    renderCorrectionState();
  }

  async function refreshHealth() {
    try {
      const health = await apiJson('/api/health');
      state.memoryOffline = !!health && health.memory === 'offline';
      state.serverDown = false;
    } catch (_) {
      state.serverDown = true;
    }
    renderMemoryPills();
  }

  /* --------------------------------------------------------------- markdown */

  // Linear-time inline tokens: **bold**, *italic*, `code`. No nesting, no links, no HTML.
  const INLINE_RE = /\*\*([^*\n]+)\*\*|\*([^*\s][^*\n]*)\*|`([^`\n]+)`/g;

  function appendInline(parent, text) {
    let last = 0;
    let match;
    INLINE_RE.lastIndex = 0;
    while ((match = INLINE_RE.exec(text)) !== null) {
      if (match.index > last) parent.appendChild(document.createTextNode(text.slice(last, match.index)));
      if (match[1] !== undefined) parent.appendChild(el('strong', { text: match[1] }));
      else if (match[2] !== undefined) parent.appendChild(el('em', { text: match[2] }));
      else parent.appendChild(el('code', { text: match[3] }));
      last = match.index + match[0].length;
    }
    if (last < text.length) parent.appendChild(document.createTextNode(text.slice(last)));
  }

  /** Minimal markdown -> DOM nodes (paragraphs, line breaks, bullet/numbered lists, bold, italic, code). */
  function renderMarkdown(source) {
    const frag = document.createDocumentFragment();
    const lines = String(source).replace(/\r\n?/g, '\n').split('\n');
    let para = [];
    let list = null;
    let listTag = '';

    function flushPara() {
      if (!para.length) return;
      const p = el('p');
      para.forEach(function (line, i) {
        if (i) p.appendChild(el('br'));
        appendInline(p, line);
      });
      frag.appendChild(p);
      para = [];
    }
    function flushList() {
      if (list) frag.appendChild(list);
      list = null;
      listTag = '';
    }

    lines.forEach(function (rawLine) {
      const line = rawLine.trim();
      if (!line) {
        flushPara();
        flushList();
        return;
      }
      const bullet = /^[-*•]\s+(.*)$/.exec(line);
      const numbered = bullet ? null : /^\d{1,3}[.)]\s+(.*)$/.exec(line);
      if (bullet || numbered) {
        flushPara();
        const tag = bullet ? 'ul' : 'ol';
        if (!list || listTag !== tag) {
          flushList();
          list = el(tag);
          listTag = tag;
        }
        const item = el('li');
        appendInline(item, (bullet || numbered)[1]);
        list.appendChild(item);
        return;
      }
      flushList();
      const heading = /^#{1,6}\s+(.*)$/.exec(line);
      if (heading) {
        flushPara();
        const h = el('p', { class: 'md-heading' });
        appendInline(h, heading[1]);
        frag.appendChild(h);
        return;
      }
      para.push(line);
    });
    flushPara();
    flushList();
    return frag;
  }

  /* --------------------------------------------------------------- evidence */

  function classifyDataset(dataset) {
    const ds = str(dataset);
    if (ds === 'public_filings') return { kind: 'public', label: 'Public filing', detail: '', iconName: 'doc' };
    const brain = /^([a-z0-9]+)_brain$/i.exec(ds);
    if (brain) return { kind: 'firm', label: 'Firm memory', detail: titleCase(brain[1]), iconName: 'firm' };
    const priv = /^([\w.-]+)_private$/i.exec(ds);
    if (priv) {
      const mine = priv[1].toLowerCase() === state.user.id.toLowerCase();
      return { kind: 'private', label: mine ? 'Your memory' : 'Private memory', detail: '', iconName: 'lock' };
    }
    return { kind: 'other', label: 'Memory', detail: ds, iconName: 'doc' };
  }

  function datasetLabel(info) {
    return info.label + (info.detail ? ' · ' + info.detail : '');
  }

  // A live card (card.live === true) holds figures fetched from SEC EDGAR for this answer.
  function cardInfo(card) {
    if (card && card.live === true) return { kind: 'live', label: 'Live · SEC EDGAR', detail: '', iconName: 'doc' };
    return classifyDataset(card && card.dataset);
  }

  // Only links to the SEC's own sites are ever made clickable.
  function secUrl(value) {
    const text = str(value);
    if (text.indexOf('https://www.sec.gov/') !== 0 && text.indexOf('https://data.sec.gov/') !== 0) return '';
    try {
      const url = new URL(text);
      const host = url.hostname === 'www.sec.gov' || url.hostname === 'data.sec.gov';
      return url.protocol === 'https:' && host && !url.username && !url.password && !url.port ? url.href : '';
    } catch (err) {
      return '';
    }
  }

  function buildLiveLinks(card) {
    const wrap = el('div', { class: 'ev-links' });
    const seen = [];
    function add(label, value) {
      const href = secUrl(value);
      if (!href || seen.indexOf(href) !== -1 || seen.length >= 4) return;
      seen.push(href);
      wrap.appendChild(el('a', {
        class: 'ev-link', href: href, target: '_blank', rel: 'noopener noreferrer',
        text: str(label).slice(0, 60) || 'View on SEC EDGAR',
      }));
    }
    (Array.isArray(card.links) ? card.links : []).forEach(function (link) {
      if (link && typeof link === 'object') add(link.label, link.url);
    });
    if (!seen.length) add('View on SEC EDGAR', card.url);
    return seen.length ? wrap : null;
  }

  // The dataset label of a card, with the green dot of a live one.
  function fillEvidenceLabel(node, info) {
    node.replaceChildren(datasetLabel(info));
    if (info.kind === 'live') node.prepend(el('span', { class: 'live-dot', 'aria-hidden': 'true' }));
  }

  function evidenceClass(base, card, info) {
    return base + ' ev-' + info.kind + (info.kind === 'live' && card.error === true ? ' ev-live-error' : '');
  }

  function buildEvidenceCard(card) {
    const c = card && typeof card === 'object' ? card : {};
    const info = cardInfo(c);
    const source = str(c.source) || 'Unknown source';
    const label = el('span', { class: 'ev-label' });
    fillEvidenceLabel(label, info);
    const top = el('div', { class: 'ev-top' }, label);
    if (str(c.record_id)) top.appendChild(el('span', { class: 'ev-id', text: c.record_id }));
    top.appendChild(icon('expand', 'icon-xs ev-expand'));
    // The card shows three lines; this button covers it (the filing links stay above it)
    // and opens the whole text. A real button: Enter and Space work without more code.
    const open = el('button', {
      type: 'button', class: 'ev-open', 'aria-haspopup': 'dialog', 'aria-label': 'Show full evidence: ' + source
    });
    open.addEventListener('click', function () { openEvidence(c, open); });
    return el(
      'div',
      { class: evidenceClass('ev', c, info), title: str(c.dataset) },
      open,
      el('span', { class: 'ev-tile' }, icon(info.iconName)),
      el('div', { class: 'ev-body' },
        top,
        el('div', { class: 'ev-source', text: source }),
        el('div', { class: 'ev-snippet', text: str(c.snippet) }),
        info.kind === 'live' ? buildLiveLinks(c) : null)
    );
  }

  /* The evidence dialog: the whole text of one card, its source and its filing links. */

  let evidenceOpener = null;   // the card button to give the focus back to
  let backdropPress = false;   // a press that began on the dialog's backdrop

  function openEvidence(card, opener) {
    const modal = $.evidenceModal;
    const info = cardInfo(card);
    modal.className = evidenceClass('ev-modal', card, info);
    fillEvidenceLabel($.evidenceModalLabel, info);
    $.evidenceModalId.textContent = str(card.record_id);
    $.evidenceModalTitle.textContent = str(card.source) || 'Unknown source';
    // `text` is the whole evidence when the server sends it; a snippet is never cut here.
    $.evidenceModalText.textContent =
      str(card.text) || str(card.snippet) || 'No text was returned for this evidence.';
    const links = buildLiveLinks(card);  // SEC links only, each in a new tab
    $.evidenceModalLinks.replaceChildren();
    if (links) $.evidenceModalLinks.appendChild(links);
    $.evidenceModalLinks.hidden = !links;
    evidenceOpener = opener || null;
    backdropPress = false;
    if (!modal.open) modal.showModal();  // modal: focus moves in and stays in; Escape closes
    $.evidenceModalText.scrollTop = 0;
  }

  function onBackdrop(event) {
    const box = $.evidenceModal.getBoundingClientRect();
    return event.target === $.evidenceModal && (
      event.clientX < box.left || event.clientX > box.right ||
      event.clientY < box.top || event.clientY > box.bottom);
  }

  function bindEvidenceModal() {
    const modal = $.evidenceModal;
    $.evidenceModalClose.addEventListener('click', function () { modal.close(); });
    // Only a press that both starts and ends on the backdrop closes, so dragging a text
    // selection out of the dialog does not.
    modal.addEventListener('pointerdown', function (event) { backdropPress = onBackdrop(event); });
    modal.addEventListener('click', function (event) {
      if (backdropPress && onBackdrop(event)) modal.close();
    });
    modal.addEventListener('close', function () {
      if (evidenceOpener && evidenceOpener.isConnected) evidenceOpener.focus();
      evidenceOpener = null;
    });
  }

  function renderEvidence(evidence) {
    const list = $.evidenceList;
    list.replaceChildren();
    // Latest signal wins: a real evidence payload updates the memory state; clearing the panel does not.
    state.currentEvidenceOffline = !!evidence && evidence.memory_state === 'offline';
    if (evidence) state.memoryOffline = state.currentEvidenceOffline;
    renderMemoryPills();

    if (!evidence) {
      list.appendChild(el('p', { class: 'note', text: 'Evidence for the latest answer appears here.' }));
      $.evidenceCount.hidden = true;
      return;
    }
    const cards = Array.isArray(evidence.cards) ? evidence.cards : [];
    if (evidence.memory_state === 'offline') {
      list.appendChild(el('p', { class: 'note note-warn', text: 'Memory is offline — answered without recalled memories.' }));
    } else if (evidence.memory_state === 'empty') {
      list.appendChild(el('p', { class: 'note note-empty', text: 'No memories yet' }));
    } else if (!cards.length) {
      list.appendChild(el('p', { class: 'note', text: 'No evidence was returned for this answer.' }));
    }
    cards.forEach(function (card) {
      list.appendChild(buildEvidenceCard(card));
    });
    $.evidenceCount.textContent = String(cards.length);
    $.evidenceCount.hidden = !cards.length;
    list.scrollTop = 0;
  }

  /* ----------------------------------------------- corrected figures inline */

  /*
   * A figure in an answer that a recalled correction set is wrapped in
   * <mark class="corrected">, with a tooltip (old figure struck out, new figure, who, when,
   * ticket, reason) and a click / Enter that opens the correction's evidence. Everything is
   * built with createElement and textContent: the answer and the correction are text, never
   * markup. The corrections come from GET /api/corrections, which lists only what the
   * current analyst may see, and only those recalled as evidence for the answer count.
   */

  let correctedSeq = 0;   // tooltip ids
  let openTip = null;     // { wrap, mark, tip } of the tooltip now showing
  let tipTimer = null;

  // Digits with optional thousands separators, as a pattern: "1234567" -> "1,?234,?567".
  function groupedDigits(digits) {
    let out = '';
    for (let i = 0; i < digits.length; i += 1) {
      if (i && (digits.length - i) % 3 === 0) out += ',?';
      out += digits.charAt(i);
    }
    return out;
  }

  /**
   * The ways an answer writes one figure of $ millions: in millions with or without the
   * unit, in whole dollars, and in billions rounded to one, two or three decimals (there
   * the unit is required: a bare rounded number could be anything).
   */
  function figurePattern(millions) {
    const whole = String(millions);
    const forms = [
      groupedDigits(whole + '000000'),
      groupedDigits(whole) + '(?:\\.0+)?(?:[\\s-]?(?:million|mm|mn|m))?'
    ];
    const billions = [];
    [1, 2, 3].forEach(function (places) {
      const scale = Math.pow(10, places);
      const rounded = Math.round(millions / Math.pow(10, 3 - places));
      if (!rounded) return;
      let frac = String(rounded % scale);
      while (frac.length < places) frac = '0' + frac;
      const int = groupedDigits(String(Math.floor(rounded / scale)));
      [frac, frac.replace(/0+$/, '')].forEach(function (digits) {
        const number = int + (digits ? '\\.' + digits : '');
        if (billions.indexOf(number) === -1) billions.push(number);
      });
    });
    billions.forEach(function (number) {
      forms.push(number + '[\\s-]?(?:billion|bn|b)');
    });
    return new RegExp('\\$?(?:' + forms.join('|') + ')(?!\\w)(?![.,]\\d)', 'gi');
  }

  // False when the digits are the tail of a longer number or of an id ("1,234,567", "AB-1234").
  function standsAlone(text, index) {
    if (text.charAt(index) === '$') return true;
    const before = text.charAt(index - 1);
    const earlier = text.charAt(index - 2);
    if (/\w/.test(before)) return false;
    if ((before === '.' || before === ',') && /\d/.test(earlier)) return false;
    return !(before === '-' && /\w/.test(earlier));
  }

  /**
   * The corrections recalled for one answer, ready to match: each is a correction card in
   * the answer's evidence that the server also lists among the caller's visible
   * corrections, with the figure it set.
   */
  async function recalledCorrections(evidence) {
    const cards = (evidence && Array.isArray(evidence.cards) ? evidence.cards : []).filter(function (card) {
      return card && typeof card === 'object' && str(card.record_id);
    });
    if (!cards.length) return [];
    let rows;
    try {
      rows = await apiJson('/api/corrections');
    } catch (err) {
      return [];  // the answer stands without its highlights
    }
    const found = [];
    // Newest first (the list is oldest first): where two set the same figure, the latest shows.
    (Array.isArray(rows) ? rows.slice().reverse() : []).forEach(function (row) {
      if (!row || typeof row !== 'object') return;
      const card = cards.find(function (c) { return c.record_id === row.record_id; });
      const value = num(row.new_value_m);
      if (!card || value === null || value <= 0 || value > 1e12 || Math.floor(value) !== value) return;
      found.push({ id: row.record_id, row: row, card: card, pattern: figurePattern(value) });
    });
    return found;
  }

  function hideTip(entry) {
    window.clearTimeout(tipTimer);
    tipTimer = null;
    if (!entry) return;
    entry.tip.hidden = true;
    if (openTip === entry) openTip = null;
  }

  function showTip(entry) {
    window.clearTimeout(tipTimer);
    tipTimer = null;
    if (openTip && openTip !== entry) hideTip(openTip);
    openTip = entry;
    entry.tip.hidden = false;
    entry.tip.scrollIntoView({ block: 'nearest' });
  }

  // A moment to move the pointer from the figure onto its tooltip, which keeps it open.
  function hideTipSoon(entry) {
    window.clearTimeout(tipTimer);
    tipTimer = window.setTimeout(function () { hideTip(entry); }, 160);
  }

  function correctedWhen(iso) {
    const when = new Date(str(iso));
    if (!str(iso) || isNaN(when.getTime())) return null;
    let label;
    try {
      label = when.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
    } catch (err) {
      label = when.toLocaleString();
    }
    return el('time', { datetime: when.toISOString(), text: label });
  }

  function buildCorrectedTip(row, id) {
    const values = el('span', { class: 'ct-values' });
    const oldM = num(row.old_value_m);
    if (oldM !== null) {
      // Struck-out text is not announced as such: say "was … now …" to a screen reader.
      values.appendChild(el('span', { class: 'ct-sr', text: 'Was ' }));
      values.appendChild(el('s', { text: money(oldM) }));
      values.appendChild(el('span', { 'aria-hidden': 'true', text: ' → ' }));
      values.appendChild(el('span', { class: 'ct-sr', text: ', now ' }));
    }
    values.appendChild(el('strong', { text: money(row.new_value_m) }));

    const meta = el('span', { class: 'ct-meta' });
    function addMeta(node) {
      if (meta.childNodes.length) meta.appendChild(document.createTextNode(' · '));
      meta.appendChild(node);
    }
    const who = str(row.author) || str(row.created_by);
    if (who) addMeta(el('span', { text: 'Corrected by ' + who }));
    const when = correctedWhen(row.created_at);
    if (when) addMeta(when);
    if (str(row.ticket_id)) addMeta(el('span', { text: 'Ticket ' + row.ticket_id }));

    const reason = str(row.reason) || str(row.text);
    return el('span', { class: 'corrected-tip', role: 'tooltip', id: id, hidden: true },
      el('span', { class: 'ct-head' }, 'Corrected figure', el('span', { class: 'ct-id', text: str(row.record_id) })),
      values,
      meta.childNodes.length ? meta : null,
      reason ? el('span', { class: 'ct-reason', text: reason }) : null,
      el('span', { class: 'ct-hint', text: 'Click or press Enter to open the evidence' }));
  }

  function buildCorrectedMark(figure, item) {
    const id = 'correctedTip' + (correctedSeq += 1);
    const mark = el('mark', {
      class: 'corrected', tabindex: '0', role: 'button', 'aria-haspopup': 'dialog',
      'aria-describedby': id, 'data-correction-id': item.id, text: figure
    });
    const tip = buildCorrectedTip(item.row, id);
    const wrap = el('span', { class: 'corrected-wrap' }, mark, tip);
    const entry = { wrap: wrap, mark: mark, tip: tip };
    let shownAtPress = false;

    function openIt() {
      hideTip(entry);
      openEvidence(item.card, mark);  // the dialog gives the focus back to the figure
    }
    wrap.addEventListener('pointerenter', function (event) {
      if (event.pointerType !== 'touch') showTip(entry);
    });
    wrap.addEventListener('pointerleave', function (event) {
      if (event.pointerType !== 'touch' && document.activeElement !== mark) hideTipSoon(entry);
    });
    mark.addEventListener('focus', function () { showTip(entry); });
    mark.addEventListener('blur', function () {
      if (!wrap.matches(':hover')) hideTip(entry);
    });
    // Touch has no hover: the first tap shows the tooltip, a tap on a shown one opens the evidence.
    mark.addEventListener('pointerdown', function (event) {
      shownAtPress = event.pointerType !== 'touch' || openTip === entry;
    });
    mark.addEventListener('click', function () {
      if (shownAtPress) {
        openIt();
      } else {
        shownAtPress = true;
        showTip(entry);
      }
    });
    mark.addEventListener('keydown', function (event) {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        openIt();
      } else if (event.key === 'Escape' && openTip === entry) {
        event.stopPropagation();
        hideTip(entry);
      }
    });
    return wrap;
  }

  /** Wrap each mention of a recalled correction's figure in the answer's text nodes. */
  function markCorrected(body, corrections) {
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) {
      const parent = walker.currentNode.parentElement;
      if (parent && !parent.closest('.corrected-wrap')) nodes.push(walker.currentNode);
    }
    nodes.forEach(function (node) {
      const text = node.nodeValue;
      const hits = [];
      corrections.forEach(function (item) {
        let match;
        item.pattern.lastIndex = 0;
        while ((match = item.pattern.exec(text)) !== null) {
          if (standsAlone(text, match.index)) {
            hits.push({ start: match.index, end: match.index + match[0].length, item: item });
          } else {
            item.pattern.lastIndex = match.index + 1;
          }
        }
      });
      if (!hits.length) return;
      hits.sort(function (a, b) { return a.start - b.start || b.end - a.end; });
      const frag = document.createDocumentFragment();
      let last = 0;
      hits.forEach(function (hit) {
        if (hit.start < last) return;  // inside an earlier hit
        if (hit.start > last) frag.appendChild(document.createTextNode(text.slice(last, hit.start)));
        frag.appendChild(buildCorrectedMark(text.slice(hit.start, hit.end), hit.item));
        last = hit.end;
      });
      if (last < text.length) frag.appendChild(document.createTextNode(text.slice(last)));
      node.parentNode.replaceChild(frag, node);
    });
  }

  /**
   * An approved correction joins the evidence at once, as the card recall returns for it
   * (firm memory, source "correction-<record id>"); the next answer's evidence replaces it.
   */
  function showCorrectionEvidence(recordId, text) {
    const list = $.evidenceList;
    const fact = text.replace(/\s+/g, ' ');  // one line, as the server stores it
    // The "nothing here" notes no longer hold; the memory-offline warning stays.
    list.querySelectorAll('.note:not(.note-warn)').forEach(function (note) { note.remove(); });
    list.prepend(buildEvidenceCard({
      dataset: TICKET_ORG.toLowerCase() + '_brain',
      source: 'correction-' + recordId,
      record_id: recordId,
      snippet: fact,
      text: fact
    }));
    $.evidenceCount.textContent = String(list.querySelectorAll('.ev').length);
    $.evidenceCount.hidden = false;
    list.scrollTop = 0;
  }

  /* ------------------------------------------------------------------ capex */

  function placeDonutLabel(node, midPct, pct) {
    const angle = (midPct / 100) * 2 * Math.PI;
    node.setAttribute('x', (DONUT_CENTER + DONUT_R * Math.sin(angle)).toFixed(1));
    node.setAttribute('y', (DONUT_CENTER - DONUT_R * Math.cos(angle) + 5).toFixed(1));
    node.textContent = Math.round(pct) + '%';
    node.classList.toggle('is-hidden', pct < 7);
  }

  function drawDonut(corePct, pilotPct, coreName, partName) {
    const coreLen = (DONUT_LEN * corePct) / 100;
    const pilotLen = (DONUT_LEN * pilotPct) / 100;
    $.donutCore.setAttribute('stroke-dasharray', coreLen.toFixed(2) + ' ' + (DONUT_LEN - coreLen).toFixed(2));
    $.donutPilot.setAttribute('stroke-dasharray', pilotLen.toFixed(2) + ' ' + (DONUT_LEN - pilotLen).toFixed(2));
    $.donutPilot.setAttribute('stroke-dashoffset', (-coreLen).toFixed(2));
    placeDonutLabel($.donutCorePct, corePct / 2, corePct);
    placeDonutLabel($.donutPilotPct, corePct + pilotPct / 2, pilotPct);
    $.donutTitle.textContent =
      'Capex split: ' + coreName + ' ' + Math.round(corePct) + '%, ' + partName + ' ' + Math.round(pilotPct) + '%';
  }

  function renderCapex() {
    const capex = state.capex;
    if (!capex) {
      // No figures yet: an empty ring, with no placeholder split or percentages.
      $.capexCard.dataset.state = 'idle';
      drawDonut(0, 0, CORE_NAME, PART_NAME);
      $.donutTitle.textContent = 'Capex split: no figures yet';
      $.capexOld.hidden = true;
      $.capexArrow.hidden = true;
      $.capexTotal.textContent = '—';
      $.capexCaption.textContent = 'Ask about capex to populate';
      $.capexCoreLabel.textContent = CORE_NAME + ' —';
      $.capexPilotLabel.textContent = PART_NAME + ' —';
      return;
    }
    const coreName = capex.coreName || CORE_NAME;
    const partName = capex.partName || PART_NAME;
    const corePct = (capex.core / (capex.core + capex.pilot)) * 100;
    drawDonut(corePct, 100 - corePct, coreName, partName);

    const proposed = state.ticket ? num(state.ticket.proposed_total_m) : null;
    const reconciled = proposed !== null && capex.total < proposed;
    $.capexCard.dataset.state = reconciled ? 'reconciled' : 'answer';
    $.capexOld.hidden = !reconciled;
    $.capexArrow.hidden = !reconciled;
    if (reconciled) $.capexOld.textContent = money(proposed);
    $.capexTotal.textContent = money(capex.total);
    $.capexCaption.textContent = reconciled ? partName + ' counted once — reconciled' : 'Total from the latest answer';
    $.capexCoreLabel.textContent = coreName + ' ' + money(capex.core);
    $.capexPilotLabel.textContent = partName + ' ' + money(capex.pilot);
  }

  function setCapex(raw) {
    if (!raw || typeof raw !== 'object') return;
    const core = num(raw.core_m);
    const pilot = num(raw.pilot_m);
    if (core === null || pilot === null || core < 0 || pilot < 0 || core + pilot <= 0) return;
    const total = num(raw.total_m);
    state.capex = {
      core: core,
      pilot: pilot,
      total: total === null ? core + pilot : total,
      // Optional names for the two parts (core_label / pilot_label), shown as plain text.
      coreName: str(raw.core_label),
      partName: str(raw.pilot_label)
    };
    renderCapex();
  }

  /** The picked company changed: put Microsoft's cards away, or bring them back as they were. */
  function syncTickerContext() {
    if (!isMsftContext()) {
      if (state.capex) capexAside = state.capex;
      state.capex = null;
    } else if (capexAside) {
      state.capex = capexAside;
      capexAside = null;
    }
    renderTicket();  // hides or shows the ticket card
    renderCapex();
  }

  /* ------------------------------------------------------------------- chat */

  function buildWelcome() {
    return el(
      'div',
      { class: 'welcome' },
      el('span', { class: 'tile tile-blue tile-lg' }, icon('spark', 'icon-fill')),
      el('h2', { text: 'Ask the Research Agent' }),
      el('p', {
        text:
          'Answers draw on public filings plus the memory ' + state.user.org +
          ' analysts have shared. Other firms never see it.'
      })
    );
  }

  function scrollToBottom(force) {
    const box = $.messages;
    if (force || box.scrollHeight - box.scrollTop - box.clientHeight < 140) box.scrollTop = box.scrollHeight;
  }

  function syncComposer() {
    const value = $.chatInput.value;
    $.chatInput.rows = Math.min(5, Math.max(1, value.split('\n').length));
    $.sendBtn.disabled = !state.streaming && !value.trim();
    $.sendBtn.dataset.mode = state.streaming ? 'stop' : 'send';
    $.sendBtn.setAttribute('aria-label', state.streaming ? 'Stop generating' : 'Send');
    $.chips.querySelectorAll('.chip').forEach(function (chip) {
      chip.disabled = state.streaming;
    });
    $.messages.querySelectorAll('.followup').forEach(function (button) {
      button.disabled = state.streaming;
    });
  }

  function appendUserMessage(text) {
    const user = state.user;
    $.messages.appendChild(
      el('div', { class: 'msg msg-user' },
        el('div', { class: 'msg-meta' }, el('span', { text: user.name.split(/\s+/)[0] }), avatarNode(user, 'avatar-sm')),
        el('div', { class: 'bubble', text: text }))
    );
    scrollToBottom(true);
  }

  function fillFoot(foot, evidence, timing, note) {
    foot.replaceChildren();
    const parts = [];
    if (timing && typeof timing === 'object') {
      const recall = num(timing.recall_s);
      const answer = num(timing.answer_s);
      if (recall !== null) parts.push('Recall ' + recall.toFixed(2) + 's');
      if (answer !== null) parts.push('Answer ' + answer.toFixed(2) + 's');
    }
    if (note) parts.push(note);
    if (parts.length) foot.appendChild(el('span', { class: 'timing', text: parts.join(' · ') }));

    const seen = [];
    const cards = evidence && Array.isArray(evidence.cards) ? evidence.cards : [];
    cards.forEach(function (card) {
      const info = cardInfo(card);
      const label = datasetLabel(info);
      if (seen.indexOf(label) !== -1) return;
      seen.push(label);
      foot.appendChild(el('span', { class: 'src-chip src-' + info.kind, text: label }));
    });
  }

  function appendAgentMessage() {
    const typing = el('div', { class: 'typing', role: 'status', 'aria-label': 'Research Agent is thinking' },
      el('span'), el('span'), el('span'));
    const body = el('div', { class: 'md' });
    const foot = el('div', { class: 'msg-foot' });
    const followups = el('div', { class: 'followups', role: 'group', 'aria-label': 'Suggested follow-up questions' });
    const main = el('div', { class: 'msg-main' }, el('div', { class: 'msg-name', text: 'Research Agent' }), typing, body, foot, followups);
    $.messages.appendChild(
      el('div', { class: 'msg msg-agent' }, el('span', { class: 'tile tile-blue' }, icon('spark', 'icon-fill')), main)
    );
    scrollToBottom(true);

    let latest = '';
    let queued = false;
    let evidence = null;
    let marked = null;  // the recalled corrections whose figures are highlighted

    function paint() {
      queued = false;
      if (openTip && body.contains(openTip.wrap)) hideTip(openTip);
      body.replaceChildren(renderMarkdown(latest));
      if (marked) markCorrected(body, marked);  // a late repaint keeps the highlights
      scrollToBottom(false);
    }
    // Once the answer is whole: highlight the figures its recalled corrections set.
    function annotate() {
      recalledCorrections(evidence).then(function (found) {
        if (!found.length || !body.isConnected) return;
        marked = found;
        markCorrected(body, marked);
      });
    }
    function settle(text, timing, note) {
      latest = text;
      typing.hidden = true;
      body.classList.remove('streaming');
      if (text) paint();
      else body.replaceChildren(el('p', { class: 'md-empty', text: 'No answer was returned.' }));
      fillFoot(foot, evidence, timing, note);
      scrollToBottom(false);
    }

    return {
      setEvidence: function (value) { evidence = value; },
      /** Up to three follow-up questions as chips under the answer; a click sends the question. */
      setFollowups: function (items) {
        const questions = (Array.isArray(items) ? items : [])
          .filter(function (item) { return typeof item === 'string' && item.trim(); })
          .slice(0, 3);
        followups.replaceChildren.apply(followups, questions.map(function (question) {
          const button = el('button', { class: 'followup', type: 'button', text: question.trim() });
          button.disabled = state.streaming;
          return button;
        }));
        scrollToBottom(false);
      },
      update: function (text) {
        latest = text;
        typing.hidden = true;
        body.classList.add('streaming');
        if (!queued) {
          queued = true;
          window.requestAnimationFrame(paint);
        }
      },
      finish: function (text, timing) {
        settle(text, timing, '');
        if (text) annotate();
      },
      stop: function (text) { settle(text, null, 'Stopped'); },
      fail: function (message) {
        typing.hidden = true;
        body.classList.remove('streaming');
        main.appendChild(el('div', { class: 'msg-error', role: 'alert', text: message }));
        scrollToBottom(false);
      }
    };
  }

  /** Parse one SSE block ("event: x\ndata: {...}"). Returns true when the reader should stop. */
  function dispatchBlock(block, onEvent) {
    let event = 'message';
    const dataLines = [];
    block.split('\n').forEach(function (line) {
      if (!line || line.charAt(0) === ':') return;
      const colon = line.indexOf(':');
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? '' : line.slice(colon + 1);
      if (value.charAt(0) === ' ') value = value.slice(1);
      if (field === 'event') event = value;
      else if (field === 'data') dataLines.push(value);
    });
    if (!dataLines.length) return false;
    const raw = dataLines.join('\n');
    let data;
    try {
      data = JSON.parse(raw);
    } catch (_) {
      if (event !== 'error') return false;
      data = { message: raw };
    }
    return onEvent(event, data) === true;
  }

  /** Read a text/event-stream body with fetch + ReadableStream (EventSource cannot POST). */
  async function readSse(body, onEvent) {
    const reader = body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    let carry = '';
    let stop = false;

    function drain(flush) {
      let idx;
      while (!stop && (idx = buffer.indexOf('\n\n')) !== -1) {
        const block = buffer.slice(0, idx);
        buffer = buffer.slice(idx + 2);
        if (dispatchBlock(block, onEvent)) stop = true;
      }
      if (!stop && flush && buffer.trim()) {
        const rest = buffer;
        buffer = '';
        if (dispatchBlock(rest, onEvent)) stop = true;
      }
    }

    try {
      while (!stop) {
        const chunk = await reader.read();
        if (chunk.done) break;
        let text = carry + decoder.decode(chunk.value, { stream: true });
        carry = '';
        // A CRLF may be split across chunks: hold a trailing CR until the next chunk arrives.
        if (text.charAt(text.length - 1) === '\r') {
          carry = '\r';
          text = text.slice(0, -1);
        }
        buffer += text.replace(/\r\n?/g, '\n');
        drain(false);
      }
      if (!stop) {
        buffer += (carry + decoder.decode()).replace(/\r\n?/g, '\n');
        drain(true);
      }
    } finally {
      if (stop) {
        try {
          await reader.cancel();
        } catch (_) {
          /* stream already closed */
        }
      }
      try {
        reader.releaseLock();
      } catch (_) {
        /* lock already released */
      }
    }
  }

  function stopStreaming() {
    if (state.abort) state.abort.abort();
  }

  async function sendMessage(text) {
    const message = str(text).trim();
    if (!message || state.streaming) return;

    const runId = ++state.runId;
    const controller = new AbortController();
    state.abort = controller;
    state.streaming = true;
    syncComposer();

    const welcome = $.messages.querySelector('.welcome');
    if (welcome) welcome.remove();
    appendUserMessage(message);
    const view = appendAgentMessage();

    let answer = '';
    let settled = false;
    let suggested = null;
    function live() {
      return runId === state.runId;
    }

    try {
      const payload = { message: message, session_id: state.sessionId };
      if (state.model) payload.model = state.model;
      // Recent questions of this session, so the suggested follow-ups do not repeat them.
      if (state.asked.length) payload.asked = state.asked.slice(-8);
      state.asked.push(message.slice(0, 300));
      if (state.asked.length > 8) state.asked.shift();
      // Optional: the company chosen in the header picker (static/picker.js).
      const ticker = typeof window.deskrelayTicker === 'function' ? window.deskrelayTicker() : '';
      if (ticker) payload.ticker = ticker;
      const res = await apiFetch('/api/chat', {
        method: 'POST',
        headers: { Accept: 'text/event-stream' },
        body: JSON.stringify(payload),
        signal: controller.signal
      });
      if (!res.ok) throw await errorFromResponse(res);
      if (!res.body) throw new Error('This browser does not support streaming responses.');

      await readSse(res.body, function (event, data) {
        if (!live()) return true;
        if (!data || typeof data !== 'object') return false;
        if (event === 'evidence') {
          view.setEvidence(data);
          renderEvidence(data);
        } else if (event === 'token') {
          if (typeof data.t === 'string' && data.t) {
            answer += data.t;
            view.update(answer);
          }
        } else if (event === 'followups') {
          if (Array.isArray(data.items)) suggested = data.items;
        } else if (event === 'done') {
          if (typeof data.answer === 'string' && data.answer) answer = data.answer;
          settled = true;
          view.finish(answer, data.timing);
          view.setFollowups(Array.isArray(data.followups) ? data.followups : suggested);
          // The capex card is Microsoft's: an answer never brings it back for another company.
          if (data.capex && isMsftContext()) setCapex(data.capex);
          return true;
        } else if (event === 'error') {
          settled = true;
          view.fail(str(data.message) || 'The agent could not answer.');
          return true;
        }
        return false;
      });
      if (live() && !settled) view.finish(answer, null);
    } catch (err) {
      if (live() && !settled) {
        if (err && err.name === 'AbortError') view.stop(answer);
        else view.fail(errorText(err));
      }
    } finally {
      if (live()) {
        state.streaming = false;
        state.abort = null;
        syncComposer();
        $.chatInput.focus();
      }
    }
  }

  /** "Fresh session": clear the chat, mint a new session_id, keep the persona. */
  function resetConversation() {
    if (state.abort) state.abort.abort();
    state.abort = null;
    state.streaming = false;
    state.runId += 1;
    state.sessionId = newSessionId();
    state.asked = [];
    state.capex = null;
    capexAside = null;
    $.sessionLabel.textContent = 'Session ' + state.sessionId.slice(0, 8);
    $.messages.replaceChildren(buildWelcome());
    renderEvidence(null);
    renderCapex();
    $.chatInput.value = '';
    syncComposer();
    $.chatInput.focus();
  }

  /* --------------------------------------------------- ticket + corrections */

  function parseTotal(text) {
    // The first "$…M" in the draft, with or without thousands separators.
    const match = /\$\s?(\d{1,3}(?:,\d{3})+|\d{1,7})(\.\d{1,2})?\s?M\b/i.exec(str(text));
    return match ? Number(match[1].replace(/,/g, '') + (match[2] || '')) : null;
  }

  function normalizeStatus(value) {
    return value === 'indexing' || value === 'remembered' || value === 'failed' ? value : '';
  }

  function renderCorrectionState() {
    const c = state.correction;
    const allowed = canApprove(state.user);
    const offline = isMemoryOffline();
    const ticketErr = allowed && !state.ticket ? state.ticketError : '';
    // Only rebuild when something changed, so the spinner animation is not restarted by each poll.
    const key = [allowed, offline, c.status, c.busy, c.error, c.visibleTo, ticketErr].join('\u0001');
    if (key === memoryRowKey) return;
    memoryRowKey = key;

    const row = $.ticketMemory;
    row.replaceChildren();
    if (offline) row.appendChild(pill('pill-offline', 'Memory offline', 'dot'));
    if (!allowed) return;

    const audience = c.visibleTo || TICKET_ORG + ' analysts';
    if (c.status === 'indexing') {
      row.appendChild(pill('pill-indexing', 'Indexing', 'spinner'));
      row.appendChild(el('span', { text: 'Writing the correction to firm memory…' }));
    } else if (c.status === 'remembered') {
      row.appendChild(pill('pill-ok', 'Remembered', 'check'));
      row.appendChild(el('span', { text: 'Shared with ' + audience + '.' }));
    } else if (c.status === 'failed') {
      const retry = el('button', { type: 'button', class: 'btn btn-ghost btn-sm', text: 'Retry' });
      retry.disabled = c.busy;
      retry.addEventListener('click', retryCorrection);
      row.appendChild(pill('pill-failed', 'Failed', 'alert'));
      row.appendChild(retry);
    }
    if (c.error && (c.status === 'idle' || c.status === 'failed')) {
      row.appendChild(el('span', { class: 'ticket-error', role: 'alert', text: c.error }));
    }
    if (ticketErr) row.appendChild(el('span', { class: 'ticket-error', text: ticketErr }));
  }

  function renderTicket() {
    const allowed = canApprove(state.user);
    const ticket = state.ticket;
    const c = state.correction;
    $.ticketCard.hidden = !isMsftContext();  // Microsoft's ticket: away while another company is picked
    $.ticketCard.dataset.locked = allowed ? 'false' : 'true';
    $.ticketLocked.hidden = allowed;
    $.ticketTotals.hidden = !allowed;

    if (!allowed) {
      // Rival-firm personas get a locked panel: no totals, no correction text, nothing to approve.
      $.ticketCard.dataset.status = 'locked';
      $.ticketTitle.textContent = 'Capex reconciliation';
      $.ticketStatus.className = 'pill pill-offline';
      $.ticketStatusText.textContent = TICKET_ORG + ' only';
      $.ticketNotes.hidden = true;
      $.correctionText.value = '';
      $.correctionText.placeholder = 'Restricted to ' + TICKET_ORG + ' analysts';
      $.correctionText.disabled = true;
      $.approveBtn.disabled = true;
      $.approveLabel.textContent = 'Approve & share';
      $.visibilityText.textContent = TICKET_ORG + ' only';
      renderCorrectionState();
      return;
    }

    const approved = (!!ticket && ticket.status === 'approved') || c.status === 'remembered';
    const busy = c.busy || c.status === 'indexing';
    const settled = c.status === 'remembered' || (approved && c.status === 'idle');
    $.ticketCard.dataset.status = approved ? 'approved' : 'open';
    $.ticketTitle.textContent = ticket
      ? str(ticket.title) || 'Untitled ticket'
      : state.ticketError ? 'Ticket unavailable' : 'Loading ticket…';
    $.ticketStatus.className = 'pill ' + (approved ? 'pill-ok' : 'pill-review');
    $.ticketStatusText.textContent = approved ? 'Approved' : 'Open';

    const proposed = ticket ? num(ticket.proposed_total_m) : null;
    const fromTicket = ticket ? num(ticket.corrected_total_m) : null;
    const corrected = fromTicket !== null ? fromTicket : parseTotal(state.draft);
    $.ticketProposed.textContent = proposed !== null ? money(proposed) : '—';
    $.ticketCorrected.textContent = corrected !== null ? money(corrected) : '—';
    $.ticketCorrectedLabel.textContent = approved ? 'Corrected' : 'Corrected (pending)';
    const notes = ticket ? str(ticket.notes) : '';
    $.ticketNotes.textContent = notes;
    $.ticketNotes.hidden = !notes;

    $.correctionText.placeholder = 'Describe the correction…';
    if ($.correctionText.value !== state.draft) $.correctionText.value = state.draft;
    $.correctionText.disabled = !ticket || busy || settled || c.status === 'failed';
    $.approveBtn.disabled = !ticket || busy || settled || c.status === 'failed' || !state.draft.trim();
    $.approveLabel.textContent = busy ? 'Indexing…' : settled ? 'Approved & shared' : 'Approve & share';
    $.visibilityText.textContent = 'Visible only to ' + (c.visibleTo || TICKET_ORG + ' analysts');
    renderCorrectionState();
  }

  async function loadTicket() {
    const forUser = state.user.id;
    if (!canApprove(state.user)) {
      state.ticket = null;
      state.ticketError = '';
      renderTicket();
      renderCapex();
      return;
    }
    try {
      const ticket = await apiJson('/api/tickets/' + encodeURIComponent(TICKET_ID));
      if (forUser !== state.user.id) return;
      state.ticket = ticket && typeof ticket === 'object' ? ticket : null;
      state.ticketError = state.ticket ? '' : 'The ticket could not be loaded.';
      // The server says the ticket is open, so a locally "remembered" correction is stale.
      if (state.ticket && state.ticket.status === 'open' && state.correction.status === 'remembered') forgetCorrection();
      // Offer the ticket's suggested correction (real filing figures) as the draft, unless
      // the analyst has already typed their own.
      const suggested = state.ticket ? str(state.ticket.suggested_correction) : '';
      if (suggested && !state.draftEdited) state.draft = suggested;
    } catch (err) {
      if (forUser !== state.user.id) return;
      state.ticket = null;
      state.ticketError = errorText(err);
    }
    renderTicket();
    renderCapex();
  }

  function stopPolling() {
    if (pollTimer !== null) {
      window.clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPolling() {
    stopPolling();
    pollErrors = 0;
    pollTimer = window.setInterval(pollCorrection, POLL_MS);
  }

  function forgetCorrection() {
    stopPolling();
    storageSet(KEY_RECORD, '');
    state.correction = { recordId: '', status: 'idle', error: '', visibleTo: '', busy: false };
  }

  async function pollCorrection() {
    const c = state.correction;
    if (!c.recordId || c.status !== 'indexing') {
      stopPolling();
      return;
    }
    // Poll only as an analyst of the owning firm, and never overlap requests.
    if (pollInFlight || c.busy || !canApprove(state.user)) return;
    pollInFlight = true;
    const recordId = c.recordId;
    try {
      const res = await apiJson('/api/corrections/' + encodeURIComponent(recordId));
      pollErrors = 0;
      const status = normalizeStatus(res && res.status);
      if (state.correction !== c || c.recordId !== recordId || c.status !== 'indexing') return;
      if (status === 'remembered' || status === 'failed') {
        stopPolling();
        c.status = status;
        c.error = status === 'failed' ? str(res.error) || 'Indexing failed.' : '';
        renderTicket();
        if (status === 'remembered') loadTicket();
      }
    } catch (err) {
      if (state.correction !== c) return;
      pollErrors += 1;
      if (err && err.status === 404) {
        forgetCorrection();
        renderTicket();
      } else if (pollErrors >= MAX_POLL_ERRORS) {
        stopPolling();
        c.status = 'failed';
        c.error = errorText(err);
        renderTicket();
      }
    } finally {
      pollInFlight = false;
    }
  }

  async function approveCorrection() {
    const c = state.correction;
    if (!canApprove(state.user) || c.busy || c.status === 'indexing' || c.status === 'remembered') return;
    const approver = state.user.id;
    const text = $.correctionText.value.trim();
    if (!text) {
      c.error = 'Enter the correction before approving.';
      renderTicket();
      return;
    }
    // Flip to "indexing" synchronously so the button is disabled before the request leaves (no double submit).
    c.busy = true;
    c.status = 'indexing';
    c.error = '';
    renderTicket();
    try {
      const res = await apiJson('/api/corrections', {
        method: 'POST',
        body: JSON.stringify({ ticket_id: TICKET_ID, text: text, share: 'org' })
      });
      const recordId = str(res && res.record_id);
      if (!recordId) throw new Error('The server did not return a record id.');
      c.recordId = recordId;
      c.visibleTo = str(res.visible_to) || c.visibleTo;
      c.status = normalizeStatus(res.status) || 'indexing';
      c.error = c.status === 'failed' ? str(res.error) || 'Indexing failed.' : '';
      c.busy = false;
      storageSet(KEY_RECORD, recordId);
      renderTicket();
      if (c.status === 'indexing') startPolling();
      loadTicket();
      // Its evidence card, at once; only for the analyst who approved (a persona switch
      // clears the panel, and another analyst's panel never gets this one's correction).
      if (c.status !== 'failed' && state.user.id === approver) showCorrectionEvidence(recordId, text);
    } catch (err) {
      c.busy = false;
      c.status = 'idle';
      c.error = errorText(err);
      renderTicket();
    }
  }

  async function retryCorrection() {
    const c = state.correction;
    if (!canApprove(state.user) || c.busy || c.status !== 'failed' || !c.recordId) return;
    c.busy = true;
    c.status = 'indexing';
    c.error = '';
    renderTicket();
    try {
      const res = await apiJson('/api/corrections/' + encodeURIComponent(c.recordId) + '/retry', { method: 'POST' });
      c.status = normalizeStatus(res && res.status) || 'indexing';
      c.visibleTo = str(res && res.visible_to) || c.visibleTo;
      c.error = c.status === 'failed' ? str(res && res.error) || 'Indexing failed.' : '';
      c.busy = false;
      renderTicket();
      if (c.status === 'indexing') startPolling();
      else if (c.status === 'remembered') loadTicket();
    } catch (err) {
      c.busy = false;
      c.status = 'failed';
      c.error = errorText(err);
      renderTicket();
    }
  }

  /** Resume polling after a persona switch, or restore a known record after a reload. */
  async function syncCorrection() {
    const c = state.correction;
    if (!canApprove(state.user)) return;
    if (c.recordId) {
      if (c.status === 'indexing' && pollTimer === null && !c.busy) startPolling();
      return;
    }
    const stored = storageGet(KEY_RECORD);
    if (!stored || c.busy || c.status !== 'idle') return;
    try {
      const res = await apiJson('/api/corrections/' + encodeURIComponent(stored));
      const status = normalizeStatus(res && res.status);
      if (state.correction !== c || c.recordId || c.status !== 'idle' || !status) return;
      c.recordId = stored;
      c.status = status;
      c.error = status === 'failed' ? str(res.error) || 'Indexing failed.' : '';
      renderTicket();
      if (status === 'indexing') startPolling();
    } catch (err) {
      if (err && (err.status === 404 || err.status === 403)) storageSet(KEY_RECORD, '');
    }
  }

  /* ------------------------------------------------------------------- init */

  function cacheDom() {
    [
      'personaBtn', 'personaMenu', 'personaAvatar', 'personaName', 'personaOrg', 'modelSelect', 'freshBtn',
      'mockBadge', 'memoryPill', 'memoryPillText', 'tenantText', 'sessionLabel', 'messages', 'chips',
      'composer', 'chatInput', 'sendBtn', 'capexCard', 'capexOld', 'capexArrow', 'capexTotal', 'capexCaption',
      'capexCoreLabel', 'capexPilotLabel', 'donutTitle', 'donutCore', 'donutPilot', 'donutCorePct',
      'donutPilotPct', 'evidenceOffline', 'evidenceCount', 'evidenceList', 'ticketCard', 'ticketTitle',
      'ticketStatus', 'ticketStatusText', 'ticketLocked', 'ticketTotals', 'ticketProposed', 'ticketCorrected',
      'ticketCorrectedLabel', 'ticketNotes', 'correctionText', 'approveBtn', 'approveLabel', 'visibilityText',
      'ticketMemory', 'evidenceModal', 'evidenceModalLabel', 'evidenceModalId', 'evidenceModalTitle',
      'evidenceModalText', 'evidenceModalLinks', 'evidenceModalClose'
    ].forEach(function (id) {
      $[id] = document.getElementById(id);
    });
  }

  function bindEvents() {
    $.personaBtn.addEventListener('click', function () {
      if ($.personaMenu.hidden) openPersonaMenu();
      else closePersonaMenu();
    });
    $.personaMenu.addEventListener('click', function (event) {
      const item = event.target.closest('[data-user]');
      if (item) selectPersona(item.getAttribute('data-user'));
    });
    document.addEventListener('click', function (event) {
      if (!$.personaMenu.hidden && !$.personaBtn.parentNode.contains(event.target)) closePersonaMenu();
    });
    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !$.personaMenu.hidden) {
        closePersonaMenu();
        $.personaBtn.focus();
      }
    });

    $.modelSelect.addEventListener('change', function () {
      state.model = $.modelSelect.value;
    });
    $.freshBtn.addEventListener('click', resetConversation);

    $.chips.addEventListener('click', function (event) {
      const chip = event.target.closest('[data-prompt]');
      if (chip && !chip.disabled) sendMessage(chip.getAttribute('data-prompt'));
    });
    $.messages.addEventListener('click', function (event) {
      const button = event.target.closest('.followup');
      if (button && !button.disabled) sendMessage(button.textContent);
    });
    $.composer.addEventListener('submit', function (event) {
      event.preventDefault();
      if (state.streaming) {
        stopStreaming();
        return;
      }
      const text = $.chatInput.value;
      if (!text.trim()) return;
      $.chatInput.value = '';
      sendMessage(text);
    });
    $.chatInput.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return;
      event.preventDefault();
      if (state.streaming || !$.chatInput.value.trim()) return;
      const text = $.chatInput.value;
      $.chatInput.value = '';
      sendMessage(text);
    });
    $.chatInput.addEventListener('input', syncComposer);

    $.correctionText.addEventListener('input', function () {
      if (!canApprove(state.user)) return;
      state.draft = $.correctionText.value;
      state.draftEdited = true;
      if (state.correction.status === 'idle') state.correction.error = '';
      renderTicket();
    });
    $.approveBtn.addEventListener('click', approveCorrection);
    // A press anywhere else closes the corrected-figure tooltip (touch has no hover to leave).
    document.addEventListener('pointerdown', function (event) {
      if (openTip && !openTip.wrap.contains(event.target)) hideTip(openTip);
    });
    // The ticket and the capex card follow the company picked in the header (static/picker.js).
    document.addEventListener('deskrelay:ticker', syncTickerContext);
    bindEvidenceModal();
  }

  function init() {
    cacheDom();
    bindEvents();
    $.mockBadge.hidden = !MOCK;

    const wanted = str(query.get('user')) || storageGet(KEY_PERSONA);
    const preset = state.users.find(function (u) { return u.id === wanted; });
    if (preset) state.user = preset;

    renderPersona();
    renderPersonaMenu();
    resetConversation();
    renderTicket();

    loadUsers(wanted).then(function () {
      loadModels();
      refreshHealth();
      loadTicket();
      syncCorrection();
    });
    window.setInterval(refreshHealth, HEALTH_MS);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
