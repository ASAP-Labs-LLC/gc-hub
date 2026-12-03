// vetting_logic.js (v9 lane W, spec D19 §23): the Vetting page's pure parts:
// each GC's line, a batch's QC in plain words and its cuts, the approval
// pop-up (the red warning and the tick when the QC failed or wasn't judged,
// the owner, the comment rule that mirrors vetting.comment_problem) and the
// request body.
const V = require('../../static/js/vetting_logic.js');

const fmt = (iso) => (iso ? 'T(' + iso + ')' : '');
const QC_PASS = { sample_id: 5, lab_id: 'AF26', injection_dt: '2026-12-03 08:00:00', status: 'final', held: true,
    outcome: 'pass', reason: '', cuts: [
        { test: 'ASTM D2887/D86, 10% Recovery', short: '10% Recovery', value: 187.774, low: 185.05, high: 190.21, ok: true },
        { test: 'ASTM D2887/D86, 90% Recovery', short: '90% Recovery', value: null, low: 331.48, high: 338.32, ok: false }],
    limits_source: 'verdict', limits_fetched_at: '2026-12-03T15:00:00+00:00' };
const QC_FAIL = Object.assign({}, QC_PASS, { outcome: 'fail', reason: '90% Recovery read 329.10, limits 331.48–338.32' });
const QC_NONE = Object.assign({}, QC_PASS, { outcome: null, reason: 'The hub has no verdict for this QC.', limits_source: 'last-known' });
const QC_NV = Object.assign({}, QC_PASS, { outcome: 'no-verdict', reason: "LEM's limits are more than 24 hours old." });
const batch = (qc, n) => ({ key: qc ? 'qc:' + qc.sample_id : 'no-qc', qc, needs_override: !qc || qc.outcome !== 'pass',
    sequence: null, samples: Array.from({ length: n || 2 }, (_, i) => ({ sample_id: 10 + i, lab_id: '26-118' + i,
        injection_dt: '2026-12-03 08:3' + i + ':00', status: 'final', kind: 'sample', flags: [], open_url: '/samples/' + (10 + i) })) });

module.exports = (t) => {
    // ── the comment (mirrors vetting.comment_problem) ──
    t.eq(V.COMMENT_MIN, 3);
    t.eq(V.COMMENT_MAX, 500);
    t.eq(V.commentProblem('  ab '), 'Write why these results can go out (3 to 500 characters).');
    t.eq(V.commentProblem(null), 'Write why these results can go out (3 to 500 characters).');
    t.eq(V.commentProblem('abc'), null);
    t.eq(V.commentProblem('x'.repeat(500)), null);
    t.eq(V.commentProblem(' ' + 'x'.repeat(500) + ' '), null);
    t.eq(V.commentProblem('x'.repeat(501)), 'Keep the comment to 500 characters.');
    t.eq(V.commentCount('  hello  '), '5 / 500');

    // ── a GC's line ──
    t.eq(V.statusLine({ on: true, since: 'S', by: 'LEM check', reason: 'LEM stopped reading this GC.', waiting: 3 }, fmt),
         { tone: 'held', pill: 'Vetting on', text: 'Since T(S) · LEM stopped reading this GC. · 3 results wait' });
    t.eq(V.statusLine({ on: true, since: 'S', by: 'Ryan C (10.0.0.5)', reason: 'Module stopped', waiting: 1 }, fmt),
         { tone: 'held', pill: 'Vetting on', text: 'Since T(S) · Module stopped (Ryan C) · 1 result waits' });
    t.eq(V.statusLine({ on: false, waiting: 0 }, fmt), { tone: 'final', pill: 'Off', text: 'LEM is reading it: results go out as usual' });
    t.eq(V.statusLine({ on: false, waiting: 2 }, fmt),
         { tone: 'final', pill: 'Off', text: 'Results go out as usual · 2 results from before still wait' });
    t.eq(V.waitingText(0), 'Nothing waits');
    t.eq(V.waitingText(1), '1 result waits');
    t.eq(V.waitingText(12), '12 results wait');
    t.eq(V.pageTotal(0), 'No results wait for approval.');
    t.eq(V.pageTotal(4), '4 results wait for approval.');

    // ── a batch's QC ──
    t.eq(V.qcSummary(QC_PASS), { tone: 'final', label: 'QC passed', reason: '' });
    t.eq(V.qcSummary(QC_FAIL), { tone: 'error', label: 'QC failed', reason: '90% Recovery read 329.10, limits 331.48–338.32' });
    t.eq(V.qcSummary(QC_NV), { tone: 'held', label: 'QC not judged', reason: "LEM's limits are more than 24 hours old." });
    t.eq(V.qcSummary(QC_NONE), { tone: 'held', label: 'QC not judged', reason: 'The hub has no verdict for this QC.' });
    t.eq(V.qcSummary(null), { tone: 'held', label: 'No QC before these results', reason: 'No QC run covers them: check each result.' });
    t.eq(V.cutRows(QC_PASS), [
        { name: '10% Recovery', value: '187.77', limits: '185.05–190.21', ok: true, verdict: 'In' },
        { name: '90% Recovery', value: 'No value', limits: '331.48–338.32', ok: false, verdict: 'Out' }]);
    t.eq(V.cutRows(null), []);
    t.eq(V.limitsNote(QC_PASS, fmt), "Against LEM's limits as of T(2026-12-03T15:00:00+00:00), as the hub judged it.");
    t.eq(V.limitsNote(QC_NONE, fmt), "Against LEM's last known limits, from T(2026-12-03T15:00:00+00:00).");
    t.eq(V.limitsNote(Object.assign({}, QC_NONE, { cuts: [], limits_source: null }), fmt), "No limits from LEM to compare with.");
    t.eq(V.batchTitle(batch(QC_PASS)), 'QC AF26 · Dec 3 08:00');
    t.eq(V.batchTitle(batch(null)), 'Before any QC');
    t.eq(V.batchMeta(batch(QC_PASS, 3)), '3 results · run at ChemStation');
    t.eq(V.batchMeta(Object.assign(batch(QC_PASS, 1), { sequence: { id: 12, name: 'Hub sequence 12' } })),
         '1 result · Hub sequence 12');
    t.eq(V.kindLabel('qc'), 'QC');
    t.eq(V.kindLabel('blank'), 'Blank');
    t.eq(V.kindLabel('sample'), '');
    t.eq(V.shortTime('2026-12-03 08:05:09'), 'Dec 3 08:05');
    t.eq(V.shortTime(null), '');

    // ── the pop-up ──
    const me = { name: 'Ryan C', can_approve: true };
    const gc = { instrument_id: 'gc2', name: 'GC-2' };
    const pass = V.dialogModel(gc, batch(QC_PASS, 2), [10, 11], me);
    t.eq(pass.title, 'Approve 2 results on GC-2');
    t.eq(pass.qc, 'QC AF26 · Dec 3 08:00 · QC passed');
    t.eq(pass.warn, null);
    t.eq(pass.tick, null);
    t.eq(pass.owner, 'Approving as Ryan C. Your name, the time and your comment are kept with these results.');
    t.eq(pass.blocked, null);
    t.eq(pass.needsOverride, false);
    t.eq(pass.ok, 'Approve 2 results');
    const fail = V.dialogModel(gc, batch(QC_FAIL, 2), [10], me);
    t.eq(fail.title, 'Approve 1 result on GC-2');
    t.eq(fail.warn, 'The QC for these results failed: 90% Recovery read 329.10, limits 331.48–338.32. Approve only what you have checked.');
    t.eq(fail.tick, "I've checked these results although the QC failed");
    t.eq(fail.needsOverride, true);
    const nj = V.dialogModel(gc, batch(QC_NV, 2), [10, 11], me);
    t.eq(nj.warn, "The QC for these results wasn't judged: LEM's limits are more than 24 hours old. Approve only what you have checked.");
    t.eq(nj.tick, "I've checked these results although the QC wasn't judged");
    const none = V.dialogModel(gc, batch(null, 2), [10, 11], me);
    t.eq(none.qc, 'No QC before these results');
    t.eq(none.tick, "I've checked these results although there is no QC before them");
    // review ruling 5: a QC that no longer vouches for the batch counts as no QC
    const oldQc = Object.assign(batch(QC_PASS, 2), { needs_override: true,
        qc_problem: { code: 'old', text: 'This QC ran more than 24 hours before some of these results.' } });
    const old = V.dialogModel(gc, oldQc, [10, 11], me);
    t.eq(old.warn, 'There is no valid QC before these results: this QC ran more than 24 hours before some of these results. Approve only what you have checked.');
    t.eq(old.tick, "I've checked these results although there is no valid QC before them");
    t.eq(V.problemLine(oldQc), 'Counts as no QC: This QC ran more than 24 hours before some of these results.');
    t.eq(V.problemLine(batch(QC_PASS)), '');
    const failOld = V.dialogModel(gc, Object.assign(batch(QC_FAIL, 2), { qc_problem: oldQc.qc_problem }), [10], me);
    t.eq(failOld.tick, "I've checked these results although the QC failed");     // the worse news first
    const glass = V.dialogModel(gc, batch(QC_PASS), [10], { name: 'Admin (break-glass)', can_approve: false });
    t.eq(glass.blocked, 'Approving needs your own account: sign out and sign in with it. Approvals are kept in your name.');
    t.eq(V.dialogModel(gc, batch(QC_PASS), [10], null).blocked !== null, true);

    // ── confirm, and the body sent ──
    t.eq(V.canConfirm({ comment: 'ok go', ticked: false, needsOverride: false, canApprove: true }), true);
    t.eq(V.canConfirm({ comment: 'ok', ticked: false, needsOverride: false, canApprove: true }), false);
    t.eq(V.canConfirm({ comment: 'ok go', ticked: false, needsOverride: true, canApprove: true }), false);
    t.eq(V.canConfirm({ comment: 'ok go', ticked: true, needsOverride: true, canApprove: true }), true);
    t.eq(V.canConfirm({ comment: 'ok go', ticked: true, needsOverride: true, canApprove: false }), false);
    t.eq(V.approveBody([11, 10], '  checked  ', false, false), { sample_ids: [11, 10], comment: 'checked' });
    t.eq(V.approveBody([10], 'checked', true, true), { sample_ids: [10], comment: 'checked', override_qc: true });
    t.eq(V.approveBody([10], 'checked', true, false), { sample_ids: [10], comment: 'checked' });
    t.eq(V.approveBody([10], 'checked', false, true), { sample_ids: [10], comment: 'checked' });

    // ── answers ──
    t.eq(V.answerText(200, { approved: 3, exported: 3 }), '3 results approved; they go out now.');
    t.eq(V.answerText(200, { approved: 1, exported: 0 }), '1 result approved. It goes out once it is released as backfill.');
    t.eq(V.answerText(200, { approved: 2, exported: 1 }), '2 results approved; 1 goes out now, the rest once released as backfill.');
    t.eq(V.answerText(403, { error: 'Approving needs a named person: sign in with your own account.', reason: 'named-person' }),
         'Approving needs a named person: sign in with your own account.');
    t.eq(V.answerText(409, { error: 'x', reason: 'not-waiting' }), 'x');
    t.eq(V.answerText(500, null), 'The hub answered HTTP 500.');
    t.eq(V.answerText(0, { error: 'Network down' }), 'Network down');

    // ── sent before vetting turned on ──
    t.eq(V.sentBeforeText({ total: 0, samples: [] }), '');
    t.eq(V.sentBeforeText({ total: 1, samples: [{}] }), "1 result went out after LEM stopped reading this GC, before vetting turned on. It can't be pulled back.");
    t.eq(V.sentBeforeText({ total: 250, samples: new Array(200).fill({}) }),
         "250 results went out after LEM stopped reading this GC, before vetting turned on (the newest 200 are listed). They can't be pulled back.");

    // ── the on/off control ──
    t.eq(V.toggleModel({ on: true, name: 'GC-2', waiting: 2 }), {
        label: 'Turn vetting off', on: false, title: 'Turn vetting off for GC-2?',
        text: "New results of GC-2 go out without approval again. The 2 results waiting still need approval: turning vetting off approves nothing.",
        input: null, ok: 'Turn off' });
    t.eq(V.toggleModel({ on: false, name: 'GC-2', waiting: 0 }), {
        label: 'Turn vetting on', on: true, title: 'Turn vetting on for GC-2?',
        text: 'New results of GC-2 wait here for approval until vetting is turned off.',
        input: 'Why? (for example: LEM module stopped)', ok: 'Turn on' });
};
