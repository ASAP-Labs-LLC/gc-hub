/* run_view.js (v9.0.0 lane J): the run page's view model (spec §13, §16;
   layout C): the hub's sequence view -> vial states, timeline blocks, the
   ETA and progress text, the top bar's pills, the lease (spec rev 3, D17);
   Tasks J6 and J7 add the gate's sentences, run rows and the QC-only card.

   The adapters (fromSequenceView here, fromQcView and fromChemstation in J7)
   are the only code that reads the hub's field names. No DOM:
   window.GCRunView, module.exports for node (tests/js/run_view.test.js).
   Needs GCSequenceLogic, GCRunSetupLogic and GCUi loaded first. Every
   string from here is set with textContent. */
(function (root) {
    'use strict';
    const SL = root.GCSequenceLogic || (typeof require !== 'undefined' ? require('./sequence_logic.js') : null);
    const RS = root.GCRunSetupLogic || (typeof require !== 'undefined' ? require('./run_setup_logic.js') : null);
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const ACTIVE = ['starting', 'running', 'paused'];
    const IN_FLIGHT = ['starting', 'running'];
    const NEEDS_PERSON = ['failed', 'refused', 'unknown'];
    const KIND_LABELS = { sample: 'Sample', test: 'Test', qc: 'QC', blank: 'Blank', cal: 'CAL' };
    const BLOCK_LABELS = { qc: 'QC', cal: 'CAL', blank: 'B' };
    const STATE_WORDS = {
        empty: 'empty', waiting: 'loaded, waiting', running: 'injecting now', done: 'done',
        'before-fail': 'ran before a failed QC', 'qc-fail': 'failed QC', 'qc-only-wait': 'waiting (QC only)',
        problem: 'needs a person', skipped: 'skipped',
    };
    // the tray's legend, in spec §13's order (state, kind ring, words)
    const LEGEND = [
        { state: 'empty', kind: null, label: 'Empty' }, { state: 'waiting', kind: 'sample', label: 'Loaded, waiting' },
        { state: 'waiting', kind: 'blank', label: 'Blank' }, { state: 'waiting', kind: 'qc', label: 'QC' },
        { state: 'waiting', kind: 'cal', label: 'CAL' }, { state: 'running', kind: 'sample', label: 'Injecting now' },
        { state: 'done', kind: 'sample', label: 'Done' }, { state: 'before-fail', kind: 'sample', label: 'Ran before a failed QC' },
        { state: 'qc-fail', kind: 'qc', label: 'Failed QC' }, { state: 'qc-only-wait', kind: 'sample', label: 'Waiting (QC only)' },
        { state: 'problem', kind: 'sample', label: 'Needs a person' },
    ];
    const MARK_WORDS = { offline: 'ran while the hub was unreachable', leased: 'may run on its own' };
    const HOLD_WORDS = {
        'waiting-qc': 'waiting for the QC result', 'no-limits': "can't judge the QC", 'qc-only': 'QC only',
        'needs-a-person': 'needs a person', 'control-off': 'remote control off', paused: 'paused',
        'nothing-to-run': 'nothing waiting', 'run-in-progress': 'a run in progress', stopped: 'ended',
    };

    const clock12 = (ms) => SL.clock12(ms);
    function ms(text) {
        const v = Date.parse(typeof text === 'string' ? text : '');
        return Number.isFinite(v) ? v : null;
    }
    function kindLabel(kind) { return KIND_LABELS[kind] || 'Sample'; }
    function isActive(state) { return ACTIVE.includes(state); }
    /** A QC that failed its verdict, or that a person treated as failed. */
    function qcFailed(r) {
        return !!r && r.kind === 'qc' && (verdictOf(r) === 'fail' || r.resolution === 'treat-as-failed');
    }
    function verdictOf(r) { return r && r.verdict && typeof r.verdict.outcome === 'string' ? r.verdict.outcome : null; }
    function inFlight(runs) { return (runs || []).find(r => IN_FLIGHT.includes(r.state)) || null; }
    /** v9.4 round 3: may the hub's Abort go now? 'running' (a run in flight),
        'between' (between a block's runs: a waiting run is leased into
        ChemStation's table) or null. The hub checks again (409 otherwise). */
    function abortable(runs) {
        if (inFlight(runs)) return 'running';
        return (runs || []).some(r => r.state === 'waiting' && r.leased_at) ? 'between' : null;
    }
    function visible(runs) { return (runs || []).filter(r => r.state !== 'removed'); }

    function _lease(l) {
        if (!l || typeof l !== 'object') return null;
        return {
            through_run_id: Number.isInteger(l.through_run_id) ? l.through_run_id : null,
            through_vial: Number.isInteger(l.through_vial) ? l.through_vial : null,
            run_ids: (Array.isArray(l.run_ids) ? l.run_ids : []).filter(Number.isInteger),
            expires_at: typeof l.expires_at === 'string' ? l.expires_at : null,
        };
    }

    /** GET /api/sequences/<id> -> {sequence, runs, gate, eta, lease, skewMs}.
        Reads (lane H sequences.view): sequence.{id, instrument_id, instrument_name, state,
        method, started_at, ended_at, paused_at, paused_by, pause_reason, qc_only_carrier};
        rack.{tray_size, blank_vial, qc_vial, cal_vial}; agent_live; runs[].{id, position, vial, vial_pinned,
        name, kind, state, state_detail, batch_id, added_in_qc_only, started_at, ended_at,
        sample_id, resolution, resolved_by, offline, verdict.{outcome, reason, cuts, at,
        injection_dt}}; gate.{decision, reason, run_id, item, late}; eta.{finish_at,
        minutes_left, on_hold, hold_reason, was_due_at, cycle_minutes}; lease.{through_run_id,
        through_vial, run_ids, expires_at}; now (the hub's clock, optional). */
    function fromSequenceView(body, readAtMs) {
        const b = body && typeof body === 'object' ? body : {};
        const runs = (Array.isArray(b.runs) ? b.runs : [])
            .filter(r => r && typeof r === 'object')
            .map(r => Object.assign({}, r, {
                verdict: r.verdict && typeof r.verdict === 'object' ? r.verdict : null,
                offline: r.offline === 1 || r.offline === true,
            }))
            .sort((x, y) => (x.position || 0) - (y.position || 0));
        const server = ms(b.now);
        const seq = b.sequence && typeof b.sequence === 'object' ? b.sequence : null;
        return {
            sequence: seq,
            runs,
            gate: b.gate && typeof b.gate === 'object' ? b.gate : null,
            eta: b.eta && typeof b.eta === 'object' ? b.eta : null,
            lease: _lease(b.lease),
            skewMs: server !== null && typeof readAtMs === 'number' ? server - readAtMs : 0,
            rack: b.rack && typeof b.rack === 'object' ? b.rack : null,
            agentLive: b.agent_live === true ? true : (b.agent_live === false ? false : null),
            instrumentName: seq && typeof seq.instrument_name === 'string' ? seq.instrument_name : null,
            // v9.5.1/v9.5.2: the block's progress, the start's stage, someone's table and its
            // copy, and when this was read (a stage's time moves on from here)
            progress: b.progress && typeof b.progress === 'object' ? b.progress : null,
            start_stage: b.start_stage && typeof b.start_stage === 'object' ? b.start_stage : null,
            lab_table: b.lab_table && typeof b.lab_table === 'object' ? b.lab_table : null,
            table_copy: b.table_copy && typeof b.table_copy === 'object' ? b.table_copy : null,
            abort_words: b.abort_words && typeof b.abort_words === 'object' ? b.abort_words : null,
            // v10.5.0: the table sent without starting, the two table buttons, the runs in
            // ChemStation's table (an older hub sends none of them)
            table_sent: _tableSent(b.table_sent),
            table_actions: _tableActions(b.table_actions),
            in_table: (Array.isArray(b.in_table) ? b.in_table : []).filter(Number.isInteger),
            readAt: typeof readAtMs === 'number' ? readAtMs : null,
        };
    }

    const TABLE_STATES = ['pending', 'sent', 'refused'];
    function _str(v) { return typeof v === 'string' && v ? v : null; }
    function _tableSent(t) {
        if (!t || typeof t !== 'object' || !TABLE_STATES.includes(t.state)) return null;
        return { at: _str(t.at), by: _str(t.by), rows: Number.isInteger(t.rows) ? t.rows : null,
                 state: t.state, words: _str(t.words) };
    }
    function _tableAction(a) {
        if (!a || typeof a !== 'object' || Array.isArray(a)) return null;
        return { ok: a.ok === true, why: _str(a.why) };
    }
    function _tableActions(t) {
        if (!t || typeof t !== 'object') return null;
        const send = _tableAction(t.send);
        const resend = _tableAction(t.resend);
        return send || resend ? { send, resend } : null;
    }

    /** v10.5.0: the line under the top bar from view.table_sent: {state, text, tone} or null. */
    function tableSentView(ts) {
        if (!ts || typeof ts !== 'object') return null;
        if (ts.state === 'pending') return { state: 'pending', text: 'Sending the table…', tone: 'info' };
        if (ts.state === 'sent') {
            const at = ms(ts.at);
            const n = Number.isInteger(ts.rows) ? ts.rows : null;
            return { state: 'sent', tone: 'info',
                     text: 'Table sent' + (at !== null ? ' at ' + clock12(at) : '') +
                           (n !== null ? ' (' + n + ' run' + (n === 1 ? '' : 's') + ')' : '') +
                           '. Press Run on the PC or Resume here.' };
        }
        if (ts.state === 'refused') {
            return { state: 'refused', tone: 'bad', text: _str(ts.words) || "The table wasn't written to ChemStation." };
        }
        return null;
    }

    const TABLE_BUTTONS = [
        { key: 'send', action: 'send-table', label: 'Send table to ChemStation',
          title: "Write the next block into ChemStation's table without starting it" },
        { key: 'resend', action: 'resend-table', label: 'Re-send table and continue',
          title: "Retry the runs that did not start, write ChemStation's table again and continue" },
    ];
    /** v10.5.0: the bar's table buttons, one per view.table_actions entry the hub sent:
        [{action, label, disabled, title, testid}]; a refused one is disabled with the hub's why. */
    function tableButtons(view) {
        const ta = view && view.table_actions;
        if (!ta) return [];
        return TABLE_BUTTONS.filter(b => ta[b.key]).map(b => {
            const a = ta[b.key];
            return { action: b.action, label: b.label, disabled: !a.ok, testid: b.action,
                     title: a.ok ? b.title : (a.why || "The hub can't send the table now.") };
        });
    }
    function tablePath(seqId, action) { return '/api/admin/sequences/' + seqId + '/' + action; }

    function sendTableConfirm(gc) {
        return { title: 'Send the table to ChemStation?', ok: 'Send the table',
                 text: "The hub writes the next block of runs into ChemStation's sequence table on " + gc + '. Nothing starts: ' +
                       "press Run on " + gc + "'s computer to start it there, or Resume here." };
    }
    function resendTableConfirm(gc, runs, seqState) {
        const n = (runs || []).filter(r => (r.state === 'refused' || r.state === 'failed') && !r.resolution).length;
        const back = n === 1 ? 'The run that did not start goes back in the queue. '
            : n > 1 ? 'The ' + n + ' runs that did not start go back in the queue. ' : '';
        return { title: 'Re-send the table and continue?', ok: 'Re-send and continue',
                 text: back + gc + "'s computer writes ChemStation's table again and the sequence continues" +
                       (seqState === 'paused' ? ' (it resumes now).' : '.') };
    }
    function tableDoneText(action, gc) {
        return action === 'send-table'
            ? 'Sent: ' + gc + "'s computer writes ChemStation's table. Nothing starts until Run or Resume."
            : 'Re-sending: ' + gc + "'s computer writes ChemStation's table again and the sequence continues.";
    }

    /** v10.5.0: is this run loaded in ChemStation's table (view.in_table)? */
    function isInTable(run, inTable) {
        return !!(run && Array.isArray(inTable) && inTable.includes(run.id));
    }

    /** Minutes per run for the row times: the eta's cycle_minutes when given,
        else read back from eta.estimate's minutes_left (= the run in flight's
        time left + one cycle per waiting run), else eta.DEFAULT_CYCLE_MIN. */
    function cycleFromEta(eta, runs, nowMs) {
        if (eta && typeof eta.cycle_minutes === 'number' && eta.cycle_minutes > 0) return eta.cycle_minutes;
        const left = eta && typeof eta.minutes_left === 'number' && Number.isFinite(eta.minutes_left) ? eta.minutes_left : null;
        if (left === null || eta.on_hold) return SL.DEFAULT_CYCLE_MIN;
        const n = (runs || []).filter(r => r.state === 'waiting').length;
        const cur = inFlight(runs);
        const st = cur ? ms(cur.started_at) : null;
        if (st !== null) {
            const e = Math.max(0, (nowMs - st) / 60000);
            const c = (left + e) / (n + 1);
            if (c >= e && c > 0) return c;
        }
        return n > 0 && left > 0 ? left / n : SL.DEFAULT_CYCLE_MIN;
    }

    /** Ended sample/test runs after the last passing QC and before a failed one (by position). */
    function beforeFailIds(runs) {
        const list = visible(runs);
        const out = new Set();
        list.forEach((r, k) => {
            if (!qcFailed(r)) return;
            for (let i = k - 1; i >= 0; i--) {
                const p = list[i];
                if (p.kind === 'qc' && verdictOf(p) === 'pass') break;
                if ((p.kind === 'sample' || p.kind === 'test') && p.state === 'ended') out.add(p.id);
            }
        });
        return out;
    }

    function _runState(r, before, qcOnly) {
        if (IN_FLIGHT.includes(r.state)) return 'running';
        if (qcFailed(r)) return 'qc-fail';
        if (NEEDS_PERSON.includes(r.state) && !r.resolution) return 'problem';
        if (before.has(r.id)) return 'before-fail';
        if (r.state === 'waiting') return qcOnly && r.kind === 'sample' ? 'qc-only-wait' : 'waiting';
        if (r.state === 'skipped') return 'skipped';
        return 'done';
    }

    const PRIORITY = ['running', 'qc-fail', 'problem', 'before-fail', 'qc-only-wait', 'waiting', 'done', 'skipped'];

    /** The tray: one {vial, state, kind, title, runIds} per vial 1..tray_size. */
    function vialStates(runs, settings, opts) {
        const s = SL.withDefaults(settings);
        const qcOnly = !!(opts && opts.qcOnly);
        const before = beforeFailIds(runs);
        const on = new Map();
        for (const r of visible(runs)) {
            if (!Number.isInteger(r.vial)) continue;
            if (!on.has(r.vial)) on.set(r.vial, []);
            on.get(r.vial).push(r);
        }
        const out = [];
        for (let v = 1; v <= s.tray_size; v++) {
            const list = on.get(v) || [];
            if (!list.length) { out.push({ vial: v, state: 'empty', kind: null, title: 'Vial ' + v + ': empty', runIds: [] }); continue; }
            const states = list.map(r => _runState(r, before, qcOnly));
            let state = PRIORITY.find(p => states.includes(p));
            const reusable = list.length > 1 && list.some(r => r.kind === 'blank' || r.kind === 'qc' || r.kind === 'cal');
            if (reusable && state !== 'running') {
                // a reusable vial shows its LATEST run that started or ended (highest position);
                // waiting only while every run on it still waits
                const STARTED = ['starting', 'running', 'ended', 'failed', 'refused', 'unknown'];
                let last = -1;
                list.forEach((r, k) => {
                    if (STARTED.includes(r.state) && (last < 0 || (r.position || 0) >= (list[last].position || 0))) last = k;
                });
                if (last >= 0) state = states[last];
            }
            if (state === 'skipped') state = 'done';
            const ring = list.find(r => r.kind === 'blank' || r.kind === 'qc' || r.kind === 'cal');
            const names = Array.from(new Set(list.map(r => r.name)));
            out.push({ vial: v, state, kind: ring ? ring.kind : list[0].kind,
                       title: 'Vial ' + v + ': ' + names.join(', ') + ' · ' + STATE_WORDS[state], runIds: list.map(r => r.id) });
        }
        return out;
    }

    /** When each waiting run should start: after the run in flight, one cycle
        apart (never in the past); none while on hold; samples wait in QC only. */
    function plannedStarts(runs, o) {
        const out = new Map();
        if (o.onHold) return out;
        const cyc = SL.cycleOf(o.cycleMin) * 60000;
        let at = o.nowMs;
        const cur = inFlight(runs);
        if (cur) {
            const st = ms(cur.started_at);
            at = st === null ? o.nowMs + cyc : Math.max(o.nowMs, st + cyc);
        }
        for (const r of runs || []) {
            if (r.state !== 'waiting') continue;
            if (o.qcOnly && r.kind === 'sample') continue;
            out.set(r.id, at);
            at += cyc;
        }
        return out;
    }

    function isLeased(run, lease) {
        return !!(lease && run && lease.run_ids.includes(run.id));
    }

    /** One block per run in order (removed left out): {id, kind, label, state,
        start, end, title, offline, leased}. o = {nowMs, cycleMin, qcOnly, onHold, lease}. */
    function timelineBlocks(runs, o) {
        const list = visible(runs);
        const before = beforeFailIds(list);
        const starts = plannedStarts(list, o);
        const cyc = SL.cycleOf(o.cycleMin) * 60000;
        return list.map(r => {
            const state = _runState(r, before, !!o.qcOnly);
            let start = ms(r.started_at);
            if (start === null && starts.has(r.id)) start = starts.get(r.id);
            let end = ms(r.ended_at);
            if (end === null && start !== null) end = start + cyc;
            let when;
            if (IN_FLIGHT.includes(r.state)) when = start !== null ? 'running since ' + clock12(start) : 'running';
            else if (r.state === 'waiting') when = starts.has(r.id) ? 'starts ~' + clock12(starts.get(r.id)) : 'waits';
            else if (ms(r.ended_at) !== null) when = 'ended ' + clock12(ms(r.ended_at));
            else when = STATE_WORDS[state];
            const leased = isLeased(r, o.lease);
            const marks = (r.offline ? ' · ' + MARK_WORDS.offline : '') + (leased ? ' · ' + MARK_WORDS.leased : '');
            return { id: r.id, kind: r.kind, label: BLOCK_LABELS[r.kind] || '', state, start, end,
                     title: '#' + r.position + ' · ' + r.name + ' · ' + kindLabel(r.kind) + ' · ' + when + marks,
                     offline: !!r.offline, leased, vial: Number.isInteger(r.vial) ? r.vial : null,
                     // v9.6: the words inside a block: a sample's lab ID, else its kind (never the QC sample's name)
                     text: r.kind === 'qc' ? 'QC' : r.kind === 'blank' ? 'Blank' : r.kind === 'cal' ? 'CAL' : String(r.name || ''),
                     held: !!o.onHold && r.state === 'waiting' };
        });
    }

    /** v9.6: where each block sits on the timeline, so it reads at a glance. Every run
        gets room for its real (ended) or expected (cycle) minutes, at least minPx;
        runs follow each other (a long wait between two shows as a short gap); the
        time axis follows the blocks (its ticks never crowd); "now" sits inside the
        run in flight or between the runs; the next QC is flagged. o = {nowMs,
        cycleMin, pxPerMin, minPx, gapPx}. -> {width, items: {id: {x, w}}, now,
        ticks: [{x, text}], nextQc: {x, text} | null, focusX}. */
    function timelineLayout(blocks, o) {
        const opts = o || {};
        const nowMs = typeof opts.nowMs === 'number' ? opts.nowMs : Date.now();
        const cyc = SL.cycleOf(opts.cycleMin) * 60000;
        const ppm = opts.pxPerMin || 2.4;
        const minPx = opts.minPx || 44;
        const gap = opts.gapPx === undefined ? 3 : opts.gapPx;
        const PAD = 8;
        const items = {};
        const anchors = [];                       // [time, x] in order
        let x = PAD;
        let prevEnd = null;
        for (const b of blocks || []) {
            let s = typeof b.start === 'number' ? b.start : null;
            // a run starting (no start yet) starts now; a waiting one after the last one, never before now
            if (s === null && b.state === 'running') s = nowMs;
            if (s === null) s = prevEnd !== null ? Math.max(prevEnd, b.state === 'waiting' ? nowMs : prevEnd) : nowMs;
            let e = typeof b.end === 'number' && b.end > s ? b.end : s + cyc;
            if (b.state === 'running' && e < nowMs) e = nowMs;              // an overrun: it is still going
            if (prevEnd !== null && s > prevEnd) x += Math.min((s - prevEnd) / 60000 * ppm, 24);
            const w = Math.max(minPx, Math.round((e - s) / 60000 * ppm));
            items[b.id] = { x: Math.round(x), w };
            anchors.push([s, x], [e, x + w]);
            x += w + gap;
            prevEnd = Math.max(prevEnd === null ? e : prevEnd, e);
        }
        const width = anchors.length ? Math.round(x - gap + PAD) : 0;
        function xAt(t) {
            if (!anchors.length) return null;
            if (t <= anchors[0][0]) return anchors[0][1];
            for (let i = 1; i < anchors.length; i++) {
                const [t1, x1] = anchors[i];
                const [t0, x0] = anchors[i - 1];
                if (t <= t1) return t1 > t0 ? x0 + (x1 - x0) * (t - t0) / (t1 - t0) : x1;
            }
            return anchors[anchors.length - 1][1];
        }
        const first = anchors.length ? anchors[0][0] : null;
        const last = anchors.length ? anchors[anchors.length - 1][0] : null;
        const now = first !== null && nowMs >= first - cyc ? Math.round(xAt(nowMs)) : null;
        // ticks on the half hour (the hour when runs are short), never closer than 64 px
        const ticks = [];
        if (first !== null) {
            const step = (30 * ppm >= 64 ? 30 : 60) * 60000;
            const d0 = new Date(first);
            let t = new Date(d0.getFullYear(), d0.getMonth(), d0.getDate(), d0.getHours()).getTime();
            let lastX = -Infinity;
            for (; t <= last; t += step) {
                if (t < first) continue;
                const tx = Math.round(xAt(t));
                if (tx - lastX < 64) continue;
                ticks.push({ x: tx, text: SL.clock12(t) });
                lastX = tx;
            }
        }
        const qc = (blocks || []).find(b => b.kind === 'qc' && (b.state === 'waiting' || b.state === 'running'));
        const nextQc = qc ? { x: items[qc.id].x, id: qc.id,
                              text: qc.state === 'running' ? 'QC now' : 'Next QC' + (typeof qc.start === 'number' ? ' ~' + SL.clock12(qc.start) : '') } : null;
        const cur = (blocks || []).find(b => b.state === 'running');
        const firstWaiting = (blocks || []).find(b => b.state === 'waiting' || b.state === 'qc-only-wait');
        const focusX = cur ? items[cur.id].x : (now !== null ? now : (firstWaiting ? items[firstWaiting.id].x : 0));
        return { width: Math.max(width, 0), items, now, ticks, nextQc, focusX };
    }

    /** "now 11:34 am → next QC ~11:58 am → last run ends ~12:34 pm". */
    function timelineCaption(blocks, eta, nowMs) {
        const parts = ['now ' + clock12(nowMs)];
        if (eta && eta.on_hold) { parts.push('on hold'); return parts.join(' → '); }
        const qc = (blocks || []).find(b => b.kind === 'qc' && b.state === 'waiting' && b.start !== null);
        if (qc) parts.push('next QC ~' + clock12(qc.start));
        const fin = eta ? ms(eta.finish_at) : null;
        if (fin !== null) parts.push('last run ends ~' + SL.whenText(fin, nowMs));
        return parts.join(' → ');
    }

    function progress(runs) {
        const list = visible(runs);
        const done = list.filter(r => r.state === 'ended' || r.state === 'skipped').length;
        const current = list.filter(r => IN_FLIGHT.includes(r.state)).length;
        return { total: list.length, done, current, left: list.length - done - current };
    }

    function progressText(runs) {
        const p = progress(runs);
        return (p.done + p.current) + ' of ' + p.total + ' runs · ' + p.left + ' left';
    }

    /** Held, for the ETA (spec §13): the hub says so, or the sequence is paused, a run
        needs a person, or the GC is QC only. Waiting for a QC result is not held. */
    function onHold(view, opts) {
        const eta = (view && view.eta) || {};
        const gate = (view && view.gate) || {};
        return !!(eta.on_hold || (view && view.sequence && view.sequence.state === 'paused') ||
                  gate.reason === 'needs-a-person' || (opts && opts.qcOnly));
    }

    /** The top bar's ETA: {big: "done ~3:55 pm", small: "9 of 40 runs · 31 left"};
        held: {big: "on hold", small: "was ~3:55 pm · a new time when it resumes"}. */
    function etaText(view, nowMs, opts) {
        const seq = view && view.sequence;
        if (!seq) return { big: '', small: '' };
        if (seq.state === 'finished') {
            const end = ms(seq.ended_at);
            return { big: 'finished' + (end !== null ? ' ' + SL.whenText(end, nowMs) : ''), small: progressText(view.runs) };
        }
        if (seq.state === 'cancelled') return { big: 'cancelled', small: progressText(view.runs) };
        if (!isActive(seq.state)) return { big: '', small: '' };
        const eta = view.eta || {};
        if (onHold(view, opts)) {
            const was = ms(eta.was_due_at) !== null ? ms(eta.was_due_at) : ms(eta.finish_at);
            return { big: 'on hold', small: (was !== null ? 'was ~' + SL.whenText(was, nowMs) + ' · ' : '') + 'a new time when it resumes' };
        }
        const fin = ms(eta.finish_at);
        if (fin !== null) return { big: 'done ~' + SL.whenText(fin, nowMs), small: progressText(view.runs) };
        return { big: 'no estimate yet', small: progressText(view.runs) };
    }

    /** QC only: "Held before vial 12 · 23 waiting" (the first waiting sample's vial). */
    function heldText(runs) {
        const waiting = visible(runs).filter(r => r.state === 'waiting');
        const first = waiting.find(r => r.kind === 'sample');
        return first ? 'Held before vial ' + first.vial + ' · ' + waiting.length + ' waiting' : null;
    }

    /** The sequence's state in one pill: {text, tone}: tone '' | run | held | final.
        opts.qcOnly: QC only holds the samples ("Held before vial N · M waiting").
        opts.pcSequence: ChemStation is running a sequence started at the GC (v10.2). */
    const PC_TAG = 'sequence running at GC';
    const PC_RUN_TAG = 'run running at GC';
    const CS_RUN_TAG = 'ChemStation running';
    const RUNNING_ACQ = ['RUN', 'POSTRUN', 'INJECTING'];
    function statePill(view, opts) {
        const pc = !!(opts && opts.pcSequence);
        const pcRun = !pc && opts && opts.pcRun === 'run';
        const csRun = !pc && !pcRun && !!(opts && opts.csRunning);
        const tag = pc ? PC_TAG : (pcRun ? PC_RUN_TAG : (csRun ? CS_RUN_TAG : null));
        const withTag = (text, tone) => ({ text: tag ? text + ' · ' + tag : text, tone });
        const seq = view && view.sequence;
        if (!seq || seq.state === 'draft') {
            return tag ? { text: 'No hub sequence · ' + tag, tone: 'run' }
                       : { text: 'No sequence running', tone: '' };
        }
        // v9.5.1: the GC's PC writing a block and reading it back, said as it goes
        const prog = view.progress && typeof view.progress.text === 'string' && view.progress.text ? view.progress.text : null;
        if (seq.state === 'starting') return withTag('Starting · ' + (prog || 'waiting for the GC PC'), 'held');
        if (prog && seq.state === 'running' && !inFlight(view.runs)) return { text: 'Next block · ' + prog, tone: 'run' };
        if (seq.state === 'paused') return withTag('Paused', 'held');
        if (seq.state === 'finished') return withTag('Finished', 'final');
        if (seq.state === 'cancelled') return withTag('Cancelled', '');
        const held = opts && opts.qcOnly ? heldText(view.runs) : null;
        if (held) return withTag(held, 'held');
        const cur = inFlight(view.runs);
        if (cur) return { text: 'Running', tone: 'run' };
        const reason = view.gate && view.gate.reason;
        if (reason && reason !== 'go' && HOLD_WORDS[reason]) return withTag('Held · ' + HOLD_WORDS[reason], 'held');
        return { text: 'Running', tone: 'run' };
    }

    /** The run injecting: "26-1187 · vial 9", or (when no hub run is in flight and ChemStation
        reports an active run) "GC running · vial 9 · Data capture", or null. */
    function runningPill(runs, cs, nowMs) {
        const cur = inFlight(runs);
        if (cur) return cur.name + (Number.isInteger(cur.vial) ? ' · vial ' + cur.vial : '');
        const live = cs ? activeChemstationRun(cs, nowMs) : null;
        if (!live) return null;
        const parts = ['GC running'];
        if (Number.isInteger(live.vial)) parts.push('vial ' + live.vial);
        if (live.stage) parts.push(live.stage);
        return parts.join(' · ');
    }

    /** The sequence's latest judged QC: {text: "QC passed 10:41 am", tone: final|error} or null. */
    function qcPill(runs) {
        const judged = visible(runs).filter(r => r.kind === 'qc' && (verdictOf(r) === 'pass' || verdictOf(r) === 'fail'));
        if (!judged.length) return null;
        const r = judged.reduce((a, b) => ((b.position || 0) > (a.position || 0) ? b : a));
        const when = SL.hubClock(r.verdict.injection_dt) || clock12(ms(r.started_at));
        const ok = verdictOf(r) === 'pass';
        return { text: 'QC ' + (ok ? 'passed' : 'failed') + (when ? ' ' + when : ''), tone: ok ? 'final' : 'error' };
    }

    /** D17: "GC-2 can't reach the hub. It may run on its own up to vial 14 (AF26), then waits." */
    function leaseText(lease, runs, gcName) {
        if (!lease) return '';
        const r = (runs || []).find(x => x.id === lease.through_run_id);
        const upTo = lease.through_vial === null ? 'the next QC'
            : 'vial ' + lease.through_vial + (r ? ' (' + r.name + ')' : '');
        return (gcName || 'This GC') + " can't reach the hub. It may run on its own up to " + upTo + ', then waits.';
    }

    // ── the gate in plain sentences (master §3.4 Decision.reason) ──────────
    const REASONS = ['stopped', 'control-off', 'paused', 'run-in-progress', 'needs-a-person',
                     'waiting-qc', 'no-limits', 'qc-only', 'nothing-to-run', 'go'];
    const PAUSE_WORDS = {
        'qc-failed': 'a QC failed', stuck: 'the GC was stuck', error: 'ChemStation reported an error',
        'no-injection': 'a vial did not inject', 'external-run': 'a run was started at the PC',
        restarted: "the GC PC's agent restarted mid-run", refused: 'the GC PC refused to start a vial',
        failed: 'a vial did not start', unknown: "a run's outcome is unknown",
        'agent-offline': 'the GC PC stopped answering', 'no-chemstation': 'ChemStation was closed', person: 'paused by hand',
    };
    const LEASED_WHY = 'The GC may run this on its own until it checks in.';
    const IN_TABLE_WHY = "Loaded in ChemStation's table: use Remove selected, the table reloads after the current injection.";

    function pauseReasonText(code) {
        if (code === null || code === undefined || code === '') return '';
        return PAUSE_WORDS[code] || String(code);
    }

    function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

    function problemWords(run) {
        const base = !run ? 'it needs a decision'
            : run.state === 'refused' ? 'the GC PC refused to start it'
            : run.state === 'unknown' ? 'its outcome is unknown (the GC PC restarted while it ran)'
            : 'it did not start';
        return base + (run && run.state_detail ? ' (' + run.state_detail + ')' : '');
    }

    const PC_HEAD = 'ChemStation is running a sequence started at the GC';
    const PC_RUN_HEAD = 'ChemStation is running a run started at the GC';

    /** {text, tone: info|warn|bad, action: null|setup|resume|resolve|qc-only}.
        ctx = {gcName, runs, sequence, nowMs, pcSequence, pcRun, csRunning}. */
    function gateSentence(gate, ctx) {
        if (!gate || typeof gate !== 'object') return { text: '', tone: '', action: null };
        const c = ctx || {};
        const gc = c.gcName || 'this GC';
        const pc = !!c.pcSequence;
        const pcRun = !pc && c.pcRun === 'run';
        const csRun = !pc && !pcRun && !!c.csRunning;
        const activeHead = pc ? PC_HEAD : (pcRun ? PC_RUN_HEAD : (csRun ? 'ChemStation is currently running' : ''));
        const pcTail = activeHead ? ' ' + activeHead + '.' : '';
        const run = gate.run_id !== null && gate.run_id !== undefined ? (c.runs || []).find(r => r.id === gate.run_id) : null;
        const which = run ? 'vial ' + run.vial + ' (' + run.name + ')' : 'a run';
        switch (gate.reason) {
        case 'go': return { text: 'Starting the next vial.', tone: 'info', action: null };
        case 'stopped': return { text: 'This sequence has ended: nothing more will start.' + pcTail, tone: 'info', action: null };
        case 'control-off': {
            const item = Number.isInteger(gate.item) ? gate.item : null;
            // v9.2 (spec §25): the setup page's own line, by its title; item 2 also holds
            // while the names differ (its own line in part 3)
            const key = item ? U.setupKey(item) : null;
            let text;
            if (item === 2) {
                text = 'Remote control is off for ' + gc + " until ChemStation's log is found and " +
                       U.setupItemTitle('name', gc) + '.';
            } else if (key) {
                text = 'Remote control is off for ' + gc + ' until this setup line is done: ' + U.setupItemTitle(key, gc) + '.';
            } else {
                text = item ? 'Remote control is off for ' + gc + ": a setup line isn't done."
                            : 'Remote control is off for ' + gc + '. Turn it on in Setup.';
            }
            return { text: text + pcTail,
                     tone: 'warn', action: 'setup' };
        }
        case 'paused': {
            const s = c.sequence || {};
            const who = U.actorName(s.paused_by);
            const at = ms(s.paused_at);
            const why = pauseReasonText(s.pause_reason);
            const tail = activeHead ? '. ' + activeHead + '; resume once it ends.' : '. Resume when the cause is cleared.';
            return { text: 'Paused' + (who ? ' by ' + who : '') + (at !== null ? ' at ' + clock12(at) : '') + (why ? ': ' + why : '') +
                           tail, tone: 'warn', action: 'resume' };
        }
        case 'run-in-progress':
            return { text: (run ? cap(which) + ' is running.' : 'A run is in progress.') + ' The next vial starts when it ends.',
                     tone: 'info', action: null };
        case 'needs-a-person':
            return { text: cap(which) + ' needs a person: ' + problemWords(run) + '. ' +
                           (run && run.kind === 'qc' ? (run.state === 'unknown' ? 'Retry it, or say it ran.' : 'Retry it.')
                            : run && run.state === 'unknown' ? 'Retry it, skip it, or say it ran.' : 'Retry it or skip it.') + pcTail,
                     tone: 'bad', action: 'resolve' };
        case 'waiting-qc':
            return gate.late
                ? { text: 'The QC result of ' + which + ' is late. Re-run QC or treat it as failed.' + pcTail, tone: 'bad', action: 'resolve' }
                : { text: 'Waiting for the QC result of ' + which + ' before the next vial.' + pcTail, tone: 'info', action: null };
        case 'no-limits':
            return { text: "Can't judge the QC of " + which + ": LEM's limits are missing, incomplete or over 24 hours old. " +
                           'Re-run QC or treat it as failed.' + pcTail, tone: 'bad', action: 'resolve' };
        case 'qc-only': return { text: 'Customer samples wait: ' + gc + ' is QC only.' + pcTail, tone: 'bad', action: 'qc-only' };
        case 'nothing-to-run': return { text: 'Nothing left to run.' + pcTail, tone: 'info', action: null };
        default: return { text: 'The hub is holding the next vial (' + String(gate.reason) + ').' + pcTail, tone: 'warn', action: null };
        }
    }

    const RESOLVED_WORDS = { retry: 'sent back to retry', skip: 'skipped', ran: 'ran (marked by %)',
                             'rerun-qc': 'no result · QC re-run', 'treat-as-failed': 'treated as failed' };

    function _resolvedText(run) {
        const who = U.actorName(run.resolved_by);
        const words = RESOLVED_WORDS[run.resolution] || String(run.resolution);
        if (words.includes('%')) return who ? words.replace('%', who) : words.replace(' (marked by %)', '');
        return words + (who ? ' by ' + who : '');
    }

    function runMarks(run, lease) {
        const out = [];
        if (run.offline) out.push(MARK_WORDS.offline);
        if (isLeased(run, lease)) out.push(MARK_WORDS.leased);
        return out;
    }

    const WAITING_RESULT = 'Waiting for its result (normally a few minutes)';

    /** A QC that ended has no verdict yet and it is late: the hub's gate says so, or
        verdict_minutes (cs_settings, ctx.verdictMinutes) passed since it ended. */
    function verdictLate(run, c) {
        if (c.gate && c.gate.late && c.gate.run_id === run.id) return true;
        const end = ms(run.ended_at);
        return end !== null && typeof c.nowMs === 'number' && typeof c.verdictMinutes === 'number' &&
            c.nowMs - end >= c.verdictMinutes * 60000;
    }

    /** A run row's status: {text, tone: ''|run|final|held|error, marks: [str]}.
        ctx = {nowMs, starts (plannedStarts), cycleMin, qcOnly, gate, lease}. */
    function runStatus(run, ctx) {
        const c = ctx || {};
        const marks = runMarks(run, c.lease);
        const out = (text, tone) => ({ text, tone, marks });
        if (run.state === 'waiting') {
            if (c.starts && c.starts.has(run.id)) return out('starts ~' + clock12(c.starts.get(run.id)), '');
            if (c.qcOnly && run.kind === 'sample') return out('waits (QC only)', 'held');
            return out('waiting', '');
        }
        if (run.state === 'starting') return out('starting', 'run');
        if (run.state === 'running') {
            const st = ms(run.started_at);
            if (st === null) return out('running', 'run');
            const left = Math.round(SL.cycleOf(c.cycleMin) - (c.nowMs - st) / 60000);
            return out(left > 0 ? 'running · ' + left + ' min left' : 'running · ending soon', 'run');
        }
        if (run.resolution) return out(_resolvedText(run), '');
        if (NEEDS_PERSON.includes(run.state)) return out(problemWords(run), 'error');
        if (run.state === 'skipped') return out('skipped', '');
        if (run.state === 'removed') return out('removed', '');
        if (run.kind === 'qc') {
            const v = verdictOf(run);
            if (v === 'pass') return out('passed', 'final');
            if (v === 'fail') return out('failed · ' + (run.verdict.reason || 'outside LEM\'s limits'), 'error');
            if (v === 'no-verdict') return out('no verdict · ' + (run.verdict.reason || "LEM's limits are missing"), 'error');
            return verdictLate(run, c) ? out('result late', 'error') : out(WAITING_RESULT, 'held');
        }
        const end = ms(run.ended_at);
        return out(end !== null ? 'done ' + clock12(end) : 'done', '');
    }

    /** The row's way out (spec §10): [{action, label, confirm?, disabled?, why?}].
        ctx = {seqState, gate, lease}. A QC is never passed by hand. Exactly what
        sequences.resolve_run accepts (tests/fixtures/chemstation/resolve_cases.json):
        a run that did not run (failed, refused, unknown) is retried or skipped, and
        "it ran" when unknown; a QC is never skipped; re-run and treat-as-failed are
        for a QC that ENDED without a pass or fail verdict. */
    function runActions(run, ctx) {
        const c = ctx || {};
        if (!run || run.resolution) return [];
        if (NEEDS_PERSON.includes(run.state)) {
            const out = run.kind === 'qc' ? [{ action: 'retry', label: 'Retry' }]
                : [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }];
            if (run.state === 'unknown') out.push({ action: 'ran', label: 'It ran' });
            return out;
        }
        if (run.kind === 'qc' && run.state === 'ended') {
            // offered once the result is late or LEM's limits gave no verdict (the hub
            // accepts them earlier; the row says the result is coming until then)
            const v = verdictOf(run);
            if (v !== 'no-verdict' && (v !== null || !verdictLate(run, c))) return [];
            return [{ action: 'rerun-qc', label: 'Re-run QC' }, { action: 'treat-as-failed', label: 'Treat as failed', confirm: true }];
        }
        if (run.state === 'waiting' && isActive(c.seqState)) {
            if (isLeased(run, c.lease)) return [{ action: 'remove', label: 'Remove', disabled: true, why: LEASED_WHY }];
            if (isInTable(run, c.inTable)) return [{ action: 'remove', label: 'Remove', disabled: true, why: IN_TABLE_WHY }];
            return [{ action: 'remove', label: 'Remove' }];
        }
        return [];
    }

    /** May a waiting run be dragged to a new place? */
    function canMove(run, ctx) {
        const c = ctx || {};
        if (!run || run.state !== 'waiting' || !isActive(c.seqState)) return { ok: false, why: 'Only waiting runs move.' };
        if (isLeased(run, c.lease)) return { ok: false, why: LEASED_WHY };
        if (isInTable(run, c.inTable)) return { ok: false, why: IN_TABLE_WHY };
        return { ok: true, why: '' };
    }

    // ── v10.5.0: the selection bar (Remove selected posts /skip-runs) ──────
    /** A run row's checkbox: null (none) | {disabled, why}. Every waiting run of an active
        sequence has one; an offline-leased run's is disabled (the hub refuses it). */
    function selectState(run, ctx) {
        const c = ctx || {};
        if (!run || run.state !== 'waiting' || !isActive(c.seqState)) return null;
        return isLeased(run, c.lease) ? { disabled: true, why: LEASED_WHY } : { disabled: false, why: '' };
    }
    /** "Select all waiting": the ids that may be selected, in run order. */
    function selectableIds(runs, ctx) {
        return visible(runs).slice().sort((x, y) => (x.position || 0) - (y.position || 0))
            .filter(r => { const s = selectState(r, ctx); return !!s && !s.disabled; }).map(r => r.id);
    }
    /** Shift-click: every selectable id from the anchor to the target takes `on`; no
        anchor in the list: only the target. Returns the new selection (in `order`'s order
        first, then any others kept as they were). */
    function selectRange(selected, order, anchor, target, on) {
        const set = new Set(selected || []);
        const ids = order || [];
        const j = ids.indexOf(target);
        if (j < 0) return Array.from(set);
        const i = ids.indexOf(anchor);
        const span = i < 0 ? [target] : ids.slice(Math.min(i, j), Math.max(i, j) + 1);
        for (const id of span) { if (on) set.add(id); else set.delete(id); }
        return ids.filter(id => set.has(id)).concat(Array.from(set).filter(id => !ids.includes(id)));
    }
    /** After a redraw: only the ids that may still be selected. */
    function keepSelected(selected, runs, ctx) {
        const ok = new Set(selectableIds(runs, ctx));
        return (selected || []).filter(id => ok.has(id));
    }
    function removeSelectedText(n) { return 'Remove selected (' + n + ')'; }
    function _runs(n) { return n + ' run' + (n === 1 ? '' : 's'); }
    function removeSelectedConfirm(ids, inTable) {
        const n = (ids || []).length;
        const loaded = (ids || []).some(id => Array.isArray(inTable) && inTable.includes(id));
        return { title: 'Remove ' + n + ' selected run' + (n === 1 ? '' : 's') + '?', ok: 'Remove ' + _runs(n),
                 text: (n === 1 ? 'The selected run will not run.' : 'The selected runs will not run.') +
                       (loaded ? " Some are loaded in ChemStation's table: the run in progress finishes, then the updated table reloads." : '') +
                       ' Vials stay in the tray.' };
    }
    function removedText(res, n) {
        const r = res || {};
        const k = Array.isArray(r.removed) ? r.removed.length : n;
        return r.reloading_table || r.reload_queued
            ? 'Removed ' + _runs(k) + '; ChemStation reloads the updated table after the current injection.'
            : 'Removed ' + _runs(k) + '.';
    }

    /** v10.5.0 builder: "Before the next waiting run" only when every added row is a blank
        or a test run (sequences.FRONT_KINDS; the hub refuses others). */
    const FRONT_KINDS = ['blank', 'test'];
    function frontInsertOk(rows) {
        return Array.isArray(rows) && rows.length > 0 && rows.every(r => r && FRONT_KINDS.includes(r.kind));
    }

    /** A 409 {error, reason} from a run edit, in words. */
    function refusalText(body) {
        if (body && body.reason === 'qc-first') return 'Keep a QC before the samples: this would leave a sample with no QC before it.';
        if (body && body.reason === 'qc-skip') return "A QC run can't be skipped: re-run it, or treat it as failed.";
        if (body && body.reason === 'leased') return 'The GC may already be running this; wait until it checks in.';
        if (body && body.reason === 'in-table') {
            return "That run is loaded in ChemStation's table: remove it with Remove selected (the table reloads after the current " +
                   'injection), or pause the sequence first to move it.';
        }
        if (body && body.reason === 'unknown-runs') {
            return _str(body.error) || 'Choose It ran, Retry or Skip for the run whose outcome is unknown first: it may have injected.';
        }
        return body && body.error ? String(body.error) : 'The hub refused that.';
    }

    /** "90% Recovery" -> "90%"; the part after the last comma; others as they are. */
    function shortCut(test) {
        const tail = String(test || '').split(',').pop().trim();
        const m = /^(\d+)\s*%\s*recovery$/i.exec(tail);
        return m ? m[1] + '%' : tail;
    }

    function _num(v, digits) { return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : null; }

    /** A verdict's cuts for the banner: [{test, value, limits, ok}]. */
    function cutRows(verdict) {
        const cuts = verdict && Array.isArray(verdict.cuts) ? verdict.cuts : [];
        return cuts.filter(c => c && typeof c === 'object').map(c => {
            const low = _num(c.low, 2);
            const high = _num(c.high, 2);
            return { test: shortCut(c.test), value: _num(c.value, 1) || 'no value',
                     limits: low !== null && high !== null ? low + ' – ' + high : '—', ok: c.ok === true };
        });
    }

    // ── the QC view (GET /api/instruments/<iid>/qc) and the QC-only card ───
    const strOrNull = (v) => (typeof v === 'string' && v ? v : null);
    const objOrNull = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null);
    const arrOf = (v) => (Array.isArray(v) ? v.filter(x => x && typeof x === 'object') : []);

    /** GET /api/instruments/<iid>/qc -> the card's model. Reads (lane H qc_check.view):
        qc_only.{since, by, reason}|null, qc_only_ended_at, failed (the verdict that
        started QC only: {outcome, qc_name, injection_dt, at, cuts}), verdicts[] (newest
        first: the last passing QC before `failed` and the QC's name come from them),
        samples_before_fail[].{sample_id, lab_id, injection_dt}, batch ({batch_id, runs}
        or a list of runs), cal_runs[] (runs with sample_id), calibration.{sample_id,
        saved_by|by, saved_at|at}, pairing[], limits, can_end?, end_reason?. Also takes
        trigger, samples_before, qc_name, last_pass_at, lem_uid when present. */
    function fromQcView(body) {
        const b = objOrNull(body) || {};
        const verdicts = arrOf(b.verdicts);
        const trigger = objOrNull(b.failed) || objOrNull(b.trigger);
        const raw = b.batch;
        const batch = Array.isArray(raw) ? { id: null, runs: arrOf(raw) }
            : objOrNull(raw) ? { id: raw.batch_id === undefined ? null : raw.batch_id, runs: arrOf(raw.runs) } : null;
        let lastPass = strOrNull(b.last_pass_at);
        if (!lastPass && trigger && typeof trigger.injection_dt === 'string') {
            const p = verdicts.find(v => v.outcome === 'pass' && typeof v.injection_dt === 'string' && v.injection_dt < trigger.injection_dt);
            lastPass = p ? p.injection_dt : null;
        }
        const cal = objOrNull(b.calibration);
        return {
            qcOnly: objOrNull(b.qc_only), qcOnlyEndedAt: strOrNull(b.qc_only_ended_at),
            // LEM's current QC sample first (limits.qc_name), then the names the verdicts carry
            qcName: (objOrNull(b.limits) && strOrNull(b.limits.qc_name)) || strOrNull(b.qc_name) ||
                    (trigger && strOrNull(trigger.qc_name)) || (verdicts[0] && strOrNull(verdicts[0].qc_name)) || null,
            lemUid: strOrNull(b.lem_uid), limits: objOrNull(b.limits), trigger, lastPassAt: lastPass,
            batch, calRuns: arrOf(b.cal_runs),
            calibration: cal ? { sample_id: Number.isInteger(cal.sample_id) ? cal.sample_id : null,
                                 saved_by: strOrNull(cal.saved_by) || strOrNull(cal.by),
                                 saved_at: strOrNull(cal.saved_at) || strOrNull(cal.at) } : null,
            samplesBefore: arrOf(b.samples_before_fail || b.samples_before), pairing: arrOf(b.pairing),
            canEnd: typeof b.can_end === 'boolean' ? b.can_end : null, endReason: strOrNull(b.end_reason),
        };
    }

    function _failedCuts(verdict) {
        return (verdict && Array.isArray(verdict.cuts) ? verdict.cuts : []).filter(c => c && c.ok !== true);
    }

    /** The test that failed in the verdict that started QC only (the batch rows show it). */
    function focusTest(qc) {
        const bad = qc && qc.trigger && qc.trigger.outcome === 'fail' ? _failedCuts(qc.trigger) : [];
        return bad.length ? String(bad[0].test) : null;
    }

    /** The QC-only banner: {title, body, cutsHead, cuts} or null when QC only is off. */
    function bannerView(qc, ctx) {
        if (!qc || !qc.qcOnly) return null;
        const gc = (ctx && ctx.gcName) || 'This GC';
        const body = 'Only blanks, CAL, QC and test runs can run; customer samples wait.';
        const t = qc.trigger;
        if (t && t.outcome === 'fail') {
            const name = qc.qcName || 'The QC';
            const bad = _failedCuts(t).map(c => shortCut(c.test));
            const n = qc.samplesBefore.length;
            const lastPass = SL.hubClock(qc.lastPassAt);
            const since = lastPass ? 'the last good QC (' + lastPass + ')' : 'the last good QC';
            return {
                title: name + ' failed' + (bad.length ? ' (' + RS.listText(bad) + ' cut' + (bad.length === 1 ? '' : 's') + ')' : '') +
                       ': ' + gc + ' is QC only until someone ends it',
                body: body + (n ? ' The ' + n + ' sample' + (n === 1 ? '' : 's') + ' run between ' + since + ' and this one need' +
                                  (n === 1 ? 's' : '') + ' checking.' : ''),
                cutsHead: name + ' · ' + (SL.hubClock(t.injection_dt) || clock12(ms(t.at))),
                cuts: cutRows(t),
            };
        }
        const who = U.actorName(qc.qcOnly.by) || 'someone';
        const why = pauseReasonText(qc.qcOnly.reason);
        return { title: gc + ' is QC only until someone ends it',
                 body: body + ' Started by ' + who + (why ? ': ' + why : '') + '.', cutsHead: '', cuts: [] };
    }

    const BUSY = ['waiting', 'starting', 'running'];

    /** {ok, text}: QC only ends only when every QC in the newest batch passed (spec §11). */
    function endView(qc) {
        const runs = qc && qc.batch ? qc.batch.runs : [];
        const n = runs.length;
        // the server decides when it says so (can_end / end_reason); else the local rule below
        if (qc && typeof qc.canEnd === 'boolean') {
            if (!qc.canEnd && !qc.endReason) return { ok: false, text: 'Not yet: every QC in the last batch has to pass.' };
            if (!qc.canEnd) return { ok: false, text: cap(qc.endReason) + (/[.!?]$/.test(qc.endReason) ? '' : '.') };
            if (qc.canEnd) {
                const all = n > 0 && runs.every(r => verdictOf(r) === 'pass');
                return { ok: true, text: (all ? (n === 1 ? 'The QC in the last batch passed.' : 'All ' + n + ' QCs in the last batch passed.')
                                              : 'QC only can end now.') + ' Ending it is logged with your name.' };
            }
        }
        if (!n) return { ok: false, text: 'Run a QC batch first: every QC in it has to pass.' };
        const passed = runs.filter(r => verdictOf(r) === 'pass').length;
        if (passed === n) {
            return { ok: true, text: (n === 1 ? 'The QC in the last batch passed.' : 'All ' + n + ' QCs in the last batch passed.') +
                                     ' Ending it is logged with your name.' };
        }
        if (runs.some(r => verdictOf(r) === 'fail' || verdictOf(r) === 'no-verdict')) {
            return { ok: false, text: 'A QC in the last batch did not pass: calibrate or run another batch.' };
        }
        return { ok: false, text: 'Every QC in the last batch has to pass: ' + passed + ' of ' + n + ' so far. Ending it is logged with your name.' };
    }

    /** The card's three stages: done | on | todo. */
    function stagesView(qc) {
        const cal = qc ? qc.calRuns : [];
        const batch = qc && qc.batch ? qc.batch.runs : [];
        const calBusy = cal.some(r => BUSY.includes(r.state));
        const calDone = cal.some(r => r.state === 'ended');
        const end = endView(qc);
        return [
            { n: 1, label: 'Calibrate', note: 'optional, repeat', state: calBusy ? 'on' : (calDone ? 'done' : 'todo') },
            { n: 2, label: 'QC', note: '', state: end.ok ? 'done' : ((batch.length || !calBusy) ? 'on' : 'todo') },
            { n: 3, label: 'End QC only', note: '', state: end.ok ? 'on' : 'todo' },
        ];
    }

    /** The CAL runs since QC only began: time, peaks, the GC's calibration now, Open. */
    function calRowsView(qc, ctx) {
        const c = ctx || {};
        const cal = qc && qc.calibration;
        return (qc ? qc.calRuns : []).map((r, i) => {
            const start = ms(r.started_at);
            const isNow = !!(cal && r.sample_id !== null && r.sample_id !== undefined && cal.sample_id === r.sample_id);
            let peaks;
            if (isNow) {
                const who = U.actorName(cal.saved_by);
                const at = clock12(ms(cal.saved_at));
                peaks = 'saved' + (at ? ' ' + at : '') + (who ? ' by ' + who : '') + ' · ' + (c.gcName || 'this GC') + "'s calibration now";
            } else if (r.state === 'ended') peaks = Number.isInteger(r.sample_id) ? 'peaks not saved' : 'result not in the hub yet';
            else peaks = BUSY.includes(r.state) ? (r.state === 'waiting' ? 'waiting' : 'running') : String(r.state);
            return { label: 'CAL ' + (i + 1), time: start !== null ? clock12(start) : '', peaks, current: isNow,
                     href: Number.isInteger(r.sample_id)
                         ? '/calibration?instrument=' + encodeURIComponent(c.iid || '') + '&sample=' + r.sample_id : null };
        });
    }

    /** The newest QC batch: each run's time and result (the cut that failed before, when known). */
    function batchRowsView(qc, ctx) {
        const c = ctx || {};
        const name = c.qcName || 'QC';
        return (qc && qc.batch ? qc.batch.runs : []).map((r, i) => {
            const label = name + ' ' + (i + 1);
            const start = ms(r.started_at);
            if (IN_FLIGHT.includes(r.state)) {
                const left = start === null ? null : Math.round(SL.cycleOf(c.cycleMin) - (c.nowMs - start) / 60000);
                return { label, time: 'running', result: left !== null && left > 0 ? '~' + left + ' min left' : 'ending soon', tone: 'run' };
            }
            const time = start !== null ? clock12(start) : '';
            if (r.state === 'waiting') return { label, time, result: 'waiting', tone: '' };
            const v = verdictOf(r);
            const focus = c.focusTest && r.verdict && Array.isArray(r.verdict.cuts)
                ? r.verdict.cuts.find(x => x && x.test === c.focusTest) : null;
            const tail = focus && typeof focus.value === 'number' ? ' · ' + shortCut(focus.test) + ' ' + focus.value.toFixed(1) : '';
            if (v === 'pass') return { label, time, result: 'passed' + tail, tone: 'final' };
            if (v === 'fail') return { label, time, result: 'failed' + tail, tone: 'error' };
            if (v === 'no-verdict') return { label, time, result: 'no verdict', tone: 'error' };
            return { label, time, result: 'waiting for its result', tone: 'held' };
        });
    }

    /** The samples that ran before the failed QC (the hub's list). */
    function beforeView(qc) {
        const list = qc ? qc.samplesBefore : [];
        const n = list.length;
        if (!n) return { count: 0, title: 'No samples before the failed QC', text: 'No customer samples ran between the last good QC and the failed one.' };
        const ids = list.map(s => String(s.lab_id || s.sample_id));
        const span = n <= 3 ? ids.join(', ') : ids[0] + ' … ' + ids[n - 1];
        return { count: n, title: n === 1 ? 'The sample before the failed QC' : 'The ' + n + ' samples before the failed QC',
                 text: span + ' · their results are kept and marked "ran before a failed QC".' };
    }

    // ── the GC's live state (GET /api/instruments/<iid>/chemstation) ──────
    /** -> {block, ageS, live, state, since, timeInStateS, abortSupported, readAt}.
        Reads (lane H): block (the agent's chemstation block), age_s, live, state,
        since, time_in_state_s. The GC's cs_settings come from GET …/run-setup. */
    function fromChemstation(body, readAtMs) {
        const b = objOrNull(body) || {};
        const block = objOrNull(b.block);
        const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
        return {
            block, ageS: num(b.age_s), live: b.live === true ? true : (b.live === false ? false : null),
            state: strOrNull(b.state), since: strOrNull(b.since), timeInStateS: num(b.time_in_state_s),
            abortSupported: !!(block && block.abort_supported === true), readAt: readAtMs,
            bridgeLocked: strOrNull(b.bridge_locked),       // v9.0.1: the lock's reason, or null
            statusAgeS: num(b.run_status_age_s),            // v10.1.1: the run status's age (GC clock + hub's since)
        };
    }

    function durationWords(seconds) {
        const s = Math.max(0, Math.round(seconds));
        if (s < 60) return s + ' s';
        const m = Math.floor(s / 60);
        if (m < 60) return m + ' min';
        return Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0') + ' min';
    }

    const BRIDGE_WORDS = {
        disabled: "The bridge is off on the GC PC (its agent.json).", 'no-chemstation': 'ChemStation is not running on the GC PC.',
        'dde-error': "The GC PC can't talk to ChemStation (a DDE error).", 'cp-busy-stuck': 'ChemStation has been busy for over a minute.',
    };

    /** The GC's live state in one line: {text, tone: ''|final|held|error}.
        settings: the GC's cs_settings (null when not known yet: no bridge check).
        locked: the run setup answer's bridge_locked (v9.0.1: the lock's reason, shown
        instead of "turn it on", which can't be done while it holds), or null; the GC's
        own answer (cs.bridgeLocked) says it too, so no fallback blames agent.json. */
    /** v9.1 (spec §24): the state read from ChemStation's own log; PRERUN with no
        sequence on is Ready (idle), never a stuck GC. */
    // ── v9.5.2: what ChemStation is doing now (Ryan: "data capture: time elapsed:" with a
    //    timer), from the agent's stage and ChemStation's own RT ─────────────────────
    function localMs(text) {
        const m = typeof text === 'string' && text.match(/^(\d{4})-(\d\d)-(\d\d)[ T](\d\d):(\d\d):(\d\d)$/);
        return m ? Date.UTC(+m[1], m[2] - 1, +m[3], +m[4], +m[5], +m[6]) : null;   // compared only with each other
    }
    /** "Data capture · 6:18 of about 11:36 · vial 1 (Blank)": the run time counts on
        from when the page read it (the GC's reading plus the seconds between it and the
        GC's poll; never the browser's clock against the GC's); `nameOf(vial)` names it;
        past AGE_SHOWN_S without word, how old it is. Null without a stage. */
    // the agent's status arrives with its 30 s heartbeat: older than this only when one is
    // missed (v9.6's STALE_S is the same 50 s)
    const AGE_SHOWN_S = 50;
    const LIVE_SECONDS = 90;       // matches live.LIVE_SECONDS on the hub
    function csBlockLive(cs, nowMs) {
        if (!cs || cs.live !== true || !cs.block) return false;
        if (typeof cs.ageS === 'number' && typeof cs.readAt === 'number' && typeof nowMs === 'number') {
            if (cs.ageS + Math.max(0, (nowMs - cs.readAt) / 1000) > LIVE_SECONDS) return false;
        }
        return true;
    }
    /** v10.2 / v10.3.2: 'sequence' | 'run' | null when a live GC PC reports a PC-started run. */
    function pcRunKind(cs, nowMs) {
        if (!csBlockLive(cs, nowMs)) return null;
        const k = cs.block.pc_run;
        return k === 'sequence' || k === 'run' ? k : null;
    }
    /** v10.2: true when a live GC PC reports ChemStation is running a sequence started at the GC.
        Stale status (hub said live=false, or browser aged past LIVE_SECONDS) is never current. */
    function hasPcSequence(cs, nowMs) {
        return pcRunKind(cs, nowMs) === 'sequence';
    }
    /** v10.3.2: what ChemStation is actively running right now from its live log (sequence or
        single run, whether started by the hub, at the PC, or after a restart/timeout), or null. */
    function activeChemstationRun(cs, nowMs) {
        if (!csBlockLive(cs, nowMs)) return null;
        const b = cs.block;
        if (b.bridge && b.bridge !== 'ok') return null;
        const pc = b.pc_run === 'sequence' || b.pc_run === 'run' ? b.pc_run : null;
        const seqOn = b.sequence_on === 1;
        const acqRun = RUNNING_ACQ.includes(b.acq_status);
        if (!pc && !seqOn && !acqRun) return null;
        const rawDf = pc ? _pcFile(b) : (typeof b.data_file === 'string' && b.data_file ? b.data_file.replace(/\.D$/i, '') : null);
        return {
            kind: seqOn || pc === 'sequence' ? 'sequence' : 'run',
            pc,
            vial: Number.isInteger(b.vial) ? b.vial : null,
            stage: typeof b.stage === 'string' && b.stage ? b.stage : null,
            dataFile: rawDf,
            method: typeof b.method === 'string' && b.method ? b.method : null,
        };
    }
    function _pcFile(b) {
        return b && typeof b.pc_data_file === 'string' && b.pc_data_file ? b.pc_data_file : null;
    }
    function _pcRunTextWith(cs, nowMs, kind) {
        const b = cs.block;
        const head = kind === 'run' ? PC_RUN_HEAD : PC_HEAD;
        const file = _pcFile(b);
        const rs = runStatusText(cs, nowMs, file ? () => file : null);
        if (rs) return head + ' · ' + rs + (!Number.isInteger(b.vial) && file ? ' · ' + file : '');
        const parts = [head];
        if (Number.isInteger(b.vial)) parts.push('vial ' + b.vial + (file ? ' (' + file + ')' : ''));
        else if (file) parts.push(file);
        const age = runStatusAgeS(cs, nowMs);
        if (age > AGE_SHOWN_S) parts.push('as of ' + durationWords(age) + ' ago');
        return parts.join(' · ');
    }
    function _pcRunWordsWith(cs, kind) {
        const b = cs.block;
        const head = kind === 'run' ? PC_RUN_HEAD : PC_HEAD;
        const file = _pcFile(b);
        const rs = runStatusWords(cs, file ? () => file : null);
        if (rs) return head + ' · ' + rs + (!Number.isInteger(b.vial) && file ? ' · ' + file : '');
        const parts = [head];
        if (Number.isInteger(b.vial)) parts.push('vial ' + b.vial + (file ? ' (' + file + ')' : ''));
        else if (file) parts.push(file);
        return parts.join(' · ');
    }
    /** v10.3.2: PC-started sequence or single run text, when fresh, else null. */
    function pcRunText(cs, nowMs) {
        const k = pcRunKind(cs, nowMs);
        return k ? _pcRunTextWith(cs, nowMs, k) : null;
    }
    /** v10.3.2: live-region version of pcRunText (never the ticking timer). */
    function pcRunWords(cs) {
        if (!cs || cs.live !== true || !cs.block) return null;
        const k = cs.block.pc_run;
        return k === 'sequence' || k === 'run' ? _pcRunWordsWith(cs, k) : null;
    }
    /** v10.2: "ChemStation is running a sequence started at the GC · Data capture · 6:18 of about
        11:36 · vial 39 (GC2_R000099)" when fresh, else null. Never names the vial from a hub sequence. */
    function pcSequenceText(cs, nowMs) {
        return hasPcSequence(cs, nowMs) ? _pcRunTextWith(cs, nowMs, 'sequence') : null;
    }
    /** v10.2: live-region version of pcSequenceText (stage/vial/file only, never the ticking timer). */
    function pcSequenceWords(cs) {
        if (!cs || cs.live !== true || !cs.block || cs.block.pc_run !== 'sequence') return null;
        return _pcRunWordsWith(cs, 'sequence');
    }
    /** v10.1: seconds into the run now (ChemStation's RT, plus the seconds between it and the
        GC's poll, plus the time since the page read it), or null: the one rule behind the
        line's timer and the round tray's ring, bar and timeline fill. */
    /** v10.1.1: the run status's age now (s): the hub's statusAgeS (its age on the GC's own
        clock when sent, plus the hub's own time since: cs_status.run_status_age_s), else the
        block's age (ageS), plus this page's time since it read it. Never a browser clock against
        any server or GC stamp (the hub's one-clock rule). */
    function runStatusAgeS(cs, nowMs) {
        if (!cs) return 0;
        const base = typeof cs.statusAgeS === 'number' ? cs.statusAgeS : (typeof cs.ageS === 'number' ? cs.ageS : 0);
        const since = typeof cs.readAt === 'number' ? Math.max(0, (nowMs - cs.readAt) / 1000) : 0;
        return base + since;
    }
    function runElapsedS(cs, nowMs) {
        const b = cs && cs.block;
        if (!b || typeof b.run_time_min !== 'number') return null;
        // RT, then the GC's own seconds from its RT line to its poll (one clock);
        // add the age only while fresh (past AGE_SHOWN_S, freeze at the reading's value
        // so "as of N min ago" never keeps counting up as if live)
        const at = localMs(b.run_time_at), polled = localMs(b.polled_at);
        const lag = at !== null && polled !== null ? Math.max(0, (polled - at) / 1000) : 0;
        const age = runStatusAgeS(cs, nowMs);
        return b.run_time_min * 60 + lag + (age > AGE_SHOWN_S ? 0 : age);
    }
    /** v10.4.1: seconds elapsed in the current ChemStation state (acq_status_since -> polled_at
        on the GC's own clock, plus fresh browser tick), for stages without RT= (Injecting, Getting ready). */
    function stageElapsedS(cs, nowMs) {
        const b = cs && cs.block;
        if (!b || !b.acq_status_since || !b.polled_at) return null;
        const since = localMs(b.acq_status_since), polled = localMs(b.polled_at);
        if (since === null || polled === null) return null;
        const age = runStatusAgeS(cs, nowMs);
        return Math.max(0, (polled - since) / 1000) + (age > AGE_SHOWN_S ? 0 : age);
    }
    /** v10.4.1: expected duration (minutes) of the current ChemStation run phase from the
        method file (IQ1.MTH / I7673.MTH method_timings), falling back to expected_run_min. */
    function stageExpectedMin(cs) {
        const b = cs && cs.block;
        if (!b || typeof b.stage !== 'string' || !b.stage) return null;
        const s = b.stage;
        const mt = b.method_timings && typeof b.method_timings === 'object' ? b.method_timings : null;
        if (s === 'Data capture') {
            if (mt && typeof mt.run_min === 'number' && mt.run_min > 0) return mt.run_min;
            return typeof b.expected_run_min === 'number' && b.expected_run_min > 0 ? b.expected_run_min : null;
        }
        if (s.startsWith('Post-run')) {
            if (mt && typeof mt.postrun_min === 'number') return mt.postrun_min > 0 ? mt.postrun_min : 0.5;
            return typeof b.expected_run_min === 'number' && b.expected_run_min > 0 ? b.expected_run_min : null;
        }
        if (s === 'Injecting') {
            return mt && typeof mt.inject_min === 'number' && mt.inject_min > 0 ? mt.inject_min : 0.75;
        }
        if (s === 'Getting ready (GC not ready yet)' || s === 'Waiting for the GC to be ready') {
            if (mt && typeof mt.notready_min === 'number' && mt.notready_min > 0) return mt.notready_min;
            if (mt && typeof mt.equil_min === 'number' && mt.equil_min > 0) return mt.equil_min;
            return 3.0;
        }
        return null;
    }
    function runStatusText(cs, nowMs, nameOf) {
        const b = cs && cs.block;
        if (!b || typeof b.stage !== 'string' || !b.stage) return null;
        const parts = [b.stage];
        const el = runElapsedS(cs, nowMs);
        if (el !== null) {
            let p = clockWords(el);
            const expMin = stageExpectedMin(cs);
            if (typeof expMin === 'number' && expMin > 0) p += ' of about ' + clockWords(expMin * 60);
            parts.push(p);
        }
        if (Number.isInteger(b.vial)) {
            const name = typeof nameOf === 'function' ? nameOf(b.vial) : null;
            parts.push('vial ' + b.vial + (name ? ' (' + name + ')' : ''));
        }
        const age = runStatusAgeS(cs, nowMs);
        if (age > AGE_SHOWN_S) parts.push('as of ' + durationWords(age) + ' ago');
        return parts.join(' · ');
    }

    /** v10.1: the run status for a live region: the stage and the vial, never the ticking
        timer or "as of": a screen reader hears it only when ChemStation's stage moves on. */
    function runStatusWords(cs, nameOf) {
        const b = cs && cs.block;
        if (!b || typeof b.stage !== 'string' || !b.stage) return null;
        const parts = [b.stage];
        if (Number.isInteger(b.vial)) {
            const name = typeof nameOf === 'function' ? nameOf(b.vial) : null;
            parts.push('vial ' + b.vial + (name ? ' (' + name + ')' : ''));
        }
        return parts.join(' · ');
    }

    function logStateText(cs, nowMs, nameOf) {
        const b = cs.block;
        if (cs.live === false) return { text: 'No word from the GC PC for ' + durationWords(cs.ageS || 0) + '.', tone: 'error' };
        if (b.bridge !== 'ok') {
            const why = (typeof b.detail === 'string' && b.detail) || BRIDGE_WORDS[b.bridge] || 'ChemStation was not found';
            return { text: why.replace(/\.$/, '') + '.', tone: 'error' };
        }
        const pc = pcRunText(cs, nowMs);
        if (pc) return { text: pc, tone: b.acq_status === 'ERROR' ? 'error' : 'final' };
        const rs = runStatusText(cs, nowMs, nameOf);
        if (rs) return { text: rs, tone: b.acq_status === 'ERROR' ? 'error' : 'final' };
        const seq = b.sequence_on === 1;
        const st = b.acq_status || 'status unknown';
        const parts = ['ChemStation ' + (st === 'PRERUN' && !seq ? 'Ready' : st)];
        if (seq) parts.push('sequence running');
        if (b.method) parts.push('method ' + b.method);
        if (cs.timeInStateS !== null) {
            const extra = typeof cs.readAt === 'number' ? Math.max(0, (nowMs - cs.readAt) / 1000) : 0;
            parts.push('for ' + durationWords(cs.timeInStateS + extra));
        }
        return { text: parts.join(' · '), tone: st === 'ERROR' ? 'error' : 'final' };
    }

    function gcStateText(cs, nowMs, settings, locked, nameOf) {
        const lock = (typeof locked === 'string' && locked) ? locked : (cs && cs.bridgeLocked) || null;
        if (cs && cs.block && cs.block.service === 'log') return logStateText(cs, nowMs, nameOf);
        if (lock) {
            // v9.0.1's lock: the DDE bridge can't be turned on, so the line is about the log
            if (settings && settings.log_bridge === true) return { text: "Waiting for the GC PC to read ChemStation's log.", tone: 'held' };
            return { text: "Not reading ChemStation's log for this GC: turn it on in Setup.", tone: '' };
        }
        if (settings && settings.bridge_enabled !== true) {
            return { text: "Not reading ChemStation's status for this GC: turn it on in Setup.", tone: '' };
        }
        if (!cs) return { text: "No word yet from this GC's PC about ChemStation.", tone: 'held' };
        const b = cs.block;
        if (!b) return { text: "The GC PC hasn't reported ChemStation yet.", tone: 'held' };
        if (cs.live === false) return { text: 'No word from the GC PC for ' + durationWords(cs.ageS || 0) + '.', tone: 'error' };
        if (b.bridge !== 'ok') return { text: BRIDGE_WORDS[b.bridge] || 'The bridge reports ' + String(b.bridge) + '.', tone: 'error' };
        const parts = ['ChemStation ' + (b.acq_status || 'status unknown')];
        if (b.method) parts.push('method ' + b.method);
        if (cs.timeInStateS !== null) {
            const extra = typeof cs.readAt === 'number' ? Math.max(0, (nowMs - cs.readAt) / 1000) : 0;
            parts.push('for ' + durationWords(cs.timeInStateS + extra));
        }
        if (b.sample) parts.push('sample ' + b.sample);
        return { text: parts.join(' · '), tone: b.acq_status === 'ERROR' || b.acq_status === 'BREAK' ? 'error' : 'final' };
    }

    // ── v9.5.2: a sequence start in stages (Ryan: "it took forever to start and that
    //    needs a loading bar too"), worded from the hub's start_stage ─────────────
    const EMPTY_TABLE_LABEL = "Empty ChemStation's table (a copy is kept)";
    const PUT_BACK_LABEL = 'Put that table back';

    function agoWords(sec) {
        const s = Math.max(0, Math.round(sec));
        if (s < 60) return s + ' s';
        const m = Math.floor(s / 60), r = s % 60;
        return m + ' min' + (r ? ' ' + r + ' s' : '');
    }
    function clockWords(sec) {
        const s = Math.max(0, Math.round(sec));
        return Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0');
    }

    /** The hub's start_stage -> {step, text, slow, action}, its time moving on from when
        the page read it (``loadedMs``): never the browser's clock against the hub's. */
    function stageView(stage, nowMs, loadedMs) {
        if (!stage || typeof stage !== 'object' || typeof stage.text !== 'string') return null;
        const since = (Number(stage.since_s) || 0) + Math.max(0, ((nowMs || 0) - (loadedMs || nowMs || 0)) / 1000);
        let text = stage.text;
        if (stage.n === 1) text += ' (' + agoWords(since) + ' ago)';
        if (stage.n === 4) text += ' (' + clockWords(since) + ' so far)';
        return { step: stage.n, text, slow: typeof stage.slow === 'string' && stage.slow ? stage.slow : null,
                 action: stage.action || null };
    }

    /** v10.1: a start stage for a live region: its words and any "slow" note, never its
        ticking "(N s ago)" / "(m:ss so far)". */
    function stageWords(stage) {
        if (!stage || typeof stage !== 'object' || typeof stage.text !== 'string') return null;
        return stage.text + (typeof stage.slow === 'string' && stage.slow ? ' · ' + stage.slow : '');
    }

    /** "Empty ChemStation's table": the confirmation names the rows and whether a sequence is on. */
    function emptyTableConfirm(lab, gc) {
        const first = (lab.first || []).join(', ') + (lab.count > (lab.first || []).length ? ' …' : '');
        return "ChemStation's table on " + gc + ' holds ' + lab.count + ' row' + (lab.count === 1 ? '' : 's') +
            (first ? ': ' + first : '') + (lab.seq_on ? ' A sequence is on in ChemStation: it is not emptied while one runs.'
                                                     : ' No sequence is on.') +
            ' ' + gc + "'s computer keeps a copy first, empties the table only while ChemStation is idle with no " +
            'window open, and the hub then resumes this sequence. The copy can be put back with ' + PUT_BACK_LABEL + '.';
    }

    /** An instrument card's run line from its /api/instruments row's `chemstation`
        (cs_status.live_summary: {state, since, sequence_id, gate_reason, eta, qc_only,
        service, sequence_on, pc_run, pc_data_file}). */
    function cardText(s, nowMs, opts) {
        if (!s || typeof s !== 'object') return '';
        const parts = [];
        if (s.qc_only) parts.push('QC only');
        // v10.1: on the Instruments cards the round tray's line says the start's stage and
        // what ChemStation is doing now (opts.trayShows): this line never repeats them
        const tray = !!(opts && opts.trayShows);
        const pcKind = (s.pc_run === 'sequence' || s.pc_run === 'run') && (!opts || opts.agentLive !== false) ? s.pc_run : null;
        const sv = tray ? null : stageView(s.start_stage, nowMs, nowMs);
        if (sv && sv.step !== 5 && s.sequence_id !== null && s.sequence_id !== undefined && !pcKind) {
            return (s.qc_only ? 'QC only · ' : '') + sv.text + (sv.slow ? ' · ' + sv.slow : '');
        }
        if (pcKind) {
            if (s.sequence_id !== null && s.sequence_id !== undefined) {
                const r = s.gate_reason;
                if (!r || r === 'go' || r === 'run-in-progress') parts.push('sequence running');
                else if (r === 'qc-only') parts.push('samples wait');
                else parts.push('held · ' + (HOLD_WORDS[r] || String(r)));
            } else {
                parts.push('no hub sequence');
            }
            if (tray) {
                parts.push(pcKind === 'run' ? PC_RUN_TAG : PC_TAG);
            } else {
                const rs = s.run_status || {};
                const cs = { live: true,
                             block: Object.assign({}, rs, { pc_run: s.pc_run, pc_data_file: s.pc_data_file || null }),
                             readAt: typeof rs.read_at === 'number' ? rs.read_at : nowMs,
                             statusAgeS: typeof rs.age_s === 'number' ? rs.age_s : 0 };
                parts.push(pcRunText(cs, nowMs) || (pcKind === 'run' ? PC_RUN_HEAD : PC_HEAD));
            }
            return parts.join(' · ');
        }
        // v9.5.2: what ChemStation is doing now, as of its last reading
        const rs = !tray && s.run_status && s.run_status.stage
            ? runStatusText({ block: s.run_status, readAt: typeof s.run_status.read_at === 'number' ? s.run_status.read_at : nowMs,
                              statusAgeS: typeof s.run_status.age_s === 'number' ? s.run_status.age_s : 0 }, nowMs) : null;
        if (rs) return (s.qc_only ? 'QC only · ' : '') + rs;
        if (s.sequence_id !== null && s.sequence_id !== undefined) {
            const r = s.gate_reason;
            if (!r || r === 'go' || r === 'run-in-progress') parts.push('sequence running');
            else if (r === 'qc-only') parts.push('samples wait');
            else parts.push('held · ' + (HOLD_WORDS[r] || String(r)));
            const fin = s.eta && !s.eta.on_hold ? ms(s.eta.finish_at) : null;
            if (fin !== null) parts.push('done ~' + SL.whenText(fin, nowMs));
        } else if (s.service === 'log') {
            // v9.1 (spec §24): ChemStation's own sequence, worded as on the run page
            const seq = s.sequence_on === 1;
            if (s.state) parts.push('ChemStation ' + (s.state === 'PRERUN' && !seq ? 'Ready' : s.state));
            parts.push(seq ? 'sequence running' : 'no sequence');
        } else {
            if (s.state) parts.push('ChemStation ' + s.state);
            parts.push('no sequence');
        }
        return parts.join(' · ');
    }

    /** v10.2.1: prominent Run-page alert when a sequence failed to load because
        ChemStation wasn't in focus, was minimized, had a dialog open, or didn't
        answer. Returns null when nothing needs attention or when another card
        (someone's table, a local PC sequence) already owns the message. */
    function chemstationAlert(view, ctx) {
        const seq = view && view.sequence;
        if (!seq || !isActive(seq.state)) return null;
        const runs = Array.isArray(view.runs) ? view.runs : [];
        const gateId = view.gate && view.gate.run_id !== null && view.gate.run_id !== undefined ? view.gate.run_id : null;
        let run = gateId !== null ? runs.find(r => r.id === gateId && NEEDS_PERSON.includes(r.state) && !r.resolution) : null;
        if (!run) run = runs.find(r => NEEDS_PERSON.includes(r.state) && !r.resolution) || null;
        if (!run) return null;
        const detail = typeof run.state_detail === 'string' ? run.state_detail.trim() : '';
        if (!detail) return null;
        const low = detail.toLowerCase();
        // Someone's table has the dedicated Empty Table action; local PC sequence/run has its own indicator
        if (low.includes("holds a sequence the hub didn't write") || low.includes('running a sequence started at the gc') ||
                low.includes('running a run started at the gc')) {
            return null;
        }
        const gc = (ctx && ctx.gcName) || 'this GC';
        const needsResume = seq.state === 'paused';
        const actionLabel = needsResume ? 'Retry & resume' : 'Retry this run';
        const runLabel = run.kind === 'qc' ? 'the QC sample' : String(run.name || 'this run');
        let kind, title, summary, steps, canRetry = true;
        if (ctx && ctx.csRunning) {
            kind = 'already-running';
            canRetry = false;
            title = 'ChemStation is already running on ' + gc;
            const liveLine = typeof ctx.csRunText === 'string' && ctx.csRunText ? ' (' + ctx.csRunText + ')' : '';
            summary = 'The hub marked ' + (Number.isInteger(run.vial) ? 'vial ' + run.vial + ' (' + runLabel + ')' : runLabel) +
                ' as ' + run.state + ', but ChemStation\'s live log shows a run is actively in progress on ' + gc + liveLine + '.';
            steps = [
                'Check ChemStation on ' + gc + "'s computer — your current run is still going and its data files will still be collected.",
                'Wait until ChemStation finishes (or stop it at the GC PC) before retrying or resuming from the hub.',
                'Once ChemStation is Ready, resolve the run in the list below or retry/resume.',
            ];
        } else if (/minimized|minimised|could not be restored/.test(low)) {
            kind = 'focus';
            title = 'ChemStation is minimized on ' + gc;
            summary = "The sequence couldn't load on " + gc + " because ChemStation is minimized on the GC computer and couldn't be restored automatically.";
            steps = [
                'On ' + gc + "'s computer, click ChemStation in the taskbar to bring its window to the front.",
                'Close any pop-up or dialog window inside ChemStation if one is open.',
                'Click "' + actionLabel + '" below to send the sequence again.',
            ];
        } else if (/not in focus|brought to the front|online main window wasn't found/.test(low)) {
            kind = 'focus';
            title = "ChemStation isn't in focus on " + gc;
            summary = "The sequence couldn't load on " + gc + " because ChemStation wasn't in front on the GC computer.";
            steps = [
                'On ' + gc + "'s computer, click ChemStation so its window is in front (not minimized or behind the browser).",
                'Close any pop-up or dialog window inside ChemStation if one is open.',
                'Click "' + actionLabel + '" below to send the sequence again.',
            ];
        } else if (/sampler module error report/.test(low)) {
            kind = 'dialog';
            title = 'Sampler Module Error Report is open on ' + gc;
            summary = "ChemStation's autosampler popped up a \"Sampler Module Error Report\" prompt (asking to return the vial after an abort or sampler fault). ChemStation won't finish stopping or accept a new sequence until someone answers it at the GC computer.";
            steps = [
                'On ' + gc + "'s computer, check the autosampler tray/turret and answer the Sampler Module Error Report pop-up (click OK / Return Vial).",
                "To avoid this pop-up on future aborts, turn off Sample Overlap in ChemStation's injector method and increase the GC's abort wait past its post-injection washes.",
                'Click "' + actionLabel + '" below once ChemStation is Ready.',
            ];
        } else if (/window is open at the pc|main window is disabled|prompt open at the pc/.test(low)) {
            kind = 'dialog';
            title = 'A ChemStation window is blocking ' + gc;
            summary = "The sequence couldn't load while a dialog or table window is open in ChemStation.";
            steps = [
                'On ' + gc + "'s computer, bring ChemStation to the front and close the open window or dialog.",
                'Click "' + actionLabel + '" below to send the sequence again.',
            ];
        } else if (/own processor \(cp\) didn't answer|didn't answer within 3 s|withdrew it|sequence can't start now|did not start the sequence/.test(low)) {
            kind = 'cp-busy';
            title = "ChemStation didn't answer on " + gc;
            summary = "The sequence didn't load because ChemStation wasn't ready to take commands — it may not be in focus, or a window or dialog may be open on the GC computer.";
            steps = [
                'On ' + gc + "'s computer, click ChemStation to bring it to the front.",
                'Close any open dialog (such as Sequence Table, Sample Info, or a message prompt).',
                'Click "' + actionLabel + '" below to send the sequence again.',
            ];
        } else {
            kind = 'load-error';
            title = "Sequence couldn't load on " + gc;
            summary = (Number.isInteger(run.vial) ? 'Vial ' + run.vial + ' (' + runLabel + ')' : cap(runLabel)) + ' did not start.';
            steps = [
                'Check the issue reported by ' + gc + "'s computer below.",
                'Click "' + actionLabel + '" below once it is cleared.',
            ];
        }
        return {
            kind, title, summary, detail, steps,
            runId: run.id,
            vial: Number.isInteger(run.vial) ? run.vial : null,
            runLabel,
            needsResume,
            actionLabel,
            canRetry,
        };
    }

    function _gcClockOffsetMs(cs, nowMs) {
        const b = cs && cs.block;
        const polled = b ? localMs(b.polled_at) : null;
        if (polled === null || typeof nowMs !== 'number') return null;
        const age = runStatusAgeS(cs, nowMs);
        return nowMs - age * 1000 - polled;
    }
    function _gcLocalToMs(text, offsetMs) {
        const lm = localMs(text);
        if (lm !== null && offsetMs !== null) return Math.round(lm + offsetMs);
        const parsed = ms(text);
        return parsed;
    }

    function _inferCsKind(name, sampleType) {
        const s = String(name || '').trim().toUpperCase();
        if (s) {
            if (s === 'BLANK' || s.startsWith('BLANK ') || s.startsWith('BLANK_') || s.startsWith('BLANK-')
                || s === 'BLK' || s.startsWith('[B]')) return 'blank';
            if (s === 'CAL' || s.startsWith('CAL ') || s.startsWith('CAL_') || s.startsWith('CAL-')
                || s.startsWith('CALIB')) return 'cal';
            if (s === 'QC' || s.startsWith('QC ') || s.startsWith('QC_') || s.startsWith('QC-')) return 'qc';
        }
        // In Agilent ChemStation SeqTable1w, sample_type 1 is Sample and 2 is Calibration
        if (sampleType === 2) return 'cal';
        return 'sample';
    }
    function _normDf(df) {
        return typeof df === 'string' && df.trim() ? df.trim().replace(/\.D$/i, '') : null;
    }

    /** v10.3.2 / v10.4.0: runs in ChemStation's active sequence or single run (even when
        not initiated by GC Hub), normalised to browser epoch ms with zero clock skew.
        Prefers passive .S seq_table rows (all past, current, and upcoming vials with real
        sample names) merged with HPCORELOG seq_runs timestamps; falls back to seq_runs. */
    function csObservedRuns(cs, nowMs) {
        const ar = activeChemstationRun(cs, nowMs);
        if (!ar) return [];
        const b = cs.block;
        const offset = _gcClockOffsetMs(cs, nowMs);
        const raw = Array.isArray(b.seq_runs) ? b.seq_runs : [];
        const expMin = typeof b.expected_run_min === 'number' && b.expected_run_min > 0 ? b.expected_run_min : SL.DEFAULT_CYCLE_MIN;
        const cycMs = SL.cycleOf(expMin) * 60000;
        const el = runElapsedS(cs, nowMs);
        const fallbackCurStart = el !== null ? Math.round(nowMs - el * 1000) : nowMs;

        const stTable = b.seq_table && typeof b.seq_table === 'object' && Array.isArray(b.seq_table.rows) && b.seq_table.rows.length
            ? b.seq_table : null;
        if (stTable) {
            const byLine = new Map();
            const byDf = new Map();
            for (let i = 0; i < raw.length; i++) {
                const r = raw[i];
                if (!r || typeof r !== 'object') continue;
                const line = Number.isInteger(r.line) && r.line > 0 ? r.line : null;
                if (line !== null) byLine.set(line, r);
                const df = _normDf(r.data_file);
                if (df) byDf.set(df.toLowerCase(), r);
            }
            const tRows = stTable.rows.filter(r => r && typeof r === 'object');
            let curLine = Number.isInteger(stTable.current_line) && stTable.current_line > 0 ? stTable.current_line : null;
            if (curLine === null) {
                const currDf = _normDf(stTable.curr_data_file) || _normDf(ar.dataFile);
                if (currDf) {
                    const hit = tRows.find((r, i) => {
                        const rdf = _normDf(r.data_file);
                        return rdf && rdf.toLowerCase() === currDf.toLowerCase();
                    });
                    if (hit) curLine = Number.isInteger(hit.line) && hit.line > 0 ? hit.line : (tRows.indexOf(hit) + 1);
                }
            }
            if (curLine === null && Number.isInteger(b.seq_line) && b.seq_line > 0) curLine = b.seq_line;
            if (curLine === null && ar.vial !== null) {
                const hit = tRows.find(r => r.vial === ar.vial && r.state === 'running') || tRows.find(r => r.vial === ar.vial);
                if (hit) curLine = Number.isInteger(hit.line) && hit.line > 0 ? hit.line : (tRows.indexOf(hit) + 1);
            }
            const out = [];
            for (let i = 0; i < tRows.length; i++) {
                const r = tRows[i];
                const line = Number.isInteger(r.line) && r.line > 0 ? r.line : (i + 1);
                const vial = Number.isInteger(r.vial) ? r.vial : null;
                const df = _normDf(r.data_file);
                const obs = byLine.get(line) || (df ? byDf.get(df.toLowerCase()) : null) || null;
                let st;
                if (obs && obs.state === 'failed') st = 'failed';
                else if (curLine !== null && line === curLine) st = 'running';
                else if (r.state === 'ended' || r.state === 'running' || r.state === 'waiting' || r.state === 'failed') st = r.state;
                else if (obs) st = obs.state === 'running' || obs.state === 'failed' ? obs.state : 'ended';
                else if (curLine !== null) st = line < curLine ? 'ended' : 'waiting';
                else st = 'waiting';
                const rawName = typeof r.name === 'string' && r.name.trim() ? r.name.trim() : null;
                const kind = ['blank', 'qc', 'cal', 'sample', 'test'].includes(r.kind) ? r.kind : _inferCsKind(rawName, r.sample_type);
                const obsStart = obs ? _gcLocalToMs(obs.started_at, offset) : null;
                const obsEnd = obs ? _gcLocalToMs(obs.ended_at, offset) : null;
                const obsDf = obs ? _normDf(obs.data_file) : null;
                out.push({
                    id: -line, position: line, vial,
                    name: rawName || df || obsDf || (vial !== null ? 'Vial ' + vial : 'Run ' + line),
                    dataFile: df || obsDf, kind, state: st,
                    startMs: st === 'running' ? (obsStart !== null ? obsStart : fallbackCurStart) : obsStart,
                    endMs: st === 'running' ? null : obsEnd,
                    estimatedTime: false,
                });
            }
            // Anchor earliest known timestamp (or current running row) and backfill/project missing times
            let anchorIdx = out.findIndex(r => r.startMs !== null);
            let curIdx = out.findIndex(r => r.state === 'running');
            if (anchorIdx < 0) {
                anchorIdx = curIdx >= 0 ? curIdx : 0;
                if (out[anchorIdx]) {
                    out[anchorIdx].startMs = fallbackCurStart;
                    out[anchorIdx].estimatedTime = out[anchorIdx].state !== 'running';
                }
            }
            const anchorMs = out[anchorIdx] ? out[anchorIdx].startMs : nowMs;
            for (let i = anchorIdx - 1; i >= 0; i--) {
                if (out[i].startMs === null) {
                    const nextStart = out[i + 1].startMs;
                    out[i].startMs = nextStart - cycMs;
                    if (out[i].endMs === null) out[i].endMs = nextStart;
                    out[i].estimatedTime = true;
                }
            }
            let planAt = curIdx >= 0
                ? Math.max(nowMs, out[curIdx].startMs + cycMs)
                : Math.max(nowMs, anchorMs + cycMs);
            for (let i = 0; i < out.length; i++) {
                if (out[i].state === 'waiting') {
                    out[i].startMs = planAt;
                    out[i].endMs = null;
                    out[i].estimatedTime = true;
                    planAt += cycMs;
                } else if (out[i].startMs === null) {
                    const prevEnd = i > 0 ? (out[i - 1].endMs || (out[i - 1].startMs + cycMs)) : anchorMs;
                    out[i].startMs = prevEnd;
                    if (out[i].state !== 'running' && out[i].endMs === null) out[i].endMs = prevEnd + cycMs;
                    out[i].estimatedTime = true;
                }
            }
            return out;
        }

        const out = [];
        for (let i = 0; i < raw.length; i++) {
            const r = raw[i];
            if (!r || typeof r !== 'object') continue;
            const line = Number.isInteger(r.line) && r.line > 0 ? r.line : (i + 1);
            const vial = Number.isInteger(r.vial) ? r.vial : null;
            const df = _normDf(r.data_file);
            const st = r.state === 'running' || r.state === 'failed' ? r.state : 'ended';
            const startMs = _gcLocalToMs(r.started_at, offset);
            const endMs = _gcLocalToMs(r.ended_at, offset);
            out.push({
                id: -line, position: line, vial,
                name: df || (vial !== null ? 'Vial ' + vial : 'Run ' + line),
                dataFile: df, kind: 'gc', state: st,
                startMs: startMs !== null ? startMs : nowMs,
                endMs, estimatedTime: false,
            });
        }
        // Fallback when seq_runs is empty (older agent, or waiting for first injection)
        if (!out.length) {
            const line = Number.isInteger(b.seq_line) && b.seq_line > 0 ? b.seq_line : 1;
            out.push({
                id: -line, position: line, vial: ar.vial,
                name: ar.dataFile || (ar.vial !== null ? 'Vial ' + ar.vial : 'ChemStation run'),
                dataFile: ar.dataFile, kind: 'gc', state: 'running',
                startMs: fallbackCurStart, endMs: null, estimatedTime: false,
            });
        }
        return out;
    }

    /** v10.4.0: ETA and counts for a ChemStation sequence/run (full ETA when .S seq_table is present). */
    function csTimelineEta(cs, nowMs, cycleMin) {
        const rows = csObservedRuns(cs, nowMs);
        if (!rows.length) return null;
        const b = cs && cs.block;
        const expMin = b && typeof b.expected_run_min === 'number' && b.expected_run_min > 0 ? b.expected_run_min : null;
        const cycMin = expMin || cycleMin || SL.DEFAULT_CYCLE_MIN;
        const cycMs = SL.cycleOf(cycMin) * 60000;
        const done = rows.filter(r => r.state === 'ended' || r.state === 'failed').length;
        const running = rows.filter(r => r.state === 'running').length;
        const left = rows.filter(r => r.state === 'waiting').length;
        const total = rows.length;
        const hasTable = !!(b && b.seq_table && Array.isArray(b.seq_table.rows) && b.seq_table.rows.length);
        let finishAtMs = null;
        if (running || left) {
            const cur = rows.find(r => r.state === 'running');
            const el = runElapsedS(cs, nowMs);
            let curRemMs = 0;
            if (cur) {
                if (el !== null) curRemMs = Math.max(0, cycMs - el * 1000);
                else curRemMs = Math.max(0, cycMs - Math.max(0, nowMs - cur.startMs));
            }
            finishAtMs = Math.round(nowMs + curRemMs + left * cycMs);
        }
        const seqName = (b && b.seq_table && typeof b.seq_table.name === 'string' && b.seq_table.name) || null;
        return { done, running, left, total, finishAtMs, hasTable, seqName };
    }

    /** v10.3.2 / v10.4.0: timeline blocks for a ChemStation sequence/run not owned by a hub
        sequence (works directly with RV.timelineLayout; includes upcoming .S vials). */
    function csTimelineBlocks(cs, nowMs, opts) {
        const rows = csObservedRuns(cs, nowMs);
        if (!rows.length) return [];
        const b = cs && cs.block;
        const expMin = b && typeof b.expected_run_min === 'number' && b.expected_run_min > 0 ? b.expected_run_min : null;
        const cycMin = expMin || (opts && opts.cycleMin) || SL.DEFAULT_CYCLE_MIN;
        const cycMs = SL.cycleOf(cycMin) * 60000;
        return rows.map(r => {
            const state = r.state === 'running' ? 'running'
                : (r.state === 'failed' ? 'problem' : (r.state === 'waiting' ? 'waiting' : 'done'));
            const start = r.startMs;
            const end = r.endMs !== null && r.endMs > start ? r.endMs : start + cycMs;
            let when;
            if (state === 'running') when = 'running since ' + clock12(start);
            else if (state === 'waiting') when = 'starts ~' + clock12(start);
            else if (r.endMs !== null && !r.estimatedTime) when = (state === 'problem' ? 'stopped ' : 'ended ') + clock12(r.endMs);
            else when = STATE_WORDS[state];
            const kind = r.kind === 'gc' ? 'sample' : r.kind;
            const text = kind === 'qc' ? 'QC' : kind === 'blank' ? 'Blank' : kind === 'cal' ? 'CAL'
                : (r.name || r.dataFile || (r.vial !== null ? 'Vial ' + r.vial : 'Run ' + r.position));
            const label = BLOCK_LABELS[kind] || '';
            const titleName = r.name || r.dataFile || ('Run ' + r.position);
            return {
                id: r.id, kind, label, state, start, end,
                title: '#' + r.position + ' · ' + titleName + (r.vial !== null ? ' · vial ' + r.vial : '') + ' · ' + when,
                offline: false, leased: false, vial: r.vial, text, held: false, csLive: true,
            };
        });
    }

    /** v10.3.2: a single live running block for ChemStation's active run (used to show live
        progress on a paused/failed hub sequence's timeline when no hub run is in flight). */
    function csLiveBlock(cs, nowMs, cycleMin) {
        const blocks = csTimelineBlocks(cs, nowMs, { cycleMin });
        if (!blocks.length) return null;
        return blocks.find(x => x.state === 'running') || blocks[blocks.length - 1];
    }

    /** v10.3.2 / v10.4.0: caption under the timeline when showing a ChemStation-initiated sequence/run. */
    function csTimelineCaption(blocks, cs, nowMs, cycleMin) {
        const parts = ['now ' + clock12(nowMs)];
        const eta = csTimelineEta(cs, nowMs, cycleMin);
        const done = (blocks || []).filter(b => b.state === 'done').length;
        const cur = (blocks || []).find(b => b.state === 'running');
        if (cur) parts.push((cur.vial !== null ? 'vial ' + cur.vial : cur.text) + ' running');
        if (eta && eta.hasTable) {
            parts.push((eta.done + eta.running) + ' of ' + eta.total + ' runs');
            if (eta.finishAtMs !== null) parts.push('last run ends ~' + SL.whenText(eta.finishAtMs, nowMs));
        } else if (done > 0) {
            parts.push(done + ' done');
        }
        const b = cs && cs.block;
        if (b && typeof b.method === 'string' && b.method) parts.push(b.method);
        return parts.join(' → ');
    }

    /** v10.4.0: warn if the active ChemStation injector method's post-injection washes exceed
        the GC's configured abort_wait_s, or if Sample Overlap is enabled (which triggers the
        Sampler Module Error Report pop-up on abort). Returns {text, tone, ...} or null. */
    function alsWarning(cs, settings) {
        const a = cs && cs.block && cs.block.als_info && typeof cs.block.als_info === 'object' ? cs.block.als_info : null;
        if (!a) return null;
        const sampleOverlap = a.sample_overlap === true;
        const rec = typeof a.recommended_abort_wait_s === 'number' && Number.isFinite(a.recommended_abort_wait_s)
            ? Math.round(a.recommended_abort_wait_s) : null;
        const configured = settings && typeof settings.abort_wait_s === 'number' && settings.abort_wait_s > 0
            ? Math.round(settings.abort_wait_s) : 60;
        const shortWait = rec !== null && rec > configured;
        if (!sampleOverlap && !shortWait) return null;
        const method = (typeof a.method === 'string' && a.method)
            || (typeof cs.block.method === 'string' && cs.block.method) || 'This method';
        const washes = (typeof a.post_washes_a === 'number' ? a.post_washes_a : 0) +
            (typeof a.post_washes_b === 'number' ? a.post_washes_b : 0);
        const bits = [];
        if (sampleOverlap) bits.push('Sample Overlap is turned on');
        if (shortWait) {
            const wPart = washes > 0 ? washes + ' post-injection washes (' : '';
            bits.push(wPart + 'recommended abort wait ' + rec + ' s, currently ' + configured + ' s' + (wPart ? ')' : ''));
        }
        const fix = [];
        if (sampleOverlap) fix.push("turn off Sample Overlap in ChemStation's injector method");
        if (shortWait) fix.push('raise the abort wait to at least ' + rec + ' s in Setup');
        const text = method + ': ' + bits.join(' and ') + '. To avoid the Sampler Module Error Report pop-up if a run is aborted, ' +
            fix.join(' and ') + '.';
        return {
            text, tone: 'warn', sampleOverlap, shortWait,
            recommendedWaitS: rec, configuredWaitS: configured, method,
        };
    }

    const api = {
        ACTIVE, IN_FLIGHT, NEEDS_PERSON, LEGEND, STATE_WORDS, MARK_WORDS, HOLD_WORDS, REASONS,
        clock12, kindLabel, isActive, inFlight, abortable, verdictOf, fromSequenceView, beforeFailIds, vialStates,
        plannedStarts, isLeased, timelineBlocks, timelineLayout, timelineCaption, progress, progressText, etaText,
        statePill, runningPill, qcPill, heldText, onHold, leaseText, cycleFromEta,
        pauseReasonText, gateSentence, chemstationAlert, runMarks, runStatus, runActions, canMove, refusalText, shortCut, cutRows,
        fromQcView, focusTest, bannerView, endView, stagesView, calRowsView, batchRowsView, beforeView,
        fromChemstation, durationWords, gcStateText, logStateText, cardText,
        stageView, stageWords, emptyTableConfirm, EMPTY_TABLE_LABEL, PUT_BACK_LABEL, runStatusText, runStatusWords,
        runElapsedS, stageElapsedS, stageExpectedMin, runStatusAgeS, AGE_SHOWN_S, hasPcSequence, pcRunKind, activeChemstationRun,
        pcRunText, pcRunWords, pcSequenceText, pcSequenceWords,
        tableSentView, tableButtons, tablePath, sendTableConfirm, resendTableConfirm, tableDoneText,
        IN_TABLE_WHY, isInTable, selectState, selectableIds, selectRange, keepSelected,
        removeSelectedText, removeSelectedConfirm, removedText, frontInsertOk,
        csObservedRuns, csTimelineEta, csTimelineBlocks, csLiveBlock, csTimelineCaption, alsWarning,
    };
    root.GCRunView = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
