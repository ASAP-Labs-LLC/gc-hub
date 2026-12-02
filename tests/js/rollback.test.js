// Admin · Server > Roll back (v9.0 lane V, spec D18): the button's state,
// the confirmation's words and the typed-version rule (the same cases as
// tests/test_rollback_request.py::test_confirm_matches).
const R = require('../../static/js/rollback.js');

const S = (over) => Object.assign({ current: 'v9.0.0', target: 'v8.4.0', reason: null, busy: [], blocked: [],
    sequences: [], pending: false, outcome: null, last_rollback: null, pid: 42 }, over || {});

module.exports = (t) => {
    // confirmMatches mirrors the server
    for (const typed of ['v8.4.0', '8.4.0', 'V8.4.0', '  v8.4.0 ']) t.eq(R.confirmMatches(typed, 'v8.4.0'), true);
    for (const typed of ['8.4', 'v8.4.1', 'vv8.4.0', '', null, 840, 'v9.0.0']) t.eq(R.confirmMatches(typed, 'v8.4.0'), false);
    t.eq(R.confirmMatches('', ''), false);
    t.eq(R.confirmMatches('v', 'v'), false);
    t.eq(R.confirmMatches('v8.4.0', null), false);

    // the button
    t.eq(R.view(S()), { label: 'Roll back to v8.4.0…', disabled: false, note: '', kind: '' });
    const off = R.view(S({ target: null, reason: "The server's updater can't roll back from here yet (it needs the v9 copy, see DEPLOY.md)." }));
    t.eq(off.disabled, true);
    t.eq(off.label, 'Roll back…');
    t.eq(off.note.includes('needs the v9 copy'), true);
    t.eq(R.view(null).disabled, true);
    t.eq(R.view(null).kind, 'err');
    const waiting = R.view(S({ pending: true }));
    t.eq([waiting.disabled, waiting.note.includes('Waiting for its answer')], [true, true]);
    const going = R.view(S({ pending: true, outcome: { state: 'accepted', to: 'v8.4.0' } }));
    t.eq([going.disabled, going.kind], [true, 'ok']);
    t.eq(going.note.startsWith('Rolling back: the hub restarts as v8.4.0 within a minute'), true);
    const refused = R.view(S({ outcome: { state: 'refused', to: 'v8.4.0', why: 'app is paused' } }));
    t.eq([refused.disabled, refused.kind], [false, 'err']);
    t.eq(refused.note, "The server's updater refused the rollback: app is paused. Nothing changed.");
    const unanswered = R.view(S({ outcome: { state: 'unanswered', to: 'v8.4.0' } }));
    t.eq(unanswered.note.includes("didn't answer within a minute"), true);
    t.eq(unanswered.note.includes('Roll back from the browser'), true);
    // refused, and now nothing to roll back to: both said
    const both = R.view(S({ target: null, reason: 'No earlier version is installed on the server.',
        outcome: { state: 'refused', to: 'v8.4.0', why: 'x' } }));
    t.eq(both.disabled, true);
    t.eq(both.note.endsWith('No earlier version is installed on the server.'), true);
    // a recent rollback that did not work is said once the page is back
    t.eq(R.view(S({ target: 'v8.3.0', last_rollback: { from: 'v9.0.0', to: 'v8.4.0', ok: false } })).note,
        'The last rollback, to v8.4.0, did not work: the server went back to v9.0.0. See updater.log on ASAPSV1.');
    t.eq(R.lastRollbackText({ from: 'v9.0.1', to: 'v9.0.0', ok: true }), 'Rolled back from v9.0.1 to v9.0.0 in the last hour.');
    t.eq(R.lastRollbackText(null), '');

    // the confirmation names each GC with an active sequence
    const c = R.confirmText(S({ sequences: [{ instrument: 'gc2', name: 'GC-2', state: 'running' },
        { instrument: 'gc1', name: 'GC-1', state: 'paused' }] }));
    t.eq(c.intro, 'Roll back the hub from v9.0.0 to v8.4.0?');
    t.eq(c.typeLabel, 'Type v8.4.0 to confirm');
    t.eq(c.goLabel, 'Roll back to v8.4.0');
    t.eq(c.items.length, 4);
    t.eq(c.items[2], 'GC-2 is running a sequence: it stops after the run in progress.');
    t.eq(c.items[3], 'GC-1 has a paused sequence: it stays paused.');
    t.eq(c.items[1].includes("held, so it won't install itself again"), true);
    t.eq(R.confirmText(S({ sequences: null })).items[2], 'Could not check whether a GC is running a sequence.');
    t.eq(R.confirmText(S()).items.length, 2);

    // busy work: like Restart, a purge can't be forced
    t.eq(R.busyPrompt(S()), null);
    t.eq(R.busyPrompt(S({ busy: ['a QBench upload is running'] })).canForce, true);
    const purge = R.busyPrompt(S({ busy: ['a purge'], blocked: ['a purge of gc1 is running'] }));
    t.eq([purge.canForce, purge.items], [false, ['a purge of gc1 is running']]);

    // the hub went quiet while a rollback waits: expected, the page waits for it
    t.eq(R.goneText('v8.4.0'), 'The hub stopped answering, as it does while it rolls back to v8.4.0. ' +
        'This page reconnects by itself.');
    t.eq(R.goneText(null).includes('the previous version'), true);

    // once /healthz answers from a new process
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v8.4.0'), 'Back up on v8.4.0. Reloading…');
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v9.0.0'), 'The hub came back on v9.0.0: the rollback did not take. Reloading…');
    t.eq(R.backText('v9.0.0', 'v8.4.0', 'v8.3.0'), 'The hub is back on v8.3.0. Reloading…');
};
