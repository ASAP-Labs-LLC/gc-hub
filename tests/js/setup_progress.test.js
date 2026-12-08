// v9.5.1: a step's progress on Setup part 3 (Ryan: "Spiny wheel while waiting for 'read
// chemstation table' it took long and I thought it errored out"), and the table a step
// read back behind "Show the table" (Ryan: "step 5.1 stretches past the screen").
const RS = require('../../static/js/run_setup_logic.js');

const step = (n, extra) => Object.assign({ n, title: 't' + n, flag: '--x', done: false, by: null, person: null, at: null,
    state: null, detail: null, error: null, result: null, issued_by: null, issued_at: null,
    progress: null, running_s: null, usual_s: null, summary: null }, extra || {});
const four = (s1) => [s1, step(2), step(3), step(4)];
const NOW = Date.parse('2026-12-07T16:10:00Z');

module.exports = (t) => {
    // the words for times
    t.eq(RS.durationWords(5), '5 s');
    t.eq(RS.durationWords(65), '1 min 5 s');
    t.eq(RS.durationWords(600), '10 min');
    t.eq(RS.usualWords(40), 'about 40 s');
    t.eq(RS.usualWords(75), 'about 1½ min');
    t.eq(RS.usualWords(90), 'about 1½ min');
    t.eq(RS.usualWords(115), 'about 2 min');
    t.eq(RS.usualWords(165), 'about 3 min');
    t.eq(RS.usualWords(2400), 'about 40 min');

    // taken by the GC's PC: what it is doing, the time so far, the usual time
    let v = RS.stepsView(four(step(1, { state: 'accepted', issued_by: 'Ryan', issued_at: '2026-12-07T16:09:00Z',
        progress: "Reading ChemStation's table: row 23 of 60", running_s: 20, usual_s: 75 })), NOW, NOW - 10000);
    t.eq(v[0].status, 'sent');
    t.eq(v[0].text, "Reading ChemStation's table: row 23 of 60.");
    t.eq(v[0].timing, '30 s so far; usually about 1½ min.');
    t.eq(v[0].slow, null);
    t.eq(v.every(s => s.canRun === false), true);              // one step at a time, as before

    // no words from the GC's PC yet: working on it, never an error
    v = RS.stepsView(four(step(1, { state: 'accepted', running_s: 4, usual_s: 75 })), NOW, NOW);
    t.eq(v[0].text, "The GC's PC is working on it.");
    t.eq(v[0].timing, '4 s so far; usually about 1½ min.');

    // past twice the usual time: said, and still no error
    v = RS.stepsView(four(step(1, { state: 'accepted', progress: 'Reading it back: row 3 of 60',
        running_s: 151, usual_s: 75 })), NOW, NOW);
    t.eq(v[0].status, 'sent');
    t.eq(v[0].slow, "Taking longer than usual. ChemStation may be busy; nothing is wrong unless the GC's PC reports an error.");

    // sent, not yet taken: as before
    v = RS.stepsView(four(step(1, { state: 'pending', issued_by: 'Ryan', issued_at: '2026-12-07T16:09:00Z', usual_s: 75 })), NOW, NOW);
    t.eq(v[0].text.endsWith(": waiting for the GC's PC."), true);
    t.eq(v[0].timing, null);

    // an error only when the GC's PC reports one (or the step's own time ran out)
    v = RS.stepsView(four(step(1, { state: 'failed', error: "unknown: no word from the GC PC 30 min after it took this request" })), NOW, NOW);
    t.eq(v[0].status, 'failed');
    t.eq(v[0].timing, null);

    // the table read back: a one-line summary first; the table behind "Show the table"
    const rows = [{ Vial: '1', SampleName: 'Blank' }, { Vial: '2', SampleName: 'AF26' }];
    v = RS.stepsView(four(step(1, { done: true, state: 'done', result: { rows },
        summary: '2 rows read: vial 1 Blank, vial 2 the QC sample. Every column read (2 columns); nothing was changed.' })), NOW, NOW);
    t.eq(v[0].summary, '2 rows read: vial 1 Blank, vial 2 the QC sample. Every column read (2 columns); nothing was changed.');
    t.eq(v[0].rows.rows.length, 2);
    t.eq(RS.TABLE_DISCLOSURE, 'Show the table');

    // the put-back: the same
    let r = RS.restoreView({ state: 'accepted', progress: "Putting the lab's table back: row 20 of 60",
        running_s: 50, usual_s: 165 }, NOW, NOW);
    t.eq(r.status, 'sent');
    t.eq(r.text, "Putting the lab's table back: row 20 of 60.");
    t.eq(r.timing, '50 s so far; usually about 3 min.');
    r = RS.restoreView({ state: 'accepted', running_s: 400, usual_s: 165 }, NOW, NOW);
    t.eq(r.slow !== null, true);
    t.eq(RS.restoreView({ state: 'pending' }, NOW, NOW).text, "Sent: waiting for the GC's PC.");
};
