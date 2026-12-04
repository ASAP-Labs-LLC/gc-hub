/* alerts_settings.js (v9 lane U): Settings → Alerts (spec §12): the ntfy
   server, the topic (New topic asks the hub for 24 random URL-safe
   characters), an optional access token (never shown again: kept unless
   replaced or removed), a switch per event, the subscribe link and its QR
   code, Send test. GET /api/alerts/settings; changes through
   GCShell.adminPost (the page's one unlock) to /api/admin/alerts/settings
   and /api/admin/alerts/test. The form edits the SAVED server
   (saved_server); when the hub's NTFY_URL wins (server_source), a line says
   where alerts go for now. The QR code is drawn with createElementNS from
   the vendored qrcode-generator 1.4.4 (static/js/vendor, MIT; no CDN); if it
   ever fails, the link alone and a line saying why. Pure parts are module.exports for
   tests/js/alerts_settings.test.js. Every string is set with textContent. */
(function (root) {
    'use strict';
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const DEFAULT_SERVER = 'https://ntfy.sh';
    const TOPIC_RE = /^[A-Za-z0-9_-]{1,64}$/;
    // alerts_text.EVENTS (lane P) in the order a person reads them, with plain words
    const EVENTS = [
        ['qc-failed', 'A QC failed', 'urgent'],
        ['sequence-paused', 'A sequence paused for a run problem', 'urgent'],
        ['qc-late', 'A QC result is late', 'urgent'],
        ['qc-no-limits', "A QC can't be judged: LEM's limits are missing", 'urgent'],
        ['agent-offline', 'A GC PC stopped answering during a sequence', 'urgent'],
        ['pc-used', 'Someone started a run at the PC', 'high'],
        ['agent-restarted', "A GC PC's agent restarted mid-sequence", 'high'],
        ['offline-runs', 'A GC ran on its own while the hub was unreachable', 'default'],
        ['sequence-started', 'A sequence started', 'default'],
        ['sequence-finished', 'A sequence finished', 'default'],
        ['qc-only-ended', 'QC only ended', 'default'],
        ['vetting-on', "LEM isn't reading a GC: results wait for approval", 'high'],
        ['vetting-off', 'Results go out again without approval', 'default'],
        // v9.1 (spec §24): read from ChemStation's own log, during ChemStation's own sequences
        ['gc-stuck', "A GC is stuck during ChemStation's sequence", 'urgent'],
        ['run-aborted', 'A run is stopped by an instrument error', 'urgent'],
        ['gc-error', 'ChemStation shows an error for over a minute', 'urgent'],
        ['cs-crashed', 'ChemStation crashed (Windows recorded it)', 'urgent'],
        ['cs-closed-unexpectedly', 'ChemStation closed unexpectedly', 'urgent'],
        ['cs-closed', 'ChemStation was closed', 'default'],
    ];

    function eventRows(events) {
        const ev = events && typeof events === 'object' ? events : {};
        const known = EVENTS.filter(([k]) => Object.prototype.hasOwnProperty.call(ev, k))
            .map(([key, label, priority]) => ({ key, label, priority, on: ev[key] === true }));
        const others = Object.keys(ev).filter(k => !EVENTS.some(([x]) => x === k))
            .map(key => ({ key, label: key, priority: 'default', on: ev[key] === true }));
        return known.concat(others);
    }

    function host(server) {
        return String(server || '').replace(/^https?:\/\//, '').replace(/\/+$/, '');
    }

    function subscribeUrl(a) {
        if (!a || !a.topic) return null;
        if (typeof a.subscribe_url === 'string' && a.subscribe_url) return a.subscribe_url;
        return String(a.server || DEFAULT_SERVER).replace(/\/+$/, '') + '/' + a.topic;
    }

    function validTopic(t) { return typeof t === 'string' && TOPIC_RE.test(t); }

    const HTTPS_RE = /^https:\/\/(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]+)(:\d{1,5})?\/?$/;
    const HTTPS_TEXT = 'The ntfy server must be an https:// address (https://host or https://host:port, no path).';

    /** The server the form edits: the saved one (lane H's saved_server), else the one in use. */
    function formServer(a) {
        if (!a) return '';
        return (typeof a.saved_server === 'string' && a.saved_server) || a.server || DEFAULT_SERVER;
    }

    /** When NTFY_URL (the server's environment) wins over the saved server: where alerts go. */
    function overrideText(a) {
        if (!a || a.server_source !== 'NTFY_URL') return '';
        return 'Alerts go to ' + a.server + ' for now: NTFY_URL is set on the server, and wins over the address above.';
    }

    function statusText(a, nowMs) {
        if (!a) return { text: 'Checking…', tone: 'never' };
        if (!a.topic) return { text: 'Not set up: make a topic, save, then send a test to your phone.', tone: 'held' };
        const where = 'Sending to ' + host(a.server) + '/' + a.topic;
        if (!a.test_sent_at) return { text: where + ' · send a test to finish setting up (run setup item 6).', tone: 'held' };
        const ev = a.events && typeof a.events === 'object' ? a.events : {};
        const keys = Object.keys(ev);
        const on = keys.filter(k => ev[k] === true).length;
        return { text: where + ' · ' + on + ' of ' + keys.length + ' alerts on · test sent ' + U.clockTime(a.test_sent_at, nowMs), tone: 'final' };
    }

    /** {body, error}: only what changed. form = {server, topic, token, tokenClear, events}. */
    function saveBody(form, cur) {
        const c = cur || {};
        const body = {};
        const srv = String(form.server || '').trim();
        if ((srv || DEFAULT_SERVER) !== (formServer(c) || DEFAULT_SERVER)) {
            if (srv && !HTTPS_RE.test(srv)) return { body: {}, error: HTTPS_TEXT };
            body.server = srv;
        }
        const topic = String(form.topic || '').trim();
        if (topic !== (c.topic || '')) {
            if (topic && !validTopic(topic)) return { body: {}, error: 'A topic is 1–64 letters, digits, _ or -.' };
            body.topic = topic;
        }
        if (form.tokenClear) body.token = '';
        else if (form.token) body.token = String(form.token);
        const ev = {};
        const was = c.events || {};
        for (const [k, v] of Object.entries(form.events || {})) if (was[k] !== v) ev[k] = v;
        if (Object.keys(ev).length) body.events = ev;
        return { body, error: null };
    }

    /** The QR code's dark modules as one SVG path of 1x1 squares, with a quiet margin. */
    function qrPath(qr, margin) {
        const n = qr.getModuleCount();
        const m = margin || 0;
        const parts = [];
        for (let r = 0; r < n; r++) {
            for (let c = 0; c < n; c++) if (qr.isDark(r, c)) parts.push('M' + (c + m) + ' ' + (r + m) + 'h1v1h-1z');
        }
        return { size: n + 2 * m, d: parts.join(' ') };
    }

    const pure = { DEFAULT_SERVER, EVENTS, eventRows, host, subscribeUrl, validTopic, formServer, overrideText, statusText,
                   saveBody, qrPath };
    root.GCAlerts = pure;
    if (typeof module !== 'undefined' && module.exports) { module.exports = pure; return; }
    if (typeof document === 'undefined') return;

    // ── the section ─────────────────────────────────────────────────────────
    const $ = (id) => document.getElementById(id);
    let cur = null;

    function msg(text, kind) {
        const m = $('alerts-msg');
        m.textContent = text || '';
        m.className = 'msg' + (kind ? ' ' + kind : '');
    }

    function drawQr(url) {
        const box = $('al-qr');
        box.replaceChildren();
        const make = root.qrcode;
        let q = null;
        if (typeof make === 'function') {
            try { q = make(0, 'M'); q.addData(url); q.make(); } catch (_e) { q = null; }
        }
        $('al-qr-note').hidden = !!q;
        box.hidden = !q;
        if (!q) return;
        const p = qrPath(q, 2);
        const NS = 'http://www.w3.org/2000/svg';
        const svg = document.createElementNS(NS, 'svg');
        svg.setAttribute('viewBox', '0 0 ' + p.size + ' ' + p.size);
        svg.setAttribute('shape-rendering', 'crispEdges');
        const path = document.createElementNS(NS, 'path');
        path.setAttribute('d', p.d);
        svg.appendChild(path);
        box.appendChild(svg);
    }

    function render() {
        const s = statusText(cur, Date.now());
        $('al-status').textContent = s.text;
        $('al-glyph').className = 'glyph ' + s.tone;
        if (!cur) return;
        $('al-server').value = formServer(cur);
        const over = overrideText(cur);
        $('al-override').textContent = over;
        $('al-override').hidden = !over;
        $('al-topic').value = cur.topic || '';
        $('al-token').value = '';
        $('al-token').placeholder = cur.has_token ? 'Leave empty to keep the saved token' : 'None';
        $('al-token-clear-wrap').hidden = !cur.has_token;
        $('al-token-clear').checked = false;
        const S = root.GCShell;
        $('al-event-list').replaceChildren(...eventRows(cur.events).map(e => S.h('label', { className: 'check al-ev' },
            S.h('input', { type: 'checkbox', 'data-event': e.key, checked: e.on }),
            S.h('span', {}, e.label, e.priority !== 'default' ? S.h('span', { className: 'pri', text: ' · ' + e.priority }) : null))));
        const url = subscribeUrl(cur);
        $('al-sub').hidden = !url;
        $('al-test').disabled = !cur.topic;
        if (url) {
            $('al-link').textContent = url;
            $('al-link').setAttribute('href', url);
            drawQr(url);
        }
    }

    async function load() {
        let r;
        try { r = await root.GCShell.getJSON('/api/alerts/settings'); } catch (e) {
            msg("Alert settings could not be loaded: the hub can't be reached (" + ((e && e.message) || 'no answer') + ').', 'err');
            return;
        }
        if (r.status === 200 && r.body) { cur = r.body; render(); return; }
        msg((r.body && r.body.error) || ('Alert settings could not be loaded (HTTP ' + r.status + ').'), 'err');
    }

    function form() {
        const events = {};
        document.querySelectorAll('#al-event-list input[data-event]').forEach(b => { events[b.dataset.event] = b.checked; });
        return { server: $('al-server').value, topic: $('al-topic').value, token: $('al-token').value,
                 tokenClear: $('al-token-clear').checked, events };
    }

    async function send(path, body, okText) {
        msg('Saving…');
        const r = await root.GCShell.adminPost(path, body, { quiet: true });
        if (!r || r.status === 403) { msg(''); return false; }
        if (r.status === 200) {
            if (path.endsWith('/settings') && r.body) { cur = r.body; render(); } else await load();
            msg(okText, 'ok');
            return true;
        }
        msg((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'), 'err');
        return false;
    }

    function save() {
        const plan = saveBody(form(), cur);
        if (plan.error) { msg(plan.error, 'err'); return null; }
        if (!Object.keys(plan.body).length) { msg('Nothing changed.'); return null; }
        return send('/api/admin/alerts/settings', plan.body, 'Saved.');
    }

    function newTopic() {
        if (cur && cur.topic && !root.confirm('Make a new topic? Phones subscribed to the old one stop getting alerts until they subscribe again.')) return null;
        return send('/api/admin/alerts/settings', { topic: 'generate' }, 'A new topic is saved: subscribe each phone to it.');
    }

    function sendTest() {
        return send('/api/admin/alerts/test', {}, 'Sent: it should reach each subscribed phone within a few seconds.');
    }

    function init() {
        if (!$('alerts')) return;
        $('al-save').addEventListener('click', save);
        $('al-new-topic').addEventListener('click', newTopic);
        $('al-test').addEventListener('click', sendTest);
        load();
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(typeof window !== 'undefined' ? window : globalThis);
