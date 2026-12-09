// v10.2.1: Run-page visual alert for ChemStation focus / minimized / dialog / CP load errors.
const RV = require('../../static/js/run_view.js');

function mkView(seqState, runExtra, gateExtra) {
    return {
        sequence: { id: 12, state: seqState, pause_reason: seqState === 'paused' ? 'refused' : null },
        runs: [
            Object.assign({
                id: 50, position: 1, vial: 1, name: 'Blank', kind: 'blank',
                state: 'refused', state_detail: '', resolution: null,
            }, runExtra || {}),
        ],
        gate: Object.assign({ decision: 'hold', reason: 'needs-a-person', run_id: 50 }, gateExtra || {}),
    };
}

module.exports = (t) => {
    // 1. Unfocused ChemStation -> clear focus banner with Retry & resume
    const unfocused = RV.chemstationAlert(mkView('paused', {
        state_detail: "ChemStation is not in focus on the GC PC and didn't answer: click ChemStation on the GC PC to bring it to the front, then retry; nothing was written",
    }), { gcName: 'GC-1' });
    t.eq(unfocused.kind, 'focus');
    t.eq(unfocused.title, "ChemStation isn't in focus on GC-1");
    t.eq(unfocused.needsResume, true);
    t.eq(unfocused.actionLabel, 'Retry & resume');
    t.eq(unfocused.runId, 50);
    t.eq(unfocused.steps.length, 3);

    // 2. Minimized ChemStation -> clear minimized banner
    const minimized = RV.chemstationAlert(mkView('paused', {
        state_detail: 'ChemStation is minimized on the GC PC and could not be restored automatically: click ChemStation in the taskbar to bring it to the front, then retry; nothing was written',
    }), { gcName: 'GC-2' });
    t.eq(minimized.kind, 'focus');
    t.eq(minimized.title, 'ChemStation is minimized on GC-2');
    t.eq(minimized.steps[0].includes('taskbar'), true);

    // 3. Blocking modal dialog -> dialog banner
    const dialog = RV.chemstationAlert(mkView('running', {
        state_detail: 'the Sequence Table window is open at the PC: close it first; nothing was written',
    }), { gcName: 'GC-2' });
    t.eq(dialog.kind, 'dialog');
    t.eq(dialog.title, 'A ChemStation window is blocking GC-2');
    t.eq(dialog.needsResume, false);
    t.eq(dialog.actionLabel, 'Retry this run');

    // 3b. Sampler Module Error Report (6890/7683 return-vial prompt) -> dedicated guidance
    const sampler = RV.chemstationAlert(mkView('paused', {
        state_detail: 'the Sampler Module Error Report window is open at the PC: close it first; nothing was written',
    }), { gcName: 'GC-1' });
    t.eq(sampler.kind, 'dialog');
    t.eq(sampler.title, 'Sampler Module Error Report is open on GC-1');
    t.eq(sampler.summary.includes('return the vial'), true);
    t.eq(sampler.steps.some(s => s.includes('Sample Overlap')), true);

    // 4. CP busy / didn't answer -> cp-busy banner mentioning focus & dialogs
    const busy = RV.chemstationAlert(mkView('paused', {
        state_detail: "ChemStation's own processor (CP) didn't answer within 3 s: a dialog may be open, or something is running in it: close it first; nothing was written",
    }), { gcName: 'GC-1' });
    t.eq(busy.kind, 'cp-busy');
    t.eq(busy.title, "ChemStation didn't answer on GC-1");
    t.eq(busy.summary.includes('not be in focus'), true);

    // 5. General refused run on QC -> uses "the QC sample" (never internal QC name)
    const qcRefused = RV.chemstationAlert(mkView('paused', {
        kind: 'qc', name: 'AF26', vial: 2,
        state_detail: 'Allow remote control is off at this PC (tray); nothing was written',
    }), { gcName: 'GC-1' });
    t.eq(qcRefused.kind, 'load-error');
    t.eq(qcRefused.runLabel, 'the QC sample');
    t.eq(qcRefused.summary.includes('AF26'), false);
    t.eq(qcRefused.summary.includes('the QC sample'), true);

    // 6. Someone's table & local PC sequence are already handled by their own cards -> null
    t.eq(RV.chemstationAlert(mkView('paused', {
        state_detail: "ChemStation's sequence table still holds a sequence the hub didn't write: the hub never writes over it.",
    }), { gcName: 'GC-2' }), null);
    t.eq(RV.chemstationAlert(mkView('paused', {
        state_detail: 'ChemStation is running a sequence started at the GC (vial 39): the hub writes nothing while it runs.',
    }), { gcName: 'GC-2' }), null);

    // 7. Resolved run or finished sequence -> null
    t.eq(RV.chemstationAlert(mkView('paused', {
        resolution: 'retry',
        state_detail: 'ChemStation is not in focus on the GC PC',
    }), { gcName: 'GC-1' }), null);
    t.eq(RV.chemstationAlert(mkView('finished', {
        state_detail: 'ChemStation is not in focus on the GC PC',
    }), { gcName: 'GC-1' }), null);
    t.eq(RV.chemstationAlert(null, { gcName: 'GC-1' }), null);
};
