// auto_qc.test.js: Auto-QC cadence insertion rules in sequence_logic.js.
const assert = require('assert');
const SL = require('../../static/js/sequence_logic.js');

const sample = (n) => ({ name: 'S' + n, kind: 'sample', vial: null });
const qc = (name) => ({ name: name || 'QC', kind: 'qc', vial: null });
const blank = () => ({ name: 'Blank', kind: 'blank', vial: null });
const testRow = (n) => ({ name: 'T' + n, kind: 'test', vial: null });
const cal = () => ({ name: 'CAL', kind: 'cal', vial: null });

module.exports = (t) => {
    // ── Basic cadence: insert QC after every N consecutive samples ──────────
    const s25 = Array.from({ length: 25 }, (_, i) => sample(i + 1));
    const r25 = SL.insertQcEvery(s25, 10, 'QC-Std');
    t.eq(r25.length, 27);
    t.eq(r25[10], { name: 'QC-Std', kind: 'qc', vial: null });
    t.eq(r25[21], { name: 'QC-Std', kind: 'qc', vial: null });
    t.eq(r25[26], sample(25));
    // Non-mutating: input untouched
    t.eq(s25.length, 25);

    // Exact multiple of everyN inserts trailing QC when last streak reaches everyN
    const s20 = Array.from({ length: 20 }, (_, i) => sample(i + 1));
    const r20 = SL.insertQcEvery(s20, 10);
    t.eq(r20.length, 22);
    t.eq(r20[10], { name: 'QC', kind: 'qc', vial: null }); // default qcName 'QC'
    t.eq(r20[21], { name: 'QC', kind: 'qc', vial: null });

    // Optional { trailing: false } skips trailing QC when no more samples follow
    const r20NoTrail = SL.insertQcEvery(s20, 10, 'QC', { trailing: false });
    t.eq(r20NoTrail.length, 21);
    t.eq(r20NoTrail[10], qc('QC'));
    t.eq(r20NoTrail[20], sample(20));

    // ── Typical draft starting with Blank + QC ──────────────────────────────
    const startDraft = [blank(), qc('QC-A')].concat(Array.from({ length: 15 }, (_, i) => sample(i + 1)));
    const rDraft = SL.insertQcEvery(startDraft, 10, 'QC-A');
    t.eq(rDraft.length, 18);
    t.eq(rDraft[0], blank());
    t.eq(rDraft[1], qc('QC-A'));
    t.eq(rDraft[12], qc('QC-A'));
    t.eq(rDraft[17], sample(15));

    // ── Existing QC resets counter ──────────────────────────────────────────
    const withMidQc = [sample(1), sample(2), qc('QC-Mid'), sample(3), sample(4), sample(5)];
    t.eq(SL.insertQcEvery(withMidQc, 3, 'QC-Mid'), [
        sample(1), sample(2), qc('QC-Mid'), sample(3), sample(4), sample(5), qc('QC-Mid'),
    ]);

    // ── Never inserts duplicate back-to-back QCs ────────────────────────────
    const alreadySpaced = [sample(1), sample(2), sample(3), qc('QC-X'), sample(4), sample(5)];
    t.eq(SL.insertQcEvery(alreadySpaced, 3, 'QC-X'), alreadySpaced);

    // Idempotent: running twice produces identical output
    const once = SL.insertQcEvery(startDraft, 10, 'QC-A');
    const twice = SL.insertQcEvery(once, 10, 'QC-A');
    t.eq(twice, once);

    // ── Non-sample rows (blank, test, cal) do not count or reset counter ────
    const mixed = [sample(1), blank(), sample(2), testRow(1), sample(3), cal(), sample(4)];
    t.eq(SL.insertQcEvery(mixed, 3, 'QC'), [
        sample(1), blank(), sample(2), testRow(1), sample(3), qc('QC'), cal(), sample(4),
    ]);

    // No samples at all: unchanged
    const onlyCtrl = [blank(), qc('QC'), cal(), testRow(1)];
    t.eq(SL.insertQcEvery(onlyCtrl, 5, 'QC'), onlyCtrl);

    // everyN = 1 inserts QC after every sample
    t.eq(SL.insertQcEvery([sample(1), sample(2)], 1, 'QC'), [
        sample(1), qc('QC'), sample(2), qc('QC'),
    ]);

    // ── Invalid / edge inputs ───────────────────────────────────────────────
    t.eq(SL.insertQcEvery([], 10, 'QC'), []);
    t.eq(SL.insertQcEvery(null, 10, 'QC'), []);
    t.eq(SL.insertQcEvery([sample(1), sample(2)], 0, 'QC'), [sample(1), sample(2)]);
    t.eq(SL.insertQcEvery([sample(1), sample(2)], -5, 'QC'), [sample(1), sample(2)]);
    t.eq(SL.insertQcEvery([sample(1), sample(2)], 2.5, 'QC'), [sample(1), sample(2)]);
    t.eq(SL.insertQcEvery([sample(1), sample(2)], NaN, 'QC'), [sample(1), sample(2)]);
    // Empty/whitespace qcName falls back to 'QC'
    t.eq(SL.insertQcEvery([sample(1), sample(2)], 2, '  ')[2], { name: 'QC', kind: 'qc', vial: null });

    // ── Works cleanly with assignVials (reusable QC vial, no clashes) ───────
    const settings = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };
    const assigned = SL.assignVials(r25, settings);
    t.eq(assigned[10], { vial: 2, pinned: false, problem: null });
    t.eq(assigned[21], { vial: 2, pinned: false, problem: null });
    assert.ok(assigned.every(a => a.problem === null));
};
