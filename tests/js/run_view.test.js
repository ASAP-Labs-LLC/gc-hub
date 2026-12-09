// run_view.js (v9.0.0 lane J): the run page's view model (spec §13, §16):
// vial states from runs and verdicts, timeline blocks, the ETA and progress
// text, the gate's reason codes in plain sentences, run rows and their way
// out, the QC-only card, the lease (spec rev 3, D17).
const RV = require('../../static/js/run_view.js');

const NOW = new Date(2026, 11, 1, 11, 34).getTime();
const MIN = 60000;
const iso = (ms) => new Date(ms).toISOString();
const S = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };
function run(id, pos, kind, state, vial, extra) {
    return Object.assign({ id, position: pos, kind, state, vial,
        name: kind === 'qc' ? 'AF26' : kind === 'blank' ? 'Blank' : '26-' + id,
        verdict: null, resolution: null, resolved_by: null, started_at: null, ended_at: null, offline: false }, extra || {});
}
const pass = { outcome: 'pass', reason: 'every cut in limits', cuts: [] };
const fail = { outcome: 'fail', reason: '90% Recovery read 329.1, limits 331.5-338.3', cuts: [] };

// A: running. 1 blank done, 2 QC passed, 3 done, 4 injecting (12 min in), 5-7 waiting, 8 removed.
const A = [run(1, 1, 'blank', 'ended', 1, { started_at: iso(NOW - 70 * MIN), ended_at: iso(NOW - 52 * MIN) }),
           run(2, 2, 'qc', 'ended', 2, { verdict: pass, started_at: iso(NOW - 52 * MIN), ended_at: iso(NOW - 34 * MIN) }),
           run(3, 3, 'sample', 'ended', 3, { started_at: iso(NOW - 30 * MIN), ended_at: iso(NOW - 12 * MIN) }),
           run(4, 4, 'sample', 'running', 4, { started_at: iso(NOW - 12 * MIN) }),
           run(5, 5, 'sample', 'waiting', 5), run(6, 6, 'qc', 'waiting', 2), run(7, 7, 'sample', 'waiting', 6),
           run(8, 8, 'sample', 'removed', 7)];
// B: a QC failed. 3 and 4 ran before it; 7 needs a person; 8 failed but was skipped.
const B = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { verdict: pass }),
           run(3, 3, 'sample', 'ended', 3), run(4, 4, 'test', 'ended', 4), run(5, 5, 'qc', 'ended', 2, { verdict: fail }),
           run(6, 6, 'sample', 'waiting', 5), run(7, 7, 'sample', 'failed', 6),
           run(8, 8, 'sample', 'skipped', 8, { resolution: 'skip' })];

// injection times are naive hub-local digits: run those checks in a zone that is not UTC
// (or the machine's), so any shift through Date would fail them
function inAuckland(fn) {
    const was = process.env.TZ;
    process.env.TZ = 'Pacific/Auckland';
    try { fn(); } finally { if (was === undefined) delete process.env.TZ; else process.env.TZ = was; }
}

module.exports = (t) => {
    // ── the view's adapter: the only place GET /api/sequences/<id>'s field names are read ──
    const v = RV.fromSequenceView({
        sequence: { id: 7, state: 'running', instrument_name: 'GC-2' },
        rack: { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 }, agent_live: false,
        runs: [run(2, 2, 'qc', 'ended', 2, { verdict: 'junk', offline: 1 }), run(1, 1, 'blank', 'ended', 1), null],
        gate: { decision: 'hold', reason: 'waiting-qc', run_id: 2, item: null, late: false },
        eta: { finish_at: null, on_hold: false, cycle_minutes: 18.5 },
        lease: { through_run_id: 2, through_vial: 2, run_ids: [1, 2, 'x'], expires_at: iso(NOW + 30 * MIN) },
        now: iso(NOW + 5000) }, NOW);
    t.eq(v.sequence, { id: 7, state: 'running', instrument_name: 'GC-2' });
    t.eq([v.instrumentName, v.agentLive, v.rack.qc_vial], ['GC-2', false, 2]);
    t.eq(v.runs.map(r => [r.id, r.verdict, r.offline]), [[1, null, false], [2, null, true]]);
    t.eq(v.gate.reason, 'waiting-qc');
    t.eq(v.eta.cycle_minutes, 18.5);
    t.eq(v.lease, { through_run_id: 2, through_vial: 2, run_ids: [1, 2], expires_at: iso(NOW + 30 * MIN) });
    t.eq(v.skewMs, 5000);
    t.eq(RV.fromSequenceView(null, NOW), { sequence: null, runs: [], gate: null, eta: null, lease: null, skewMs: 0,
                                           rack: null, agentLive: null, instrumentName: null,
                                           progress: null, start_stage: null, lab_table: null, table_copy: null,
                                           abort_words: null, readAt: NOW,           // v9.5.2
                                           table_sent: null, table_actions: null, in_table: [] });   // v10.5.0
    // the per-run cycle: the eta's own, else read back from minutes_left (eta.estimate's sum), else 20
    t.eq(RV.cycleFromEta({ cycle_minutes: 15 }, A, NOW), 15);
    t.eq(RV.cycleFromEta({ minutes_left: 60, on_hold: false }, A, NOW), 18);          // (18-12) + 3 x 18
    t.eq(RV.cycleFromEta({ minutes_left: 54 }, A.filter(r => r.state !== 'running'), NOW), 18);
    t.eq(RV.cycleFromEta({ on_hold: true, minutes_left: null }, A, NOW), 20);
    t.eq(RV.cycleFromEta(null, A, NOW), 20);
    t.eq(RV.isActive('paused'), true);
    t.eq(RV.isActive('draft'), false);
    t.eq(RV.kindLabel('cal'), 'CAL');
    t.eq(RV.kindLabel('qc'), 'QC');

    // ── "ran before a failed QC": after the last passing QC, before the failed one ──
    t.eq([...RV.beforeFailIds(B)].sort(), [3, 4]);
    t.eq([...RV.beforeFailIds(A)], []);

    // ── the tray: one cell per vial, the state from its runs, the kind's ring ──
    const tray = RV.vialStates(A, S, { qcOnly: false });
    t.eq(tray.length, 100);
    t.eq(tray[0], { vial: 1, state: 'done', kind: 'blank', title: 'Vial 1: Blank · done', runIds: [1] });
    t.eq(tray[1], { vial: 2, state: 'done', kind: 'qc', title: 'Vial 2: AF26 · done', runIds: [2, 6] });   // its latest started run passed; the next QC still waits
    t.eq(tray[3], { vial: 4, state: 'running', kind: 'sample', title: 'Vial 4: 26-4 · injecting now', runIds: [4] });
    t.eq(tray[4].state, 'waiting');
    t.eq(tray[6], { vial: 7, state: 'empty', kind: null, title: 'Vial 7: empty', runIds: [] });   // removed run
    t.eq(RV.vialStates(A, S, { qcOnly: true })[4].state, 'qc-only-wait');
    t.eq(RV.vialStates(A, S, { qcOnly: true })[1].state, 'done');         // the QC vial shows its latest started run
    const bt = RV.vialStates(B, S, { qcOnly: true });
    t.eq(bt.slice(0, 8).map(c => c.state), ['done', 'qc-fail', 'before-fail', 'before-fail', 'qc-only-wait', 'problem', 'empty', 'done']);
    t.eq(RV.vialStates([], { tray_size: 12 }, {}).length, 12);
    t.eq(RV.LEGEND.map(l => l.label), ['Empty', 'Loaded, waiting', 'Blank', 'QC', 'CAL', 'Injecting now', 'Done',
        'Ran before a failed QC', 'Failed QC', 'Waiting (QC only)', 'Needs a person']);

    // ── planned starts: after the run in flight, one cycle apart; none on hold; samples wait in QC only ──
    const starts = (m) => Array.from(m.entries()).map(([id, at]) => [id, (at - NOW) / MIN]);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: false, qcOnly: false })), [[5, 6], [6, 24], [7, 42]]);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: true, qcOnly: false })), []);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: false, qcOnly: true })), [[6, 6]]);
    t.eq(starts(RV.plannedStarts([run(9, 1, 'sample', 'waiting', 3)], { nowMs: NOW, cycleMin: null })), [[9, 0]]);
    // a run past its cycle: the next one starts "now", never in the past
    t.eq(starts(RV.plannedStarts([run(1, 1, 'sample', 'running', 3, { started_at: iso(NOW - 40 * MIN) }),
                                  run(2, 2, 'sample', 'waiting', 4)], { nowMs: NOW, cycleMin: 18 })), [[2, 0]]);

    // ── timeline: one block per run in order (removed left out) ───────────
    const blocks = RV.timelineBlocks(A, { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: false, lease: null });
    t.eq(blocks.map(b => b.id), [1, 2, 3, 4, 5, 6, 7]);
    t.eq(blocks.map(b => b.state), ['done', 'done', 'done', 'running', 'waiting', 'waiting', 'waiting']);
    t.eq(blocks.map(b => b.label), ['B', 'QC', '', '', '', 'QC', '']);
    t.eq(blocks[4].start, NOW + 6 * MIN);
    t.eq(blocks[4].end, NOW + 24 * MIN);
    t.eq(blocks[3].title, '#4 · 26-4 · Sample · running since ' + RV.clock12(NOW - 12 * MIN));
    t.eq(blocks[0].title, '#1 · Blank · Blank · ended ' + RV.clock12(NOW - 52 * MIN));
    t.eq(blocks[5].title, '#6 · AF26 · QC · starts ~' + RV.clock12(NOW + 24 * MIN));
    const bb = RV.timelineBlocks(B, { nowMs: NOW, cycleMin: 18, qcOnly: true, onHold: true, lease: null });
    t.eq(bb.map(b => b.state), ['done', 'done', 'before-fail', 'before-fail', 'qc-fail', 'qc-only-wait', 'problem', 'skipped']);
    t.eq(bb[5].title, '#6 · 26-6 · Sample · waits');
    // D17: a run that ran offline, and a run the lease lets the GC start on its own
    const lease = { through_run_id: 6, through_vial: 2, run_ids: [5, 6], expires_at: null };
    const lb = RV.timelineBlocks(A.map(r => (r.id === 3 ? Object.assign({}, r, { offline: true }) : r)),
                                 { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: false, lease });
    t.eq(lb[2].title, '#3 · 26-3 · Sample · ended ' + RV.clock12(NOW - 12 * MIN) + ' · ran while the hub was unreachable');
    t.eq(lb[4].title, '#5 · 26-5 · Sample · starts ~' + RV.clock12(NOW + 6 * MIN) + ' · may run on its own');
    t.eq(lb[4].leased, true);
    t.eq(lb[2].offline, true);

    // ── the line under it ─────────────────────────────────────────────────
    t.eq(RV.timelineCaption(blocks, { finish_at: iso(NOW + 60 * MIN), on_hold: false }, NOW),
        'now 11:34 am → next QC ~11:58 am → last run ends ~12:34 pm');
    t.eq(RV.timelineCaption(blocks, { on_hold: true }, NOW), 'now 11:34 am → on hold');
    t.eq(RV.timelineCaption([], null, NOW), 'now 11:34 am');

    // ── progress and the ETA ──────────────────────────────────────────────
    t.eq(RV.progress(A), { total: 7, done: 3, current: 1, left: 3 });
    t.eq(RV.progressText(A), '4 of 7 runs · 3 left');
    const running = { sequence: { state: 'running' }, runs: A, eta: { finish_at: iso(NOW + 60 * MIN), on_hold: false }, gate: null };
    t.eq(RV.etaText(running, NOW), { big: 'done ~12:34 pm', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: { on_hold: true, was_due_at: iso(NOW + 60 * MIN) } }), NOW),
        { big: 'on hold', small: 'was ~12:34 pm · a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: { on_hold: true } }), NOW), { big: 'on hold', small: 'a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: {} }), NOW), { big: 'no estimate yet', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText({ sequence: { state: 'finished', ended_at: iso(NOW) }, runs: A, eta: null }, NOW),
        { big: 'finished 11:34 am', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText({ sequence: { state: 'cancelled' }, runs: [], eta: null }, NOW), { big: 'cancelled', small: '0 of 0 runs · 0 left' });
    t.eq(RV.etaText(null, NOW), { big: '', small: '' });
    // spec §13 (lane U review): paused, needs a person or QC only is on hold whatever the
    // estimate says: "was ~<when it was due>"
    t.eq(RV.etaText(Object.assign({}, running, { sequence: { state: 'paused' } }), NOW),
        { big: 'on hold', small: 'was ~12:34 pm · a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { gate: { reason: 'needs-a-person', run_id: 3 } }), NOW),
        { big: 'on hold', small: 'was ~12:34 pm · a new time when it resumes' });
    t.eq(RV.etaText(running, NOW, { qcOnly: true }), { big: 'on hold', small: 'was ~12:34 pm · a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { gate: { reason: 'waiting-qc', run_id: 2 } }), NOW),
        { big: 'done ~12:34 pm', small: '4 of 7 runs · 3 left' });                 // waiting for a QC keeps going

    // ── the top bar's pills ───────────────────────────────────────────────
    t.eq(RV.statePill(null), { text: 'No sequence running', tone: '' });
    // one pill for the sequence's state, one for the run injecting (lane U review)
    t.eq(RV.statePill(running), { text: 'Running', tone: 'run' });
    const held = { sequence: { state: 'running' }, runs: B.slice(0, 5), gate: { reason: 'waiting-qc' } };
    t.eq(RV.statePill(held), { text: 'Held · waiting for the QC result', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'running' }, runs: [], gate: { reason: 'go' } }), { text: 'Running', tone: 'run' });
    t.eq(RV.statePill({ sequence: { state: 'paused' }, runs: A, gate: null }), { text: 'Paused', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'starting' }, runs: [], gate: null }), { text: 'Starting · waiting for the GC PC', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'finished' }, runs: [], gate: null }), { text: 'Finished', tone: 'final' });
    // v9.5.1: while the GC's PC writes a block and reads it back, it says so
    t.eq(RV.statePill({ sequence: { state: 'starting' }, runs: [], gate: null,
                        progress: { run_id: 1, text: "Writing the hub's block: row 2 of 3", age_s: 4 } }),
         { text: "Starting · Writing the hub's block: row 2 of 3", tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'running' }, runs: [], gate: { reason: 'go' },
                        progress: { run_id: 4, text: 'Reading it back: row 3 of 5', age_s: 2 } }),
         { text: 'Next block · Reading it back: row 3 of 5', tone: 'run' });
    t.eq(RV.runningPill(A), '26-4 · vial 4');
    t.eq(RV.runningPill(B), null);
    // QC only: the sequence is held before the first waiting sample's vial
    const qo = { sequence: { state: 'running' }, gate: { reason: 'control-off' },
                 runs: [run(1, 1, 'qc', 'ended', 2, { verdict: fail }), run(2, 2, 'qc', 'running', 2),
                        run(3, 3, 'qc', 'waiting', 2), run(4, 4, 'sample', 'waiting', 12), run(5, 5, 'sample', 'waiting', 13)] };
    t.eq(RV.statePill(qo, { qcOnly: true }), { text: 'Held before vial 12 · 3 waiting', tone: 'held' });
    t.eq(RV.statePill(qo, { qcOnly: false }), { text: 'Running', tone: 'run' });
    // the latest judged QC of the sequence (the mockup's "QC passed 10:41")
    t.eq(RV.qcPill([run(1, 1, 'qc', 'ended', 2, { verdict: Object.assign({ injection_dt: '2026-12-01 10:41:00' }, pass) }),
                    run(2, 2, 'sample', 'running', 3)]), { text: 'QC passed 10:41 am', tone: 'final' });
    t.eq(RV.qcPill([run(1, 1, 'qc', 'ended', 2, { verdict: Object.assign({ injection_dt: '2026-12-01 10:41:00' }, pass) }),
                    run(2, 2, 'qc', 'ended', 2, { verdict: Object.assign({ injection_dt: '2026-12-01 13:05:00' }, fail) })]),
        { text: 'QC failed 1:05 pm', tone: 'error' });
    t.eq(RV.qcPill([run(1, 1, 'qc', 'ended', 2)]), null);

    // ── D17: the lease banner and its runs ────────────────────────────────
    t.eq(RV.leaseText({ through_run_id: 6, through_vial: 14, run_ids: [5, 6] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to vial 14 (AF26), then waits.");
    t.eq(RV.leaseText({ through_run_id: 99, through_vial: 14, run_ids: [] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to vial 14, then waits.");
    t.eq(RV.leaseText({ through_run_id: null, through_vial: null, run_ids: [] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to the next QC, then waits.");
    t.eq(RV.leaseText(null, A, 'GC-2'), '');
    t.eq(RV.isLeased(A[4], lease), true);
    t.eq(RV.isLeased(A[6], lease), false);
    t.eq(RV.isLeased(A[4], null), false);
    // ── J6: every Decision.reason (master §3.4) in a plain sentence, with its way out ──
    t.eq(RV.REASONS, ['stopped', 'control-off', 'paused', 'run-in-progress', 'needs-a-person',
                      'waiting-qc', 'no-limits', 'qc-only', 'nothing-to-run', 'go']);
    const RA = A.concat([run(9, 9, 'sample', 'failed', 6, { state_detail: 'not ready for 12 min' }),
                         run(10, 10, 'sample', 'unknown', 8)]);
    const ctxG = { gcName: 'GC-2', runs: RA, nowMs: NOW,
                   sequence: { state: 'paused', paused_by: 'Ryan C (10.0.0.5)', paused_at: iso(NOW - 28 * MIN), pause_reason: 'qc-failed' } };
    for (const reason of RV.REASONS) {
        const g = RV.gateSentence({ decision: reason === 'go' ? 'go' : 'hold', reason, run_id: 2, item: 5 }, ctxG);
        if (!g.text) throw new Error('no sentence for ' + reason);
        if (/The hub is holding/.test(g.text)) throw new Error(reason + ' falls to the default sentence');
    }
    t.eq(RV.gateSentence({ reason: 'qc-only' }, ctxG), { text: 'Customer samples wait: GC-2 is QC only.', tone: 'bad', action: 'qc-only' });
    t.eq(RV.gateSentence({ reason: 'go', run_id: 5 }, ctxG), { text: 'Starting the next vial.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'stopped' }, ctxG), { text: 'This sequence has ended: nothing more will start.', tone: 'info', action: null });
    // v9.2 (spec §25): the setup page's own line, by its title (never "run setup item 5")
    t.eq(RV.gateSentence({ reason: 'control-off', item: 5 }, ctxG),
        { text: 'Remote control is off for GC-2 until this setup line is done: QC check paired with LEM.', tone: 'warn', action: 'setup' });
    t.eq(RV.gateSentence({ reason: 'control-off', item: 9 }, ctxG),
        { text: 'Remote control is off for GC-2 until this setup line is done: Each control tried once.', tone: 'warn', action: 'setup' });
    // item 2 also holds while the names differ (shown as its own line in part 3)
    t.eq(RV.gateSentence({ reason: 'control-off', item: 2 }, ctxG).text,
        "Remote control is off for GC-2 until ChemStation's log is found and ChemStation's name for GC-2 matches the hub's.");
    t.eq(RV.gateSentence({ reason: 'control-off', item: null }, ctxG),
        { text: 'Remote control is off for GC-2. Turn it on in Setup.', tone: 'warn', action: 'setup' });
    t.eq(RV.gateSentence({ reason: 'paused' }, ctxG),
        { text: 'Paused by Ryan C at ' + RV.clock12(NOW - 28 * MIN) + ': a QC failed. Resume when the cause is cleared.', tone: 'warn', action: 'resume' });
    t.eq(RV.gateSentence({ reason: 'paused' }, Object.assign({}, ctxG, { sequence: { state: 'paused', pause_reason: 'changing the liner' } })).text,
        'Paused: changing the liner. Resume when the cause is cleared.');
    t.eq(RV.gateSentence({ reason: 'run-in-progress', run_id: 4 }, ctxG),
        { text: 'Vial 4 (26-4) is running. The next vial starts when it ends.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'run-in-progress', run_id: null }, ctxG).text, 'A run is in progress. The next vial starts when it ends.');
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 9 }, ctxG),
        { text: 'Vial 6 (26-9) needs a person: it did not start (not ready for 12 min). Retry it or skip it.', tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 10 }, ctxG).text,
        'Vial 8 (26-10) needs a person: its outcome is unknown (the GC PC restarted while it ran). Retry it, skip it, or say it ran.');
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 2, late: false }, ctxG),
        { text: 'Waiting for the QC result of vial 2 (AF26) before the next vial.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 2, late: true }, ctxG),
        { text: 'The QC result of vial 2 (AF26) is late. Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'no-limits', run_id: 2 }, ctxG),
        { text: "Can't judge the QC of vial 2 (AF26): LEM's limits are missing, incomplete or over 24 hours old. Re-run QC or treat it as failed.",
          tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'nothing-to-run' }, ctxG), { text: 'Nothing left to run.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'mystery' }, ctxG), { text: 'The hub is holding the next vial (mystery).', tone: 'warn', action: null });
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 99 }, ctxG).text, 'Waiting for the QC result of a run before the next vial.');
    t.eq(RV.gateSentence(null, ctxG), { text: '', tone: '', action: null });

    // why a sequence paused: the hub's codes in words; a person's own reason as typed
    t.eq(RV.pauseReasonText('stuck'), 'the GC was stuck');
    t.eq(RV.pauseReasonText('external-run'), 'a run was started at the PC');
    t.eq(RV.pauseReasonText('agent-offline'), 'the GC PC stopped answering');
    t.eq(RV.pauseReasonText('changing the liner'), 'changing the liner');
    t.eq(RV.pauseReasonText(null), '');

    // ── a run row's status (the run list) ─────────────────────────────────
    const rctx = { nowMs: NOW, starts: RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18 }), cycleMin: 18, qcOnly: false,
                   gate: { reason: 'waiting-qc', run_id: 12, late: true }, lease: null };
    t.eq(RV.runStatus(A[4], rctx), { text: 'starts ~' + RV.clock12(NOW + 6 * MIN), tone: '', marks: [] });
    t.eq(RV.runStatus(run(11, 11, 'sample', 'waiting', 9), Object.assign({}, rctx, { qcOnly: true })),
        { text: 'waits (QC only)', tone: 'held', marks: [] });
    t.eq(RV.runStatus(run(11, 11, 'sample', 'waiting', 9), rctx).text, 'waiting');
    t.eq(RV.runStatus(A[3], rctx), { text: 'running · 6 min left', tone: 'run', marks: [] });
    t.eq(RV.runStatus(run(4, 4, 'sample', 'running', 4, { started_at: iso(NOW - 40 * MIN) }), rctx).text, 'running · ending soon');
    t.eq(RV.runStatus(run(4, 4, 'sample', 'starting', 4), rctx), { text: 'starting', tone: 'run', marks: [] });
    t.eq(RV.runStatus(A[2], rctx), { text: 'done ' + RV.clock12(NOW - 12 * MIN), tone: '', marks: [] });
    t.eq(RV.runStatus(A[1], rctx), { text: 'passed', tone: 'final', marks: [] });
    t.eq(RV.runStatus(B[4], rctx), { text: 'failed · 90% Recovery read 329.1, limits 331.5-338.3', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(12, 12, 'qc', 'ended', 2, { verdict: { outcome: 'no-verdict', reason: "LEM's limits for AF26 are incomplete" } }), rctx),
        { text: "no verdict · LEM's limits for AF26 are incomplete", tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(12, 12, 'qc', 'ended', 2), rctx), { text: 'result late', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(13, 13, 'qc', 'ended', 2), rctx), { text: 'Waiting for its result (normally a few minutes)', tone: 'held', marks: [] });
    t.eq(RV.runStatus(RA[8], rctx), { text: 'it did not start (not ready for 12 min)', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(9, 9, 'sample', 'failed', 6, { resolution: 'skip', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text, 'skipped by Ryan C');
    t.eq(RV.runStatus(run(9, 9, 'sample', 'unknown', 6, { resolution: 'ran', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text, 'ran (marked by Ryan C)');
    t.eq(RV.runStatus(run(9, 9, 'qc', 'ended', 2, { resolution: 'rerun-qc' }), rctx).text, 'no result · QC re-run');
    t.eq(RV.runStatus(run(9, 9, 'qc', 'ended', 2, { resolution: 'treat-as-failed', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text,
        'treated as failed by Ryan C');
    t.eq(RV.runStatus(run(9, 9, 'sample', 'skipped', 6), rctx).text, 'skipped');
    // D17 marks: ran offline; may run on its own under the lease
    t.eq(RV.runStatus(Object.assign({}, A[2], { offline: true }), rctx).marks, ['ran while the hub was unreachable']);
    t.eq(RV.runStatus(A[4], Object.assign({}, rctx, { lease: { run_ids: [5] } })).marks, ['may run on its own']);

    // ── the way out on a row (spec §10: every hold has one) ───────────────
    const actx = { seqState: 'running', gate: { reason: 'waiting-qc', run_id: 12, late: true }, lease: null };
    t.eq(RV.runActions(RA[8], actx), [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }]);
    t.eq(RV.runActions(RA[9], actx), [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }, { action: 'ran', label: 'It ran' }]);
    const rerun = [{ action: 'rerun-qc', label: 'Re-run QC' }, { action: 'treat-as-failed', label: 'Treat as failed', confirm: true }];
    t.eq(RV.runActions(run(12, 12, 'qc', 'ended', 2, { verdict: { outcome: 'no-verdict' } }), actx), rerun);
    t.eq(RV.runActions(run(12, 12, 'qc', 'ended', 2), actx), rerun);                         // late
    // lane U review: offered once the result is late (the gate says so, or verdict_minutes passed)
    t.eq(RV.runActions(run(13, 13, 'qc', 'ended', 2, { ended_at: iso(NOW - 5 * MIN) }), Object.assign({}, actx, { nowMs: NOW, verdictMinutes: 20 })), []);
    t.eq(RV.runActions(run(13, 13, 'qc', 'ended', 2, { ended_at: iso(NOW - 25 * MIN) }), Object.assign({}, actx, { nowMs: NOW, verdictMinutes: 20 })), rerun);
    t.eq(RV.runActions(A[1], actx), []);                                                     // a passed QC is never resolved by hand
    t.eq(RV.runActions(A[4], actx), [{ action: 'remove', label: 'Remove' }]);
    t.eq(RV.runActions(A[4], Object.assign({}, actx, { lease: { run_ids: [5] } })),
        [{ action: 'remove', label: 'Remove', disabled: true, why: 'The GC may run this on its own until it checks in.' }]);
    t.eq(RV.runActions(A[4], Object.assign({}, actx, { seqState: 'finished' })), []);
    t.eq(RV.runActions(run(9, 9, 'sample', 'failed', 6, { resolution: 'skip' }), actx), []);
    t.eq(RV.canMove(A[4], actx), { ok: true, why: '' });
    t.eq(RV.canMove(A[4], Object.assign({}, actx, { lease: { run_ids: [5] } })),
        { ok: false, why: 'The GC may run this on its own until it checks in.' });
    t.eq(RV.canMove(A[3], actx), { ok: false, why: 'Only waiting runs move.' });

    // a refused edit: the reason code in words (D17's "leased"), else the hub's own words
    t.eq(RV.refusalText({ error: 'run 5 is leased', reason: 'leased' }), 'The GC may already be running this; wait until it checks in.');
    t.eq(RV.refusalText({ error: 'Nothing to move.', reason: 'bad' }), 'Nothing to move.');
    t.eq(RV.refusalText(null), 'The hub refused that.');

    // ── QC cuts against LEM's limits ──────────────────────────────────────
    t.eq(['IBP', '90% Recovery', 'AF26, 90% Recovery', 'FBP', '5 % recovery', 'Density'].map(RV.shortCut),
        ['IBP', '90%', '90%', 'FBP', '5%', 'Density']);
    t.eq(RV.cutRows({ cuts: [{ test: 'IBP', value: 154.8, low: 148.15, high: 161.87, ok: true },
                             { test: '90% Recovery', value: 329.1, low: 331.48, high: 338.32, ok: false },
                             { test: 'FBP', value: null, raw: null, low: 358.96, high: 368.2, ok: false }] }), [
        { test: 'IBP', value: '154.8', limits: '148.15 – 161.87', ok: true },
        { test: '90%', value: '329.1', limits: '331.48 – 338.32', ok: false },
        { test: 'FBP', value: 'no value', limits: '358.96 – 368.20', ok: false }]);
    t.eq(RV.cutRows(null), []);

    // ── J7: GET /api/instruments/<iid>/qc's adapter ──────────────────────
    const cut = (test, value, ok) => ({ test, value, low: 331.48, high: 338.32, ok });
    const trig = { outcome: 'fail', qc_name: 'AF26', injection_dt: '2026-12-01 13:05:00', at: iso(NOW),
                   cuts: [cut('IBP', 154.8, true), cut('90% Recovery', 329.1, false)] };
    const q = (id, outcome, extra) => run(id, id, 'qc', outcome ? 'ended' : 'running', 2,
        Object.assign({ batch_id: 'b1', started_at: iso(NOW - (60 - id) * MIN),
                        verdict: outcome ? { outcome, cuts: [cut('90% Recovery', outcome === 'pass' ? 334.8 + (id - 41) * 0.3 : 329.0, outcome === 'pass')] } : null },
                      extra || {}));
    const before = Array.from({ length: 9 }, (_, i) => ({ sample_id: 200 + i, lab_id: '26-' + (1183 + i), injection_dt: '2026-12-01 11:0' + i + ':00' }));
    const qcBody = {
        qc_only: { since: iso(NOW - 90 * MIN), by: 'QC check', reason: 'qc-failed' }, qc_only_ended_at: null,
        lem_uid: 'gc2-agilent-8890', limits: { fetched_at: iso(NOW), age_s: 30, source: 'live' },
        failed: trig,
        verdicts: [trig, { outcome: 'pass', qc_name: 'AF26', injection_dt: '2026-12-01 10:41:00' },
                   { outcome: 'pass', qc_name: 'AF26', injection_dt: '2026-12-01 08:02:00' }],
        batch: { batch_id: 'b1', runs: [q(41, 'pass'), q(42, 'pass'), q(43, null, { started_at: iso(NOW - 9 * MIN) })] },
        cal_runs: [run(31, 31, 'cal', 'ended', 100, { started_at: iso(NOW - 80 * MIN), sample_id: 501 }),
                   run(32, 32, 'cal', 'ended', 100, { started_at: iso(NOW - 60 * MIN), sample_id: 502 }),
                   run(33, 33, 'cal', 'waiting', 100)],
        calibration: { sample_id: 502, saved_by: 'Ryan C (10.0.0.5)', saved_at: iso(NOW - 40 * MIN) },
        samples_before_fail: before, pairing: [] };
    const qv = RV.fromQcView(qcBody);
    t.eq(qv.qcOnly, { since: iso(NOW - 90 * MIN), by: 'QC check', reason: 'qc-failed' });
    t.eq([qv.qcName, qv.lemUid, qv.lastPassAt, qv.canEnd], ['AF26', 'gc2-agilent-8890', '2026-12-01 10:41:00', null]);
    t.eq(qv.batch.id, 'b1');
    t.eq(qv.batch.runs.length, 3);
    t.eq(qv.calRuns.map(r => r.id), [31, 32, 33]);
    t.eq(qv.calibration.sample_id, 502);
    t.eq(qv.samplesBefore.length, 9);
    t.eq(qv.trigger, trig);
    // the other spellings (a batch as a bare list, trigger, samples_before, qc_name, last_pass_at) read the same
    const alt = RV.fromQcView({ batch: [q(41, 'pass')], trigger: trig, samples_before: before.slice(0, 1),
                                qc_name: 'XQ', last_pass_at: '2026-12-01 09:00:00',
                                calibration: { sample_id: 7, by: 'Ryan C (10.0.0.5)', at: iso(NOW) } });
    t.eq([alt.batch.runs.length, alt.batch.id, alt.qcName, alt.lastPassAt, alt.samplesBefore.length],
        [1, null, 'XQ', '2026-12-01 09:00:00', 1]);
    t.eq(alt.calibration, { sample_id: 7, saved_by: 'Ryan C (10.0.0.5)', saved_at: iso(NOW) });
    // lane U review: the QC name is LEM's current QC sample (the QC view's limits.qc_name) first
    t.eq(RV.fromQcView({ limits: { qc_name: 'AF27' }, failed: trig, verdicts: [{ outcome: 'pass', qc_name: 'AF26' }] }).qcName, 'AF27');
    t.eq(RV.fromQcView({ limits: { qc_name: null }, verdicts: [{ outcome: 'pass', qc_name: 'AF26' }] }).qcName, 'AF26');
    t.eq(RV.fromQcView(null), { qcOnly: null, qcOnlyEndedAt: null, qcName: null, lemUid: null, limits: null, trigger: null,
        lastPassAt: null, batch: null, calRuns: [], calibration: null, samplesBefore: [], pairing: [], canEnd: null, endReason: null });

    // ── the banner: the failed cuts against LEM's limits (spec §11) ───────
    inAuckland(() => {
        t.eq(RV.bannerView(qv, { gcName: 'GC-2' }), {
            title: 'AF26 failed (90% cut): GC-2 is QC only until someone ends it',
            body: 'Only blanks, CAL, QC and test runs can run; customer samples wait. The 9 samples run between the last good QC (10:41 am) and this one need checking.',
            cutsHead: 'AF26 · 1:05 pm', cuts: RV.cutRows(trig) });
    });
    const two = Object.assign({}, qv, { trigger: Object.assign({}, trig, { cuts: [cut('90% Recovery', 1, false), cut('FBP', 1, false)] }),
                                        samplesBefore: before.slice(0, 1), lastPassAt: null });
    t.eq(RV.bannerView(two, { gcName: 'GC-2' }).title, 'AF26 failed (90% and FBP cuts): GC-2 is QC only until someone ends it');
    t.eq(RV.bannerView(two, { gcName: 'GC-2' }).body,
        'Only blanks, CAL, QC and test runs can run; customer samples wait. The 1 sample run between the last good QC and this one needs checking.');
    const byHand = Object.assign({}, qv, { trigger: null, qcOnly: { since: iso(NOW), by: 'Ryan C (10.0.0.5)', reason: 'oven drift' } });
    t.eq(RV.bannerView(byHand, { gcName: 'GC-2' }), { title: 'GC-2 is QC only until someone ends it',
        body: 'Only blanks, CAL, QC and test runs can run; customer samples wait. Started by Ryan C: oven drift.', cutsHead: '', cuts: [] });
    t.eq(RV.bannerView(Object.assign({}, qv, { qcOnly: null }), { gcName: 'GC-2' }), null);
    t.eq(RV.focusTest(qv), '90% Recovery');
    t.eq(RV.focusTest(byHand), null);

    // ── "Get GC-2 back to green": calibrate (optional) → QC → end ─────────
    // CAL 3 waiting keeps stage 1 "on"; with only the two ended CALs it is done
    t.eq(RV.stagesView(qv).map(s => s.state), ['on', 'on', 'todo']);
    const qv2 = Object.assign({}, qv, { calRuns: qv.calRuns.slice(0, 2) });
    t.eq(RV.stagesView(qv2), [{ n: 1, label: 'Calibrate', note: 'optional, repeat', state: 'done' },
                             { n: 2, label: 'QC', note: '', state: 'on' }, { n: 3, label: 'End QC only', note: '', state: 'todo' }]);
    const fresh = Object.assign({}, qv, { calRuns: [], batch: null });
    t.eq(RV.stagesView(fresh).map(s => s.state), ['todo', 'on', 'todo']);
    t.eq(RV.stagesView(Object.assign({}, fresh, { calRuns: [run(33, 33, 'cal', 'running', 100)] })).map(s => s.state), ['on', 'todo', 'todo']);
    const allPass = Object.assign({}, qv2, { batch: { id: 'b1', runs: [q(41, 'pass'), q(42, 'pass'), q(43, 'pass')] } });
    t.eq(RV.stagesView(allPass).map(s => s.state), ['done', 'done', 'on']);

    t.eq(RV.endView(qv), { ok: false, text: 'Every QC in the last batch has to pass: 2 of 3 so far. Ending it is logged with your name.' });
    t.eq(RV.endView(fresh), { ok: false, text: 'Run a QC batch first: every QC in it has to pass.' });
    t.eq(RV.endView(Object.assign({}, qv, { batch: { id: 'b1', runs: [q(41, 'pass'), q(42, 'fail')] } })),
        { ok: false, text: 'A QC in the last batch did not pass: calibrate or run another batch.' });
    t.eq(RV.endView(allPass), { ok: true, text: 'All 3 QCs in the last batch passed. Ending it is logged with your name.' });
    t.eq(RV.endView(Object.assign({}, qv, { batch: { id: 'b2', runs: [q(41, 'pass')] } })),
        { ok: true, text: 'The QC in the last batch passed. Ending it is logged with your name.' });

    // the CAL runs: time, peaks, which is the GC's calibration now, Open on the Calibration page
    t.eq(RV.calRowsView(qv, { iid: 'gc2', gcName: 'GC-2', nowMs: NOW }), [
        { label: 'CAL 1', time: RV.clock12(NOW - 80 * MIN), peaks: 'peaks not saved', current: false, href: '/calibration?instrument=gc2&sample=501' },
        { label: 'CAL 2', time: RV.clock12(NOW - 60 * MIN), peaks: 'saved ' + RV.clock12(NOW - 40 * MIN) + " by Ryan C · GC-2's calibration now",
          current: true, href: '/calibration?instrument=gc2&sample=502' },
        { label: 'CAL 3', time: '', peaks: 'waiting', current: false, href: null }]);
    t.eq(RV.calRowsView(Object.assign({}, qv, { calRuns: [run(34, 34, 'cal', 'ended', 100)] }), { iid: 'gc 2', gcName: 'GC-2', nowMs: NOW }),
        [{ label: 'CAL 1', time: '', peaks: 'result not in the hub yet', current: false, href: null }]);

    // the QC batch: each run's result, the cut that failed before shown
    t.eq(RV.batchRowsView(qv, { qcName: 'AF26', nowMs: NOW, cycleMin: 18, focusTest: '90% Recovery' }), [
        { label: 'AF26 1', time: RV.clock12(NOW - 19 * MIN), result: 'passed · 90% 334.8', tone: 'final' },
        { label: 'AF26 2', time: RV.clock12(NOW - 18 * MIN), result: 'passed · 90% 335.1', tone: 'final' },
        { label: 'AF26 3', time: 'running', result: '~9 min left', tone: 'run' }]);
    t.eq(RV.batchRowsView(Object.assign({}, qv, { batch: { id: 'b', runs: [q(41, 'fail'), q(42, 'no-verdict'), run(44, 44, 'qc', 'ended', 2), run(45, 45, 'qc', 'waiting', 2)] } }),
                          { qcName: 'AF26', nowMs: NOW, cycleMin: 18, focusTest: null }).map(r => [r.result, r.tone]),
        [['failed', 'error'], ['no verdict', 'error'], ['waiting for its result', 'held'], ['waiting', '']]);
    t.eq(RV.batchRowsView(fresh, { qcName: 'AF26', nowMs: NOW }), []);

    // the samples that ran before the failed QC (the hub's list, spec §9)
    t.eq(RV.beforeView(qv), { count: 9, title: 'The 9 samples before the failed QC',
        text: '26-1183 … 26-1191 · their results are kept and marked "ran before a failed QC".' });
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: before.slice(0, 2) })).text,
        '26-1183, 26-1184 · their results are kept and marked "ran before a failed QC".');
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: before.slice(0, 1) })).title, 'The sample before the failed QC');
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: [] })),
        { count: 0, title: 'No samples before the failed QC', text: 'No customer samples ran between the last good QC and the failed one.' });

    // ── the GC's live state (GET /api/instruments/<iid>/chemstation) ──────
    const csBody = { instrument_id: 'gc2', block: { bridge: 'ok', acq_status: 'STANDBY', method: 'SIMDISB.M', sample: null, abort_supported: false },
                     seen: iso(NOW), age_s: 4, live: true, state: 'STANDBY', since: '2026-12-01 11:22:00', time_in_state_s: 700 };
    const ON = { bridge_enabled: true };
    const cs = RV.fromChemstation(csBody, NOW);
    t.eq([cs.abortSupported, cs.live, cs.ageS, cs.timeInStateS, cs.state, cs.since],
        [false, true, 4, 700, 'STANDBY', '2026-12-01 11:22:00']);
    t.eq(RV.fromChemstation(null, NOW), { block: null, ageS: null, live: null, state: null, since: null,
                                          timeInStateS: null, abortSupported: false, readAt: NOW, bridgeLocked: null,
                                          statusAgeS: null });
    t.eq(RV.durationWords(42), '42 s');
    t.eq(RV.durationWords(700), '11 min');
    t.eq(RV.durationWords(7500), '2 h 05 min');
    // settings = the GC's cs_settings (from GET …/run-setup); null = not known yet (no bridge check)
    t.eq(RV.gcStateText(cs, NOW + 20000, ON), { text: 'ChemStation STANDBY · method SIMDISB.M · for 12 min', tone: 'final' });
    t.eq(RV.gcStateText(cs, NOW + 20000, null).text, 'ChemStation STANDBY · method SIMDISB.M · for 12 min');
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: Object.assign({}, csBody.block, { acq_status: 'RUN', sample: '26-1187' }) }), NOW), NOW, ON),
        { text: 'ChemStation RUN · method SIMDISB.M · for 11 min · sample 26-1187', tone: 'final' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: Object.assign({}, csBody.block, { acq_status: 'ERROR' }) }), NOW), NOW, ON).tone, 'error');
    t.eq(RV.gcStateText(null, NOW, ON), { text: "No word yet from this GC's PC about ChemStation.", tone: 'held' });
    t.eq(RV.gcStateText(cs, NOW, { bridge_enabled: false }),
        { text: "Not reading ChemStation's status for this GC: turn it on in Setup.", tone: '' });
    // v9.0.1: while the bridge is locked the line never asks for the bridge or blames
    // agent.json; v9.1: it is about reading ChemStation's log instead (spec §24)
    const LOCK = 'Locked: reading ChemStation over DDE crashed it on GC-2 during phase 0 (Dec 3). ' +
                 'The bridge stays off until a safe way to read it is confirmed at the PC.';
    const LOG_OFF = { text: "Not reading ChemStation's log for this GC: turn it on in Setup.", tone: '' };
    t.eq(RV.gcStateText(cs, NOW, { bridge_enabled: false }, LOCK), LOG_OFF);
    t.eq(RV.gcStateText(cs, NOW, { bridge_enabled: true }, LOCK), LOG_OFF);
    t.eq(RV.gcStateText(null, NOW, null, LOCK), LOG_OFF);
    t.eq(RV.gcStateText(null, NOW, { log_bridge: true }, LOCK),
        { text: "Waiting for the GC PC to read ChemStation's log.", tone: 'held' });
    // v9.1: the log's state; PRERUN with no sequence is Ready
    const logBody = Object.assign({}, csBody, { state: 'PRERUN', block: { bridge: 'ok', service: 'log', acq_status: 'PRERUN',
                                   sequence_on: 0, method: 'SIMDISTB.M', sample: null } });
    const logCs = RV.fromChemstation(logBody, NOW);
    t.eq(RV.gcStateText(logCs, NOW + 20000, { log_bridge: true }, LOCK),
        { text: 'ChemStation Ready · method SIMDISTB.M · for 12 min', tone: 'final' });
    const inSeq = RV.fromChemstation(Object.assign({}, logBody, { block: Object.assign({}, logBody.block, { sequence_on: 1 }) }), NOW);
    t.eq(RV.gcStateText(inSeq, NOW, null, LOCK).text, 'ChemStation PRERUN · sequence running · method SIMDISTB.M · for 11 min');
    const notReady = RV.fromChemstation(Object.assign({}, logBody, { block: Object.assign({}, logBody.block, { acq_status: 'NOTREADY' }) }), NOW);
    t.eq(RV.gcStateText(notReady, NOW, null, LOCK).text, 'ChemStation NOTREADY · method SIMDISTB.M · for 11 min');
    const gone = RV.fromChemstation(Object.assign({}, logBody, { block: { bridge: 'no-chemstation', service: 'log', detail: 'ChemStation is not running' } }), NOW);
    t.eq(RV.gcStateText(gone, NOW, null, LOCK), { text: 'ChemStation is not running.', tone: 'error' });
    const noLog = RV.fromChemstation(Object.assign({}, logBody, { block: { bridge: 'no-chemstation', service: 'log', detail: "ChemStation's log isn't there" } }), NOW);
    t.eq(RV.gcStateText(noLog, NOW, null, LOCK), { text: "ChemStation's log isn't there.", tone: 'error' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, logBody, { live: false, age_s: 190 }), NOW), NOW, null, LOCK),
        { text: 'No word from the GC PC for 3 min.', tone: 'error' });
    t.eq(RV.gcStateText(cs, NOW + 20000, ON, null).text, 'ChemStation STANDBY · method SIMDISB.M · for 12 min');
    // the GC's own answer carries the lock too: with no run setup answer (or settings) the
    // "disabled" fallback gives the lock's reason, not agent.json
    const offBody = Object.assign({}, csBody, { block: { bridge: 'disabled' } });
    const lockedCs = RV.fromChemstation(Object.assign({}, offBody, { bridge_locked: LOCK }), NOW);
    t.eq(lockedCs.bridgeLocked, LOCK);
    t.eq(RV.gcStateText(lockedCs, NOW, null, null), LOG_OFF);
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, offBody, { bridge_locked: null }), NOW), NOW, null, null),
        { text: 'The bridge is off on the GC PC (its agent.json).', tone: 'error' });
    t.eq(RV.fromChemstation(Object.assign({}, csBody, { bridge_locked: 7 }), NOW).bridgeLocked, null);
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: null }), NOW), NOW, ON),
        { text: "The GC PC hasn't reported ChemStation yet.", tone: 'held' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { live: false, age_s: 190 }), NOW), NOW, ON),
        { text: 'No word from the GC PC for 3 min.', tone: 'error' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: { bridge: 'no-chemstation' } }), NOW), NOW, ON),
        { text: 'ChemStation is not running on the GC PC.', tone: 'error' });

    // ── the instrument card's run line (an /api/instruments row's `chemstation`) ──
    t.eq(RV.cardText({ state: 'RUN', sequence_id: 7, gate_reason: 'run-in-progress', qc_only: false,
                       eta: { finish_at: iso(NOW + 60 * MIN) } }, NOW), 'sequence running · done ~12:34 pm');
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'qc-only', qc_only: true, eta: { on_hold: true } }, NOW), 'QC only · samples wait');
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'paused', qc_only: false, eta: { on_hold: true } }, NOW), 'held · paused');
    t.eq(RV.cardText({ state: 'STANDBY', sequence_id: null, qc_only: false }, NOW), 'ChemStation STANDBY · no sequence');
    t.eq(RV.cardText({}, NOW), 'no sequence');
    // v9.1 (review 7): read from ChemStation's log, the card says what the run page says
    t.eq(RV.cardText({ state: 'PRERUN', service: 'log', sequence_on: 0, sequence_id: null }, NOW), 'ChemStation Ready · no sequence');
    t.eq(RV.cardText({ state: 'PRERUN', service: 'log', sequence_on: 1, sequence_id: null }, NOW), 'ChemStation PRERUN · sequence running');
    t.eq(RV.cardText({ state: 'RUN', service: 'log', sequence_on: 1, sequence_id: null }, NOW), 'ChemStation RUN · sequence running');
    t.eq(RV.cardText({ state: 'NOTREADY', service: 'log', sequence_on: null, sequence_id: null }, NOW), 'ChemStation NOTREADY · no sequence');
    t.eq(RV.cardText(null, NOW), '');

    // review fix: a QC treated as failed counts as a failed QC (before-fail ids and the tray)
    const C = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { verdict: pass }),
               run(3, 3, 'sample', 'ended', 3),
               run(4, 4, 'qc', 'failed', 2, { resolution: 'treat-as-failed', resolved_by: 'Ryan' })];
    t.eq([...RV.beforeFailIds(C)], [3]);
    const ct = RV.vialStates(C, S, {});
    t.eq(ct[2].state, 'before-fail');
    t.eq(ct[1].state, 'qc-fail');
    // review fix: a reusable vial shows its LATEST run's state, not the worst it ever had
    const D = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { verdict: fail }),
               run(3, 3, 'sample', 'ended', 3), run(4, 4, 'qc', 'ended', 2, { verdict: pass })];
    t.eq(RV.vialStates(D, S, {})[1].state, 'done');
    t.eq(RV.vialStates(D.slice(0, 2), S, {})[1].state, 'qc-fail');
    t.eq(RV.vialStates(D.concat([run(5, 5, 'qc', 'running', 2)]), S, {})[1].state, 'running');
    // review nits
    t.eq(RV.gateSentence({ reason: 'surprise' }, ctxG).text, 'The hub is holding the next vial (surprise).');
    t.eq(RV.statePill({ sequence: { state: 'running' }, runs: [run(1, 1, 'sample', 'running', null)], gate: null }), { text: 'Running', tone: 'run' });
    t.eq(RV.runningPill([run(1, 1, 'sample', 'running', null, { name: '26-1' })]), '26-1');
    const noTime = Object.assign({}, qv, { calibration: { sample_id: 502, saved_by: 'Ryan C (10.0.0.5)', saved_at: null } });
    t.eq(RV.calRowsView(noTime, { iid: 'gc2', gcName: 'GC-2', nowMs: NOW })[1].peaks, "saved by Ryan C · GC-2's calibration now");
    t.eq(/ {2}/.test(RV.calRowsView(Object.assign({}, qv, { calibration: { sample_id: 502, saved_by: null, saved_at: null } }),
        { gcName: 'GC-2', nowMs: NOW })[1].peaks), false);
    // the server's can_end / end_reason win when it sends them
    const sv = RV.fromQcView({ can_end: false, end_reason: 'every QC in the batch has to pass', batch: [q(41, 'pass'), q(42, 'pass')] });
    t.eq([sv.canEnd, sv.endReason], [false, 'every QC in the batch has to pass']);
    t.eq(RV.endView(sv), { ok: false, text: 'Every QC in the batch has to pass.' });
    t.eq(RV.endView(Object.assign({}, sv, { canEnd: false, endReason: null })), { ok: false, text: 'Not yet: every QC in the last batch has to pass.' });
    const sy = RV.fromQcView({ can_end: true, batch: [q(41, 'pass')] });
    t.eq(RV.endView(sy), { ok: true, text: 'The QC in the last batch passed. Ending it is logged with your name.' });
    t.eq(RV.endView(RV.fromQcView({ can_end: true, batch: [q(41, 'pass'), q(42, 'fail')] })).ok, true);   // the server decides
    t.eq(RV.endView(RV.fromQcView({ can_end: 'yes', batch: [q(41, 'pass')] })).ok, true);                 // not boolean: local rule
    // re-review: a reusable vial's latest run is the latest that STARTED or ENDED; waiting only when all wait
    const F = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { verdict: pass }), run(3, 3, 'sample', 'ended', 3),
               run(4, 4, 'qc', 'ended', 2, { verdict: fail }), run(5, 5, 'sample', 'waiting', 5), run(6, 6, 'qc', 'waiting', 2)];
    t.eq(RV.vialStates(F, S, {})[1].state, 'qc-fail');
    const G = [run(1, 1, 'blank', 'failed', 1), run(2, 2, 'blank', 'waiting', 1)];
    t.eq(RV.vialStates(G, S, {})[0].state, 'problem');
    t.eq(RV.vialStates([run(1, 1, 'qc', 'waiting', 2), run(2, 2, 'qc', 'waiting', 2)], S, {})[1].state, 'waiting');
    t.eq(RV.vialStates([run(1, 1, 'qc', 'ended', 2, { verdict: pass }), run(2, 2, 'qc', 'waiting', 2)], S, {})[1].state, 'done');
    // a QC run can't be skipped (spec §10); one that did not run is retried (and "it ran" when
    // unknown); re-run and treat-as-failed are for a QC that ENDED without a verdict (lane U review)
    const qcActs = [{ action: 'retry', label: 'Retry' }];
    for (const st of ['failed', 'refused']) t.eq(RV.runActions(run(20, 20, 'qc', st, 2), actx), qcActs);
    t.eq(RV.runActions(run(21, 21, 'qc', 'unknown', 2), actx), qcActs.concat([{ action: 'ran', label: 'It ran' }]));
    // every case the hub's resolve_run is pinned with (tests/chemstation/test_resolve_cases.py)
    const RC = require('../fixtures/chemstation/resolve_cases.json');
    for (const c of RC.cases) {
        const r = run(40, 40, c.kind, c.state, 3, { verdict: c.verdict ? { outcome: c.verdict, reason: '', cuts: [] } : null,
                                                    resolution: c.resolution,
                                                    ended_at: c.ended_minutes_ago === null ? null : iso(NOW - c.ended_minutes_ago * MIN) });
        const offered = RV.runActions(r, { seqState: 'paused', gate: null, lease: null, nowMs: NOW, verdictMinutes: RC.verdict_minutes })
            .map(a => a.action).filter(a => a !== 'remove');
        t.eq(offered, c.offered, c.name);
    }
    // a QC whose result is not late yet says it is coming; the hub's gate calling it late counts too
    const newQc = run(41, 41, 'qc', 'ended', 2, { ended_at: iso(NOW - 5 * MIN) });
    t.eq(RV.runStatus(newQc, { nowMs: NOW, verdictMinutes: 20 }), { text: 'Waiting for its result (normally a few minutes)', tone: 'held', marks: [] });
    t.eq(RV.runActions(newQc, { seqState: 'running', gate: { reason: 'waiting-qc', run_id: 41, late: true }, nowMs: NOW, verdictMinutes: 20 }).map(a => a.action),
        ['rerun-qc', 'treat-as-failed']);
    t.eq(RV.runStatus(newQc, { nowMs: NOW + 30 * MIN, verdictMinutes: 20 }).text, 'result late');
    for (const st of ['failed', 'refused', 'unknown']) {
        t.eq(RV.runActions(run(22, 22, 'qc', st, 2), actx).some(a => a.action === 'skip'), false);
    }
    t.eq(RV.runActions(run(23, 23, 'sample', 'failed', 6), actx).some(a => a.action === 'skip'), true);   // others keep Skip
    t.eq(RV.refusalText({ error: 'x', reason: 'qc-skip' }), "A QC run can't be skipped: re-run it, or treat it as failed.");
    t.eq(/skip/i.test(RV.gateSentence({ reason: 'needs-a-person', run_id: 30 }, { gcName: 'GC-2', runs: [run(30, 30, 'qc', 'failed', 2)] }).text), false);
    // the sentence names only what the row offers (a QC that did not run is retried)
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 30 }, { gcName: 'GC-2', runs: [run(30, 30, 'qc', 'failed', 2)] }).text.endsWith('it did not start. Retry it.'), true);
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 31 }, { gcName: 'GC-2', runs: [run(31, 31, 'qc', 'unknown', 2)] }).text.endsWith('Retry it, or say it ran.'), true);
    t.eq(RV.refusalText({ error: 'x', reason: 'qc-first' }), 'Keep a QC before the samples: this would leave a sample with no QC before it.');
    // J6 and J7 add their blocks above this line

    // v9.4 round 3 (B4): Abort also between a block's runs (post-run, cool-down):
    // a waiting run leased into ChemStation's table is still the hub's block
    t.eq(RV.abortable([run(1, 1, 'blank', 'running', 1)]), 'running');
    t.eq(RV.abortable([run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'waiting', 2, { leased_at: iso(NOW) })]), 'between');
    t.eq(RV.abortable([run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'waiting', 2)]), null);
    t.eq(RV.abortable([run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { leased_at: iso(NOW) })]), null);
    t.eq(RV.abortable([]), null);
};
