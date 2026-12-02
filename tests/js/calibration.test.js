// calibration.js (v4.0 lane E2): the peak-assignment page's pure parts, moved
// out of the template (a shell page has no inline script).
const C = require('../../static/js/calibration.js');

module.exports = (t) => {
    const compounds = [{ carbon: 5, bp: 36 }, { carbon: 6, bp: 69 }];
    // a saved assignment lands on the detected peak within 0.02 min
    const peaks = [{ rt: 1.00, intensity: 10 }, { rt: 2.00, intensity: 20 }, { rt: 3.0, intensity: 5 }];
    const prior = [{ rt: 1.01, choice: '5' }, { rt: 2.5, choice: '6' }, { rt: 3.0, choice: 'ignore' }];
    t.eq(C.matchChoices(peaks, prior).map(s => s.choice), ['5', '', 'ignore']);
    t.eq(C.priorFromAssignments([{ rt: 1, carbon: 5 }, { rt: 2, ignore: true }, { rt: 3 }]),
        [{ rt: 1, choice: '5' }, { rt: 2, choice: 'ignore' }, { rt: 3, choice: '' }]);
    t.eq(C.bpFor('5', compounds), 36);
    t.eq(C.bpFor('ignore', compounds), null);
    t.eq(C.bpFor('', compounds), null);
    t.eq(C.assignmentsFor([{ rt: 1, choice: '5' }, { rt: 2, choice: 'ignore' }, { rt: 3, choice: '' }]),
        [{ rt: 1, carbon: 5 }, { rt: 2, ignore: true }, { rt: 3 }]);
    t.eq(C.choiceOptions(compounds), [['', '— Unassigned —'], ['ignore', 'Ignore (extra)'],
        ['5', 'C5 — 36°C'], ['6', 'C6 — 69°C']]);
    // what Save says
    t.eq(C.savedText({ anchors: 2 }), ['Saved, but only 2 carbons assigned: assign at least 4 ' +
        '(ideally the full ladder) for accurate distillation numbers.', 'err']);
    t.eq(C.savedText({ anchors: 9, queued: 3 }), ['Saved: 9 calibration anchors active; 3 waiting samples queued', 'ok']);
    t.eq(C.savedText({ anchors: 9, queued: 1 }), ['Saved: 9 calibration anchors active; 1 waiting sample queued', 'ok']);
    t.eq(C.savedText({ anchors: 9 }), ['Saved: 9 calibration anchors active', 'ok']);
    t.eq(C.counts([{ choice: '5' }, { choice: 'ignore' }, { choice: '' }]), { peaks: 3, assigned: 1 });
    // v9 lane U: /calibration?instrument=<id>&sample=<id> names the CAL run and offers
    // "Use this run" unless it already is the GC's calibration run (the QC view's `calibration`)
    const meta = { sample_id: 502, instrument: 'gc3', lab_id: 'D2887 Cal Std', injection_datetime: '2026-12-01 13:42:00' };
    t.eq(C.preselect(meta, { sample_id: 502 }, 'gc3', 'GC-3'),
        { mode: 'current', text: "CAL run D2887 Cal Std (2026-12-01 13:42) is GC-3's calibration run: assign its peaks and save." });
    t.eq(C.preselect(meta, { sample_id: 501 }, 'gc3', 'GC-3').mode, 'offer');
    t.eq(C.preselect(meta, null, 'gc3', 'GC-3'),
        { mode: 'offer', text: "CAL run D2887 Cal Std (2026-12-01 13:42) is not GC-3's calibration run yet. Use it to assign its peaks " +
                               "here: its peak assignments start empty, and until you save, GC-3's new results wait for a calibration." });
    t.eq(C.preselect(Object.assign({}, meta, { instrument: 'gc1' }), null, 'gc3', 'GC-3'),
        { mode: 'other', text: 'CAL run D2887 Cal Std (2026-12-01 13:42) was received from gc1, not GC-3: a calibration must come from the same GC.' });
    t.eq(C.preselect(null, null, 'gc3', 'GC-3'), { mode: 'missing', text: 'That run is not in the hub.' });
    t.eq(C.sampleParam('?instrument=gc3&sample=502'), 502);
    t.eq(C.sampleParam('?instrument=gc3&sample=5x'), null);
    t.eq(C.sampleParam('?instrument=gc3'), null);
};
