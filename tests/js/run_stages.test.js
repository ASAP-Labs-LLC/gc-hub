// v9.5.2: a sequence start in stages (Ryan: "it took forever to start and that needs a
// loading bar too"): the hub's start_stage worded on the Run page and the GC's card,
// with the time so far moving on from when the page loaded, never a bare spinner.
const RV = require('../../static/js/run_view.js');

const NOW = Date.parse('2026-12-07T17:35:00Z');
const st = (n, text, since_s, extra) => Object.assign({ n, text, since_s, usual_s: 30, slow: null, action: null, run_id: 1 }, extra || {});

module.exports = (t) => {
    t.eq(RV.stageView(null, NOW, NOW), null);
    t.eq(RV.stageView(st(1, "Sent to GC-2's computer", 12), NOW, NOW).text, "Sent to GC-2's computer (12 s ago)");
    t.eq(RV.stageView(st(1, "Sent to GC-2's computer", 12), NOW + 60000, NOW).text, "Sent to GC-2's computer (1 min 12 s ago)");
    t.eq(RV.stageView(st(2, 'Writing the block to ChemStation (2 of 3)', 3), NOW, NOW).text,
         'Writing the block to ChemStation (2 of 3)');
    t.eq(RV.stageView(st(3, 'Read back and checked', 6), NOW, NOW).text, 'Read back and checked');
    let v = RV.stageView(st(4, 'Started: ChemStation is getting the GC ready', 130, { usual_s: 240 }), NOW + 5000, NOW);
    t.eq(v.text, 'Started: ChemStation is getting the GC ready (2:15 so far)');
    t.eq(v.slow, null);
    v = RV.stageView(st(4, 'Started: ChemStation is getting the GC ready', 600,
                        { usual_s: 240, slow: 'Taking longer than usual: ChemStation shows Not Ready' }), NOW, NOW);
    t.eq(v.slow, 'Taking longer than usual: ChemStation shows Not Ready');
    t.eq(v.step, 4);
    t.eq(RV.stageView(st(5, 'Injected vial 1 at 17:38', 5), NOW, NOW).text, 'Injected vial 1 at 17:38');
    v = RV.stageView(st(0, "ChemStation's sequence table still holds a sequence the hub didn't write (60 rows: Blank, the QC sample, 42100 …). The hub never writes over it.", 0,
                        { action: 'empty-table' }), NOW, NOW);
    t.eq(v.action, 'empty-table');
    t.eq(v.text.startsWith("ChemStation's sequence table still holds"), true);
    t.eq(RV.EMPTY_TABLE_LABEL, "Empty ChemStation's table (a copy is kept)");
    t.eq(RV.PUT_BACK_LABEL, 'Put that table back');
    // the confirmation names the rows and whether a sequence is on
    t.eq(RV.emptyTableConfirm({ count: 60, first: ['Blank', 'the QC sample', '42100'], seq_on: false }, 'GC-2'),
         "ChemStation's table on GC-2 holds 60 rows: Blank, the QC sample, 42100 … No sequence is on. " +
         "GC-2's computer keeps a copy first, empties the table only while ChemStation is idle with no window open, " +
         "and the hub then resumes this sequence. The copy can be put back with Put that table back.");
    t.eq(RV.emptyTableConfirm({ count: 1, first: ['Blank'], seq_on: true }, 'GC-2').indexOf('A sequence is on in ChemStation') > 0, true);
    // the Run page reads the view through fromSequenceView: what it draws must survive it
    const body = { sequence: { id: 7, state: 'starting', instrument_name: 'GC-2' }, runs: [], gate: null, eta: null,
                   progress: { run_id: 1, text: "Writing the hub's block: row 2 of 3", age_s: 1 },
                   start_stage: st(2, 'Writing the block to ChemStation (2 of 3)', 3),
                   lab_table: { count: 60, first: ['Blank'], seq_on: false, run_id: 1 },
                   table_copy: { rows: 60, first: ['Blank'], by: 'Ryan', at: 'x', kept: 'k.json' },
                   abort_words: { text: 'Stopping once the autosampler has put vial 1 back (0:40 left)', age_s: 2 } };
    const fv = RV.fromSequenceView(body, NOW);
    t.eq([fv.progress.text, fv.start_stage.n, fv.lab_table.count, fv.table_copy.rows, fv.readAt],
         ["Writing the hub's block: row 2 of 3", 2, 60, 60, NOW]);
    t.eq(fv.abort_words.text.startsWith('Stopping once the autosampler'), true);

    // what ChemStation is doing now: the stage, its run time ticking from the page's read
    // (v10.1.1: and counting the reading's own age, here the block's 1 s: one age for the
    // timer and "as of")
    const cs = { readAt: NOW, ageS: 1, live: true, block: { service: 'log', bridge: 'ok', acq_status: 'RUN', sequence_on: 1,
        stage: 'Data capture', run_time_min: 6.3, run_time_at: '2026-12-07 17:44:47', polled_at: '2026-12-07T17:44:47',
        expected_run_min: 11.6, vial: 1, seq_line: 1 } };
    t.eq(RV.runStatusText(cs, NOW, v => (v === 1 ? 'Blank' : null)), 'Data capture · 6:19 of about 11:36 · vial 1 (Blank)');
    t.eq(RV.runStatusText(cs, NOW + 12000, null), 'Data capture · 6:31 of about 11:36 · vial 1');
    // the 30 s heartbeat: a 25 s old reading is not stale; a 65 s one says how old it is
    t.eq(RV.runStatusText(Object.assign({}, cs, { ageS: 25 }), NOW, null).indexOf('as of'), -1);
    t.eq(RV.runStatusText(Object.assign({}, cs, { ageS: 65 }), NOW, null).endsWith('as of 1 min ago'), true);
    t.eq(RV.AGE_SHOWN_S, 50);
    t.eq(RV.gcStateText(cs, NOW, null, null, () => 'Blank').text, 'Data capture · 6:19 of about 11:36 · vial 1 (Blank)');
    t.eq(RV.runStatusText({ readAt: NOW, ageS: 0, block: { stage: 'Waiting for the GC to be ready' } }, NOW),
         'Waiting for the GC to be ready');
    t.eq(RV.runStatusText({ readAt: NOW, block: { acq_status: 'RUN' } }, NOW), null);      // an older agent

    // the card, once the start is over: what ChemStation is doing now
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'go', qc_only: false, start_stage: st(5, 'Injected vial 1 at 17:38', 5),
                       run_status: { stage: 'Data capture', run_time_min: 6.0, run_time_at: '2026-12-07 17:44:00',
                                     polled_at: '2026-12-07 17:44:00', expected_run_min: 11.6, vial: 1, seq_line: 1 } }, NOW),
         'Data capture · 6:00 of about 11:36 · vial 1');

    // the GC's card: the stage instead of "sequence running"
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'go', qc_only: false,
                       start_stage: st(4, 'Started: ChemStation is getting the GC ready', 70, { usual_s: 240 }) }, NOW),
         'Started: ChemStation is getting the GC ready (1:10 so far)');
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'go', qc_only: false,
                       start_stage: st(4, 'Started: ChemStation is getting the GC ready', 600,
                                       { usual_s: 240, slow: 'Taking longer than usual: ChemStation shows Not Ready' }) }, NOW),
         'Started: ChemStation is getting the GC ready (10:00 so far) · Taking longer than usual: ChemStation shows Not Ready');
};
