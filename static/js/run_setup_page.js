/* run_setup_page.js (v9 lane U): a GC's run setup page (spec §14).

   Reads GET /api/instruments/<iid>/{run-setup, qc, chemstation,
   chemstation/methods}; the hub derives every item (run_setup_rules.items)
   and lane J's GCRunSetupLogic words it. What a person changes here:
   item 1 (the bridge; v9.1, while it is locked: the "Read ChemStation's log"
   switch), 2 ("Use '<ChemStation's name>'" when the names
   differ), 4 (tray and vials, ChemStation's name for the GC), 5 (which result column each LEM
   test is read from), 7 and 9 (ticks), 9's 60-minute supervised trial (typed
   GC name, "someone is at the PC") and 10 (the remote-control switch, locked
   until 1-9 are done). Every change goes through GCShell.adminPost (the
   page's one unlock); a refusal shows in its item. An item being edited is
   not redrawn by a live update. Text only. */
(function () {
    'use strict';
    const S = window.GCShell;
    const U = window.GCUi;
    const SL = window.GCSequenceLogic;
    const RS = window.GCRunSetupLogic;
    const RV = window.GCRunView;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const MAIN = $('main');
    const IID = MAIN.dataset.instrument;
    const NAME = MAIN.dataset.name || IID;
    const BASE = '/api/instruments/' + enc(IID);
    const ADMIN = '/api/admin/instruments/' + enc(IID);
    const INT_FIELDS = [['tray_size', 'Tray size'], ['blank_vial', 'Blank vial'], ['qc_vial', 'QC vial'], ['cal_vial', 'CAL vial']];
    const MORE_FIELDS = [['stuck_minutes', 'Stuck after (min)'], ['verdict_minutes', 'QC result late after (min)']];

    const st = { cl: null, qc: null, cs: null, methods: { methods: [], result_columns: [] }, loadedAt: 0, loaded: false };
    const msgs = {};
    const DIRTY = new Set();
    const OPEN = new Set();           // the <details> a person opened (data-key): kept open across redraws

    // ── load ────────────────────────────────────────────────────────────────
    /** A load that failed: a line with Try again; the items already drawn stay. */
    function problem(text) {
        $('rs-problem').hidden = !text;
        $('rs-problem-text').textContent = text || '';
        if (text && !st.loaded) $('rs-list').replaceChildren();
    }

    let loadSeq = 0;
    async function load(background) {
        const bg = background === true;
        const mine = ++loadSeq;
        let cl, qc, cs, m;
        try {
            [cl, qc, cs, m] = await Promise.all([
                S.getJSON(BASE + '/run-setup', bg), S.getJSON(BASE + '/qc', bg),
                S.getJSON(BASE + '/chemstation', bg), S.getJSON(BASE + '/chemstation/methods', bg)]);
        } catch (e) {
            if (mine === loadSeq) problem("The hub can't be reached (" + ((e && e.message) || 'no answer') + '). What you see may be out of date.');
            return;
        }
        if (mine !== loadSeq) return;
        st.loadedAt = Date.now();
        if (cl.status !== 200 || !cl.body) {
            problem((cl.body && cl.body.error) || ('The hub answered HTTP ' + cl.status + '.'));
            return;
        }
        problem('');
        st.cl = RS.fromChecklist(cl.body, st.loadedAt);
        st.qc = qc.status === 200 ? RV.fromQcView(qc.body) : null;
        st.cs = cs.status === 200 ? RV.fromChemstation(cs.body, st.loadedAt) : null;
        if (m.status === 200 && m.body) st.methods = m.body;
        st.loaded = true;
        render();
    }

    // ── render ──────────────────────────────────────────────────────────────
    function settings() { return Object.assign({}, SL.SETTINGS_DEFAULTS, (st.cl && st.cl.settings) || {}); }
    // phase 0: the GC PC's status block says the vial variable and abort work (the hub
    // refuses item 9's tick, the trial and the switch until then)
    function phase0() { return { phase0: RS.phase0Ok(st.cs ? st.cs.block : null) }; }

    function busy(li) {
        const n = +li.dataset.item;
        const a = document.activeElement;
        return DIRTY.has(n) || !!(a && a !== document.body && li.contains(a) && a.tagName !== 'BUTTON');
    }

    function render() {
        const cl = st.cl;
        $('rs-count').textContent = cl.done + ' of ' + cl.total;
        const cv = RS.controlView(cl, cl.controlEnabled, phase0());
        $('rs-lock').textContent = cv.on ? 'Remote control on' : 'Remote control locked';
        $('rs-lock').className = 'pill ' + (cv.on ? 'final' : 'held');
        $('rs-summary').textContent = RS.summaryText(cl);
        $('rs-bar').setAttribute('aria-valuenow', String(cl.done));
        $('rs-bar-fill').style.width = Math.round(100 * cl.done / (cl.total || 10)) + '%';
        document.title = NAME + ' · Run setup · GC Hub';
        const states = RS.itemStates(cl.items);
        const list = $('rs-list');
        for (const it of cl.items) {
            const old = list.querySelector('li[data-item="' + it.item + '"]');
            if (old && busy(old)) continue;
            const el = itemEl(it, states[it.item]);
            if (old) old.replaceWith(el); else list.appendChild(el);
        }
    }

    function itemEl(it, state) {
        const msg = msgs[it.item];
        const more = (EXTRA[it.item] || (() => []))(it);
        // item 2's "ChemStation calls this GC …" says what the hub's detail says, and what to do
        const replaced = it.item === 2 && !!RS.csNameView(it, st.cs ? st.cs.block : null, settings(), NAME);
        return h('li', { className: 'rs-item' + (state === 'current' ? ' current' : ''), 'data-item': it.item, 'data-state': state, 'data-testid': 'setup-item' },
            h('span', { className: 'rs-g', 'data-state': state, role: 'img', 'aria-label': state === 'done' ? 'Done' : 'Item ' + it.item + ': ' + state },
                state === 'done' ? S.icon('check') : String(it.item)),
            h('div', { className: 'rs-t' },
                h('h3', { text: it.item + ' · ' + it.title }),
                it.detail && !replaced ? h('p', { className: 'rs-d', text: it.detail }) : null,
                ...more,
                msg ? h('p', { className: 'rs-msg ' + (msg.kind || ''), role: 'status', text: msg.text }) : null),
            h('div', { className: 'rs-who', text: RS.whoText(it, Date.now(), st.loadedAt) }));
    }

    function switchEl(testid, on, label, disabled, onchange) {
        return h('label', { className: 'switch' },
            h('input', { type: 'checkbox', role: 'switch', 'data-testid': testid, checked: on, disabled: disabled ? true : null, onchange }),
            h('span', { className: 'track', 'aria-hidden': 'true' }),
            h('span', { 'data-testid': testid.replace('-switch', '-text'), text: label }));
    }

    function field(key, label, value, attrs) {
        return h('label', { className: 'field' + (attrs && attrs.wide ? ' wide' : '') }, h('span', { text: label }),
            h('input', Object.assign({ type: 'text', id: 'rs-' + key, value: value === null || value === undefined ? '' : String(value),
                                       spellcheck: 'false' }, (attrs && attrs.input) || {})));
    }

    const EXTRA = {
        2: (it) => {
            const v = RS.csNameView(it, st.cs ? st.cs.block : null, settings(), NAME);
            if (!v) return [];
            // no label: ChemStation's name breaks the sample-name rule, so it is renamed there, not used here
            if (!v.label) return [h('p', { className: 'rs-d', 'data-testid': 'cs-name-text', text: v.text })];
            return [h('p', { className: 'rs-d', 'data-testid': 'cs-name-text', text: v.text }),
                    h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'use-cs-name', text: v.label,
                        onclick: () => post(ADMIN + '/chemstation/settings', { settings: { cs_inst_name: v.name } }, it.item,
                                            "Saved: the hub now sends '" + v.name + "' to the GC PC.") }))];
        },
        1: (it) => {
            // v9.1 (spec §24): while the DDE bridge is locked, item 1 is the "Read
            // ChemStation's log" switch (the lock's reason is on item 9)
            if (st.cl && st.cl.bridgeLocked) {
                const lv = RS.logSwitchView(settings());
                return [h('p', { className: 'rs-d', 'data-testid': 'log-explain', text: RS.LOG_EXPLAIN }),
                        switchEl('log-switch', lv.on, lv.label, false, (ev) => {
                            const want = ev.target.checked;
                            ev.target.checked = !want;
                            post(ADMIN + '/chemstation/settings', { settings: { log_bridge: want } }, it.item,
                                 want ? "Reading ChemStation's log: sent to the GC PC at its next check-in."
                                      : "Stopped reading ChemStation's log.");
                        })];
            }
            const v = RS.bridgeSwitchView(st.cl, settings());
            return [switchEl('bridge-switch', v.on, v.label, v.disabled, v.disabled ? null : (ev) => {
                const want = ev.target.checked;
                ev.target.checked = !want;
                post(ADMIN + '/chemstation/settings', { settings: { bridge_enabled: want } }, it.item,
                     want ? 'Bridge on: sent to the GC PC at its next check-in.' : 'Bridge off.');
            })];
        },
        4: (it) => {
            const s = settings();
            const methods = (st.methods.methods || []).slice();
            if (s.default_method && !methods.includes(s.default_method)) methods.unshift(s.default_method);
            const sel = h('select', { id: 'rs-default_method', 'aria-label': 'Default method' },
                h('option', { value: '', text: methods.length ? '— choose —' : 'No methods from the GC PC yet' }),
                ...methods.map(n => h('option', { value: n, text: n, selected: n === s.default_method ? true : null })));
            return [
                h('div', { className: 'rs-fields' },
                    ...INT_FIELDS.map(([k, label]) => field(k, label, s[k], { input: { inputmode: 'numeric' } })),
                    field('cal_name', 'CAL name', s.cal_name, { wide: true, input: { maxlength: 40 } }),
                    field('cs_inst_name', RS.CS_NAME_LABEL, s.cs_inst_name, { wide: true, input: { maxlength: 40, placeholder: NAME } }),
                    h('label', { className: 'field wide' }, h('span', { text: 'Default method' }), sel)),
                h('details', { className: 'more', 'data-key': 'alert-times', open: OPEN.has('alert-times') ? true : null },
                    h('summary', { text: 'When to alert' }),
                    h('div', { className: 'rs-fields' }, ...MORE_FIELDS.map(([k, label]) => field(k, label, s[k], { input: { inputmode: 'numeric' } })))),
                h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'save-tray',
                                                             text: 'Save tray and vials', onclick: () => saveTray(it.item) })),
            ];
        },
        5: (it) => {
            const rows = RS.pairingRows(st.qc ? st.qc.pairing : []);
            if (!rows.length) {
                return [h('p', { className: 'caption' }, "LEM names no QC sample for this GC yet, or its LEM machine isn't chosen: ",
                    h('a', { className: 'link', href: '/instruments/' + enc(IID) + '?edit=1', text: 'choose the LEM machine' }), '.')];
            }
            const cols = (st.methods.result_columns || []).slice();
            return [
                h('div', { className: 'tablewrap' }, h('table', { className: 'tbl rs-mini', 'data-testid': 'pairing' },
                    h('thead', {}, h('tr', {}, ...['LEM test', 'Hub column', 'LEM read', 'Hub has', ''].map(t => h('th', { scope: 'col', text: t })))),
                    h('tbody', {}, ...rows.map(r => h('tr', {},
                        h('td', { text: r.test }),
                        h('td', {}, h('select', { 'data-test': r.test, 'aria-label': 'Hub column for ' + r.test },
                            ...(cols.includes(r.column) ? cols : [r.column].concat(cols)).map(c => h('option', { value: c, text: c, selected: c === r.column ? true : null })))),
                        h('td', { text: r.lem }), h('td', { text: r.hub }),
                        h('td', { className: r.state === 'matches' ? 'ok' : (r.state === 'differs' ? 'bad' : ''), text: r.text })))))),
                h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'save-columns',
                                                             text: 'Save columns', onclick: () => saveColumns(it.item) })),
            ];
        },
        6: () => [h('p', { className: 'caption' }, 'The ntfy topic and a test are set in ',
            h('a', { className: 'link', href: '/settings#alerts', text: 'Settings › Alerts' }), '.')],
        7: (it) => {
            const tv = RS.tickView(it, phase0());
            return [
                h('div', { className: 'row' }, h('button', { type: 'button', className: 'btn btn-sm' + (it.done ? '' : ' btn-primary'), 'data-testid': 'tick-7',
                    text: tv.label, onclick: () => tick(7, !it.done) })),
                timelineDetails(),
            ];
        },
        9: (it) => {
            const tv = RS.trialView(st.cl, Date.now(), phase0());
            const t9 = RS.tickView(it, phase0());
            const tries = RS.tryRows(st.cl.trial, Date.now());
            const anyTry = Object.keys(st.cl.trial.tries || {}).length > 0;
            return [
                h('p', { className: 'rs-d', 'data-testid': 'trial-text', text: tv.text }),
                anyTry ? h('ul', { className: 'rs-tries' }, ...tries.map(t => h('li', {}, h('b', { text: t.label }), h('span', { text: t.text })))) : null,
                h('div', { className: 'row' },
                    tv.open
                        ? h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'end-trial', text: 'End the trial', onclick: endTrial })
                        : h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'start-trial', text: 'Start a 60-minute trial',
                                        disabled: !tv.canStart ? true : null, onclick: startTrial }),
                    tv.why ? h('span', { className: 'caption', 'data-testid': 'trial-why', text: tv.why }) : null,
                    h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'tick-9', text: t9.label,
                                  disabled: t9.disabled ? true : null, title: t9.why || null, onclick: () => tick(9, !it.done) }),
                    t9.why ? h('span', { className: 'caption', 'data-testid': 'tick9-why', text: t9.why }) : null),
            ];
        },
        10: (it) => {
            const cv = RS.controlView(st.cl, st.cl.controlEnabled, phase0());
            return [switchEl('control-switch', cv.on, cv.text, !cv.canChange, async (ev) => {
                const want = ev.target.checked;
                ev.target.checked = !want;
                if (want) {
                    const a = await C.ask({ title: 'Turn on remote control for ' + NAME + '?', ok: 'Turn it on',
                        text: 'The hub may start ' + NAME + "'s vials one at a time, only when its gate says go. Turning it off here, " +
                              "or Allow remote control off at the PC, stops control at once." });
                    if (!a) return;
                }
                post(ADMIN + '/chemstation/settings', { control_enabled: want }, it.item, want ? 'Remote control is on.' : 'Remote control is off.');
            })];
        },
    };

    // the timeline under item 7: the last answer is drawn at once when the item is
    // redrawn open (OPEN), then asked again
    let timelineCache = null;
    function timelineBody(r) {
        const b = r.body;
        const events = Array.isArray(b) ? b : ((b && (b.events || b.timeline)) || []);
        if (r.status !== 200) return h('p', { className: 'rs-msg err', text: (b && b.error) || ('HTTP ' + r.status) });
        if (!events.length) return h('p', { className: 'caption', text: "No runs seen yet: the timeline fills as the GC PC reports ChemStation's states." });
        return h('table', { className: 'tbl rs-mini' },
            h('thead', {}, h('tr', {}, ...['When', 'What', 'Method', 'Data file'].map(t => h('th', { scope: 'col', text: t })))),
            h('tbody', {}, ...events.map(e => h('tr', {},
                h('td', { text: SL.hubClock(e.at) || String(e.at || '') }),
                h('td', { text: String(e.kind || '') + (e.from_state || e.to_state ? ' ' + (e.from_state || '?') + ' → ' + (e.to_state || '?') : '') }),
                h('td', { text: e.method || '' }), h('td', { text: e.data_file || '' })))));
    }

    function timelineDetails() {
        const box = h('div', { className: 'rs-timeline' });
        if (timelineCache) box.replaceChildren(timelineBody(timelineCache));
        const det = h('details', { className: 'more', 'data-testid': 'timeline-details', 'data-key': 'timeline',
                                   open: OPEN.has('timeline') ? true : null }, h('summary', { text: 'Show the timeline' }), box);
        det.addEventListener('toggle', async () => {
            if (!det.open) return;
            if (!timelineCache) box.replaceChildren(h('p', { className: 'caption', text: 'Loading…' }));
            try {
                timelineCache = await S.getJSON(BASE + '/chemstation/timeline?limit=100', true);
            } catch (e) {
                timelineCache = { status: 0, body: { error: "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').' } };
            }
            box.replaceChildren(timelineBody(timelineCache));
        });
        return det;
    }

    // ── changes (admin) ─────────────────────────────────────────────────────
    async function post(path, body, item, okText) {
        msgs[item] = null;
        const r = await S.adminPost(path, body, { quiet: true });
        if (!r || r.status === 403) return false;
        if (r.status === 200) {
            msgs[item] = { text: okText || 'Saved.', kind: 'ok' };
            DIRTY.delete(item);
            await load(true);
            return true;
        }
        msgs[item] = { text: r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')), kind: 'err' };
        DIRTY.delete(item);
        if (st.cl) {
            const li = $('rs-list').querySelector('li[data-item="' + item + '"]');
            const keep = li ? Array.from(li.querySelectorAll('input[id], select[id]')).map(e => [e.id, e.value]) : [];
            render();
            for (const [id, v] of keep) { const e = $(id); if (e) e.value = v; }
        }
        return false;
    }

    function readInt(key, label) {
        const v = $('rs-' + key).value.trim();
        if (!/^\d+$/.test(v)) throw new Error(label + ' must be a whole number.');
        return parseInt(v, 10);
    }

    function saveTray(item) {
        const out = {};
        try {
            for (const [k, label] of INT_FIELDS.concat(MORE_FIELDS)) out[k] = readInt(k, label);
        } catch (e) {
            msgs[item] = { text: e.message, kind: 'err' };
            DIRTY.delete(item);
            render();
            return null;
        }
        const cal = $('rs-cal_name').value.trim();
        out.cal_name = cal || null;
        out.cs_inst_name = $('rs-cs_inst_name').value.trim() || null;       // empty: the GC's display name
        out.default_method = $('rs-default_method').value || null;
        return post(ADMIN + '/chemstation/settings', { settings: out }, item, 'Saved.');
    }

    function saveColumns(item) {
        const cols = {};
        $('rs-list').querySelectorAll('li[data-item="5"] select[data-test]').forEach(sel => { cols[sel.dataset.test] = sel.value; });
        return post(ADMIN + '/chemstation/settings', { settings: { qc_columns: cols } }, item, 'Columns saved.');
    }

    function tick(item, done) {
        return post(ADMIN + '/run-setup/tick', { item, done }, item, done ? 'Ticked, with your name.' : 'Unticked.');
    }

    async function startTrial() {
        const a = await C.ask({ title: 'Start a 60-minute trial on ' + NAME + '?', typed: NAME, check: 'Someone is at the PC, with a blank vial on the tray',
            ok: 'Start the trial',
            text: 'For 60 minutes the hub may start blank-vial runs on ' + NAME + ', one at a time: try loading a method, one vial, ' +
                  'a pause before the next and an abort. The trial ends by itself; ending it is logged.' });
        if (a) post(ADMIN + '/run-setup/trial', { confirm: a.typed }, 9, 'The trial is open for 60 minutes.');
    }

    function endTrial() { return post(ADMIN + '/run-setup/trial', { end: true }, 9, 'The trial has ended.'); }

    // ── wiring ──────────────────────────────────────────────────────────────
    // toggle does not bubble: listen while it passes down
    $('rs-list').addEventListener('toggle', (ev) => {
        const d = ev.target;
        if (!d || !d.dataset || !d.dataset.key) return;
        if (d.open) OPEN.add(d.dataset.key); else OPEN.delete(d.dataset.key);
    }, true);
    $('rs-list').addEventListener('input', (ev) => {
        const li = ev.target.closest('li[data-item]');
        if (li && ev.isTrusted) DIRTY.add(+li.dataset.item);
    });
    let reloadTimer = null;
    function reloadSoon() { clearTimeout(reloadTimer); reloadTimer = setTimeout(() => load(true), 500); }
    if (window.GCLiveAdapter) {
        window.GCLiveAdapter.subscribe((u) => { if (u.reset || (u.instruments || []).includes(IID)) reloadSoon(); });
    }
    // the 15 s redraw and the 60 s reload rest while the tab is hidden; showing it reloads
    setInterval(() => { if (st.loaded && !document.hidden) render(); }, 15000);
    setInterval(() => { if (!document.hidden) load(true); }, 60000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) reloadSoon(); });
    $('rs-retry').addEventListener('click', () => load(false));
    S.addRecent({ href: location.pathname, label: NAME + ' · Run setup' });
    load(false);

    window.GCRunSetupPage = { state: st, render, reload: () => load(false) };
})();
