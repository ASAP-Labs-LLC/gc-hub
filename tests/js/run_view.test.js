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
    }
    t.eq(RV.gateSentence({ reason: 'qc-only' }, ctxG), { text: 'Customer samples wait: GC-2 is QC only', tone: 'bad', action: 'qc-only' });
    t.eq(RV.gateSentence({ reason: 'go', run_id: 5 }, ctxG), { text: 'Starting the next vial.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'stopped' }, ctxG), { text: 'This sequence has ended: nothing more will start.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'control-off', item: 5 }, ctxG),
        { text: 'Remote control is off for GC-2: run setup item 5 (QC check matches LEM) is not done.', tone: 'warn', action: 'setup' });
    t.eq(RV.gateSentence({ reason: 'control-off', item: null }, ctxG),
        { text: 'Remote control is off for GC-2. Turn it on in Run setup.', tone: 'warn', action: 'setup' });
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
    t.eq(RV.runStatus(run(13, 13, 'qc', 'ended', 2), rctx), { text: 'waiting for its result', tone: 'held', marks: [] });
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
    t.eq(RV.runActions(run(13, 13, 'qc', 'ended', 2), actx), []);                            // not late yet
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

    // J6 and J7 add their blocks above this line
};
