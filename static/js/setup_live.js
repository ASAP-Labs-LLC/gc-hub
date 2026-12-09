/* setup_live.js (v9.2, spec §25): parts 2 and 3 of a GC's one setup page,
   the run setup checklist that was its own page in v9.0-v9.1
   (/instruments/<id>/run-setup now redirects to /setup?instrument=<id>#live).

   GCSetupLive.mount({iid, name, onLoad}) reads GET /api/instruments/<iid>/
   {run-setup, qc, chemstation, chemstation/methods}; the hub derives every
   line (run_setup_rules.items and .view), GCUi.setupSummary places and counts
   them (setup_guide.js hands the summary to render()), GCRunSetupLogic words
   them plainly. What a person changes here, as on the old page: the "Read
   ChemStation's log" switch, which result column each LEM test is read from,
   "Use '<ChemStation's name>'", tray and vials, the ticks, the 60-minute
   supervised trial and the remote-control switch. v9.4 (spec §27), v9.5
   (§28): while DDE is locked the "tried" line is the four phase-0 steps, each
   a button that sends the step to the GC's PC (3 and 4 name who is at the
   GC), its answer in plain words and the table read back, plus "Put the lab's
   table back". They run over the GC Hub macro: part 3 opens with its state
   on the GC's PC, "Check GC-x first" (the dry run, its words shown), "Install
   on GC-x" and "Restart ChemStation once", and phase 0's two settings; the
   lock's reason links its entry on the Help page. Every change goes through
   GCShell.adminPost (the page's one unlock); a refusal shows in its line. A
   line being edited is not redrawn by a live update. Text only. */
(function () {
    'use strict';
    const S = window.GCShell;
    const SL = window.GCSequenceLogic;
    const RS = window.GCRunSetupLogic;
    const RV = window.GCRunView;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const INT_FIELDS = [['tray_size', 'Tray size'], ['blank_vial', 'Blank vial'], ['qc_vial', 'QC vial'], ['cal_vial', 'CAL vial']];
    const MORE_FIELDS = [['stuck_minutes', 'Stuck after (min)'], ['verdict_minutes', 'QC result late after (min)']];
    const STATE_CLASS = { done: 'done', current: 'current', todo: 'todo', waits: 'waits', blocked: 'waits', later: 'later', na: 'later' };
    // part 3 opens by itself on these locks: what fixes them is on the page (the macro block)
    const FIX_HERE = ['not-installed', 'not-restarted', 'stopped', 'closed', 'offline'];

    function mount(opts) {
        const IID = opts.iid;
        const NAME = opts.name || IID;
        const BASE = '/api/instruments/' + enc(IID);
        const ADMIN = '/api/admin/instruments/' + enc(IID);
        const st = { cl: null, body: null, qc: null, cs: null, methods: { methods: [], result_columns: [] }, loadedAt: 0, loaded: false };
        const msgs = {};
        const DIRTY = new Set();          // the lines (keys) a person is typing in
        const OPEN = new Set();           // the <details> a person opened (data-key): kept open across redraws
        let SM = null;                    // GCUi.setupSummary, from setup_guide.js
        let foldTouched = false;

        // ── load ────────────────────────────────────────────────────────────
        function problem(text) {
            $('rs-problem').hidden = !text;
            $('rs-problem-text').textContent = text || '';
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
                if (mine === loadSeq) {
                    problem("The hub can't be reached (" + ((e && e.message) || 'no answer') + '). What you see may be out of date.');
                    opts.onLoad(st.body);
                }
                return;
            }
            if (mine !== loadSeq) return;
            st.loadedAt = Date.now();
            if (cl.status !== 200 || !cl.body) {
                problem((cl.body && cl.body.error) || ('The hub answered HTTP ' + cl.status + '.'));
                opts.onLoad(st.body);
                return;
            }
            problem('');
            st.body = cl.body;
            st.cl = RS.fromChecklist(cl.body, st.loadedAt);
            st.qc = qc.status === 200 ? RV.fromQcView(qc.body) : null;
            st.cs = cs.status === 200 ? RV.fromChemstation(cs.body, st.loadedAt) : null;
            if (m.status === 200 && m.body) st.methods = m.body;
            st.loaded = true;
            opts.onLoad(st.body);                 // setup_guide.js re-summarizes, then calls render()
        }

        // ── render ──────────────────────────────────────────────────────────
        function settings() { return Object.assign({}, SL.SETTINGS_DEFAULTS, (st.cl && st.cl.settings) || {}); }
        // phase 0: the GC PC's status block says the vial variable and abort work (the hub
        // refuses item 9's tick, the trial and the switch until then)
        // v9.5.2: on the macro route (the four steps) the DDE-era phase 0 flags (the vial
        // variable, the abort command) are never set and never apply: the server's rules do
        function phase0() {
            return { phase0: st.cl && st.cl.fourSteps === true ? true : RS.phase0Ok(st.cs ? st.cs.block : null) };
        }
        function view() { return (st.cl && st.cl.view) || {}; }

        // a line is being edited while a person types in it (a field or a select has focus);
        // a focused button or switch is not editing, so its line is redrawn after a change
        function busy(li) {
            const a = document.activeElement;
            const typing = !!(a && a !== document.body && li.contains(a) && a.tagName !== 'BUTTON' &&
                              !(a.tagName === 'INPUT' && a.type === 'checkbox'));
            return DIRTY.has(li.dataset.key) || typing;
        }

        function render(sm) {
            if (sm) SM = sm;
            if (!SM) return;
            const live = SM.parts[1];
            const control = SM.parts[2];
            $('live').hidden = false;
            $('control').hidden = false;
            $('live').querySelector('[data-testid=part-line]').textContent = live.line;
            $('control').querySelector('[data-testid=part-line]').textContent = control.line;
            $('live').dataset.available = live.available ? 'true' : 'false';
            $('control').dataset.available = control.available ? 'true' : 'false';
            const reason = $('control-reason');
            reason.textContent = control.available ? '' : (control.reason || '');
            reason.hidden = control.available || !control.reason;
            const help = $('control-help');                // v9.5: the lock's own Help entry
            help.hidden = control.available || !control.help;
            if (control.help) help.href = control.help;
            const lock = st.cl && st.cl.controlLock;
            const fixHere = !!(lock && FIX_HERE.includes(lock.reason));
            if ((control.available || fixHere) && !foldTouched) $('control-fold').open = true;
            drawMacro();
            // part 2 before the agent checks in: its one line says so, and nothing is listed
            $('live-list').hidden = !live.available;
            drawList($('live-list'), live.available ? live : null);
            drawList($('control-list'), control);
        }

        function drawList(list, part) {
            if (!st.cl || !part) { list.replaceChildren(); return; }
            let prev = null;
            for (const it of part.items) {
                const old = list.querySelector('li[data-key="' + it.key + '"]');
                const el = old && busy(old) ? old : itemEl(it, part);
                if (old && old !== el) old.replaceWith(el);
                else if (!old) list.insertBefore(el, prev ? prev.nextSibling : list.firstChild);
                prev = el;
            }
        }

        /** done, current (the part's next line a person can do), todo, waits (it ticks
            itself), blocked (waits on another line), na (not needed on this GC), later
            (part not available). */
        function lineState(it, part) {
            if (it.done) return 'done';
            if (it.state === 'na') return 'na';                    // not needed on this GC: not counted
            if (!part.available) return 'later';
            if (part.next && part.next.anchor === it.anchor && !part.next.waiting) return 'current';
            if (it.state === 'waits') return 'waits';
            return it.blocked_by ? 'blocked' : 'todo';
        }

        function badgeText(state, it, part) {
            const by = it.blocked_by ? part.items.find(x => x.key === it.blocked_by) : null;
            switch (state) {
            case 'current': return 'Now';
            case 'todo': return 'To do';
            case 'na': return 'Not needed for live status';
            case 'waits': return by ? 'Nothing to do · after item ' + by.n : 'Nothing to do · waiting';
            case 'blocked': return by ? 'After item ' + by.n : 'Waiting';
            default: return '';
            }
        }

        function itemEl(it, part) {
            const state = lineState(it, part);
            const plain = RS.plainItem(it.key, { gc: NAME, view: view(), done: it.done, locked: !!st.cl.bridgeLocked,
                                                 fourSteps: st.cl.fourSteps });
            const mean = part.available ? RS.meanwhileText(SM, it.key) : '';
            const primary = state === 'current';
            const badge = badgeText(state, it, part);
            const msg = msgs[it.key];
            const link = plain.link ? h('a', { className: 'btn btn-sm' + (primary ? ' btn-primary' : ''), 'data-testid': 'item-link',
                href: plain.link.edit ? '/instruments/' + enc(IID) + '?edit=1' : plain.link.href, text: plain.link.text }) : null;
            const more = (EXTRA[it.key] || (() => []))(it, primary);
            return h('li', { className: 'card gstep ' + STATE_CLASS[state], id: (part.key === 'live' ? 'live-' : 'control-') + it.key,
                             'data-key': it.key, 'data-state': state, 'data-testid': 'setup-item', 'aria-current': primary ? 'step' : null },
                h('span', { className: 'num', 'aria-hidden': 'true' }, it.done ? S.icon('check') : String(it.n)),
                h('div', {},
                    h('div', { className: 'top' }, h('h3', { text: plain.title }),
                        badge ? h('span', { className: 'badge', text: badge }) : null),
                    h('p', { className: 'detail', 'data-testid': 'item-text', text: plain.text }),
                    mean ? h('p', { className: 'meanwhile', 'data-testid': 'item-meanwhile', text: mean }) : null,
                    link || more.length ? h('div', { className: 'item-do' }, link, ...more) : null,
                    msg ? h('p', { className: 'rs-msg ' + (msg.kind || ''), role: 'status', text: msg.text }) : null));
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

        function btn(testid, label, primary, onclick, extra) {
            return h('button', Object.assign({ type: 'button', className: 'btn btn-sm' + (primary ? ' btn-primary' : ''),
                                               'data-testid': testid, text: label, onclick }, extra || {}));
        }

        // ── each line's controls (the old run setup page's), by line ────────
        const EXTRA = {
            log: (it) => {
                // while remote control is locked (v9.0.1), the "Read ChemStation's log" switch (v9.1)
                if (st.cl.bridgeLocked) {
                    const lv = RS.logSwitchView(settings());
                    return [switchEl('log-switch', lv.on, lv.label, false, (ev) => {
                        const want = ev.target.checked;
                        ev.target.checked = !want;
                        post(ADMIN + '/chemstation/settings', { settings: { log_bridge: want } }, it.key,
                             want ? "Reading ChemStation's log: sent to " + NAME + "'s computer at its next check-in."
                                  : "Stopped reading ChemStation's log.");
                    })];
                }
                const v = RS.bridgeSwitchView(st.cl, settings());
                return [switchEl('bridge-switch', v.on, v.on ? 'On' : 'Off', v.disabled, v.disabled ? null : (ev) => {
                    const want = ev.target.checked;
                    ev.target.checked = !want;
                    post(ADMIN + '/chemstation/settings', { settings: { bridge_enabled: want } }, it.key, want ? 'On.' : 'Off.');
                })];
            },
            qc: (it, primary) => {
                const rows = view().lem_set ? RS.pairingRows(st.qc ? st.qc.pairing : []) : [];
                if (!rows.length) return [];
                const cols = (st.methods.result_columns || []).slice();
                return [
                    h('div', { className: 'tablewrap' }, h('table', { className: 'tbl rs-mini', 'data-testid': 'pairing' },
                        h('thead', {}, h('tr', {}, ...["LEM's test", 'Read from', 'LEM has', 'The hub has', ''].map(t => h('th', { scope: 'col', text: t })))),
                        h('tbody', {}, ...rows.map(r => h('tr', {},
                            h('td', { text: r.test }),
                            h('td', {}, h('select', { 'data-test': r.test, 'aria-label': 'Result column for ' + r.test },
                                ...(cols.includes(r.column) ? cols : [r.column].concat(cols)).map(c => h('option', { value: c, text: c, selected: c === r.column ? true : null })))),
                            h('td', { text: r.lem }), h('td', { text: r.hub }),
                            h('td', { className: r.state === 'matches' ? 'ok' : (r.state === 'differs' ? 'bad' : ''), text: r.text })))))),
                    btn('save-columns', 'Save columns', primary, () => saveColumns(it.key)),
                ];
            },
            tray: (it, primary) => {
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
                    btn('save-tray', 'Save tray and vials', primary, () => saveTray(it.key)),
                ];
            },
            name: (it, primary) => {
                const v = view();
                if (it.done || !v.cs_name) return [];
                const nv = RS.csNameView({ action: 'use-cs-name' }, { inst_name: v.cs_name }, settings(), NAME);
                if (!nv) return [];
                // no label: ChemStation's name breaks the sample-name rule, so it is renamed there, not used here
                if (!nv.label) return [h('p', { className: 'rs-d', 'data-testid': 'cs-name-text', text: nv.text })];
                return [btn('use-cs-name', nv.label, primary, () => post(ADMIN + '/chemstation/settings', { settings: { cs_inst_name: nv.name } },
                                                                          it.key, "Saved: the hub now sends '" + nv.name + "' to " + NAME + "'s computer."))];
            },
            week: (it, primary) => {
                const tv = RS.tickView(it, phase0());
                return [btn('tick-7', tv.label, primary && !it.done, () => tick(7, !it.done)), timelineDetails()];
            },
            tried: (it, primary) => {
                if (st.cl.fourSteps) return stepEls(it, primary);     // v9.4/v9.5: the four steps, from here
                const tv = RS.trialView(st.cl, Date.now(), phase0());
                const t9 = RS.tickView(it, phase0());
                const tries = RS.tryRows(st.cl.trial, Date.now());
                const anyTry = Object.keys(st.cl.trial.tries || {}).length > 0;
                return [
                    h('p', { className: 'rs-d', 'data-testid': 'trial-text', text: tv.text }),
                    anyTry ? h('ul', { className: 'rs-tries' }, ...tries.map(t => h('li', {}, h('b', { text: t.label }), h('span', { text: t.text })))) : null,
                    tv.open ? btn('end-trial', 'End the trial', false, endTrial)
                        : btn('start-trial', 'Start a 60-minute trial', primary, startTrial, { disabled: !tv.canStart ? true : null }),
                    tv.why ? h('span', { className: 'caption', 'data-testid': 'trial-why', text: tv.why }) : null,
                    h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'tick-9', text: t9.label,
                                  disabled: t9.disabled ? true : null, title: t9.why || null, onclick: () => tick(9, !it.done) }),
                    t9.why ? h('span', { className: 'caption', 'data-testid': 'tick9-why', text: t9.why }) : null,
                ].filter(Boolean);
            },
            on: (it) => {
                const cv = RS.controlView(st.cl, st.cl.controlEnabled, phase0());
                return [switchEl('control-switch', cv.on, cv.text, !cv.canChange, async (ev) => {
                    const want = ev.target.checked;
                    ev.target.checked = !want;
                    if (want) {
                        const a = await C.ask({ title: 'Turn on remote control for ' + NAME + '?', ok: 'Turn it on',
                            text: st.cl.fourSteps
                                ? 'The hub may start ' + NAME + "'s runs through the GC Hub macro in ChemStation, a block at a time: " +
                                  "each block ends with a QC, ChemStation stops after it, and the next block starts only when the hub's " +
                                  'QC check passes. Turning it off here, or Allow remote control off at the PC, starts nothing more.'
                                : 'The hub may start ' + NAME + "'s vials one at a time, only when its gate says go. Turning it off here, " +
                                  "or Allow remote control off at the PC, stops control at once." });
                        if (!a) return;
                    }
                    post(ADMIN + '/chemstation/settings', { control_enabled: want }, it.key, want ? 'Remote control is on.' : 'Remote control is off.');
                }), ...controlOpenEls(cv)];
            },
        };

        // v9.5.2: while the switch is locked, exactly what is still open, each line by its
        // title and part, linked (and its own action, where it has one); Alerts only as a
        // reminder, never a lock
        function controlOpenEls(cv) {
            const out = [];
            if (cv.open && cv.open.length) {
                out.push(h('p', { className: 'rs-d', text: 'Still to do:' }),
                    h('ul', { className: 'rs-open', 'data-testid': 'control-open' }, ...cv.open.map(o => {
                        const key = window.GCUi ? window.GCUi.setupKey(o.item) : null;
                        const plain = key ? RS.plainItem(key, { gc: NAME, view: view(), done: false, locked: !!st.cl.bridgeLocked,
                                                                fourSteps: st.cl.fourSteps }) : {};
                        const act = plain && plain.link ? h('a', { className: 'link', 'data-testid': 'control-open-action',
                            href: plain.link.edit ? '/instruments/' + enc(IID) + '?edit=1' : plain.link.href, text: plain.link.text }) : null;
                        return h('li', {}, h('a', { className: 'link', href: o.href, text: o.title }), ' (' + o.part + ')',
                                 act ? ' · ' : null, act);
                    })));
            }
            if (cv.reminder) {
                out.push(h('p', { className: 'rs-msg warn', 'data-testid': 'alerts-reminder' }, cv.reminder.text + ' ',
                    h('a', { className: 'link', href: cv.reminder.link.href, text: cv.reminder.link.text })));
            }
            return out;
        }

        // ── v9.4 (spec §27): the four phase-0 steps, sent to the GC's PC from here ──
        // v9.5.1 (Ryan: "step 5.1 stretches past the screen when it gets the sequence back"):
        // a one-line summary first; the table behind "Show the table", in a box of its own
        // (its own scrolling, the header and first column kept in view) that never widens the page
        function tableEl(t, summary, key) {
            const open = !!(st.openTables && st.openTables[key]);      // kept across re-renders
            const table = h('table', { className: 'tbl rs-mini', 'data-testid': 'step-table' },
                h('thead', {}, h('tr', {}, ...t.columns.map(c => h('th', { scope: 'col', text: c })))),
                h('tbody', {}, ...t.rows.map(r => h('tr', {}, ...r.map(v => h('td', { text: v }))))));
            return h('div', { className: 'rs-tableblock' },
                summary ? h('p', { className: 'rs-d', 'data-testid': 'step-summary', text: summary }) : null,
                h('details', { className: 'rs-tabledetails', 'data-testid': 'step-table-box', open: open || null,
                               ontoggle: (e) => { st.openTables = Object.assign({}, st.openTables, { [key]: e.target.open }); } },
                    h('summary', { text: RS.TABLE_DISCLOSURE + ' (' + t.rows.length + ' rows, ' + t.columns.length + ' columns)' }),
                    h('div', { className: 'rs-tablebox', tabindex: '0', role: 'region',
                               'aria-label': 'The table read back' }, table)));
        }

        function progressEls(x, prefix) {
            return [x.timing ? h('p', { className: 'rs-d', 'data-testid': prefix + '-timing', text: x.timing }) : null,
                    x.slow ? h('p', { className: 'rs-msg warn', 'data-testid': prefix + '-slow', role: 'status', text: x.slow }) : null];
        }

        function stepEls(it, primary) {
            const steps = RS.stepsView(view().steps, Date.now(), st.loadedAt);
            const next = steps.find(x => x.status !== 'done') || null;
            const rv = RS.restoreView(view().restore, Date.now(), st.loadedAt);
            const locked = !!st.cl.controlLocked;          // the macro isn't running: part 3 says why
            const out = [];
            for (const x of steps) {
                if (x.n === 2) out.push(h('p', { className: 'rs-d', 'data-testid': 'before-step-2', text: RS.BEFORE_STEP_2 }));
                out.push(h('div', { className: 'rs-step', 'data-testid': 'cs-step', 'data-step': String(x.n), 'data-status': x.status },
                    btn('step-' + x.n, x.n + '. ' + x.label, primary && next === x, () => runStep(x),
                        { disabled: x.canRun && rv.status !== 'sent' && !locked ? null : true }),
                    h('p', { className: 'rs-d', 'data-testid': 'step-text', text: x.text }),
                    ...progressEls(x, 'step'),
                    x.rows ? tableEl(x.rows, x.summary, 'step-' + x.n) : null));
            }
            const canReset = rv.status === 'refused' || rv.status === 'failed'
                || (steps[1] && steps[1].status === 'refused' && /hasn't been put back|Put the lab's table back/i.test(steps[1].text || ''));
            const restoreBtns = [
                btn('restore-table', "Put the lab's table back", false, restoreTable,
                    { disabled: locked || steps.some(x => x.status === 'sent') || rv.status === 'sent' ? true : null }),
            ];
            if (canReset) {
                restoreBtns.push(btn('clear-kept-table', 'Reset kept table', false, clearKeptTable,
                    { disabled: locked || steps.some(x => x.status === 'sent') || rv.status === 'sent' ? true : null }));
            }
            out.push(h('div', { className: 'rs-step', 'data-testid': 'cs-restore', 'data-status': rv.status },
                h('div', { className: 'row' }, ...restoreBtns),
                rv.text ? h('p', { className: 'rs-d', 'data-testid': 'restore-text', text: rv.text }) : null,
                ...progressEls(rv, 'restore')));
            return out;
        }

        async function runStep(x) {
            const body = { step: x.n };
            if (x.needsPerson) {
                const a = await C.ask({ title: (x.n === 3 ? 'Run the test table' : 'Run it again and abort it') + ' on ' + NAME + '?',
                    ok: x.n === 3 ? 'Run the test table' : 'Run it and abort it',
                    input: 'Who is at the GC?', inputRequired: true,
                    check: 'Someone is at ' + NAME + ' with vials 1 and 2 loaded (the Blank and the QC sample)',
                    text: x.n === 3 ? NAME + "'s computer types RunSequence: vial 1 then vial 2 run, and ChemStation should stop by itself " +
                                      'after vial 2, as it does after every block. This takes about 40 minutes.'
                                    : NAME + "'s computer types RunSequence again and, once the blank (vial 1) is injected, StopMethod: " +
                                      "ChemStation should stop and vial 2 never run. Then it puts the lab's table back." });
                if (!a) return;
                body.person = a.input;
                body.confirm = a.checked === true;
            } else if (x.n === 2) {
                const a = await C.ask({ title: 'Write the 2-line test table on ' + NAME + '?', ok: 'Write it', text: RS.BEFORE_STEP_2 });
                if (!a) return;
            }
            post(ADMIN + '/run-setup/step', body, 'tried', 'Sent to ' + NAME + "'s computer; the answer shows here.");
        }

        function restoreTable() {
            return post(ADMIN + '/run-setup/step', { step: 'restore' }, 'tried',
                        'Sent to ' + NAME + "'s computer: it puts the lab's table back and reads it back.");
        }

        async function clearKeptTable() {
            const a = await C.ask({
                title: 'Reset pending lab table restore on ' + NAME + '?',
                ok: 'Reset kept table',
                text: "ChemStation's current sequence table on " + NAME + " will be left as-is (the saved backup file stays in the agent's folder), and you'll be able to run Step 2 again.",
            });
            if (!a) return;
            return post(ADMIN + '/run-setup/step', { step: 'clear-kept' }, 'tried',
                        'Sent to ' + NAME + "'s computer: clearing the pending table restore.");
        }

        // ── v9.5 (spec §28): the GC Hub macro, first in part 3 ─────────────────
        function drawMacro() {
            const box = $('control-macro');
            if (!st.cl || !st.cl.fourSteps) { box.hidden = true; box.replaceChildren(); return; }
            box.hidden = false;
            if (busy(box)) return;                       // phase 0's settings being edited
            const allowed = settings().macro_install_allowed === true;
            const m = RS.macroView(view(), st.cl.controlLock, NAME, Date.now(), allowed);
            const ms = RS.macroSettingsView(settings());
            const msg = msgs.macro;
            const mode = h('select', { id: 'rs-macro_mode', 'aria-label': 'Where the macro runs commands' },
                ...RS.MACRO_MODES.map(o => h('option', { value: o.value, text: o.text, selected: o.value === ms.mode ? true : null })));
            const enc = h('select', { id: 'rs-macro_cmd_encoding', 'aria-label': "The command files' encoding" },
                ...RS.MACRO_ENCODINGS.map(o => h('option', { value: o.value, text: o.text, selected: o.value === ms.encoding ? true : null })));
            box.replaceChildren(
                h('p', { className: 'rs-macro-line', 'data-testid': 'macro-line', text: m.line }),
                m.why ? h('p', { className: 'rs-d', 'data-testid': 'macro-why', text: m.why }) : null,
                h('div', { className: 'item-do' },
                    btn('check-macro', m.checkLabel, m.state !== 'ok' && !m.canInstall, checkMacro, { disabled: m.canAsk ? null : true }),
                    btn('install-macro', m.installLabel, m.canInstall && m.state !== 'ok', installMacro,
                        { disabled: m.canInstall ? null : true,
                          title: m.canInstall ? null : (m.installWhy || 'Check first: it shows what installing changes.') }),
                    // stage-2 review: off until an admin allows it for this GC
                    switchEl('install-switch', allowed, 'Allow installing the GC Hub macro on ' + NAME, false, (ev) => {
                        const want = ev.target.checked;
                        ev.target.checked = !want;
                        post(ADMIN + '/chemstation/settings', { settings: { macro_install_allowed: want } }, 'macro',
                             want ? 'Installing is allowed on ' + NAME + '.' : 'Installing is off on ' + NAME + '.');
                    })),
                h('p', { className: 'caption', 'data-testid': 'install-switch-why', text: RS.INSTALL_SWITCH_TEXT(NAME) }),
                m.installWhy ? h('p', { className: 'rs-d', 'data-testid': 'install-why', text: m.installWhy }) : null,
                m.text ? h('p', { className: 'rs-d', 'data-testid': 'macro-text', text: m.text }) : null,
                m.lines.length ? h('ul', { className: 'rs-lines', 'data-testid': 'macro-lines' },
                    ...m.lines.map(x => h('li', { text: x }))) : null,
                m.restart ? h('p', { className: 'rs-msg ok', 'data-testid': 'macro-restart', role: 'status', text: m.restartText }) : null,
                h('details', { className: 'more', 'data-testid': 'macro-settings', 'data-key': 'macro-settings',
                               open: OPEN.has('macro-settings') ? true : null },
                    h('summary', { text: 'Phase 0 settings' + (ms.safe ? ' (the safe choices)' : '') }),
                    h('p', { className: 'caption', text: 'Phase 0 decides these at ' + NAME + '. Until it does, leave the safe choices.' }),
                    h('div', { className: 'rs-fields' },
                        h('label', { className: 'field wide' }, h('span', { text: 'Where the macro runs commands' }), mode),
                        h('label', { className: 'field wide' }, h('span', { text: "The command files' encoding" }), enc),
                        h('label', { className: 'field wide' },
                            h('input', { type: 'checkbox', id: 'rs-macro_cp_guard', checked: ms.guard ? true : null }),
                            h('span', { text: "Check first that no dialog holds ChemStation (a no-op in its own processor)" }))),
                    btn('save-macro-settings', 'Save phase 0 settings', false, saveMacroSettings)),
                msg ? h('p', { className: 'rs-msg ' + (msg.kind || ''), role: 'status', text: msg.text }) : null);
        }

        function checkMacro() {
            return post(ADMIN + '/run-setup/macro', { action: 'check' }, 'macro',
                        'Sent to ' + NAME + "'s computer: it checks what installing would change; its answer shows here.");
        }

        async function installMacro() {
            const a = await C.ask({ title: 'Install the GC Hub macro on ' + NAME + '?', ok: 'Install it',
                check: 'Someone is at ' + NAME + ' to say Yes on its screen',
                text: NAME + "'s computer asks the person there first (Yes or No, for 5 minutes), then makes the changes its " +
                      "check listed: a few lines at the end of ChemStation's start-up macro (user.mac, copied first) and " +
                      'the file gchub.mac beside it. Nothing runs until ChemStation is restarted once, when no run is going.' });
            if (!a) return;
            post(ADMIN + '/run-setup/macro', { action: 'install' }, 'macro',
                 'Sent to ' + NAME + "'s computer; its answer shows here.");
        }

        function saveMacroSettings() {
            const out = { macro_mode: $('rs-macro_mode').value, macro_cp_guard: $('rs-macro_cp_guard').checked,
                          macro_cmd_encoding: $('rs-macro_cmd_encoding').value };
            return post(ADMIN + '/chemstation/settings', { settings: out }, 'macro', 'Saved: sent to ' + NAME + "'s computer at its next check-in.");
        }

        // the timeline under "A week of runs watched": the last answer is drawn at once when
        // the line is redrawn open (OPEN), then asked again
        let timelineCache = null;
        function timelineBody(r) {
            const b = r.body;
            const events = Array.isArray(b) ? b : ((b && (b.events || b.timeline)) || []);
            if (r.status !== 200) return h('p', { className: 'rs-msg err', text: (b && b.error) || ('HTTP ' + r.status) });
            if (!events.length) return h('p', { className: 'caption', text: "No runs seen yet: the timeline fills as " + NAME + "'s computer reports ChemStation's states." });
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

        // ── changes (admin) ─────────────────────────────────────────────────
        function lineEl(key) {
            if (key === 'macro') return $('control-macro');
            return document.querySelector('[data-testid=setup-item][data-key="' + key + '"]');
        }

        async function post(path, body, key, okText) {
            msgs[key] = null;
            const r = await S.adminPost(path, body, { quiet: true });
            if (!r || r.status === 403) return false;
            if (r.status === 200) {
                msgs[key] = { text: okText || 'Saved.', kind: 'ok' };
                DIRTY.delete(key);
                await load(true);
                return true;
            }
            msgs[key] = { text: r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')), kind: 'err' };
            DIRTY.delete(key);
            if (st.cl) {
                const li = lineEl(key);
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

        function saveTray(key) {
            const out = {};
            try {
                for (const [k, label] of INT_FIELDS.concat(MORE_FIELDS)) out[k] = readInt(k, label);
            } catch (e) {
                msgs[key] = { text: e.message, kind: 'err' };
                DIRTY.delete(key);
                render();
                return null;
            }
            out.cal_name = $('rs-cal_name').value.trim() || null;
            out.cs_inst_name = $('rs-cs_inst_name').value.trim() || null;       // empty: the GC's display name
            out.default_method = $('rs-default_method').value || null;
            return post(ADMIN + '/chemstation/settings', { settings: out }, key, 'Saved.');
        }

        function saveColumns(key) {
            const cols = {};
            const li = lineEl(key);
            if (li) li.querySelectorAll('select[data-test]').forEach(sel => { cols[sel.dataset.test] = sel.value; });
            return post(ADMIN + '/chemstation/settings', { settings: { qc_columns: cols } }, key, 'Columns saved.');
        }

        function tick(item, done) {
            return post(ADMIN + '/run-setup/tick', { item, done }, item === 7 ? 'week' : 'tried',
                        done ? 'Ticked, with your name.' : 'Unticked.');
        }

        async function startTrial() {
            const a = await C.ask({ title: 'Start a 60-minute trial on ' + NAME + '?', typed: NAME, check: 'Someone is at the PC, with a blank vial on the tray',
                ok: 'Start the trial',
                text: 'For 60 minutes the hub may start blank-vial runs on ' + NAME + ', one at a time: try loading a method, one vial, ' +
                      'a pause before the next and an abort. The trial ends by itself; ending it is logged.' });
            if (a) post(ADMIN + '/run-setup/trial', { confirm: a.typed }, 'tried', 'The trial is open for 60 minutes.');
        }

        function endTrial() { return post(ADMIN + '/run-setup/trial', { end: true }, 'tried', 'The trial has ended.'); }

        // ── wiring ──────────────────────────────────────────────────────────
        for (const list of [$('live-list'), $('control-list'), $('control-macro')]) {
            // toggle does not bubble: listen while it passes down
            list.addEventListener('toggle', (ev) => {
                const d = ev.target;
                if (!d || !d.dataset || !d.dataset.key) return;
                if (d.open) OPEN.add(d.dataset.key); else OPEN.delete(d.dataset.key);
            }, true);
            list.addEventListener('input', (ev) => {
                const li = ev.target.closest('li[data-key], #control-macro');
                if (li && ev.isTrusted) DIRTY.add(li.dataset.key);
            });
        }
        $('control-fold').querySelector('summary').addEventListener('click', () => { foldTouched = true; });
        let reloadTimer = null;
        function reloadSoon() { clearTimeout(reloadTimer); reloadTimer = setTimeout(() => load(true), 500); }
        if (window.GCLiveAdapter) {
            window.GCLiveAdapter.subscribe((u) => { if (u.reset || (u.instruments || []).includes(IID)) reloadSoon(); });
        }
        // the 15 s redraw and the 60 s reload rest while the tab is hidden; showing it reloads
        // v9.5.1: a step's time so far moves on while the GC's PC works on it
        setInterval(() => {
            if (!st.loaded || document.hidden) return;
            const v = view();
            const busy = ((v.steps || []).some(s => s && s.state === 'accepted') || (v.restore && v.restore.state === 'accepted'));
            if (busy || Date.now() - (st.renderedAt || 0) >= 15000) { st.renderedAt = Date.now(); render(); }
        }, 5000);
        setInterval(() => { if (!document.hidden) load(true); }, 60000);
        document.addEventListener('visibilitychange', () => { if (!document.hidden) reloadSoon(); });
        $('rs-retry').addEventListener('click', () => load(false));
        load(false);
        return { state: st, render, reload: () => load(false) };
    }

    window.GCSetupLive = { mount };
})();
