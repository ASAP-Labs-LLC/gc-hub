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
    function verdictOf(r) { return r && r.verdict && typeof r.verdict.outcome === 'string' ? r.verdict.outcome : null; }
    function inFlight(runs) { return (runs || []).find(r => IN_FLIGHT.includes(r.state)) || null; }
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
        };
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
            if (r.kind !== 'qc' || verdictOf(r) !== 'fail') return;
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
        if (r.kind === 'qc' && verdictOf(r) === 'fail') return 'qc-fail';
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
                     offline: !!r.offline, leased };
        });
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

    /** The top bar's ETA: {big: "done ~3:55 pm", small: "9 of 40 runs · 31 left"}. */
    function etaText(view, nowMs) {
        const seq = view && view.sequence;
        if (!seq) return { big: '', small: '' };
        if (seq.state === 'finished') {
            const end = ms(seq.ended_at);
            return { big: 'finished' + (end !== null ? ' ' + SL.whenText(end, nowMs) : ''), small: progressText(view.runs) };
        }
        if (seq.state === 'cancelled') return { big: 'cancelled', small: progressText(view.runs) };
        if (!isActive(seq.state)) return { big: '', small: '' };
        const eta = view.eta || {};
        if (eta.on_hold) {
            const was = ms(eta.was_due_at);
            return { big: 'on hold', small: (was !== null ? 'was ~' + SL.whenText(was, nowMs) + ' · ' : '') + 'a new time when it resumes' };
        }
        const fin = ms(eta.finish_at);
        if (fin !== null) return { big: 'done ~' + SL.whenText(fin, nowMs), small: progressText(view.runs) };
        return { big: 'no estimate yet', small: progressText(view.runs) };
    }

    /** {text, tone}: tone '' | run | held | final (the page's pill classes). */
    function statePill(view) {
        const seq = view && view.sequence;
        if (!seq || seq.state === 'draft') return { text: 'No sequence running', tone: '' };
        if (seq.state === 'starting') return { text: 'Starting · waiting for the GC PC', tone: 'held' };
        if (seq.state === 'paused') return { text: 'Paused', tone: 'held' };
        if (seq.state === 'finished') return { text: 'Finished', tone: 'final' };
        if (seq.state === 'cancelled') return { text: 'Cancelled', tone: '' };
        const cur = inFlight(view.runs);
        if (cur) return { text: 'Running vial ' + cur.vial, tone: 'run' };
        const reason = view.gate && view.gate.reason;
        if (reason && reason !== 'go' && HOLD_WORDS[reason]) return { text: 'Held · ' + HOLD_WORDS[reason], tone: 'held' };
        return { text: 'Running', tone: 'run' };
    }

    /** "Running 26-1187 · vial 9", or null when nothing is in flight. */
    function runningPill(runs) {
        const cur = inFlight(runs);
        return cur ? 'Running ' + cur.name + ' · vial ' + cur.vial : null;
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

    /** {text, tone: info|warn|bad, action: null|setup|resume|resolve|qc-only}.
        ctx = {gcName, runs, sequence, nowMs}. */
    function gateSentence(gate, ctx) {
        if (!gate || typeof gate !== 'object') return { text: '', tone: '', action: null };
        const c = ctx || {};
        const gc = c.gcName || 'this GC';
        const run = gate.run_id !== null && gate.run_id !== undefined ? (c.runs || []).find(r => r.id === gate.run_id) : null;
        const which = run ? 'vial ' + run.vial + ' (' + run.name + ')' : 'a run';
        switch (gate.reason) {
        case 'go': return { text: 'Starting the next vial.', tone: 'info', action: null };
        case 'stopped': return { text: 'This sequence has ended: nothing more will start.', tone: 'info', action: null };
        case 'control-off': {
            const item = Number.isInteger(gate.item) ? gate.item : null;
            return { text: item ? 'Remote control is off for ' + gc + ': run setup item ' + item + ' (' + RS.itemTitle(item) + ') is not done.'
                                : 'Remote control is off for ' + gc + '. Turn it on in Run setup.',
                     tone: 'warn', action: 'setup' };
        }
        case 'paused': {
            const s = c.sequence || {};
            const who = U.actorName(s.paused_by);
            const at = ms(s.paused_at);
            const why = pauseReasonText(s.pause_reason);
            return { text: 'Paused' + (who ? ' by ' + who : '') + (at !== null ? ' at ' + clock12(at) : '') + (why ? ': ' + why : '') +
                           '. Resume when the cause is cleared.', tone: 'warn', action: 'resume' };
        }
        case 'run-in-progress':
            return { text: (run ? cap(which) + ' is running.' : 'A run is in progress.') + ' The next vial starts when it ends.',
                     tone: 'info', action: null };
        case 'needs-a-person':
            return { text: cap(which) + ' needs a person: ' + problemWords(run) + '. ' +
                           (run && run.state === 'unknown' ? 'Retry it, skip it, or say it ran.' : 'Retry it or skip it.'),
                     tone: 'bad', action: 'resolve' };
        case 'waiting-qc':
            return gate.late
                ? { text: 'The QC result of ' + which + ' is late. Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' }
                : { text: 'Waiting for the QC result of ' + which + ' before the next vial.', tone: 'info', action: null };
        case 'no-limits':
            return { text: "Can't judge the QC of " + which + ": LEM's limits are missing, incomplete or over 24 hours old. " +
                           'Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' };
        case 'qc-only': return { text: 'Customer samples wait: ' + gc + ' is QC only', tone: 'bad', action: 'qc-only' };
        case 'nothing-to-run': return { text: 'Nothing left to run.', tone: 'info', action: null };
        default: return { text: 'The hub is holding the next vial (' + String(gate.reason) + ').', tone: 'warn', action: null };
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
            const late = c.gate && c.gate.late && c.gate.run_id === run.id;
            return late ? out('result late', 'error') : out('waiting for its result', 'held');
        }
        const end = ms(run.ended_at);
        return out(end !== null ? 'done ' + clock12(end) : 'done', '');
    }

    /** The row's way out (spec §10): [{action, label, confirm?, disabled?, why?}].
        ctx = {seqState, gate, lease}. A QC is never passed by hand. */
    function runActions(run, ctx) {
        const c = ctx || {};
        if (!run || run.resolution) return [];
        if (NEEDS_PERSON.includes(run.state)) {
            const out = [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }];
            if (run.state === 'unknown') out.push({ action: 'ran', label: 'It ran' });
            return out;
        }
        if (run.kind === 'qc' && run.state === 'ended') {
            const v = verdictOf(run);
            const late = v === null && c.gate && c.gate.late && c.gate.run_id === run.id;
            if (v === 'no-verdict' || late) {
                return [{ action: 'rerun-qc', label: 'Re-run QC' }, { action: 'treat-as-failed', label: 'Treat as failed', confirm: true }];
            }
            return [];
        }
        if (run.state === 'waiting' && isActive(c.seqState)) {
            return isLeased(run, c.lease) ? [{ action: 'remove', label: 'Remove', disabled: true, why: LEASED_WHY }]
                : [{ action: 'remove', label: 'Remove' }];
        }
        return [];
    }

    /** May a waiting run be dragged to a new place? */
    function canMove(run, ctx) {
        const c = ctx || {};
        if (!run || run.state !== 'waiting' || !isActive(c.seqState)) return { ok: false, why: 'Only waiting runs move.' };
        if (isLeased(run, c.lease)) return { ok: false, why: LEASED_WHY };
        return { ok: true, why: '' };
    }

    /** A 409 {error, reason} from a run edit, in words. */
    function refusalText(body) {
        if (body && body.reason === 'leased') return 'The GC may already be running this; wait until it checks in.';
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

    const api = {
        ACTIVE, IN_FLIGHT, NEEDS_PERSON, LEGEND, STATE_WORDS, MARK_WORDS, HOLD_WORDS, REASONS,
        clock12, kindLabel, isActive, verdictOf, fromSequenceView, beforeFailIds, vialStates,
        plannedStarts, isLeased, timelineBlocks, timelineCaption, progress, progressText, etaText,
        statePill, runningPill, leaseText, cycleFromEta,
        pauseReasonText, gateSentence, runMarks, runStatus, runActions, canMove, refusalText, shortCut, cutRows,
    };
    root.GCRunView = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
