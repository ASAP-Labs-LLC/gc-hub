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
                                           rack: null, agentLive: null, instrumentName: null });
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
    t.eq(tray[1], { vial: 2, state: 'waiting', kind: 'qc', title: 'Vial 2: AF26 · loaded, waiting', runIds: [2, 6] });
    t.eq(tray[3], { vial: 4, state: 'running', kind: 'sample', title: 'Vial 4: 26-4 · injecting now', runIds: [4] });
    t.eq(tray[4].state, 'waiting');
    t.eq(tray[6], { vial: 7, state: 'empty', kind: null, title: 'Vial 7: empty', runIds: [] });   // removed run
    t.eq(RV.vialStates(A, S, { qcOnly: true })[4].state, 'qc-only-wait');
    t.eq(RV.vialStates(A, S, { qcOnly: true })[1].state, 'waiting');      // the QC itself may run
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

    // ── the top bar's pills ───────────────────────────────────────────────
    t.eq(RV.statePill(null), { text: 'No sequence running', tone: '' });
    t.eq(RV.statePill(running), { text: 'Running vial 4', tone: 'run' });
    const held = { sequence: { state: 'running' }, runs: B.slice(0, 5), gate: { reason: 'waiting-qc' } };
    t.eq(RV.statePill(held), { text: 'Held · waiting for the QC result', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'running' }, runs: [], gate: { reason: 'go' } }), { text: 'Running', tone: 'run' });
    t.eq(RV.statePill({ sequence: { state: 'paused' }, runs: A, gate: null }), { text: 'Paused', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'starting' }, runs: [], gate: null }), { text: 'Starting · waiting for the GC PC', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'finished' }, runs: [], gate: null }), { text: 'Finished', tone: 'final' });
    t.eq(RV.runningPill(A), 'Running 26-4 · vial 4');
    t.eq(RV.runningPill(B), null);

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
    // J6 and J7 add their blocks above this line
};
