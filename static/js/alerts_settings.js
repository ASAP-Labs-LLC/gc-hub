/* alerts_settings.js (v9.3, spec §26): Settings → Alerts. Alerts arrive as
   this browser's own notifications (Web Push), even with no hub tab open.
   - "Alerts on this computer/phone": one switch for the device in use. On
     asks the browser for permission, registers /sw.js, subscribes with the
     hub's key (GET /api/push/key) and hands the subscription to POST
     /api/push/subscribe; Off unsubscribes (POST /api/push/unsubscribe).
     When it can't be on, the line says why and what to do: not https, an
     iPhone not yet added to the Home Screen, a browser without push,
     notifications blocked. "Send a test to this device": POST /api/push/test.
   - Your devices (GET /api/push/devices): label (Rename), last alert, last
     error, Remove. "This device" is matched by the endpoint's sha256 prefix,
     so the hub never sends endpoints back.
   - The phone: a link and QR code to this page on the hub's https address
     (qrcode-generator 1.4.4, vendored, drawn with createElementNS).
   - Which alerts (admin): the per-alert switches (/api/alerts/settings,
     POST /api/admin/alerts/settings through GCShell.adminPost), and every
     device (POST /api/admin/push/devices, …/<id>/remove).
   Pure parts are module.exports for tests/js/alerts_settings.test.js; the
   DOM is built with textContent only. */
(function (root) {
    'use strict';
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const HUB_URL = 'https://gc.asaplabs.net';
    const NO_PERMISSION_TEXT = 'Alerts stay off: this browser did not get permission to show notifications.';
    const MAX_LABEL = 40;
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
        ['run-starting', 'A run is starting on a GC', 'default'],
        ['sequence-progress', 'A sequence hits 25%, 50%, or 75% (over 10 samples)', 'default'],
        ['sequence-heartbeat', 'Hourly status update while a sequence is running', 'default'],
        ['sequence-finished', 'A sequence finished', 'default'],
        ['qc-only-ended', 'QC only ended', 'default'],
        ['vetting-on', "LEM isn't reading a GC: results wait for approval", 'high'],
        ['vetting-off', 'Results go out again without approval', 'default'],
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

    /** {body, error}: the switches that changed. form = {events}. */
    function saveBody(form, cur) {
        const ev = {};
        const was = (cur && cur.events) || {};
        for (const [k, v] of Object.entries((form && form.events) || {})) if (was[k] !== v) ev[k] = v;
        return { body: Object.keys(ev).length ? { events: ev } : {}, error: null };
    }

    function summaryText(a) {
        if (!a) return 'Checking…';
        const n = Number(a.devices) || 0;
        if (!n) return 'No device has alerts on yet';
        const ev = a.events || {};
        const keys = Object.keys(ev);
        return (n === 1 ? '1 device has' : n + ' devices have') + ' alerts on · ' +
            keys.filter(k => ev[k] === true).length + ' of ' + keys.length + ' alerts switched on';
    }

    /** The hub's https address: the session's link_url when it is https, else gc.asaplabs.net. */
    function httpsHub(linkUrl) {
        return (typeof linkUrl === 'string' && /^https:\/\/[^\s/]+/.test(linkUrl)) ? linkUrl.replace(/\/+$/, '') : HUB_URL;
    }
    function phoneUrl(hub) { return hub + '/settings#alerts'; }

    /** iPhone, iPod or iPad (iPadOS reports a Mac with a touch screen). */
    function isIOS(nav) {
        if (!nav) return false;
        const ua = String(nav.userAgent || '');
        return /iPhone|iPad|iPod/.test(ua) || (nav.platform === 'MacIntel' && Number(nav.maxTouchPoints) > 1);
    }

    function errorIsNewer(d) {
        if (!d || !d.last_error || !d.last_error_at) return false;
        return !d.last_ok_at || Date.parse(d.last_error_at) > Date.parse(d.last_ok_at);
    }

    /** "Alerts on this computer/phone": {key, tone, text, on, can: {toggle, test, takeOver}, action?, owner?}.
        env = {secure, sw, push, notify, ios, standalone, permission, subscribed, device, busy};
        device is the hub's answer for this browser (GET /api/push/devices?here=<key>):
        null (not on at the hub) or {on, mine, id, user_name, label, last_ok_at, last_error, …}. */
    function deviceState(env, nowMs, hub) {
        const e = env || {};
        const none = { toggle: false, test: false, takeOver: false };
        const out = (key, tone, text, extra) => Object.assign({ key, tone, text, on: false, can: none }, extra || {});
        if (!e.secure) {
            return out('insecure', 'held', 'Open ' + hub + " to turn on alerts: browsers allow them only on the hub's secure address.",
                       { action: { text: 'Open ' + hub, href: phoneUrl(hub) } });
        }
        if (e.ios && !e.standalone && !e.push) {
            return out('ios-install', 'held', 'Add the hub to your Home Screen from Safari first: tap Share, then Add to ' +
                       'Home Screen. Open GC Hub from the Home Screen, sign in, and turn alerts on there.');
        }
        if (!e.sw || !e.push || !e.notify) {
            return out('unsupported', 'held', "This browser can't show the hub's alerts. Use Chrome or Edge on a computer " +
                       "or an Android phone, or the hub's Home Screen app on an iPhone.");
        }
        if (e.permission === 'denied') {
            return out('blocked', 'error', 'Notifications from the hub are blocked in this browser. In Chrome: click the icon ' +
                       'left of the address, open Site settings, set Notifications to Allow, then reload this page.');
        }
        const busy = !!e.busy;
        const d = e.device;
        if (!e.subscribed || !d) {
            return out('off', 'never', 'Off: this computer or phone gets no alerts.',
                       { can: { toggle: !busy, test: false, takeOver: false } });
        }
        if (d.mine === false) {          // a shared PC: someone else turned it on
            const who = 'On (turned on by ' + d.user_name + ')';
            const extra = { on: true, owner: d.user_name, can: { toggle: !busy, test: false, takeOver: !busy } };
            if (errorIsNewer(d)) {
                return out('on-other', 'error', who + ", but the last alert didn't reach it (" +
                           U.clockTime(d.last_error_at, nowMs) + ': ' + d.last_error + ').', extra);
            }
            return out('on-other', 'final', who + ': alerts show here as notifications, even with no hub tab open.', extra);
        }
        const can = { toggle: !busy, test: !busy, takeOver: false };
        if (errorIsNewer(d)) {
            return out('on', 'error', "On, but the last alert didn't reach it (" + U.clockTime(d.last_error_at, nowMs) + ': ' +
                       d.last_error + '). Send a test to try again.', { on: true, can });
        }
        const lead = 'On: alerts show here as notifications, even with no hub tab open. ';
        return out('on', 'final', lead + (d.test_ok_at ? 'Last test sent ' + U.clockTime(d.test_ok_at, nowMs) + '.'
                                                         : 'Send a test to make sure.'), { on: true, can });
    }

    /** One device in a list: {label, here, delivered, error} (sentences for
        your devices) and {lastAlert, lastError} (cells for every device). */
    function deviceLine(d, nowMs, hereKey) {
        const ok = d.last_ok_at ? U.clockTime(d.last_ok_at, nowMs) : '';
        const err = d.last_error ? U.clockTime(d.last_error_at, nowMs) + ': ' + d.last_error : '';
        return {
            label: d.label,
            here: !!hereKey && d.endpoint_key === hereKey,
            delivered: ok ? 'Last alert ' + ok : 'No alert yet',
            error: err ? 'Last error ' + err : '',
            lastAlert: ok || 'None yet',
            lastError: err,
        };
    }

    /** The hub's lower-case reason as a sentence on its own. */
    function sentence(text) {
        const s = String(text || '').trim();
        if (!s) return '';
        return s.charAt(0).toUpperCase() + s.slice(1) + (/[.!?]$/.test(s) ? '' : '.');
    }

    /** Where the switch is no use, the line says what to do instead. */
    function showsSwitch(key) { return key === 'off' || key === 'on' || key === 'on-other'; }

    /** The hub's base64url public key as the bytes PushManager.subscribe wants. */
    function keyBytes(b64url) {
        const s = String(b64url || '').replace(/-/g, '+').replace(/_/g, '/');
        const bin = (typeof atob === 'function') ? atob(s + '='.repeat((4 - s.length % 4) % 4))
            : Buffer.from(s, 'base64').toString('binary');
        const out = new Uint8Array(bin.length);
        for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
        return out;
    }

    /** This browser's subscription is dead when the hub's device list loaded
        (env.listed) and doesn't know it (a push service answered 404/410 and
        the hub dropped it): turning on replaces it. Never when the list
        failed to load: then the hub's answer is unknown, not "no". */
    function needsFresh(env) { return !!(env && env.subscribed && env.listed === true && !env.device); }

    function takeOverText(owner) {
        return 'Alerts on this computer or phone were turned on by ' + owner + '. Make them yours? ' +
               'Every device gets every alert either way; only who manages it changes.';
    }
    function offConfirmText(owner) {
        return owner ? 'Turn alerts off on this computer or phone? ' + owner + ' turned them on.' : null;
    }

    function validLabel(v) {
        const s = String(v === null || v === undefined ? '' : v).trim();
        return s && s.length <= MAX_LABEL && !/[\u0000-\u001f\u007f]/.test(s) ? s : null;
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

    const pure = { HUB_URL, NO_PERMISSION_TEXT, MAX_LABEL, EVENTS, eventRows, saveBody, summaryText, httpsHub, phoneUrl, isIOS,
                   deviceState, deviceLine, sentence, showsSwitch, needsFresh, takeOverText, offConfirmText, keyBytes,
                   validLabel, qrPath };
    root.GCAlerts = pure;
    if (typeof module !== 'undefined' && module.exports) { module.exports = pure; return; }
    if (typeof document === 'undefined') return;

    // ── the section ─────────────────────────────────────────────────────────
    const $ = (id) => document.getElementById(id);
    const S = () => root.GCShell;
    const st = { settings: null, devices: [], here: null, listed: false, hereKey: null, sub: null, reg: null,
                 busy: false, hub: HUB_URL, env: null };
    root.GCAlertsPage = st;

    function msg(id, text, kind) {
        const m = $(id);
        if (!m) return;
        m.textContent = text || '';
        m.className = 'msg' + (kind ? ' ' + kind : '');
    }

    async function postJSON(path, body) {
        try {
            const r = await fetch(path, { method: 'POST', cache: 'no-store',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(body || {}) });
            return await root.GCSession.readJson(r);
        } catch (e) {
            return { status: 0, body: { error: "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').' } };
        }
    }

    async function sha16(text) {
        const buf = await root.crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
        return Array.from(new Uint8Array(buf)).map(b => b.toString(16).padStart(2, '0')).join('').slice(0, 16);
    }

    function envNow() {
        const nav = root.navigator || {};
        const standalone = (root.matchMedia && root.matchMedia('(display-mode: standalone)').matches) || nav.standalone === true;
        return { secure: root.isSecureContext === true, sw: 'serviceWorker' in nav, push: 'PushManager' in root,
                 notify: 'Notification' in root, ios: isIOS(nav), standalone: !!standalone,
                 permission: 'Notification' in root ? root.Notification.permission : 'default',
                 subscribed: !!st.sub, device: st.here, listed: st.listed, busy: st.busy };
    }

    async function readBrowser() {
        st.reg = null; st.sub = null; st.hereKey = null;
        const nav = root.navigator;
        if (!root.isSecureContext || !nav.serviceWorker || !('PushManager' in root)) return;
        try {
            st.reg = await nav.serviceWorker.getRegistration('/');
            st.sub = st.reg ? await st.reg.pushManager.getSubscription() : null;
            st.hereKey = st.sub ? await sha16(st.sub.endpoint) : null;
        } catch (_e) { st.sub = null; }
    }

    function renderHere() {
        st.env = envNow();
        const s = deviceState(st.env, Date.now(), st.hub);
        st.state = s;
        $('al-status').textContent = s.text;
        $('al-glyph').className = 'glyph ' + s.tone;
        $('alerts-here').dataset.state = s.key;
        const sw = $('al-switch');
        sw.checked = s.on;
        sw.disabled = !s.can.toggle;
        sw.setAttribute('aria-checked', s.on ? 'true' : 'false');
        $('al-switch-text').textContent = s.on ? 'On' : 'Off';
        $('al-test').disabled = !s.can.test;
        $('al-test').hidden = s.key === 'on-other';
        $('al-take').hidden = !s.can.takeOver;
        $('al-controls').hidden = !showsSwitch(s.key);
        $('al-action').hidden = !s.action;
        if (s.action) { $('al-action-link').textContent = s.action.text; $('al-action-link').href = s.action.href; }
    }

    function renderMine() {
        const now = Date.now();
        const list = $('al-mine');
        list.replaceChildren(...st.devices.map((d) => {
            const v = deviceLine(d, now, st.hereKey);
            const h = S().h;
            const name = h('b', { className: 'al-dev-name', text: v.label });
            const info = h('div', { className: 'al-dev-main' }, name,
                v.here ? h('span', { className: 'al-here-chip', text: 'This device' }) : null,
                h('span', { className: 'caption', text: v.delivered }),
                v.error ? h('span', { className: 'caption al-err', text: v.error }) : null);
            const rename = h('button', { type: 'button', className: 'btn btn-sm', text: 'Rename', 'data-act': 'rename' });
            const remove = h('button', { type: 'button', className: 'btn btn-sm', text: 'Remove', 'data-act': 'remove' });
            rename.addEventListener('click', () => startRename(d, info, name));
            remove.addEventListener('click', () => removeMine(d));
            return h('li', { className: 'al-dev', 'data-id': String(d.id) }, info, h('div', { className: 'al-dev-acts' }, rename, remove));
        }));
        list.hidden = !st.devices.length;
        $('al-mine-empty').hidden = st.devices.length > 0;
    }

    function startRename(d, info, name) {
        const h = S().h;
        const input = h('input', { type: 'text', value: d.label, maxLength: MAX_LABEL, className: 'al-rename',
                                   'aria-label': 'Device name' });
        const save = h('button', { type: 'button', className: 'btn btn-sm btn-primary', text: 'Save' });
        const cancel = h('button', { type: 'button', className: 'btn btn-sm', text: 'Cancel' });
        const form = h('div', { className: 'row al-rename-row' }, input, save, cancel);
        name.replaceWith(form);
        input.focus();
        cancel.addEventListener('click', () => renderMine());
        const go = async () => {
            const label = validLabel(input.value);
            if (!label) { msg('al-mine-msg', 'A name is 1–' + MAX_LABEL + ' characters.', 'err'); return; }
            const r = await postJSON('/api/push/label', { id: d.id, label });
            if (r.status !== 200) { msg('al-mine-msg', sentence((r.body && r.body.error) || ('HTTP ' + r.status)), 'err'); return; }
            msg('al-mine-msg', 'Renamed.', 'ok');
            await loadDevices();
        };
        save.addEventListener('click', go);
        input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); if (e.key === 'Escape') renderMine(); });
    }

    async function removeMine(d) {
        if (!root.confirm('Stop alerts on ' + d.label + '?')) return;
        const here = st.hereKey && d.endpoint_key === st.hereKey;
        const r = await postJSON('/api/push/unsubscribe', { id: d.id });
        if (r.status !== 200) { msg('al-mine-msg', sentence((r.body && r.body.error) || ('HTTP ' + r.status)), 'err'); return; }
        if (here && st.sub) { try { await st.sub.unsubscribe(); } catch (_e) { /* the hub no longer sends to it */ } }
        msg('al-mine-msg', d.label + ' gets no more alerts.', 'ok');
        await refresh();
    }

    async function loadDevices() {
        const q = st.hereKey ? '?here=' + encodeURIComponent(st.hereKey) : '';
        let r;
        try { r = await S().getJSON('/api/push/devices' + q); } catch (_e) { r = { status: 0, body: null }; }
        st.listed = !!(r.status === 200 && r.body && Array.isArray(r.body.devices));
        st.devices = st.listed ? r.body.devices : [];
        st.here = (st.listed && r.body.here) || null;
        renderMine();
        renderHere();
    }

    async function loadSettings() {
        const r = await S().getJSON('/api/alerts/settings');
        if (r.status !== 200 || !r.body) { msg('alerts-save-msg', (r.body && r.body.error) || ('HTTP ' + r.status), 'err'); return; }
        st.settings = r.body;
        $('al-summary').textContent = summaryText(st.settings);
        $('al-event-list').replaceChildren(...eventRows(st.settings.events).map(e => S().h('label', { className: 'check al-ev' },
            S().h('input', { type: 'checkbox', 'data-event': e.key, checked: e.on }),
            S().h('span', {}, e.label, e.priority !== 'default' ? S().h('span', { className: 'pri', text: ' · ' + e.priority }) : null))));
    }

    async function refresh() {
        await readBrowser();
        await Promise.all([loadDevices(), loadSettings()]);
    }

    // ── on, off, test ───────────────────────────────────────────────────────
    /** This browser's subscription for the hub's key: the one it has, unless
        the hub no longer knows it (fresh: a push service ended it) or it was
        made with another hub key; then a new one (and the hub forgets the old). */
    async function subscribe(reg, fresh) {
        const k = await S().getJSON('/api/push/key');
        if (k.status !== 200 || !k.body || !k.body.public_key) throw new Error((k.body && k.body.error) || 'no push key');
        const opts = { userVisibleOnly: true, applicationServerKey: keyBytes(k.body.public_key) };
        const sub = await reg.pushManager.getSubscription();
        if (sub) {
            const had = sub.options && sub.options.applicationServerKey;
            const same = had && new Uint8Array(had).join() === opts.applicationServerKey.join();
            if (same && !fresh) return sub;
            const old = sub.endpoint;
            await sub.unsubscribe();
            if (!fresh) await postJSON('/api/push/unsubscribe', { endpoint: old });
        }
        return reg.pushManager.subscribe(opts);
    }

    async function turnOn() {
        st.busy = true; renderHere();
        msg('alerts-msg', 'Turning alerts on…');
        try {
            if (root.Notification.permission !== 'granted') {
                const p = await root.Notification.requestPermission();
                if (p !== 'granted') { msg('alerts-msg', p === 'denied' ? '' : NO_PERMISSION_TEXT); return; }
            }
            const reg = await root.navigator.serviceWorker.register('/sw.js', { scope: '/' });
            await root.navigator.serviceWorker.ready;
            const sub = await subscribe(reg, needsFresh(st.env));
            let r = await postJSON('/api/push/subscribe', sub.toJSON());
            if (r.status === 409 && r.body && r.body.reason === 'owned') {
                const owner = (st.here && st.here.user_name) || 'someone else';
                if (!root.confirm(takeOverText(owner))) { msg('alerts-msg', 'Left as ' + owner + "'s."); return; }
                r = await postJSON('/api/push/subscribe', Object.assign(sub.toJSON(), { take_over: true }));
            }
            if (r.status !== 200) { msg('alerts-msg', sentence((r.body && r.body.error) || ('HTTP ' + r.status)), 'err'); return; }
            msg('alerts-msg', 'On. Send a test to make sure it reaches this device.', 'ok');
        } catch (e) {
            msg('alerts-msg', 'Alerts could not be turned on here: ' + ((e && e.message) || 'the browser refused') + '.', 'err');
        } finally {
            st.busy = false;
            await refresh();
        }
    }

    async function takeOver() {
        const owner = st.here && st.here.user_name;
        if (!st.sub || !owner || !root.confirm(takeOverText(owner))) return;
        const r = await postJSON('/api/push/subscribe', Object.assign(st.sub.toJSON(), { take_over: true }));
        if (r.status === 200) msg('alerts-msg', 'This computer or phone is yours now.', 'ok');
        else msg('alerts-msg', sentence((r.body && r.body.error) || ('HTTP ' + r.status)), 'err');
        await refresh();
    }

    async function turnOff() {
        const ask = offConfirmText(st.here && st.here.mine === false ? st.here.user_name : null);
        if (ask && !root.confirm(ask)) { renderHere(); return; }
        st.busy = true; renderHere();
        try {
            if (st.sub) {
                await postJSON('/api/push/unsubscribe', { endpoint: st.sub.endpoint });
                try { await st.sub.unsubscribe(); } catch (_e) { /* the hub no longer sends to it */ }
            }
            msg('alerts-msg', 'Off: this computer or phone gets no more alerts.', 'ok');
        } finally {
            st.busy = false;
            await refresh();
        }
    }

    async function sendTest() {
        const d = st.here;
        if (!d || !d.mine) return;
        $('al-test').disabled = true;
        msg('alerts-msg', 'Sending a test…');
        const r = await postJSON('/api/push/test', { id: d.id });
        if (r.status === 200 && r.body && r.body.ok) msg('alerts-msg', 'Sent. It should show on this device within a few seconds.', 'ok');
        else msg('alerts-msg', sentence((r.body && r.body.error) || ('The test could not be sent (HTTP ' + r.status + ')')), 'err');
        await refresh();
    }

    // ── admin: the switches, every device ───────────────────────────────────
    async function saveSwitches() {
        const events = {};
        document.querySelectorAll('#al-event-list input[data-event]').forEach(b => { events[b.dataset.event] = b.checked; });
        const plan = saveBody({ events }, st.settings);
        if (!Object.keys(plan.body).length) { msg('alerts-save-msg', 'Nothing changed.'); return; }
        msg('alerts-save-msg', 'Saving…');
        const r = await S().adminPost('/api/admin/alerts/settings', plan.body, { quiet: true });
        if (!r || r.status === 403) { msg('alerts-save-msg', ''); return; }
        if (r.status !== 200) { msg('alerts-save-msg', (r.body && r.body.error) || ('HTTP ' + r.status), 'err'); return; }
        msg('alerts-save-msg', 'Saved.', 'ok');
        await loadSettings();
    }

    async function showAll() {
        msg('al-all-msg', 'Loading…');
        const r = await S().adminPost('/api/admin/push/devices', {}, { quiet: true });
        if (!r || r.status === 403) { msg('al-all-msg', ''); return; }
        if (r.status !== 200) { msg('al-all-msg', (r.body && r.body.error) || ('HTTP ' + r.status), 'err'); return; }
        const devs = (r.body && r.body.devices) || [];
        const now = Date.now();
        const h = S().h;
        $('al-all-rows').replaceChildren(...devs.map((d) => {
            const v = deviceLine(d, now, st.hereKey);
            const rm = h('button', { type: 'button', className: 'btn btn-sm', text: 'Remove' });
            rm.addEventListener('click', async () => {
                if (!root.confirm('Stop alerts on ' + d.user_name + "'s " + d.label + '?')) return;
                const x = await S().adminPost('/api/admin/push/devices/' + d.id + '/remove', {}, { quiet: true });
                if (x && x.status === 200) { await showAll(); await refresh(); }
            });
            return h('tr', { 'data-id': String(d.id) }, h('td', { text: d.user_name }),
                h('td', {}, h('span', { className: 'al-dev-name', text: v.label }),
                  v.here ? h('span', { className: 'al-here-chip', text: 'This device' }) : null),
                h('td', { text: v.lastAlert }), h('td', { className: v.lastError ? 'al-err' : '', text: v.lastError || '—' }),
                h('td', {}, rm));
        }));
        $('al-all-wrap').hidden = false;
        msg('al-all-msg', devs.length === 1 ? '1 device has alerts on.' : devs.length + ' devices have alerts on.');
    }

    // ── the phone: a link and QR code to this page on the https address ─────
    function drawQr(url) {
        const box = $('al-qr');
        box.replaceChildren();
        let q = null;
        if (typeof root.qrcode === 'function') {
            try { q = root.qrcode(0, 'M'); q.addData(url); q.make(); } catch (_e) { q = null; }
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

    async function loadHub() {
        try {
            const r = await S().getJSON('/api/session');
            st.hub = httpsHub(r.body && r.body.link_url);
        } catch (_e) { st.hub = HUB_URL; }
        const url = phoneUrl(st.hub);
        $('al-phone-link').textContent = url;
        $('al-phone-link').href = url;
        drawQr(url);
    }

    function init() {
        if (!$('alerts')) return;
        $('al-switch').addEventListener('change', (e) => { (e.target.checked ? turnOn : turnOff)(); });
        $('al-test').addEventListener('click', sendTest);
        $('al-take').addEventListener('click', takeOver);
        $('al-save').addEventListener('click', saveSwitches);
        $('al-all').addEventListener('click', showAll);
        st.ready = loadHub().then(refresh).then(() => { st.loaded = true; });
        document.addEventListener('visibilitychange', () => { if (!document.hidden && st.loaded) refresh(); });
    }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init); else init();
})(typeof window !== 'undefined' ? window : globalThis);
