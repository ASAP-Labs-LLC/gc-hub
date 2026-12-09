// run_view.js (v10.5.0): send the table only, re-send it and continue, and the
// run list's polish: in-table runs, the selection bar (Remove selected, shift-click
// ranges, Select all waiting), the new refusals and the builder's front insert.
const RV = require('../../static/js/run_view.js');

const AT = new Date(2026, 11, 9, 11, 52).getTime();
function run(id, pos, kind, state, vial, extra) {
    return Object.assign({ id, position: pos, kind, state, vial,
        name: kind === 'qc' ? 'AF26' : kind === 'blank' ? 'Blank' : '26-' + id,
        verdict: null, resolution: null, resolved_by: null, started_at: null, ended_at: null, offline: false }, extra || {});
}
const IN_TABLE_WHY = "Loaded in ChemStation's table: use Remove selected, the table reloads after the current injection.";

module.exports = (t) => {
    // ── the adapter: the three new fields, and an older hub without them ──────
    const body = {
        sequence: { id: 7, state: 'paused' }, runs: [],
        table_sent: { at: new Date(AT).toISOString(), by: 'Ryan C (10.0.0.5)', rows: 12, state: 'sent', words: null },
        table_actions: { send: { ok: false, why: 'The sequence is not paused.' }, resend: { ok: true, why: null } },
        in_table: [5, 6, 'x', null],
    };
    const v = RV.fromSequenceView(body, AT);
    t.eq(v.table_sent, { at: new Date(AT).toISOString(), by: 'Ryan C (10.0.0.5)', rows: 12, state: 'sent', words: null });
    t.eq(v.table_actions, { send: { ok: false, why: 'The sequence is not paused.' }, resend: { ok: true, why: null } });
    t.eq(v.in_table, [5, 6]);
    const old = RV.fromSequenceView({ sequence: { id: 7, state: 'running' }, runs: [] }, AT);
    t.eq(old.table_sent, null);
    t.eq(old.table_actions, null);
    t.eq(old.in_table, []);
    // half an answer: only the action that came, a bad one dropped; a table_sent with no known state dropped
    t.eq(RV.fromSequenceView({ table_actions: { send: { ok: true } } }, AT).table_actions,
        { send: { ok: true, why: null }, resend: null });
    t.eq(RV.fromSequenceView({ table_actions: { send: 'yes', resend: null } }, AT).table_actions, null);
    t.eq(RV.fromSequenceView({ table_sent: { state: 'odd' } }, AT).table_sent, null);
    t.eq(RV.fromSequenceView({ table_sent: { state: 'pending', rows: 'x' } }, AT).table_sent,
        { at: null, by: null, rows: null, state: 'pending', words: null });

    // ── the status line from view.table_sent ──────────────────────────────────
    t.eq(RV.tableSentView(null), null);
    t.eq(RV.tableSentView({ state: 'pending', rows: 12 }), { state: 'pending', text: 'Sending the table…', tone: 'info' });
    t.eq(RV.tableSentView({ state: 'sent', at: new Date(AT).toISOString(), rows: 12 }),
        { state: 'sent', text: 'Table sent at 11:52 am (12 runs). Press Run on the PC or Resume here.', tone: 'info' });
    t.eq(RV.tableSentView({ state: 'sent', at: new Date(AT).toISOString(), rows: 1 }).text,
        'Table sent at 11:52 am (1 run). Press Run on the PC or Resume here.');
    t.eq(RV.tableSentView({ state: 'sent', at: null, rows: null }).text, 'Table sent. Press Run on the PC or Resume here.');
    t.eq(RV.tableSentView({ state: 'refused', words: "ChemStation's table holds a sequence the hub didn't write." }),
        { state: 'refused', text: "ChemStation's table holds a sequence the hub didn't write.", tone: 'bad' });
    t.eq(RV.tableSentView({ state: 'refused', words: null }).text, "The table wasn't written to ChemStation.");

    // ── the two buttons from view.table_actions ───────────────────────────────
    t.eq(RV.tableButtons(null), []);
    t.eq(RV.tableButtons({ table_actions: null }), []);
    const btns = RV.tableButtons(v);
    t.eq(btns.map(b => [b.action, b.label, b.disabled, b.testid]), [
        ['send-table', 'Send table to ChemStation', true, 'send-table'],
        ['resend-table', 'Re-send table and continue', false, 'resend-table'],
    ]);
    t.eq(btns[0].title, 'The sequence is not paused.');                  // the hub's why as the title
    t.eq(typeof btns[1].title === 'string' && btns[1].title.length > 0, true);
    t.eq(RV.tableButtons({ table_actions: { send: { ok: true, why: null }, resend: null } }).map(b => b.action), ['send-table']);
    t.eq(RV.tableButtons({ table_actions: { send: { ok: false, why: null }, resend: null } })[0].title,
        "The hub can't send the table now.");
    // the paths: {} bodies on the admin sequence routes
    t.eq(RV.tablePath(7, 'send-table'), '/api/admin/sequences/7/send-table');
    t.eq(RV.tablePath(7, 'resend-table'), '/api/admin/sequences/7/resend-table');

    // ── their confirmations: nothing starts; Run at the PC or Resume here ─────
    const sc = RV.sendTableConfirm('GC-1');
    t.eq(sc.title, 'Send the table to ChemStation?');
    t.eq(sc.ok, 'Send the table');
    t.eq(/Nothing starts/.test(sc.text), true);
    t.eq(/press Run on GC-1's computer/.test(sc.text), true);
    t.eq(/Resume here/.test(sc.text), true);
    const rc = RV.resendTableConfirm('GC-1', [run(1, 1, 'sample', 'refused', 3), run(2, 2, 'sample', 'failed', 4),
                                              run(3, 3, 'sample', 'failed', 5, { resolution: 'skip' }), run(4, 4, 'sample', 'waiting', 6)], 'paused');
    t.eq(rc.title, 'Re-send the table and continue?');
    t.eq(rc.ok, 'Re-send and continue');
    t.eq(/The 2 runs that did not start go back in the queue/.test(rc.text), true);
    t.eq(/resumes/.test(rc.text), true);
    const rc1 = RV.resendTableConfirm('GC-1', [run(1, 1, 'sample', 'refused', 3)], 'running');
    t.eq(/The run that did not start goes back in the queue/.test(rc1.text), true);
    t.eq(/resumes/.test(rc1.text), false);
    t.eq(/did not start/.test(RV.resendTableConfirm('GC-1', [], 'running').text), false);
    // the toasts after a 200
    t.eq(RV.tableDoneText('send-table', 'GC-1'), "Sent: GC-1's computer writes ChemStation's table. Nothing starts until Run or Resume.");
    t.eq(RV.tableDoneText('resend-table', 'GC-1'), "Re-sending: GC-1's computer writes ChemStation's table again and the sequence continues.");

    // ── in-table runs: no single Remove or drag, and the why ──────────────────
    const w5 = run(5, 5, 'sample', 'waiting', 5, { leased_at: '2026-12-09T11:00:00Z' });
    const w7 = run(7, 7, 'sample', 'waiting', 7);
    const actx = { seqState: 'running', gate: null, lease: null, inTable: [5] };
    t.eq(RV.IN_TABLE_WHY, IN_TABLE_WHY);
    t.eq(RV.isInTable(w5, [5]), true);
    t.eq(RV.isInTable(w7, [5]), false);
    t.eq(RV.isInTable(w5, null), false);
    t.eq(RV.runActions(w5, actx), [{ action: 'remove', label: 'Remove', disabled: true, why: IN_TABLE_WHY }]);
    t.eq(RV.runActions(w7, actx), [{ action: 'remove', label: 'Remove' }]);
    t.eq(RV.canMove(w5, actx), { ok: false, why: IN_TABLE_WHY });
    t.eq(RV.canMove(w7, actx), { ok: true, why: '' });
    // the offline lease still says its own words first
    const both = Object.assign({}, actx, { lease: { run_ids: [5] } });
    t.eq(RV.canMove(w5, both).why, 'The GC may run this on its own until it checks in.');
    t.eq(RV.runActions(w5, both)[0].why, 'The GC may run this on its own until it checks in.');
    // an older hub (no in_table): as before
    t.eq(RV.runActions(w5, { seqState: 'running', gate: null, lease: null }), [{ action: 'remove', label: 'Remove' }]);
    t.eq(RV.canMove(w5, { seqState: 'running', gate: null, lease: null }), { ok: true, why: '' });

    // ── refusals: in-table and unknown-runs ───────────────────────────────────
    t.eq(RV.refusalText({ error: 'ChemStation is running this from its own sequence table: pause…', reason: 'in-table' }),
        "That run is loaded in ChemStation's table: remove it with Remove selected (the table reloads after the current " +
        'injection), or pause the sequence first to move it.');
    t.eq(RV.refusalText({ error: 'Choose It ran, Retry or Skip for vial 9 first: it may have injected.', reason: 'unknown-runs' }),
        'Choose It ran, Retry or Skip for vial 9 first: it may have injected.');
    t.eq(RV.refusalText({ reason: 'unknown-runs' }),
        'Choose It ran, Retry or Skip for the run whose outcome is unknown first: it may have injected.');

    // ── the selection bar ─────────────────────────────────────────────────────
    t.eq(RV.removeSelectedText(3), 'Remove selected (3)');
    const runs = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'sample', 'running', 3),
                  run(3, 3, 'sample', 'waiting', 4, { leased_at: 'x' }), run(4, 4, 'qc', 'waiting', 2),
                  run(5, 5, 'sample', 'waiting', 5), run(6, 6, 'sample', 'removed', 6), run(7, 7, 'sample', 'waiting', 7)];
    const sctx = { seqState: 'running', lease: { run_ids: [3] } };
    // a checkbox on every waiting run of an active sequence; an offline-leased one is disabled
    t.eq(RV.selectState(runs[0], sctx), null);
    t.eq(RV.selectState(runs[1], sctx), null);
    t.eq(RV.selectState(runs[2], sctx), { disabled: true, why: 'The GC may run this on its own until it checks in.' });
    t.eq(RV.selectState(runs[3], sctx), { disabled: false, why: '' });
    t.eq(RV.selectState(runs[3], { seqState: 'finished', lease: null }), null);
    // an in-table run can be selected (Remove selected reloads the table)
    t.eq(RV.selectState(w5, { seqState: 'running', lease: null, inTable: [5] }), { disabled: false, why: '' });
    // Select all waiting: the waiting runs that may be selected, in run order
    t.eq(RV.selectableIds(runs, sctx), [4, 5, 7]);
    t.eq(RV.selectableIds(runs, { seqState: 'running', lease: null }), [3, 4, 5, 7]);
    t.eq(RV.selectableIds(runs, { seqState: 'cancelled', lease: null }), []);
    // shift-click: every selectable run between the last one clicked and this one takes this one's state
    const order = RV.selectableIds(runs, sctx);
    t.eq(RV.selectRange([], order, 4, 7, true), [4, 5, 7]);
    t.eq(RV.selectRange([], order, 7, 4, true), [4, 5, 7]);
    t.eq(RV.selectRange([4, 5, 7], order, 7, 5, false), [4]);
    t.eq(RV.selectRange([4], order, null, 7, true), [4, 7]);          // no anchor: just this one
    t.eq(RV.selectRange([4], order, 99, 7, true), [4, 7]);            // an anchor gone from the list
    t.eq(RV.selectRange([], order, 4, 3, true), []);                  // a disabled target is never added
    // a redraw keeps only what may still be selected
    t.eq(RV.keepSelected([3, 4, 6, 7, 8], runs, sctx), [4, 7]);
    // the confirmation names in-table runs' reload
    const rs = RV.removeSelectedConfirm([4, 5], [5]);
    t.eq(rs.title, 'Remove 2 selected runs?');
    t.eq(rs.ok, 'Remove 2 runs');
    t.eq(/reloads/.test(rs.text), true);
    const rs1 = RV.removeSelectedConfirm([4], []);
    t.eq(rs1.title, 'Remove 1 selected run?');
    t.eq(rs1.ok, 'Remove 1 run');
    t.eq(/reloads/.test(rs1.text), false);
    t.eq(/Vials stay in the tray/.test(rs1.text), true);
    t.eq(RV.removedText({ removed: [4, 5], reloading_table: true }, 2),
        "Removed 2 runs; ChemStation reloads the updated table after the current injection.");
    t.eq(RV.removedText({ removed: [4] }, 1), 'Removed 1 run.');
    t.eq(RV.removedText({}, 3), 'Removed 3 runs.');

    // ── the builder: "Before the next waiting run" only for blank and test rows ─
    t.eq(RV.frontInsertOk([{ kind: 'blank' }, { kind: 'test', typed: 'T1' }]), true);
    t.eq(RV.frontInsertOk([{ kind: 'blank' }, { kind: 'sample' }]), false);
    t.eq(RV.frontInsertOk([{ kind: 'qc' }]), false);
    t.eq(RV.frontInsertOk([]), false);
    t.eq(RV.frontInsertOk(null), false);
};
