/* run_page.js (v9 lane U): a GC's run page (spec §13, §16; layout C).

   Reads GET /api/instruments/<iid>/{sequences, qc, chemstation, run-setup}
   and /api/sequences/<active id>; every word comes from lane J's GCRunView
   and GCRunSetupLogic (their adapters are the only readers of field names).
   Every change is an admin POST through GCShell.adminPost (the page's one
   GCAdminUnlock); a refusal is shown where the person acted (the list's or
   the card's line), in GCRunView.refusalText's words. Live: an update whose
   `instruments` names this GC, whose `kinds` names sequence or qc, or a
   reset, reloads in the background; times re-render every 15 s and a full
   reload runs every 60 s as a safety net. Every string is set with
   textContent. window.GCRunPage = {state, render, reload} for the smoke test. */
(function () {
    'use strict';
    const S = window.GCShell;
    const U = window.GCUi;
    const SL = window.GCSequenceLogic;
    const RV = window.GCRunView;
    const RS = window.GCRunSetupLogic;
    const C = window.GCConfirm;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const MAIN = $('main');
    const IID = MAIN.dataset.instrument;
    const BASE = '/api/instruments/' + enc(IID);
    const ADMIN = '/api/admin/instruments/' + enc(IID);
    // v9.2 (spec §25): run setup is part 2 (and 3) of the GC's setup page
    const SETUP_BASE = '/setup?instrument=' + enc(IID);
    const SETUP_HREF = SETUP_BASE + '#live';
    let ROW = null;                 // this GC's /api/instruments row (its setup summary, agent)
    let NAME = MAIN.dataset.name || IID;

    const st = { seqs: null, view: null, draftId: null, qc: null, cs: null, setup: null, setupBody: null, drift: null, loaded: false, problem: null };
    let qcCount = 3;
    let hlVial = null;
    let hlRun = null;
    let listScrolled = false;
    let pendingList = false;
    let recentAdded = false;
    let dragId = null;
    const selectedSkipIds = new Set();

    const now = () => Date.now() + (st.view ? st.view.skewMs : 0);
    const seqState = () => (st.view && st.view.sequence ? st.view.sequence.state : null);
    const qcOnly = () => !!(st.qc && st.qc.qcOnly);
    const pcSeq = () => RV.hasPcSequence(st.cs, Date.now());
    const pcRunKind = () => RV.pcRunKind(st.cs, Date.now());
    const activeCsRun = () => RV.activeChemstationRun(st.cs, Date.now());
    function activeCsText(nowMs) {
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        if (!ar) return null;
        return RV.pcRunText(st.cs, nowMs) || RV.runStatusText(st.cs, nowMs, vialName);
    }
    function settings() {
        return Object.assign({}, SL.SETTINGS_DEFAULTS, (st.setup && st.setup.settings) || {}, (st.view && st.view.rack) || {});
    }
    function cycle() { return st.view ? RV.cycleFromEta(st.view.eta, st.view.runs, now()) : SL.DEFAULT_CYCLE_MIN; }

    // ── load ────────────────────────────────────────────────────────────────
    // Everything is read into locals and put in `st` at once, so a render while a
    // load waits (the 15 s tick, onInstruments) draws the last whole answer; an
    // older load's answer that comes after a newer one is dropped (loadSeq).
    let loadSeq = 0;
    async function load(background) {
        const bg = background === true;
        const mine = ++loadSeq;
        try {
            const [seqs, qc, cs, setup, drift] = await Promise.all([
                S.getJSON(BASE + '/sequences', bg), S.getJSON(BASE + '/qc', bg),
                S.getJSON(BASE + '/chemstation', bg), S.getJSON(BASE + '/run-setup', bg),
                S.getJSON(BASE + '/drift', bg).catch(() => ({ status: 0, body: null }))]);
            if (mine !== loadSeq) return;
            const readAt = Date.now();
            if (seqs.status !== 200 || !seqs.body) {
                st.problem = (seqs.body && seqs.body.error) || ('The hub answered HTTP ' + seqs.status + '.');
                if (st.loaded) render(); else showProblem(st.problem);
                return;
            }
            const next = {
                seqs: seqs.body, draftId: Number.isInteger(seqs.body.draft_id) ? seqs.body.draft_id : null,
                qc: qc.status === 200 ? RV.fromQcView(qc.body) : null,
                cs: cs.status === 200 ? RV.fromChemstation(cs.body, readAt) : null,
                setup: setup.status === 200 ? RS.fromChecklist(setup.body, readAt) : null,
                setupBody: setup.status === 200 ? setup.body : null,
                drift: drift && drift.status === 200 ? drift.body : st.drift,
                view: null, problem: null,
            };
            const active = Number.isInteger(seqs.body.active_id) ? seqs.body.active_id : null;
            if (active !== null) {
                const v = await S.getJSON('/api/sequences/' + active, bg);
                if (mine !== loadSeq) return;
                if (v.status === 200) next.view = RV.fromSequenceView(v.body, Date.now());
                else {
                    // keep the last view of this sequence rather than an empty page
                    next.view = st.view && st.view.sequence && st.view.sequence.id === active ? st.view : null;
                    next.problem = (v.body && v.body.error) || ('The hub answered HTTP ' + v.status + '.');
                }
            }
            Object.assign(st, next);
            if (st.view && st.view.instrumentName) NAME = st.view.instrumentName;
            st.loaded = true;
            render();
        } catch (e) {
            if (mine !== loadSeq) return;
            st.problem = "The hub can't be reached (" + ((e && e.message) || 'no answer') + '). What you see may be out of date.';
            if (st.loaded) render(); else showProblem(st.problem);
        }
    }

    function showProblem(text) {
        const g = $('gate-note');
        g.hidden = false;
        g.dataset.tone = 'bad';
        $('gate-glyph').className = 'glyph error';
        $('gate-text').textContent = text;
        $('gate-way').replaceChildren(h('button', { type: 'button', className: 'btn btn-sm', text: 'Try again', onclick: () => load(false) }));
    }

    // ── render ──────────────────────────────────────────────────────────────
    // the top bar's Setup link: the GC's one setup summary (GCUi.setupSummary), to part 2
    function renderSetupLink() {
        const link = $('setup-link');
        if (!ROW) { link.textContent = 'Setup'; return; }
        const sm = U.setupSummary({ id: IID, name: NAME, setup: ROW.setup, runSetup: st.setupBody || ROW.run_setup, agent: ROW.agent });
        link.textContent = 'Setup · ' + sm.line;
        link.title = sm.long;
    }

    function render() {
        document.title = NAME + ' · Run · GC Hub';
        $('run-gc').textContent = NAME;
        $('crumb-inst').textContent = NAME;
        $('qc-title').textContent = 'Get ' + NAME + ' back to green';
        renderSetupLink();
        renderBar();
        renderNotes();
        renderBanner();
        renderCsAlert();
        renderIdle();
        renderGrid();
        renderQcCard();
        renderBefore();
        renderDrift();
        if (!recentAdded) { S.addRecent({ href: location.pathname, label: NAME + ' · Run' }); recentAdded = true; }
    }

    // the top bar: the sequence's state, QC only, the run injecting, the latest QC (mockups)
    function renderBar() {
        renderStage();
        const nowMs = Date.now();
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        const pill = RV.statePill(st.view, { qcOnly: qcOnly(), pcSequence: pcSeq(), pcRun: pcRunKind(), csRunning: !!ar });
        const sp = $('state-pill');
        sp.textContent = pill.text;
        sp.className = 'pill' + (pill.tone ? ' ' + pill.tone : '');
        $('qc-only-pill').hidden = !qcOnly();
        const rp = RV.runningPill(st.view ? st.view.runs : [], st.cs, nowMs);
        $('running-pill').hidden = !rp;
        $('running-pill').textContent = rp || '';
        const qp = st.view && !qcOnly() ? RV.qcPill(st.view.runs) : null;
        $('qc-pill').hidden = !qp;
        $('qc-pill').textContent = qp ? qp.text : '';
        $('qc-pill').className = 'pill' + (qp ? ' ' + qp.tone : '');
        const eta = st.view ? RV.etaText(st.view, now(), { qcOnly: qcOnly() })
            : (ar ? (() => {
                const ce = RV.csTimelineEta(st.cs, nowMs, cycle());
                if (ce && ce.hasTable) {
                    return {
                        big: ce.finishAtMs !== null ? 'done ~' + SL.whenText(ce.finishAtMs, nowMs) : (ar.stage || 'Running at GC'),
                        small: (ce.done + ce.running) + ' of ' + ce.total + ' runs · ' + ce.left + ' left',
                    };
                }
                const obs = RV.csObservedRuns(st.cs, nowMs);
                const done = obs.filter(x => x.state === 'ended').length;
                const parts = [];
                if (done > 0) parts.push(done + ' done');
                parts.push(ar.kind === 'sequence' ? 'sequence at ChemStation' : 'run at ChemStation');
                return { big: ar.stage || 'Running at GC', small: parts.join(' · ') };
            })() : { big: '', small: '' });
        $('eta-big').textContent = eta.big;
        $('eta-small').textContent = eta.small;
        renderActions();
    }

    function renderActions() {
        const s = seqState();
        const out = [];
        if (st.view && (s === 'running' || s === 'starting')) {
            out.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'pause', text: 'Pause after this run', onclick: pause }));
        }
        if (st.view && s === 'paused') {
            out.push(h('button', { type: 'button', className: 'btn btn-primary btn-sm', 'data-testid': 'resume', text: 'Resume', onclick: resume }));
        }
        // v10.5.0: send the table only / re-send it and continue (only when the hub offers them)
        if (st.view && RV.isActive(s)) {
            for (const b of RV.tableButtons(st.view)) {
                out.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': b.testid, text: b.label,
                                       disabled: b.disabled, title: b.title, onclick: () => tableAction(b) }));
            }
        }
        if (st.view && RV.isActive(s)) {
            out.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'cancel', text: 'Cancel…', onclick: cancelSeq }));
            const when = RV.abortable(st.view.runs);           // v9.4: between a block's runs too
            const can = !!when && !!(st.cs && st.cs.abortSupported);
            out.push(h('button', { type: 'button', className: 'btn btn-sm btn-danger', 'data-testid': 'abort', text: 'Abort…', disabled: !can,
                                   title: !when ? 'Nothing is injecting.' : !can ? "Abort waits for the supervised test at the GC's computer."
                                       : when === 'running' ? 'Stop the run injecting now'
                                       : "Stop ChemStation's block now, between its runs", onclick: abortRun }));
        }
        if (!qcOnly()) {
            out.push(h('button', { type: 'button', className: 'btn btn-ghost btn-sm', 'data-testid': 'start-qc-only', text: 'QC only…', onclick: startQcOnly }));
        }
        $('run-actions').replaceChildren(...out);
    }

    function wayOut(action) {
        if (action === 'setup') {
            const gate = st.view && st.view.gate;
            const item = gate && Number.isInteger(gate.item) ? gate.item : null;
            const view = st.setupBody && st.setupBody.view;
            return [h('a', { className: 'btn btn-sm', href: SETUP_BASE + U.setupAnchor(item, view), text: 'Open setup' })];
        }
        if (action === 'resume') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'Resume', onclick: resume })];
        if (action === 'resolve') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'Show the run', onclick: showGateRun })];
        if (action === 'qc-only') return [h('button', { type: 'button', className: 'btn btn-sm', text: 'What to do', onclick: () => $('qc-card').scrollIntoView({ block: 'start' }) })];
        return [];
    }

    function renderNotes() {
        const lease = st.view ? st.view.lease : null;
        $('lease-note').hidden = !lease;
        $('lease-text').textContent = lease ? RV.leaseText(lease, st.view.runs, NAME) : '';
        const alsBox = $('als-note');
        if (alsBox) {
            const aw = RV.alsWarning(st.cs, settings());
            alsBox.hidden = !aw;
            if (aw) $('als-text').textContent = aw.text;
        }
        const note = $('gate-note');
        if (st.problem) { showProblem(st.problem); return; }          // the hub's answer failed: say so first
        if (!st.view || !st.view.gate) { note.hidden = true; return; }
        // a paused sequence shows who paused it and why, with Resume, whatever else holds
        const gate = seqState() === 'paused' ? { decision: 'hold', reason: 'paused' } : st.view.gate;
        // v10.3: when #cs-alert already owns a refused/failed/unknown load error with
        // Retry & resume (or an active-run notice), suppress the redundant generic #gate-note above it
        const nowMs = Date.now();
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        const csAlert = RV.chemstationAlert(st.view, { gcName: NAME, csRunning: !!ar, csRunText: activeCsText(nowMs) });
        const pr = st.view.sequence && st.view.sequence.pause_reason;
        if (csAlert && (gate.reason === 'needs-a-person' || (gate.reason === 'paused' && ['refused', 'failed', 'unknown'].includes(pr)))) {
            note.hidden = true;
            return;
        }
        const s = RV.gateSentence(gate, { gcName: NAME, runs: st.view.runs, sequence: st.view.sequence, nowMs: now(),
                                          pcSequence: pcSeq(), pcRun: pcRunKind(), csRunning: !!ar });
        note.hidden = !s.text;
        note.dataset.tone = s.tone === 'info' ? '' : s.tone;
        $('gate-glyph').className = 'glyph ' + (s.tone === 'bad' ? 'error' : (s.tone === 'warn' ? 'held' : 'working'));
        $('gate-text').textContent = s.text;
        $('gate-way').replaceChildren(...wayOut(s.action));
    }

    function showGateRun() {
        const v = st.view;
        const id = v && v.gate && v.gate.run_id !== null && v.gate.run_id !== undefined ? v.gate.run_id
            : ((v && v.runs.find(r => RV.NEEDS_PERSON.includes(r.state) && !r.resolution)) || {}).id;
        const row = id === undefined ? null : $('run-rows').querySelector('tr[data-run="' + id + '"]');
        if (!row) return;
        row.scrollIntoView({ block: 'center' });
        const b = row.querySelector('button[data-action]:not([disabled])');
        if (b) b.focus();
    }

    function renderBanner() {
        const b = RV.bannerView(st.qc, { gcName: NAME });
        $('qc-banner').hidden = !b;
        if (!b) return;
        $('qcb-title').textContent = b.title;
        $('qcb-text').textContent = b.body;
        $('qcb-cuts').hidden = !b.cuts.length;
        $('qcb-head').textContent = b.cutsHead;
        $('qcb-rows').replaceChildren(...b.cuts.map(c => h('tr', { className: c.ok ? null : 'out' },
            h('td', { text: c.test }), h('td', { text: c.value }), h('td', { text: c.limits }))));
    }

    function renderCsAlert() {
        const box = $('cs-alert');
        if (!box) return;
        const nowMs = Date.now();
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        const a = RV.chemstationAlert(st.view, { gcName: NAME, csRunning: !!ar, csRunText: activeCsText(nowMs) });
        box.hidden = !a;
        if (!a) return;
        box.dataset.kind = a.kind;
        $('csa-title').textContent = a.title;
        $('csa-summary').textContent = a.summary;
        $('csa-steps').replaceChildren(...a.steps.map(s => h('li', { text: s })));
        const det = $('csa-detail');
        det.hidden = !a.detail;
        det.textContent = a.detail ? 'Reported by ' + NAME + ': ' + a.detail : '';
        const btns = [];
        if (a.canRetry !== false) {
            btns.push(h('button', { type: 'button', className: 'btn btn-primary btn-sm', 'data-testid': 'cs-alert-retry',
                                    text: a.actionLabel, onclick: () => retryFromAlert(a) }));
        }
        btns.push(h('button', { type: 'button', className: 'btn btn-sm', 'data-testid': 'cs-alert-show',
                                text: 'Show the run', onclick: showGateRun }));
        $('csa-actions').replaceChildren(...btns);
    }

    async function retryFromAlert(a) {
        barMsg('');
        const r = await S.adminPost(seqPath() + '/runs/' + a.runId + '/resolve', { action: 'retry' }, { quiet: true });
        if (!r || r.status === 403) return;
        if (r.status !== 200) {
            barMsg(r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')), true);
            return;
        }
        if (a.needsResume) {
            const r2 = await S.adminPost(seqPath() + '/resume', {}, { quiet: true });
            if (r2 && r2.status !== 200 && r2.status !== 403) {
                barMsg(r2.status === 409 ? RV.refusalText(r2.body) : ((r2.body && r2.body.error) || ('The hub answered HTTP ' + r2.status + '.')), true);
                await load(true);
                return;
            }
            S.toast('Retrying and resuming sequence.');
        } else {
            S.toast('Sent back to the front of the queue.');
        }
        await load(true);
    }

    function renderIdle() {
        const idle = !st.view;
        $('run-idle').hidden = !idle;
        if (!idle) return;
        const nowMs = Date.now();
        const gs = RV.gcStateText(st.cs, nowMs, st.setup ? st.setup.settings : null, st.setup ? st.setup.bridgeLocked : null, vialName);
        $('idle-glyph').className = 'glyph ' + ({ error: 'error', held: 'held', final: 'final' }[gs.tone] || 'never');
        $('idle-text').textContent = gs.text;
        const draft = st.draftId !== null;
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        $('idle-title').textContent = ar
            ? (ar.pc === 'sequence' ? 'Sequence running at ChemStation'
               : ar.pc === 'run' ? 'Run in progress at ChemStation' : 'ChemStation is running')
            : (draft ? 'A draft is waiting' : 'No sequence running');
        const acts = [h('button', { type: 'button', className: 'btn btn-primary', 'data-testid': 'new-sequence',
                                    text: draft ? 'Open the draft' : 'New sequence', onclick: openBuilder })];
        if (draft) acts.push(h('button', { type: 'button', className: 'btn btn-ghost btn-danger', 'data-testid': 'discard-draft', text: 'Discard the draft', onclick: discardDraft }));
        if (st.setup && !st.setup.controlEnabled) {
            acts.push(h('span', { className: 'caption' }, 'Remote control is off for ' + NAME + ': build a sequence now, and ',
                h('a', { className: 'link', href: SETUP_BASE + '#control', text: 'finish its setup' }), ' to start it.'));
        }
        $('idle-actions').replaceChildren(...acts);
        const past = ((st.seqs && st.seqs.sequences) || []).filter(q => q.state === 'finished' || q.state === 'cancelled').slice(0, 5);
        $('idle-history').replaceChildren(...past.map(q => h('li', { text: 'Sequence ' + q.id + ' · ' + q.state +
            (q.ended_at ? ' ' + SL.whenText(Date.parse(q.ended_at), now()) : '') + (q.created_by ? ' · built by ' + U.actorName(q.created_by) : '') })));
    }

    function renderGrid() {
        const v = st.view;
        const csOnly = !v && !!activeCsRun();
        const show = !!v || csOnly;
        $('run-grid').hidden = !show && !qcOnly();
        $('run-grid').classList.toggle('solo', !show);
        $('run-left').hidden = !show;
        $('run-tl').hidden = !show;
        $('run-list').hidden = !show;
        if (!show) return;
        renderTray();
        renderTimeline();
        renderList();
    }

    // v9.6: the round tray, like ChemStation's (GCTray, shared with the Instruments cards and
    // the GC page): it turns the vial injecting to the injector mark
    let trayView = null;
    let trayCurrent = null;
    // v10.1.1 / v10.2: is this GC's computer reporting now? Both /chemstation's live flag
    // and the shell's /api/live agent feed (90 s rule, refreshed every 3 s) must agree,
    // so an open Run page learns within ~90 s without waiting for its 60 s reload.
    let lastLive = null;
    function csLive(nowMs) {
        if (!st.cs || st.cs.live === false) return false;
        const G = window.GCLive;
        if (G && typeof G.agents === 'function') {
            const a = G.agents().find(x => x.instrument_id === IID);
            if (a) return G.agentLive(a, nowMs);
        }
        if (typeof st.cs.ageS === 'number' && typeof st.cs.readAt === 'number'
            && st.cs.ageS + Math.max(0, (nowMs - st.cs.readAt) / 1000) > 90) return false;
        return true;
    }
    // the run status (v10.0.0's agent: its stage, RT, the run's likely length) on the vial
    // injecting: the words are GCRunView's (the status line in this card, renderStage); the
    // ring, the bar and the middle's timer come from GCTrayLogic.runProgress
    function stageNow() {
        // v10.1.1 / v10.3.2 / v10.4.1: no ring or ticking timer from a GC PC that has stopped
        // reporting; draw the middle progress circle through every portion of an active run
        const nowMs = Date.now();
        if (!csLive(nowMs)) return null;
        const p = window.GCTrayLogic.runProgress(st.cs, nowMs);
        if (!p) return null;
        if (trayCurrent === null && p.fraction === null) return null;
        if (trayCurrent !== null && p.vial !== null && p.vial !== trayCurrent) return null;
        const text = RV.pcRunText(st.cs, nowMs) || RV.runStatusText(st.cs, nowMs, vialName);
        return Object.assign(p, { text });
    }
    function renderTray() {
        const s = settings();
        const nowMs = Date.now();
        if (!trayView) trayView = window.GCTray.create($('tray'), { label: NAME + "'s tray, vial by vial" });
        const cv = window.GCTray.cellsFromView(st.view, s, { nowMs: now(), qcOnly: qcOnly() });
        const hubInFlight = !!(st.view && RV.inFlight(st.view.runs));
        const ov = window.GCTrayLogic.overlayChemstationTray(cv.cells, cv.current, {
            rack: s, cs: st.cs, agentLive: csLive(nowMs), nowMs, hubInFlight,
        });
        trayCurrent = ov.current;
        trayView.draw({ size: s.tray_size, cells: ov.cells, current: ov.current, stage: ov.active ? ov.stage : stageNow() });
        trayView.highlight(hlVial);
        const loaded = ov.cells.filter(c => c.state !== 'empty').length;
        $('rack-cap').textContent = !st.view && ov.active
            ? 'Tray · ' + s.tray_size + ' vials · ' + (loaded ? loaded + ' seen at GC' : 'running at GC')
            : 'Tray · ' + s.tray_size + ' vials · ' + loaded + ' loaded';
        if (!$('legend').childElementCount) {
            $('legend').replaceChildren(...RV.LEGEND.map(l => h('li', {},
                window.GCTray.swatch(l.state, l.kind), h('span', { text: l.label }))));
        }
        $('rack-note').textContent = 'Blank, QC and CAL use ' + NAME + "'s saved vials (" + s.blank_vial + ', ' + s.qc_vial + ', ' +
            s.cal_vial + '). The tray turns the vial injecting to the injector mark. Point at a run to find its vial.';
    }

    // v9.6: the timeline reads at a glance (GCRunView.timelineLayout): each run as wide as
    // its minutes (at least 44 px), the track scrolling inside its card with the run in
    // flight kept in view (unless the person scrolled it in the last minute), "now" and the
    // next QC marked; finished, running, queued and held in the round tray's colours
    const TL_LEGEND = [['done', 'Done'], ['running', 'Running'], ['waiting', 'Queued'], ['held', 'Held'], ['qc', 'QC']];
    let tlScrolledAt = 0;
    let tlTabRun = null;
    let tlAuto = false;
    function renderTimeline() {
        const v = st.view;
        const nowMs = Date.now();
        const csOnly = !v;
        const expMin = st.cs && st.cs.block && typeof st.cs.block.expected_run_min === 'number' && st.cs.block.expected_run_min > 0
            ? st.cs.block.expected_run_min : null;
        const cyc = v ? cycle() : (expMin || SL.DEFAULT_CYCLE_MIN);
        // held (paused, needs a person, the hub's hold): its waiting runs read as held; QC only
        // marks its waiting samples itself (qc-only-wait)
        const held = v ? RV.onHold(v, { qcOnly: false }) : false;
        let blocks = v
            ? RV.timelineBlocks(v.runs, { nowMs: now(), cycleMin: cyc, qcOnly: qcOnly(),
                                          onHold: !!(v.eta && v.eta.on_hold), lease: v.lease })
            : RV.csTimelineBlocks(st.cs, nowMs, { cycleMin: cyc });
        if (v && !blocks.some(b => b.state === 'running') && activeCsRun()) {
            const liveBlk = RV.csLiveBlock(st.cs, nowMs, cyc);
            if (liveBlk) blocks = blocks.concat([liveBlk]);
        }
        tlBlocks = blocks;
        // the keyboard: the runs are one tab stop (the focused one, else the run in flight, else the
        // first); a redraw puts the focus back on the same run
        const had = document.activeElement && document.activeElement.closest ? document.activeElement.closest('#timeline .tl-blk') : null;
        const focusRun = had ? +had.dataset.run : null;
        if (focusRun !== null) tlTabRun = focusRun;
        if (!blocks.some(b => b.id === tlTabRun)) {
            const cur = blocks.find(b => b.state === 'running');
            tlTabRun = cur ? cur.id : (blocks.length ? blocks[0].id : null);
        }
        const refNow = v ? now() : nowMs;
        const L = RV.timelineLayout(blocks, { nowMs: refNow, cycleMin: cyc, pxPerMin: 7.4, minPx: 136, gapPx: 6 });
        $('tl-canvas').style.width = L.width + 'px';
        $('timeline').replaceChildren(...blocks.map(b => {
            const at = L.items[b.id];
            const state = held && b.state === 'waiting' ? 'held' : b.state;
            const meta = window.GCTrayLogic.timelineBlockMeta(b, cyc);
            return h('li', {
                className: 'tl-blk' + (b.kind === 'qc' ? ' k-qc' : '') + (hlRun === b.id ? ' hl' : ''), 'data-run': b.id, 'data-state': state,
                'data-vial': b.vial, 'data-leased': b.leased ? 'true' : null, title: b.title, 'aria-label': b.title,
                tabindex: b.id === tlTabRun ? '0' : '-1',
                style: 'left:' + at.x + 'px;width:' + at.w + 'px' + (state === 'running' ? ';--p:' + runFill(b) : '') },
                h('span', { className: 'tl-id', text: b.text }),
                meta ? h('span', { className: 'tl-meta', text: meta }) : null);
        }));
        $('tl-axis').replaceChildren(...L.ticks.filter(tk => L.now === null || Math.abs(tk.x - L.now) > 40)
            .map(tk => h('span', { className: 'tl-tick', style: 'left:' + tk.x + 'px', text: tk.text })));
        $('tl-flags').replaceChildren(...(L.nextQc ? [h('span', { className: 'tl-flag', 'data-testid': 'timeline-next-qc',
            style: 'left:' + L.nextQc.x + 'px', text: L.nextQc.text })] : []));
        $('tl-now').hidden = L.now === null;
        if (L.now !== null) $('tl-now').style.left = L.now + 'px';
        if (!$('tl-legend').childElementCount) {
            $('tl-legend').replaceChildren(...TL_LEGEND.map(([state, label]) => h('li', {},
                h('span', { className: 'tl-sw' + (state === 'qc' ? ' k-qc' : ''), 'data-state': state === 'qc' ? 'waiting' : state,
                            'aria-hidden': 'true' }), h('span', { text: label }))));
        }
        $('tl-caption').textContent = csOnly ? RV.csTimelineCaption(blocks, st.cs, nowMs, cyc) : RV.timelineCaption(blocks, v.eta, now());
        if (focusRun !== null) {
            const li = $('timeline').querySelector('[data-run="' + focusRun + '"]');
            if (li) li.focus({ preventScroll: true });
        }
        // keep the run in flight (else now, else the next run) in view, a third of the way in
        const sc = $('tl-scroll');
        if (Date.now() - tlScrolledAt > 60000 && sc.clientWidth) {
            const want = Math.max(0, Math.min(L.focusX - sc.clientWidth / 3, L.width - sc.clientWidth));
            if (Math.abs(sc.scrollLeft - want) > 2) { tlAuto = true; sc.scrollLeft = want; }
        }
    }
    // how far the run in flight has gone: the run status's "of about N min" when ChemStation
    // says it, else its time since it started against the expected cycle
    function runFill(b) {
        const sv = stageNow();
        let f = sv && sv.fraction !== null ? sv.fraction : null;
        if (f === null && typeof b.start === 'number' && typeof b.end === 'number' && b.end > b.start) {
            f = (now() - b.start) / (b.end - b.start);
        }
        return Math.round(Math.max(0, Math.min(1, f || 0)) * 100) + '%';
    }
    let tlBlocks = [];
    function tickStage() {
        const nowMs = Date.now();
        const curLive = csLive(nowMs);
        if (lastLive !== curLive) {
            lastLive = curLive;
            if (st.view || RV.activeChemstationRun(st.cs, nowMs)) renderStage();
        }
        if (!st.view) {
            if (RV.activeChemstationRun(st.cs, nowMs)) {
                renderIdle();
                renderStage();
            } else {
                return;
            }
        }
        if (trayView) {
            trayView.setStage(stageNow());
        }
        const b = tlBlocks.find(x => x.state === 'running');
        const li = b ? $('timeline').querySelector('[data-run="' + b.id + '"]') : null;
        if (li) li.style.setProperty('--p', runFill(b));
    }
    function tlTip(li) {
        const tip = $('tl-tip');
        if (!li) { tip.hidden = true; return; }
        tip.textContent = li.getAttribute('title');
        tip.hidden = false;
        const card = $('run-tl').getBoundingClientRect();
        const r = li.getBoundingClientRect();
        const w = tip.offsetWidth;
        const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2 - card.left, card.width - w - 8));
        tip.style.left = Math.round(left) + 'px';
        tip.style.top = Math.round(r.bottom - card.top + 26) + 'px';
    }

    // a redraw waits only while a run is dragged or a text field in the list is being
    // edited; a focused button or checkbox (Remove, Skip, a grip) is redrawn and its focus kept
    function listBusy() {
        const a = document.activeElement;
        return dragId !== null || !!(a && $('run-rows').contains(a) && a.matches('input:not([type="checkbox"]), textarea, select'));
    }

    /** What has the keyboard in the list: {run, sel, index} or null. */
    function focusKey() {
        const a = document.activeElement;
        const tbody = $('run-rows');
        if (!a || !tbody.contains(a)) return null;
        const tr = a.closest('tr[data-run]');
        const sel = a.classList.contains('grip') ? '.grip' : (a.dataset.action ? '[data-action="' + a.dataset.action + '"]' : 'button');
        return { run: tr ? tr.dataset.run : null, sel, index: tr ? Array.prototype.indexOf.call(tbody.children, tr) : -1 };
    }

    /** Back to the same control of the same run; a run that is gone: the same control
        of the run now in its place (or the one before), else the list itself. */
    function restoreFocus(k) {
        const tbody = $('run-rows');
        const usable = (el) => el && !el.disabled ? el : null;
        const inRow = (tr) => tr ? (usable(tr.querySelector(k.sel)) || usable(tr.querySelector('button'))) : null;
        const same = k.run === null ? null : tbody.querySelector('tr[data-run="' + k.run + '"]');
        const el = (same && inRow(same)) || inRow(tbody.children[k.index]) || inRow(tbody.children[k.index - 1]);
        if (el) { el.focus({ preventScroll: true }); el.scrollIntoView({ block: 'nearest' }); return; }
        $('list-scroll').focus({ preventScroll: true });
    }

    // v10.5.0: the selection bar: Remove selected (n), Select all waiting, Clear
    const selCtx = () => ({ seqState: seqState(), lease: st.view ? st.view.lease : null, inTable: st.view ? st.view.in_table : [] });
    let selAnchor = null;              // the last run clicked, for a shift-click range
    function updateSkipButton() {
        const btn = $('skip-selected');
        if (!btn) return;
        const n = selectedSkipIds.size;
        const active = !!st.view && RV.isActive(seqState());
        btn.hidden = n === 0 || !active;
        if (n > 0) btn.textContent = RV.removeSelectedText(n);
        const all = $('select-waiting');
        if (all) {
            const ids = active ? RV.selectableIds(st.view.runs, selCtx()) : [];
            all.hidden = !ids.length || ids.every(id => selectedSkipIds.has(id));
        }
        const clear = $('select-clear');
        if (clear) clear.hidden = n === 0 || !active;
    }
    function syncChecks() {
        $('run-rows').querySelectorAll('input[data-skip-run]').forEach(cb => { cb.checked = selectedSkipIds.has(+cb.dataset.skipRun); });
        updateSkipButton();
    }
    function setSelection(ids) {
        selectedSkipIds.clear();
        for (const id of ids) selectedSkipIds.add(id);
        syncChecks();
    }
    function clickCheck(ev, r) {
        const on = ev.target.checked;
        if (ev.shiftKey && selAnchor !== null && selAnchor !== r.id) {
            setSelection(RV.selectRange(Array.from(selectedSkipIds), RV.selectableIds(st.view.runs, selCtx()), selAnchor, r.id, on));
        } else {
            if (on) selectedSkipIds.add(r.id); else selectedSkipIds.delete(r.id);
            updateSkipButton();
        }
        selAnchor = r.id;
    }

    function renderList() {
        const v = st.view;
        if (listBusy()) { pendingList = true; return; }
        pendingList = false;
        const keep = focusKey();
        if (!v) {
            selectedSkipIds.clear();
            updateSkipButton();
            if ($('reconcile-btn')) $('reconcile-btn').hidden = true;
            const nowMs = Date.now();
            const obs = RV.csObservedRuns(st.cs, nowMs);
            const ce = RV.csTimelineEta(st.cs, nowMs, cycle());
            const done = obs.filter(r => r.state === 'ended').length;
            const running = obs.filter(r => r.state === 'running').length;
            const waiting = obs.filter(r => r.state === 'waiting').length;
            $('list-cap').textContent = ce && ce.seqName ? 'ChemStation · ' + ce.seqName : 'ChemStation runs';
            $('list-count').textContent = ce && ce.hasTable
                ? (done + running) + ' of ' + obs.length + ' runs · ' + waiting + ' left'
                : done + ' done · ' + running + ' running';
            $('add-runs').hidden = true;
            const expMin = st.cs && st.cs.block && typeof st.cs.block.expected_run_min === 'number' && st.cs.block.expected_run_min > 0
                ? st.cs.block.expected_run_min : SL.DEFAULT_CYCLE_MIN;
            $('run-rows').replaceChildren(...obs.map(r => {
                let stText = 'done';
                let tone = '';
                if (r.state === 'running') {
                    const left = Math.round(expMin - Math.max(0, (nowMs - r.startMs) / 60000));
                    stText = left > 0 ? 'running · ~' + left + ' min left' : 'running · ending soon';
                    tone = 'run';
                } else if (r.state === 'waiting') {
                    stText = r.startMs ? 'starts ~' + RV.clock12(r.startMs) : 'waiting';
                } else if (r.state === 'failed') {
                    stText = r.endMs && !r.estimatedTime ? 'stopped ' + RV.clock12(r.endMs) : 'stopped';
                    tone = 'error';
                } else if (r.endMs && !r.estimatedTime) {
                    stText = 'done ' + RV.clock12(r.endMs);
                }
                const kindText = r.kind && r.kind !== 'gc' ? RV.kindLabel(r.kind) : 'GC';
                return h('tr', { 'data-run': r.id, 'data-vial': r.vial === null ? null : r.vial,
                                 'data-testid': 'run-row', className: r.state === 'running' ? 'now' : null },
                    h('td', {}),
                    h('td', { className: 'm', text: String(r.position) }),
                    h('td', { text: r.vial === null ? '—' : String(r.vial) }),
                    h('td', { className: 'name', text: r.name }),
                    h('td', { className: 'm', text: kindText }),
                    h('td', {}, h('span', { className: tone ? 'st-' + tone : null, text: stText })),
                    h('td', {}));
            }));
            if (keep) restoreFocus(keep);
            return;
        }
        $('list-cap').textContent = 'Run order';
        const s = seqState();
        const active = RV.isActive(s);
        const kept = RV.keepSelected(Array.from(selectedSkipIds), v.runs, selCtx());
        selectedSkipIds.clear();
        for (const id of kept) selectedSkipIds.add(id);
        updateSkipButton();
        const recBtn = $('reconcile-btn');
        if (recBtn) {
            const hasUnfinished = active && v.runs.some(r => r.state === 'waiting' || r.state === 'failed' || r.state === 'unknown');
            recBtn.hidden = !hasUnfinished;
        }
        const onHold = !!(v.eta && v.eta.on_hold);
        const starts = RV.plannedStarts(v.runs, { nowMs: now(), cycleMin: cycle(), onHold, qcOnly: qcOnly() });
        // a QC's result is late after the GC's verdict_minutes (cs_settings; 20 by default)
        const vm = Number.isFinite(+settings().verdict_minutes) && settings().verdict_minutes !== null ? +settings().verdict_minutes : 20;
        const ctx = { nowMs: now(), starts, cycleMin: cycle(), qcOnly: qcOnly(), gate: v.gate, lease: v.lease, verdictMinutes: vm };
        const actx = { seqState: s, gate: v.gate, lease: v.lease, inTable: v.in_table, nowMs: now(), verdictMinutes: vm };
        $('list-count').textContent = RV.progressText(v.runs);
        $('add-runs').hidden = !active;
        $('run-rows').replaceChildren(...v.runs.filter(r => r.state !== 'removed').map(r => runRow(r, ctx, actx)));
        if (keep) restoreFocus(keep);
        if (!listScrolled) {
            const cur = $('run-rows').querySelector('tr.now');
            const box = $('list-scroll');
            if (cur) box.scrollTop = Math.max(0, cur.offsetTop - box.clientHeight / 2);
            listScrolled = true;
        }
    }

    function runRow(r, ctx, actx) {
        const stt = RV.runStatus(r, ctx);
        const mv = RV.canMove(r, actx);
        const acts = RV.runActions(r, actx);
        const sel = RV.selectState(r, actx);
        const ctrl = sel ? h('span', { className: 'row-ctrl' },
            h('input', {
                type: 'checkbox', 'data-skip-run': r.id, 'data-testid': 'skip-check',
                checked: !sel.disabled && selectedSkipIds.has(r.id), disabled: sel.disabled, title: sel.why || null,
                'aria-label': 'Select run ' + r.position + ' (' + r.name + ') to remove (Shift selects a range)',
                onclick: (ev) => clickCheck(ev, r),
            }),
            h('button', { type: 'button', className: 'grip', 'data-move': r.id, draggable: mv.ok ? 'true' : null,
                          disabled: !mv.ok, 'aria-label': 'Move run ' + r.position + ' (arrow keys)',
                          title: mv.ok ? 'Drag, or use the arrow keys, to move it' : mv.why, text: '⋮⋮' })) : null;
        return h('tr', { 'data-run': r.id, 'data-vial': r.vial === null || r.vial === undefined ? null : r.vial,
                         'data-testid': 'run-row', className: RV.IN_FLIGHT.includes(r.state) ? 'now' : null },
            h('td', {}, ctrl),
            h('td', { className: 'm', text: String(r.position) }),
            h('td', { text: r.vial === null || r.vial === undefined ? '—' : String(r.vial) }),
            h('td', { className: 'name', text: r.name }),
            h('td', { className: 'm', text: RV.kindLabel(r.kind) }),
            h('td', {}, h('span', { className: stt.tone ? 'st-' + stt.tone : null, text: stt.text }),
                stt.marks.length ? h('span', { className: 'marks' }, ...stt.marks.map(m => h('span', { className: 'mark', 'data-testid': 'run-mark', text: m }))) : null),
            h('td', {}, h('span', { className: 'row-actions' }, ...acts.map(a => h('button', {
                type: 'button', className: 'btn btn-sm' + (a.action === 'remove' || a.action === 'treat-as-failed' ? ' btn-ghost' : ''),
                'data-action': a.action, 'data-run': r.id, text: a.label, disabled: a.disabled ? true : null, title: a.why || null,
                onclick: () => runAction(r, a) })))));
    }

    // ── QC only: the card and the samples before the failed QC ──────────────
    function renderQcCard() {
        const on = qcOnly();
        $('qc-card').hidden = !on;
        if (!on) return;
        const q = st.qc;
        const s = settings();
        const stages = RV.stagesView(q);
        const items = [];
        stages.forEach((g, i) => {
            items.push(h('li', { className: 'stg', 'data-state': g.state }, g.n + ' · ' + g.label,
                g.note ? h('span', { className: 'note', text: ' (' + g.note + ')' }) : null));
            if (i < stages.length - 1) items.push(h('li', { className: 'caption', 'aria-hidden': 'true', text: '→' }));
        });
        $('qc-stages').replaceChildren(...items);
        const cal = RV.calRowsView(q, { iid: IID, gcName: NAME, nowMs: now() });
        $('cal-rows').replaceChildren(...(cal.length ? cal.map(c => h('tr', { className: c.current ? 'current' : null },
            h('td', { text: c.label }), h('td', { text: c.time }), h('td', { text: c.peaks }),
            h('td', {}, c.href ? h('a', { className: 'link', href: c.href, text: 'Open' }) : null)))
            : [h('tr', {}, h('td', { colspan: 4, className: 'caption', text: 'No calibration run yet. It is optional.' }))]));
        $('cal-note').textContent = 'CAL is vial ' + s.cal_vial + (s.cal_name ? ' (' + s.cal_name + ')' : '') + ' · ~' + Math.round(cycle()) + ' min';
        $('qc-run-label').textContent = 'Run ' + (q.qcName || 'the QC');
        renderCount();
        const rows = RV.batchRowsView(q, { qcName: q.qcName, nowMs: now(), cycleMin: cycle(), focusTest: RV.focusTest(q) });
        $('batch-rows').replaceChildren(...(rows.length ? rows.map(r => h('tr', { className: r.tone === 'run' ? 'now' : null },
            h('td', { text: r.label }), h('td', { text: r.time }), h('td', { className: r.tone ? 'st-' + r.tone : null, text: r.result })))
            : [h('tr', {}, h('td', { colspan: 3, className: 'caption', text: 'No QC batch yet.' }))]));
        const calNow = q.calibration && q.calibration.saved_at ? ' the calibration saved at ' + SL.clock12(Date.parse(q.calibration.saved_at)) + ' and'
            : ' ' + NAME + "'s calibration and";
        $('batch-note').replaceChildren('Results use' + calNow + ' ' + NAME + "'s current correction factors (",
            h('a', { className: 'link', href: '/instruments/' + enc(IID) + '#corrections', text: 'change' }), ').');
        const end = RV.endView(q);
        $('end-text').textContent = end.text;
        $('end-resume').disabled = !end.ok;
        $('end-stay').disabled = !end.ok;
        const active = !!st.view && RV.isActive(seqState());
        for (const id of ['add-blank', 'add-test']) {
            $(id).disabled = !active;
            $(id).title = active ? 'It runs at the front, before the waiting runs.' : 'Run calibration or QC first: that starts a QC-only sequence.';
        }
    }

    function renderCount() {
        $('qc-count').textContent = String(qcCount);
        $('qc-minus').disabled = qcCount <= 1;
        $('qc-plus').disabled = qcCount >= 10;
        $('run-qc').textContent = 'Run ' + qcCount + ' QC' + (qcCount === 1 ? '' : 's');
    }

    function renderBefore() {
        const b = qcOnly() ? RV.beforeView(st.qc) : null;
        $('before-card').hidden = !b;
        if (!b) return;
        $('before-title').textContent = b.title;
        $('before-text').textContent = b.text;
        $('requeue-all').hidden = !b.count;
        $('requeue-all').textContent = b.count === 1 ? 'Put it back in the queue' : 'Put all ' + b.count + ' back in the queue';
        $('requeue-pick').hidden = b.count < 2;
    }

    function renderDrift() {
        const card = $('drift-card');
        const host = $('drift-charts');
        const DC = window.GCDriftChart;
        if (!card || !host || !DC || !st.drift) {
            if (card) card.hidden = true;
            return;
        }
        const qcs = Array.isArray(st.drift.qcs) ? st.drift.qcs : (Array.isArray(st.drift.qc) ? st.drift.qc : []);
        const blanks = Array.isArray(st.drift.blanks) ? st.drift.blanks : [];
        if (!qcs.length && !blanks.length) {
            card.hidden = true;
            return;
        }
        card.hidden = false;
        const meta = $('drift-meta');
        if (meta) meta.textContent = [qcs.length ? qcs.length + ' QC runs' : null, blanks.length ? blanks.length + ' blanks' : null].filter(Boolean).join(' · ');
        if (typeof DC.render === 'function') {
            DC.render(host, st.drift);
        }
    }

    // ── changes (admin) ─────────────────────────────────────────────────────
    function say(id) {
        return (text) => {
            const el = $(id);
            el.textContent = text;
            el.hidden = !text;
            el.classList.toggle('err', !!text);
        };
    }
    const listMsg = say('list-msg');
    const barMsg = say('bar-msg');
    const qcMsg = say('qc-msg');

    async function post(path, body, okText, where) {
        if (where) where('');
        const r = await S.adminPost(path, body || {}, { quiet: true });
        if (!r || r.status === 403) return null;
        if (r.status === 200) {
            if (okText) S.toast(okText);
            reloadSoon(0);
            return r.body || {};
        }
        const msg = r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'));
        if (where) where(msg); else S.toast(msg, 'err');
        return null;
    }

    // v9.5.2: a vial named for the status line: the hub's run in it ("the QC sample", never
    // its name), else nothing
    function vialName(v) {
        const runs = st.view ? st.view.runs : [];
        const r = runs.find(x => x.vial === v && (x.state === 'running' || x.state === 'starting'))
            || runs.find(x => x.vial === v);
        return r ? (r.kind === 'qc' ? 'the QC sample' : r.name) : null;
    }

    // ── v9.5.2: the start in stages, never a bare spinner; someone's table ────────
    const stageMsg = say('stage-msg');
    function renderStage() {
        const box = $('start-stage');
        if (!box) return;
        const v = st.view;
        const nowMs = Date.now();
        const kids = [];
        const aw = v && v.abort_words && v.abort_words.text;
        const sv = v ? RV.stageView(v.start_stage, nowMs, v.readAt) : null;   // the page's own clock, from readAt
        const ar = RV.activeChemstationRun(st.cs, nowMs);
        // Don't let an old refusal (step 0) hide live ChemStation progress when a run is going
        const starting = !!(sv && sv.step !== 5 && !(sv.step === 0 && ar));
        const hasRun = !!((v || ar) && st.cs && st.cs.block && typeof st.cs.block.stage === 'string' && st.cs.block.stage);
        const hasPc = !!((v || ar) && st.cs && st.cs.block && (st.cs.block.pc_run === 'sequence' || st.cs.block.pc_run === 'run'));
        const live = csLive(nowMs);
        lastLive = live;
        const notReporting = !aw && (starting || hasRun || hasPc) && !live ? NAME + "'s computer isn't reporting." : null;
        const pc = !notReporting && live && (v || ar) ? RV.pcRunText(st.cs, nowMs) : null;
        const rs = !notReporting && !pc && hasRun ? RV.runStatusText(st.cs, nowMs, vialName) : null;
        if (aw) kids.push(h('p', { className: 'stage-text', 'data-testid': 'stage-text', text: aw }));
        else if (notReporting) {
            kids.push(h('p', { className: 'stage-text', 'data-testid': 'run-status', text: notReporting }));
        } else if (starting) {
            kids.push(h('p', { className: 'stage-text', 'data-testid': 'stage-text', text: sv.text }));
            if (sv.slow) kids.push(h('p', { className: 'rs-msg warn', 'data-testid': 'stage-slow', text: sv.slow }));
        } else if (pc) {
            kids.push(h('p', { className: 'stage-text', 'data-testid': 'run-status', text: pc }));
        } else if (rs) {
            // injected, or between runs: what ChemStation is doing now, its time ticking
            kids.push(h('p', { className: 'stage-text', 'data-testid': 'run-status', text: rs }));
        } else if (sv) {
            kids.push(h('p', { className: 'stage-text', 'data-testid': 'stage-text', text: sv.text }));
        }
        // v10.5.0: the table sent without starting (refused: its words, with the Empty-table offer below)
        const ts = v && RV.isActive(v.sequence && v.sequence.state) ? RV.tableSentView(v.table_sent) : null;
        if (ts) {
            kids.push(h('p', { className: ts.tone === 'bad' ? 'rs-msg err' : 'stage-text', 'data-testid': 'table-sent',
                               'data-state': ts.state, text: ts.text }));
        }
        const acts = [];
        if (v && v.lab_table) {
            acts.push(h('button', { type: 'button', className: 'btn btn-primary', 'data-testid': 'empty-table',
                                    text: RV.EMPTY_TABLE_LABEL, onclick: emptyTable }));
        }
        if (v && v.table_copy) {
            acts.push(h('button', { type: 'button', className: 'btn', 'data-testid': 'put-table-back',
                                    text: RV.PUT_BACK_LABEL, onclick: putTableBack }));
        }
        if (acts.length) kids.push(h('div', { className: 'stage-acts' }, ...acts));
        kids.push(h('p', { className: 'rs-msg', id: 'stage-msg', role: 'status' }));
        box.replaceChildren(...kids);
        box.hidden = kids.length <= 1;
        // v10.1: the line above ticks (it is not live); a screen reader hears only its words,
        // rewritten when they change (the stage, the vial, a slow start, an abort)
        const said = aw || notReporting || (starting ? RV.stageWords(v.start_stage)
            : (pc ? RV.pcRunWords(st.cs) : (rs ? RV.runStatusWords(st.cs, vialName) : (sv ? RV.stageWords(v.start_stage) : null)))) ||
            (ts ? ts.text : '') || '';
        const liveEl = $('stage-live');
        if (liveEl && liveEl.textContent !== said) liveEl.textContent = said;
    }
    async function emptyTable() {
        const lab = st.view && st.view.lab_table;
        if (!lab) return;
        const a = await C.ask({ title: RV.EMPTY_TABLE_LABEL + '?', ok: 'Empty it, keeping a copy', typed: NAME,
                                text: RV.emptyTableConfirm(lab, NAME) });
        if (!a) return;
        await post(ADMIN + '/chemstation/empty-table', { expect: { count: lab.count, first: lab.first }, confirm: a.typed },
                   'Sent: ' + NAME + "'s computer keeps a copy, then empties ChemStation's table.", stageMsg);
    }
    async function putTableBack() {
        const c = st.view && st.view.table_copy;
        if (!c) return;
        const a = await C.ask({ title: RV.PUT_BACK_LABEL + '?', ok: RV.PUT_BACK_LABEL, typed: NAME,
                                text: 'The table ' + (c.by ? c.by + ' had emptied' : 'emptied') + ' (' + c.rows + ' rows) goes back into ' +
                                      "ChemStation's table on " + NAME + ', only if that table is empty, and is read back.' });
        if (!a) return;
        await post(ADMIN + '/chemstation/put-table-back', { confirm: a.typed }, 'Sent: the copy goes back once the table is empty.', stageMsg);
    }

    const seqPath = () => '/api/admin/sequences/' + st.view.sequence.id;
    // v10.5.0: "Send table to ChemStation" / "Re-send table and continue": a confirm, then {}
    async function tableAction(b) {
        if (b.disabled || !st.view) return;
        const c = b.action === 'send-table' ? RV.sendTableConfirm(NAME)
            : RV.resendTableConfirm(NAME, st.view.runs, seqState());
        const ok = await C.ask({ title: c.title, ok: c.ok, text: c.text });
        if (!ok || !st.view) return;
        await post(RV.tablePath(st.view.sequence.id, b.action), {}, RV.tableDoneText(b.action, NAME), barMsg);
    }
    function pause() { return post(seqPath() + '/pause', {}, 'Pausing: the run in progress finishes, the next vial waits.', barMsg); }
    function resume() { return post(seqPath() + '/resume', {}, 'Resumed.', barMsg); }

    async function cancelSeq() {
        const a = await C.ask({ title: 'Cancel this sequence?', danger: true, typed: NAME, ok: 'Cancel the sequence',
                                text: 'Nothing more starts on ' + NAME + '. The run in progress finishes. This is logged with your name.' });
        if (a) await post(seqPath() + '/cancel', { confirm: a.typed }, 'Sequence cancelled.', barMsg);
    }

    async function abortRun() {
        const between = RV.abortable(st.view ? st.view.runs : []) === 'between';
        const a = await C.ask(between
            ? { title: "Stop ChemStation's block now?", danger: true, typed: NAME, ok: 'Stop the block',
                text: 'No run is injecting on ' + NAME + ": ChemStation's sequence stops before its next run, and the hub's sequence pauses for a person. Pause first if you only want the next vial to wait." }
            : { title: 'Abort the run in progress?', danger: true, typed: NAME, ok: 'Abort the run',
                text: 'ChemStation stops the run injecting now on ' + NAME + '; its result is lost. Pause first if you only want the next vial to wait.' });
        if (a) await post(ADMIN + '/chemstation/abort', { confirm: a.typed }, 'Abort sent to the GC PC.', barMsg);
    }

    async function startQcOnly() {
        const a = await C.ask({ title: 'Turn on QC only?', input: 'Why', inputRequired: true, ok: 'Turn on QC only',
                                text: 'Only blanks, CAL, QC and test runs may start on ' + NAME + '; customer samples wait until someone ends it.' });
        if (a) await post(ADMIN + '/qc-only/start', { reason: a.input }, NAME + ' is QC only.', barMsg);
    }

    async function endQcOnly(resumeAfter) {
        const a = await C.ask({ title: resumeAfter ? 'End QC only and resume?' : 'End QC only and stay paused?',
                                ok: resumeAfter ? 'End and resume' : 'End, stay paused',
                                text: (resumeAfter ? 'Customer samples start again on ' + NAME + '.' : 'Customer samples may run again once you resume.') +
                                      ' This is logged with your name.' });
        if (a) await post(ADMIN + '/qc-only/end', { resume: resumeAfter }, 'QC only ended.', qcMsg);
    }

    async function discardDraft() {
        const a = await C.ask({ title: 'Discard the draft?', danger: true, ok: 'Discard', text: 'Its runs are deleted. Nothing has run.' });
        if (a) await post(ADMIN + '/draft/discard', {}, 'Draft discarded.', barMsg);
    }

    const RESOLVED = { retry: 'Sent back to the front of the queue.', skip: 'Skipped.', ran: 'Marked as run.',
                       'rerun-qc': 'A new QC run is at the front.', 'treat-as-failed': 'Treated as failed: QC only is on.' };

    async function runAction(r, a) {
        if (a.disabled) return;
        if (a.action === 'remove') {
            const ok = await C.ask({ title: 'Remove run ' + r.position + '?', ok: 'Remove',
                                     text: r.name + ' (vial ' + r.vial + ') will not run. The vial stays in the tray; vials never move once a sequence starts.' });
            if (ok) await post(seqPath() + '/runs', { remove: [r.id] }, 'Removed.', listMsg);
            return;
        }
        if (a.confirm) {
            const ok = await C.ask({ title: 'Treat this QC as failed?', danger: true, ok: 'Treat as failed',
                                     text: NAME + ' becomes QC only: customer samples wait until someone ends it. A QC is never passed by hand.' });
            if (!ok) return;
        }
        await post(seqPath() + '/runs/' + r.id + '/resolve', { action: a.action }, RESOLVED[a.action], listMsg);
    }

    function waitingIds() {
        return st.view.runs.filter(r => r.state === 'waiting').sort((x, y) => x.position - y.position).map(r => r.id);
    }

    function moveTo(id, targetId) {
        const ids = waitingIds();
        const from = ids.indexOf(id);
        const to = ids.indexOf(targetId);
        if (from < 0 || to < 0 || from === to) return null;
        ids.splice(to, 0, ids.splice(from, 1)[0]);
        return post(seqPath() + '/runs', { move: ids }, 'Moved.', listMsg);
    }

    function openPick() {
        const list = (st.qc && st.qc.samplesBefore) || [];
        $('pick-list').replaceChildren(...list.map(sb => h('li', {}, h('label', {},
            h('input', { type: 'checkbox', value: String(sb.sample_id), checked: true }),
            h('span', { text: String(sb.lab_id || sb.sample_id) + (sb.injection_dt ? ' · injected ' + SL.hubClock(sb.injection_dt) : '') })))));
        $('pick-dialog').showModal();
    }

    function openBuilder(mode) {
        if (!window.GCBuilder) { S.toast('The sequence builder did not load: reload the page.', 'err'); return; }
        const s = settings();
        window.GCBuilder.open({
            mode: mode === 'add' ? 'add' : 'draft', iid: IID, gcName: NAME, draftId: st.draftId,
            seqId: st.view && st.view.sequence ? st.view.sequence.id : null,
            method: st.view && st.view.sequence ? st.view.sequence.method || null : null,
            // "Add runs" checks the new rows in their place among these (/api/sequences/check)
            existing: st.view ? st.view.runs.filter(r => r.state !== 'removed')
                .map(r => ({ name: r.name, kind: r.kind, vial: r.vial, state: r.state })) : [],
            // every run's vial, removed ones included: Remove leaves the tube in the tray
            used: st.view ? st.view.runs.filter(r => Number.isInteger(r.vial)).map(r => r.vial) : [],
            settings: s, qcName: st.qc ? st.qc.qcName : null, calName: s.cal_name || null,
            gcState: RV.gcStateText(st.cs, Date.now(), st.setup ? st.setup.settings : null, st.setup ? st.setup.bridgeLocked : null, vialName),
            cycleMin: cycle(), onDone: () => reloadSoon(0),
        });
    }

    // ── highlight: a run row lights its vial and its block ──────────────────
    function highlight(vial, runId) {
        if (vial === hlVial && runId === hlRun) return;
        hlVial = vial;
        hlRun = runId;
        document.querySelectorAll('#timeline .tl-blk.hl').forEach(e => e.classList.remove('hl'));
        if (trayView) trayView.highlight(vial);
        if (runId !== null) { const b = $('timeline').querySelector('[data-run="' + runId + '"]'); if (b) b.classList.add('hl'); }
    }
    function rowHover(ev) {
        const tr = ev.target.closest('tr[data-run]');
        if (!tr) return;
        highlight(tr.dataset.vial ? +tr.dataset.vial : null, +tr.dataset.run);
    }

    // ── wiring ──────────────────────────────────────────────────────────────
    // v10.2: Key toggles for the tray and timeline (closed by default, remembered in localStorage)
    function wireKeyToggle(btnId, panelId, storageKey) {
        const btn = $(btnId);
        const panel = $(panelId);
        if (!btn || !panel) return;
        let open = false;
        try { open = localStorage.getItem(storageKey) === '1'; } catch (e) {}
        function apply() {
            panel.hidden = !open;
            btn.setAttribute('aria-expanded', open ? 'true' : 'false');
        }
        apply();
        btn.addEventListener('click', () => {
            open = !open;
            apply();
            try { localStorage.setItem(storageKey, open ? '1' : '0'); } catch (e) {}
        });
    }
    wireKeyToggle('tray-key-btn', 'tray-key-panel', 'gc.run.trayKey');
    wireKeyToggle('tl-key-btn', 'tl-key-panel', 'gc.run.tlKey');

    // the timeline: a person's scroll is kept for a minute; a block lights its vial and says its run
    const tlScroll = $('tl-scroll');
    tlScroll.addEventListener('scroll', () => { if (tlAuto) tlAuto = false; else tlScrolledAt = Date.now(); }, { passive: true });
    $('timeline').addEventListener('click', (ev) => {
        const li = ev.target.closest('.tl-blk');
        if (!li) return;
        highlight(li.dataset.vial ? +li.dataset.vial : null, +li.dataset.run);
        tlTip(li);
    });
    $('timeline').addEventListener('mouseover', (ev) => {
        const li = ev.target.closest('.tl-blk');
        if (li) highlight(li.dataset.vial ? +li.dataset.vial : null, +li.dataset.run);
    });
    $('timeline').addEventListener('mouseleave', () => { if ($('tl-tip').hidden) highlight(null, null); });
    // the keyboard: focus says the run (the tip) and lights its vial; arrows, Home and End walk the runs
    $('timeline').addEventListener('focusin', (ev) => {
        const li = ev.target.closest('.tl-blk');
        if (!li) return;
        tlTabRun = +li.dataset.run;
        highlight(li.dataset.vial ? +li.dataset.vial : null, +li.dataset.run);
        tlTip(li);
    });
    $('timeline').addEventListener('keydown', (ev) => {
        const li = ev.target.closest('.tl-blk');
        if (!li) return;
        if (ev.key === 'Escape') { tlTip(null); highlight(null, null); return; }
        const all = Array.from($('timeline').querySelectorAll('.tl-blk'));
        const i = all.indexOf(li);
        const j = { ArrowRight: i + 1, ArrowDown: i + 1, ArrowLeft: i - 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[ev.key];
        if (j === undefined || j < 0 || j >= all.length) return;
        ev.preventDefault();
        li.setAttribute('tabindex', '-1');
        all[j].setAttribute('tabindex', '0');
        all[j].focus();
    });
    $('timeline').addEventListener('focusout', (ev) => {
        if (!ev.relatedTarget || !$('timeline').contains(ev.relatedTarget)) { tlTip(null); highlight(null, null); }
    });
    document.addEventListener('pointerdown', (ev) => {
        if (!$('tl-tip').hidden && !ev.target.closest('#timeline')) { tlTip(null); highlight(null, null); }
    }, true);
    const rows = $('run-rows');
    rows.addEventListener('mouseover', rowHover);
    rows.addEventListener('focusin', rowHover);
    rows.addEventListener('mouseleave', () => highlight(null, null));
    rows.addEventListener('focusout', () => { setTimeout(() => { if (pendingList && !listBusy() && st.view) renderList(); }, 0); });
    // A list control that opens a dialog (Remove's confirm, the admin password) gets
    // the focus back when it closes; but a redraw while the dialog is open (a live
    // event, the 15 s tick, a load) replaces that control, the dialog's focus goes
    // nowhere and every later redraw has nothing to keep. So the list remembers its
    // last focused control until the focus goes somewhere else (not into a dialog),
    // and a dialog that closes onto nothing puts it back on that run's control.
    let lastListFocus = null;
    document.addEventListener('focusin', (ev) => {
        const t = ev.target;
        if (rows.contains(t)) lastListFocus = focusKey();
        else if (!(t && t.closest && t.closest('dialog'))) lastListFocus = null;
    }, true);
    document.addEventListener('close', () => {
        // the focus is still on the closed dialog's control (or the page) when it
        // could not go back: anywhere but the list or another open dialog
        const a = document.activeElement;
        const kept = a && (rows.contains(a) || (a.closest && a.closest('dialog[open]')));
        if (lastListFocus && st.view && !kept) restoreFocus(lastListFocus);
    }, true);
    rows.addEventListener('keydown', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g || g.disabled || (ev.key !== 'ArrowUp' && ev.key !== 'ArrowDown')) return;
        ev.preventDefault();
        const id = +g.dataset.move;
        const ids = waitingIds();
        const j = ids.indexOf(id) + (ev.key === 'ArrowUp' ? -1 : 1);
        if (j >= 0 && j < ids.length) moveTo(id, ids[j]);
    });
    rows.addEventListener('dragstart', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g || g.disabled) { ev.preventDefault(); return; }
        dragId = +g.dataset.move;
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(dragId));
        g.closest('tr').classList.add('dragging');
    });
    rows.addEventListener('dragover', (ev) => {
        const tr = ev.target.closest('tr[data-run]');
        if (dragId === null || !tr || !waitingIds().includes(+tr.dataset.run)) return;
        ev.preventDefault();
        rows.querySelectorAll('tr.drop-above').forEach(x => x.classList.remove('drop-above'));
        tr.classList.add('drop-above');
    });
    rows.addEventListener('drop', (ev) => {
        const tr = ev.target.closest('tr[data-run]');
        if (dragId === null || !tr) return;
        ev.preventDefault();
        const from = dragId;
        dragId = null;
        moveTo(from, +tr.dataset.run);
    });
    rows.addEventListener('dragend', () => {
        dragId = null;
        rows.querySelectorAll('tr.dragging, tr.drop-above').forEach(x => x.classList.remove('dragging', 'drop-above'));
        if (pendingList && st.view) renderList();            // a redraw held during the drag
    });

    $('qc-minus').addEventListener('click', () => { qcCount = Math.max(1, qcCount - 1); renderCount(); });
    $('qc-plus').addEventListener('click', () => { qcCount = Math.min(10, qcCount + 1); renderCount(); });
    $('run-cal').addEventListener('click', () => post(ADMIN + '/qc-only/run-calibration', { blank_first: $('cal-blank').checked },
        'Calibration run added at the front.', qcMsg));
    $('run-qc').addEventListener('click', () => post(ADMIN + '/qc-only/run-qc', { count: qcCount },
        qcCount + ' QC run' + (qcCount === 1 ? '' : 's') + ' added at the front.', qcMsg));
    $('end-resume').addEventListener('click', () => endQcOnly(true));
    $('end-stay').addEventListener('click', () => endQcOnly(false));
    $('add-blank').addEventListener('click', () => post(seqPath() + '/runs',
        { insert: { rows: [{ name: 'Blank', kind: 'blank', vial: null }], front: true } }, 'A blank is at the front.', qcMsg));
    $('add-test').addEventListener('click', async () => {
        const a = await C.ask({ title: 'Add a test run', input: 'Name (sent to ChemStation)', inputRequired: true, ok: 'Add',
                                text: 'It runs at the front, before the waiting runs. Letters, digits, spaces, _ - . only; at most 40.' });
        if (a) await post(seqPath() + '/runs', { insert: { rows: [{ name: a.input, kind: 'test', vial: null }], front: true } },
            'The test run is at the front.', qcMsg);
    });
    $('requeue-all').addEventListener('click', () => post(ADMIN + '/qc-only/requeue', { sample_ids: null },
        'Put back in the queue, after the QC-only runs.', qcMsg));
    $('requeue-pick').addEventListener('click', openPick);
    $('pick-cancel').addEventListener('click', () => $('pick-dialog').close());
    $('pick-form').addEventListener('submit', (ev) => {
        ev.preventDefault();
        const ids = Array.from($('pick-list').querySelectorAll('input:checked')).map(i => +i.value);
        $('pick-dialog').close();
        if (ids.length) post(ADMIN + '/qc-only/requeue', { sample_ids: ids }, ids.length + ' put back in the queue.', qcMsg);
    });
    $('add-runs').addEventListener('click', () => openBuilder('add'));
    if ($('skip-selected')) {
        $('skip-selected').addEventListener('click', async () => {
            const ids = Array.from(selectedSkipIds);
            if (!ids.length || !st.view) return;
            const ok = await C.ask(RV.removeSelectedConfirm(ids, st.view.in_table));
            if (!ok) return;
            const res = await post(seqPath() + '/skip-runs', { run_ids: ids }, null, listMsg);
            if (res) {
                selectedSkipIds.clear();
                selAnchor = null;
                syncChecks();
                S.toast(RV.removedText(res, ids.length));
            }
        });
    }
    if ($('select-waiting')) {
        $('select-waiting').addEventListener('click', () => {
            if (!st.view) return;
            setSelection(RV.selectableIds(st.view.runs, selCtx()));
        });
    }
    if ($('select-clear')) {
        $('select-clear').addEventListener('click', () => { selAnchor = null; setSelection([]); });
    }
    if ($('reconcile-btn')) {
        $('reconcile-btn').addEventListener('click', async () => {
            if (!st.view) return;
            const res = await post(seqPath() + '/reconcile', {}, null, listMsg);
            if (res) {
                const n = Number(res.reconciled || 0);
                S.toast(n > 0 ? 'Synced ' + n + ' completed run' + (n === 1 ? '' : 's') + ' from saved data.' : 'Already up to date — no new completed runs found.');
            }
        });
    }

    S.onInstruments((body) => {
        const inst = ((body && body.instruments) || []).find(i => i.id === IID);
        ROW = inst || ROW;
        if (inst && inst.name && inst.name !== NAME && !(st.view && st.view.instrumentName)) { NAME = inst.name; if (st.loaded) render(); }
        else renderSetupLink();
    });

    let reloadTimer = null;
    function reloadSoon(ms) {
        clearTimeout(reloadTimer);
        reloadTimer = setTimeout(() => load(true), ms === undefined ? 300 : ms);
    }
    // lane H names the GC in `instruments` for its own sequence and qc events too:
    // another GC's change never reloads this page
    function onLive(u) {
        if (u.reset || (u.instruments || []).includes(IID)) reloadSoon();
        if (st.loaded) tickStage();
    }
    if (window.GCLiveAdapter) window.GCLiveAdapter.subscribe(onLive);
    // times ("N min left", countdowns) every 15 s and a reload every 60 s as a safety
    // net; both rest while the tab is hidden, and showing it again reloads at once
    function tick() {
        if (document.hidden || !st.loaded) return;
        renderBar();
        renderNotes();
        renderCsAlert();
        renderIdle();
        if (st.view) { renderTimeline(); renderList(); }
        else { renderGrid(); }
        renderQcCard();
    }
    function safetyNet() { if (!document.hidden) load(true); }
    setInterval(tick, 15000);
    // v9.5.2: a stage's time moves on while it is shown
    setInterval(() => {
        if (document.hidden) return;
        const ticking = st.cs && st.cs.block && (typeof st.cs.block.run_time_min === 'number' || !!activeCsRun());
        if ((st.view && (st.view.start_stage || st.view.abort_words || ticking)) || (!st.view && ticking)) renderStage();
        if (!st.view && ticking) renderIdle();
    }, 5000);
    // v9.6: the live stage's timer ticks every second (the tray, its line, the timeline's run in flight)
    setInterval(() => { if (!document.hidden && st.loaded) tickStage(); }, 1000);
    setInterval(safetyNet, 60000);
    document.addEventListener('visibilitychange', () => { if (!document.hidden) reloadSoon(0); });
    load(false);

    window.GCRunPage = { state: st, render, reload: () => load(false), openBuilder, tick, safetyNet };
})();
