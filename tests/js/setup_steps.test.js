// v9.4 (spec §27; Ryan 2026-12-04): Setup part 3 opens once the GC's agent found
// ChemStation's command line (the hub's control_locked is null), and its "tried"
// line is the four phase-0 steps, run from here: each a button, steps 3 and 4
// naming who is at the GC, the outcome in plain words and the table read back.
const RS = require('../../static/js/run_setup_logic.js');
const U = require('../../static/js/ui_logic.js');

const LOCK = 'Locked: DDE';
const VIEW = { log: 'reading', found: true, names_match: true, reads: true, cs_name: 'D7096' };
const items = (done) => [1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map(n => ({ item: n, done: done.includes(n), blocked_by: null }));
const step = (n, extra) => Object.assign({ n, title: 't' + n, flag: '--x', done: false, by: null, person: null, at: null,
    state: null, detail: null, error: null, result: null, issued_by: null, issued_at: null }, extra || {});

module.exports = (t) => {
    // ── part 3: the hub's control_locked decides (DDE's bridge_locked does not) ──
    const rs = (control_locked) => ({ items: items([1, 2, 3, 5, 6]), view: VIEW, bridge_locked: LOCK, control_locked });
    const agent = { last_seen: '2026-12-04T10:00:00Z' };
    let sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: rs("Remote control needs ChemStation's command line on the GC's PC: ChemStation's online window isn't open."), agent });
    t.eq(sm.parts[2].available, false);
    t.eq(sm.parts[2].reason, "Remote control needs ChemStation's command line on the GC's PC: ChemStation's online window isn't open.");
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: rs(null), agent });
    t.eq(sm.parts[2].available, true);
    t.eq(sm.parts[2].total, 6);
    // an older hub (no control_locked): DDE's lock keeps part 3 closed, as in v9.2
    sm = U.setupSummary({ id: 'gc2', name: 'GC-2', runSetup: { items: items([1]), view: VIEW, bridge_locked: LOCK }, agent });
    t.eq(sm.parts[2].available, false);
    t.eq(sm.parts[2].reason, U.CONTROL_LOCKED);

    // ── fromChecklist ──
    const cl = RS.fromChecklist({ items: [], bridge_locked: LOCK, control_locked: null, view: { steps: [step(1)] } }, 0);
    t.eq(cl.controlLocked, null);
    t.eq(cl.cmdline, true);                          // the four steps, not the v9.0 trial
    t.eq(RS.fromChecklist({ items: [], bridge_locked: LOCK }, 0).cmdline, false);

    // ── the four buttons and their words ──
    t.eq(RS.STEP_BUTTONS, ["Read ChemStation's sequence table", "Write a 2-line test table (doesn't run it)",
        'Run the 2-line test table — someone must be at the GC with vials 1 and 2 loaded',
        'Start it again and abort it during the blank, then put the lab\'s table back']);
    const NOW = Date.parse('2026-12-04T10:10:00Z');
    let v = RS.stepsView([step(1, { done: true, by: 'Ryan', at: '2026-12-04T10:00:00Z', state: 'done',
                                   detail: "ChemStation's sequence table holds 2 rows.",
                                   result: { rows: [{ Vial: '1', SampleName: 'Blank' }, { Vial: '2', SampleName: 'AF26' }] } }),
                          step(2, { state: 'pending', issued_by: 'Ryan', issued_at: '2026-12-04T10:09:00Z' }),
                          step(3), step(4, { state: 'refused', error: 'remote control is off at this PC' })], NOW);
    t.eq(v.map(s => s.status), ['done', 'sent', 'todo', 'refused']);
    t.eq(v[0].text.startsWith('Done by Ryan'), true);
    t.eq(v[0].rows, { columns: ['Vial', 'SampleName'], rows: [['1', 'Blank'], ['2', 'AF26']] });
    t.eq(v[1].text, "Sent by Ryan 1 min ago: waiting for GC's PC.".replace("GC's", "the GC's"));
    t.eq(v[3].text, "Refused: remote control is off at this PC.");
    t.eq(v.map(s => s.canRun), [false, false, false, false]);      // one step at a time
    t.eq(v.map(s => s.needsPerson), [false, false, true, true]);
    v = RS.stepsView([step(1, { done: true, state: 'done' }), step(2), step(3), step(4)], NOW);
    t.eq(v.map(s => s.canRun), [true, true, true, true]);
    t.eq(v[1].label, "Write a 2-line test table (doesn't run it)");
    // before step 2, said plainly: the lab's table is kept and put back; no file is ever saved
    t.eq(/kept/.test(RS.BEFORE_STEP_2) && /put back/.test(RS.BEFORE_STEP_2) && /never/.test(RS.BEFORE_STEP_2), true);
    t.eq(/sequence file/.test(RS.BEFORE_STEP_2), true);
    // a column ChemStation lacks shows in the words
    v = RS.stepsView([step(1, { state: 'done', done: true, detail: 'x', result: { rows: [], missing_columns: ['DataFilename or DataFile'] } }), step(2), step(3), step(4)], NOW);
    t.eq(/DataFilename or DataFile/.test(v[0].text), true);
    // ChemStation's column order, whatever order the hub's JSON put the keys in
    v = RS.stepsView([step(1, { state: 'done', done: true, result: { rows: [{ SampleName: 'Blank', DataFilename: 'x', Vial: '1' }] } }),
                      step(2), step(3), step(4)], NOW);
    t.eq(v[0].rows.columns, ['Vial', 'SampleName', 'DataFilename']);

    // ── putting the lab's table back ──
    t.eq(RS.restoreView(null), { text: '', status: 'none' });
    t.eq(RS.restoreView({ state: 'done', detail: "Put the lab's table back: 3 rows, read back and compared." }).status, 'done');

    // ── the line's words in command-line mode ──
    const p = RS.plainItem('tried', { gc: 'GC-2', view: {}, done: false, cmdline: true });
    t.eq(p.title, 'The four command-line steps, with someone at the GC');
    t.eq(/vials 1 and 2/.test(p.text), true);
    t.eq(RS.plainItem('tried', { gc: 'GC-2', done: true, cmdline: true }).text, 'Done: all four steps worked on GC-2.');
};
