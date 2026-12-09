// sequence_logic.js (v9.0.0 lane J): the sequence builder's pure rules,
// mirroring sequence_rules.py (master plan §3.3). The vial rules are pinned
// with Python by the shared case file tests/fixtures/chemstation/
// assign_vials_cases.json (lane P), which this test runs in full.
const fs = require('fs');
const path = require('path');
const SL = require('../../static/js/sequence_logic.js');

const CASES = path.join(__dirname, '..', 'fixtures', 'chemstation', 'assign_vials_cases.json');
const S = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };
const row = (kind, vial, name) => ({ kind, vial: vial === undefined ? null : vial, name: name || kind });
const V = (vial, pinned, problem) => ({ vial, pinned, problem: problem || null });

// the case file's `expect` is assign_vials's exact answer (contract note 1)
function caseExpect(c) { return c.expect; }

// injection times are naive hub-local digits: run those checks in a zone that is not UTC
// (or the machine's), so any shift through Date would fail them
function inAuckland(fn) {
    const was = process.env.TZ;
    process.env.TZ = 'Pacific/Auckland';
    try { fn(); } finally { if (was === undefined) delete process.env.TZ; else process.env.TZ = was; }
}

module.exports = (t) => {
    // ── constants mirror sequence_rules.py ────────────────────────────────
    t.eq(SL.RUN_KINDS, ['sample', 'test', 'qc', 'blank', 'cal']);
    t.eq(SL.REUSABLE, { blank: 'blank_vial', qc: 'qc_vial', cal: 'cal_vial' });
    t.eq(SL.MAX_RUNS, 200);

    // ── assignVials: rule 2, reusable kinds take their saved vial ─────────
    t.eq(SL.assignVials([row('blank'), row('qc'), row('cal')], S),
        [V(1, false), V(2, false), V(100, false)]);
    // rule 3: other rows, in order, the lowest vial not typed, reserved or given
    t.eq(SL.assignVials([row('blank'), row('qc'), row('sample'), row('sample'), row('test')], S),
        [V(1, false), V(2, false), V(3, false), V(4, false), V(5, false)]);
    // rule 1: a typed vial is kept and pinned; nobody else gets it
    t.eq(SL.assignVials([row('sample'), row('sample', 3), row('sample')], S),
        [V(4, false), V(3, true), V(5, false)]);
    // over the tray: kept, pinned, marked
    t.eq(SL.assignVials([row('sample', 120)], S), [V(120, true, 'over-tray')]);
    // rule 4: two rows on one vial clash, every row on it
    t.eq(SL.assignVials([row('sample', 7), row('test', 7), row('sample')], S),
        [V(7, true, 'clash'), V(7, true, 'clash'), V(3, false)]);
    // ...unless every row on it is the same reusable kind on its saved vial
    t.eq(SL.assignVials([row('qc'), row('sample'), row('qc')], S),
        [V(2, false), V(3, false), V(2, false)]);
    t.eq(SL.assignVials([row('blank'), row('blank', 1)], S), [V(1, false), V(1, true)]);
    // a reusable kind typed onto another vial, and a sample on the blank's vial
    t.eq(SL.assignVials([row('qc', 9), row('qc', 9)], S), [V(9, true, 'clash'), V(9, true, 'clash')]);
    t.eq(SL.assignVials([row('blank'), row('sample', 1)], S), [V(1, false), V(1, true, 'reserved')]);
    // reserved: a row typed onto another kind's saved vial; over-tray > reserved > clash; the rightful row is not flagged
    t.eq(SL.assignVials([row('sample', 2), row('qc')], S), [V(2, true, 'reserved'), V(2, false)]);
    t.eq(SL.assignVials([row('qc', 100)], S), [V(100, true, 'reserved')]);
    t.eq(SL.assignVials([row('qc', 2)], S), [V(2, true)]);
    t.eq(SL.assignVials([row('sample', 100)], { tray_size: 50, blank_vial: 1, qc_vial: 2, cal_vial: 100 }), [V(100, true, 'over-tray')]);
    t.eq(SL.vialForInsert('sample', 2, new Set(), S), [2, 'reserved']);
    t.eq(SL.vialForInsert('qc', 100, new Set(), S), [100, 'reserved']);
    t.eq(SL.vialForInsert('sample', 150, new Set(), S), [150, 'over-tray']);
    // over-tray wins over clash: two rows typed onto one vial past the tray stay over-tray
    t.eq(SL.assignVials([row('sample', 150), row('sample', 150)], S),
        [V(150, true, 'over-tray'), V(150, true, 'over-tray')]);
    // typed = not null: 0, a string or a bool is kept, pinned, over-tray
    t.eq(SL.assignVials([row('sample', 0), row('sample', '5'), row('test', true)], S),
        [V(0, true, 'over-tray'), V('5', true, 'over-tray'), V(true, true, 'over-tray')]);
    // a reusable kind whose saved vial is outside the tray
    t.eq(SL.assignVials([row('cal')], { tray_size: 50, blank_vial: 1, qc_vial: 2, cal_vial: 100 }), [V(100, false, 'over-tray')]);
    // none left: no-vial for every row after the tray runs out
    const small = { tray_size: 4, blank_vial: 1, qc_vial: 2, cal_vial: 4 };
    t.eq(SL.assignVials([row('sample'), row('sample'), row('sample')], small),
        [V(3, false), V(null, false, 'no-vial'), V(null, false, 'no-vial')]);
    // missing settings keys take cs_settings.DEFAULTS
    t.eq(SL.assignVials([row('cal'), row('sample')], {}), [V(100, false), V(3, false)]);
    t.eq(SL.assignVials([], S), []);

    // ── vialForInsert: after start, vials are frozen (used = the sequence's) ──
    const used = new Set([1, 2, 3, 4, 5]);
    t.eq(SL.vialForInsert('sample', null, used, S), [6, null]);
    t.eq(SL.vialForInsert('blank', null, used, S), [1, null]);
    t.eq(SL.vialForInsert('qc', 2, used, S), [2, null]);          // reusable on its saved vial
    t.eq(SL.vialForInsert('sample', 3, used, S), [3, 'clash']);
    t.eq(SL.vialForInsert('sample', 40, used, S), [40, null]);
    t.eq(SL.vialForInsert('sample', 101, used, S), [101, 'over-tray']);
    t.eq(SL.vialForInsert('sample', 0, used, S), [0, 'over-tray']);
    for (const bad of ['5', 5.5, true]) {
        let threw = false;
        try { SL.vialForInsert('sample', bad, used, S); } catch (e) { threw = /whole number/.test(e.message); }
        t.eq([bad, threw], [bad, true]);
    }
    t.eq(SL.vialForInsert('sample', null, new Set([3]), small), [null, 'no-vial']);

    // insertVials: several new rows in order; each takes the next free vial
    t.eq(SL.insertVials([row('sample'), row('blank'), row('sample'), row('sample', 6)], [1, 2, 3], S),
        [V(4, false), V(1, false), V(5, false), V(6, true)]);
    t.eq(SL.insertVials([row('sample', 4), row('sample', 4)], [1, 2], S), [V(4, true), V(4, true, 'clash')]);

    // ── splitPaste: line breaks, commas, semicolons, tabs; trimmed; order kept ──
    t.eq(SL.splitPaste('26-1183\n26-1184\r\n 26-1185 ,26-1186;26-1187\t26-1188\n\n'),
        ['26-1183', '26-1184', '26-1185', '26-1186', '26-1187', '26-1188']);
    t.eq(SL.splitPaste(''), []);
    t.eq(SL.splitPaste(null), []);
    t.eq(SL.splitPaste(' , ;\n'), []);

    // ── parseCsv: no header, one Lab ID per line (first cell) ──────────────
    t.eq(SL.parseCsv('26-1183\n26-1184,extra\n\n  \n26-1185\n'),
        { rows: [{ name: '26-1183', vial: null, kind: null }, { name: '26-1184', vial: null, kind: null },
                 { name: '26-1185', vial: null, kind: null }], errors: [] });
    // a header row: the Lab ID column by name (four unambiguous spellings), optional Vial and Kind
    t.eq(SL.parseCsv('Customer,Lab ID,Vial,Kind\nAcme,26-1183,,\nAcme,26-1184,20,sample\nX,AF26,,QC\n'),
        { rows: [{ name: '26-1183', vial: null, kind: null }, { name: '26-1184', vial: 20, kind: 'sample' },
                 { name: 'AF26', vial: null, kind: 'qc' }], errors: [] });
    for (const h of ['lab id', 'LabID', 'LAB_ID', ' Sample ID ']) {
        t.eq(SL.parseCsv(h + '\n26-1\n').rows, [{ name: '26-1', vial: null, kind: null }]);
    }
    // RFC 4180 quotes: commas and line breaks inside quotes, "" for a quote; a BOM is dropped
    t.eq(SL.parseCsv('﻿Lab ID,Note\n"26-1183","a, b"\n"26-""9""","line\nbreak"\n').rows,
        [{ name: '26-1183', vial: null, kind: null }, { name: '26-"9"', vial: null, kind: null }]);
    // errors name the line; a line with no Lab ID, a bad vial or a bad kind is dropped
    t.eq(SL.parseCsv('Lab ID,Vial,Kind\n,4,\n26-1,0,\n26-2,x7,\n26-3,,standard\n'), {
        rows: [{ name: '26-1', vial: 0, kind: null }],       // 0 is digits: kept; the vial rules call it over-tray
        errors: ['Row 2: no Lab ID.', 'Row 4: the vial must be a whole number.',
                 'Row 5: the kind must be one of sample, test, qc, blank, cal.'] });
    // more than 200 data lines: no rows come back, only the error the builder refuses on
    const big = SL.parseCsv(Array.from({ length: 201 }, (_, i) => 'S' + i).join('\n'));
    t.eq(big.rows.length, 0);
    t.eq(big.errors, ['The file has 201 rows; a sequence holds at most 200 runs. Nothing was added.']);
    t.eq(SL.parseCsv(''), { rows: [], errors: ['The file has no Lab IDs.'] });
    t.eq(SL.parseCsv('Lab ID\n'), { rows: [], errors: ['The file has no Lab IDs.'] });

    // ── clocks: local h:mm am/pm; injection times from their own digits ────
    const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime();     // Dec d 2026, this machine's zone
    t.eq(SL.clock12(at(1, 0, 5)), '12:05 am');
    t.eq(SL.clock12(at(1, 12, 0)), '12:00 pm');
    t.eq(SL.clock12(at(1, 13, 38)), '1:38 pm');
    t.eq(SL.clock12(at(1, 11, 34)), '11:34 am');
    t.eq(SL.clock12(NaN), '');
    inAuckland(() => {
        t.eq(SL.hubClock('2026-12-01 13:05:00'), '1:05 pm');
        t.eq(SL.hubClock('2026-12-01T10:41:00'), '10:41 am');
    });
    t.eq(SL.hubClock('junk'), '');
    t.eq(SL.hubClock(null), '');
    t.eq(SL.whenText(at(1, 15, 55), at(1, 11, 34)), '3:55 pm');
    t.eq(SL.whenText(at(2, 1, 10), at(1, 23, 0)), 'tomorrow 1:10 am');
    t.eq(SL.whenText(at(3, 9, 0), at(1, 23, 0)), 'Dec 3, 9:00 am');

    // ── duration: "~2 h 05 min" and "done ~… if started now" ──────────────
    t.eq(SL.durationText(45), '~45 min');
    t.eq(SL.durationText(125), '~2 h 05 min');
    t.eq(SL.durationText(60), '~1 h 00 min');
    t.eq(SL.cycleOf(undefined), 20);
    t.eq(SL.cycleOf(15.6), 15.6);
    t.eq(SL.cycleOf(-1), 20);
    t.eq(SL.cycleOf(NaN), 20);
    t.eq(SL.buildDuration(8, 15.6, at(1, 11, 34)), { big: '~2 h 05 min', small: '8 runs · done ~1:38 pm if started now' });
    t.eq(SL.buildDuration(1, null, at(1, 11, 34)), { big: '~20 min', small: '1 run · done ~11:54 am if started now' });
    t.eq(SL.buildDuration(0, 15, at(1, 11, 34)), { big: '', small: 'No runs yet' });

    // ── names sent to ChemStation (spec §7) and the rows a draft is saved as ──
    const ctx = { qcName: 'AF26', calName: 'D2887 Cal Std' };
    t.eq(SL.nameFor({ typed: ' 26-1 ', kind: 'sample' }, ctx), '26-1');
    t.eq(SL.nameFor({ typed: 'x', kind: 'blank' }, ctx), 'Blank');
    t.eq(SL.nameFor({ typed: 'x', kind: 'qc' }, ctx), 'AF26');
    // lane U review: never a made-up QC name ("QC" would never be judged): none until LEM names one
    t.eq(SL.nameFor({ typed: 'x', kind: 'qc' }, {}), '');
    t.eq(SL.nameFor({ typed: 'x', kind: 'cal' }, ctx), 'D2887 Cal Std');
    t.eq(SL.nameFor({ typed: 'x', kind: 'cal' }), 'CAL');
    t.eq(SL.nameFor({ typed: 'Leak check', kind: 'test' }, ctx), 'Leak check');
    t.eq(SL.draftRuns([{ typed: ' 26-1 ', kind: 'sample', vial: null }, { typed: 'x', kind: 'blank', vial: 1 }], ctx),
        [{ name: '26-1', kind: 'sample', vial: null }, { name: 'Blank', kind: 'blank', vial: 1 }]);
    t.eq(SL.startRows(ctx), [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: 'AF26', kind: 'qc', vial: null }]);
    t.eq(SL.startRows({}), [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: '', kind: 'qc', vial: null }]);
    // a saved draft's runs back into builder rows: only a pinned vial is typed; removed dropped; by position
    t.eq(SL.rowsFromRuns([
        { position: 2, name: '26-1', kind: 'sample', vial: 20, vial_pinned: 1 },
        { position: 1, name: 'Blank', kind: 'blank', vial: 1, vial_pinned: 0 },
        { position: 3, name: '26-2', kind: 'sample', vial: 4, vial_pinned: false },
        { position: 4, name: 'x', kind: 'sample', vial: 5, vial_pinned: 1, state: 'removed' },
        { position: 5, name: 'Odd', kind: 'nonsense', vial: null, vial_pinned: 0 }]),
    [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: '26-1', kind: 'sample', vial: 20 },
     { typed: '26-2', kind: 'sample', vial: null }, { typed: 'Odd', kind: 'sample', vial: null }]);
    t.eq(SL.checkBody('gc2', [{ typed: '26-1', kind: 'sample', vial: null }], 'SIMDISB.M', ctx),
        { instrument_id: 'gc2', runs: [{ name: '26-1', kind: 'sample', vial: null }], method: 'SIMDISB.M' });
    t.eq(SL.checkBody('gc2', [], '', ctx).method, null);

    // ── the insert point: new rows go to the end, or below the row whose + was pressed ──
    t.eq(SL.addRows(['A', 'B', 'C'], ['X', 'Y'], null), { rows: ['A', 'B', 'C', 'X', 'Y'], at: null });
    t.eq(SL.addRows(['A', 'B', 'C'], ['X', 'Y'], 1), { rows: ['A', 'X', 'Y', 'B', 'C'], at: 3 });
    t.eq(SL.addRows(['A', 'B'], ['X'], 5), { rows: ['A', 'B', 'X'], at: null });
    t.eq(SL.removeRow(['A', 'B', 'C', 'D'], 0, 2), { rows: ['B', 'C', 'D'], at: 1 });
    t.eq(SL.removeRow(['A', 'B', 'C', 'D'], 3, 2), { rows: ['A', 'B', 'C'], at: 2 });
    t.eq(SL.removeRow(['A', 'B', 'C'], 1, null), { rows: ['A', 'C'], at: null });
    t.eq(SL.removeRow(['A', 'B', 'C'], 2, 2), { rows: ['A', 'B'], at: null });
    t.eq(SL.moveRow(['A', 'B', 'C', 'D'], 0, 3, 2), { rows: ['B', 'C', 'D', 'A'], at: 1 });
    t.eq(SL.moveRow(['A', 'B', 'C', 'D'], 3, 0, 2), { rows: ['D', 'A', 'B', 'C'], at: 3 });
    t.eq(SL.moveRow(['A', 'B', 'C'], 0, 1, null), { rows: ['B', 'A', 'C'], at: null });
    t.eq(SL.moveRow(['A', 'B'], 0, 5, null), { rows: ['A', 'B'], at: null });
    t.eq(SL.insertBelow(1, 4), 2);
    t.eq(SL.insertBelow(3, 4), null);
    t.eq(SL.markerText(null), 'New Lab IDs go to the end of the run order.');
    t.eq(SL.markerText(3), 'New Lab IDs go after row 3.');

    // ── a typed vial: empty unpins, a whole number pins ───────────────────
    t.eq(SL.parseVialInput('', 100), { vial: null });
    t.eq(SL.parseVialInput(' 20 ', 100), { vial: 20 });
    t.eq(SL.parseVialInput('101', 100), { vial: 101 });          // shown as "no vial 101", not refused here
    t.eq(SL.parseVialInput('0', 100), { error: 'A vial is a whole number from 1 to 100.' });
    t.eq(SL.parseVialInput('7b', 100), { error: 'A vial is a whole number from 1 to 100.' });

    // ── row notes: vial problems, the server's errors, twice in the list, the server's notes ──
    const rows = [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: '26-1', kind: 'sample', vial: null },
                  { typed: '26-1 ', kind: 'sample', vial: null }, { typed: '26-2', kind: 'sample', vial: 7 },
                  { typed: 'T', kind: 'test', vial: 7 }, { typed: '26-3', kind: 'sample', vial: 150 },
                  { typed: "26'4", kind: 'sample', vial: null }];
    const assigned = SL.assignVials(rows, S);
    t.eq(assigned.map(a => a.vial), [1, 3, 4, 7, 7, 150, 5]);
    const check = { errors: [{ row: 6, message: 'a name may not hold a quote' }, { row: null, message: 'x' }],
                    notes: [{ row: 0, message: 'ran on GC-1 yesterday · run again?' }] };
    t.eq(SL.rowNotes(rows, assigned, S, check), [
        { text: 'ran on GC-1 yesterday · run again?', bad: false },
        { text: 'also row 3', bad: false },
        { text: 'also row 2', bad: false },
        { text: 'vial 7 is used twice', bad: true },
        { text: 'vial 7 is used twice', bad: true },
        { text: 'no vial 150 (tray has 100)', bad: true },
        { text: 'a name may not hold a quote', bad: true }]);
    t.eq(SL.rowNotes([{ typed: 'a', kind: 'sample', vial: null }], [{ vial: null, pinned: false, problem: 'no-vial' }], S, null),
        [{ text: 'no free vial left on the tray', bad: true }]);

    // ── the builder's tray: what each vial holds, a clash in red ──────────
    const tray = SL.builderTray(rows, assigned, S, ctx);
    t.eq(tray.length, 100);
    t.eq(tray[0], { vial: 1, state: 'blank', title: 'Vial 1: Blank' });
    t.eq(tray[1], { vial: 2, state: 'empty', title: 'Vial 2: empty' });
    t.eq(tray[2], { vial: 3, state: 'loaded', title: 'Vial 3: 26-1' });
    t.eq(tray[6], { vial: 7, state: 'clash', title: 'Vial 7: 26-2, T' });
    t.eq(SL.builderTray([{ typed: 'x', kind: 'qc', vial: null }], [{ vial: 2, pinned: false, problem: null }], S, ctx)[1],
        { vial: 2, state: 'qc', title: 'Vial 2: AF26' });

    // reserved: the vial's own words; the rightful row has none; the tray shows it red
    const rsv = [{ typed: '26-1', kind: 'sample', vial: 2 }, { typed: 'x', kind: 'qc', vial: null },
                 { typed: '26-2', kind: 'sample', vial: 1 }, { typed: '26-3', kind: 'test', vial: 100 }];
    const rsvA = SL.assignVials(rsv, S);
    t.eq(SL.rowNotes(rsv, rsvA, S, null).map(n => n.text), [
        'vial 2 is the QC vial: only the QC can go there', '',
        'vial 1 is the Blank vial: only a Blank can go there', 'vial 100 is the CAL vial: only the CAL can go there']);
    t.eq(SL.rowNotes(rsv, rsvA, S, null).map(n => n.bad), [true, false, true, true]);
    t.eq(SL.builderTray(rsv, rsvA, S, ctx)[1].state, 'clash');
    t.eq(SL.canStart(rsv, rsvA, 'SIMDISB.M', null), { ok: false, why: 'Fix the vials marked in red first.' });

    // the server's check messages are shown as given (check_runs: "Put a QC before the first sample.")
    const qcFirst = { ok: false, errors: [{ row: 0, message: 'Put a QC before the first sample.' }] };
    const qfRows = [{ typed: '26-1', kind: 'sample', vial: null }];
    const qfV = SL.assignVials(qfRows, S);
    t.eq(SL.canStart(qfRows, qfV, 'SIMDISB.M', qcFirst), { ok: false, why: 'Row 1: Put a QC before the first sample.' });
    t.eq(SL.rowNotes(qfRows, qfV, S, qcFirst)[0], { text: 'Put a QC before the first sample.', bad: true });

    // ── the count line ────────────────────────────────────────────────────
    t.eq(SL.countText(rows, S), '7 runs · 3 vials pinned by hand');
    t.eq(SL.countText([{ typed: 'Blank', kind: 'blank', vial: 1 }, { typed: 'a', kind: 'sample', vial: 9 }], S),
        '2 runs · 1 vial pinned by hand');
    t.eq(SL.countText([{ typed: 'a', kind: 'sample', vial: null }], S), '1 run · vials follow the run order');

    // ── can it start? the first reason it can't, in the order a person fixes them ──
    const ok = [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: '26-1', kind: 'sample', vial: null }];
    const okV = SL.assignVials(ok, S);
    t.eq(SL.canStart([], [], 'SIMDISB.M', null), { ok: false, why: 'Add at least one run.' });
    t.eq(SL.canStart(Array.from({ length: 201 }, () => ok[1]), [], 'SIMDISB.M', null),
        { ok: false, why: 'A sequence holds at most 200 runs.' });
    t.eq(SL.canStart([ok[0], { typed: ' ', kind: 'sample', vial: null }], okV, 'SIMDISB.M', null),
        { ok: false, why: 'Row 2 has no Lab ID.' });
    t.eq(SL.canStart(rows, assigned, 'SIMDISB.M', null), { ok: false, why: 'Fix the vials marked in red first.' });
    t.eq(SL.canStart(ok, okV, '', null), { ok: false, why: 'Choose a method.' });
    t.eq(SL.canStart(ok, okV, 'SIMDISB.M', { ok: false, errors: [{ row: 1, message: 'bad name' }] }),
        { ok: false, why: 'Row 2: bad name' });
    t.eq(SL.canStart(ok, okV, 'SIMDISB.M', { ok: false, errors: [{ row: null, message: "the GC PC hasn't sent its method list yet" }] }),
        { ok: false, why: "the GC PC hasn't sent its method list yet" });
    t.eq(SL.canStart(ok, okV, 'SIMDISB.M', { ok: true, errors: [] }), { ok: true, why: '' });
    // a QC row LEM names no sample for: said on the row, and Start waits (with the way out)
    const noQc = [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: '', kind: 'qc', vial: null }, { typed: '26-1', kind: 'sample', vial: null }];
    const noQcV = SL.assignVials(noQc, S);
    t.eq(SL.rowNotes(noQc, noQcV, S, { ok: false, errors: [{ row: 1, message: 'name rule' }] }, {})[1],
        { text: 'LEM names no QC sample for this GC yet', bad: true });
    t.eq(SL.rowNotes(noQc, noQcV, S, null, { qcName: 'AF26' })[1], { text: '', bad: false });
    t.eq(SL.canStart(noQc, noQcV, 'SIMDISB.M', null, {}),
        { ok: false, why: "LEM names no QC sample for this GC yet: choose its LEM machine on the instrument page, or set the machine's QC sample in LEM." });
    t.eq(SL.canStart(noQc, noQcV, 'SIMDISB.M', null, { qcName: 'AF26' }), { ok: true, why: '' });

    // ── LabVision by date: always sorted low to high; greyed with why (on this rack: here; already run: the hub's words) ──
    inAuckland(() => {
        t.eq(SL.labvisionItems([
            { lab_id: '26-1189', customer: 'Coastal', logged_at: '2026-12-01 08:12:00' },
            { lab_id: '26-1186', customer: 'North', logged_at: '2026-12-01T10:05:00' },
            { lab_id: '26-1180', customer: 'Harbor', logged_at: '2026-12-01 07:55:00', already_run: 'run on GC-1 today 10:14' },
            { lab_id: '' }, null], [{ typed: '26-1186', kind: 'sample', vial: null }]), [
            { lab_id: '26-1180', customer: 'Harbor', logged: '7:55 am', off: 'run on GC-1 today 10:14' },
            { lab_id: '26-1186', customer: 'North', logged: '10:05 am', off: 'already on this rack' },
            { lab_id: '26-1189', customer: 'Coastal', logged: '8:12 am', off: null }]);
    });
    // natural numeric ascending order: 999 < 1000, 26-99 < 26-100 < 26-1000, 44288 < 44289 < 44290
    t.eq(SL.labvisionItems([
        { lab_id: '44290' }, { lab_id: '44288' }, { lab_id: '44289' },
        { lab_id: '1000' }, { lab_id: '999' },
        { lab_id: '26-1000' }, { lab_id: '26-100' }, { lab_id: '26-99' },
    ], []).map(x => x.lab_id), [
        '26-99', '26-100', '26-1000', '999', '1000', '44288', '44289', '44290',
    ]);

    // review fixes: a bad Vial/Kind cell drops the row (as Python's parse_csv does)
    t.eq(SL.parseCsv('Lab ID,Vial,Kind\nAF26,x,qc\nAF27,3,bogus\n26-5,4,sample\n'), {
        rows: [{ name: '26-5', vial: 4, kind: 'sample' }],
        errors: ['Row 2: the vial must be a whole number.',
                 'Row 3: the kind must be one of sample, test, qc, blank, cal.'] });
    // header rule: some cell is an unambiguous Lab ID name, or "Sample" beside another column name
    t.eq(SL.parseCsv('26-1183,sample\n26-1184,qc\n').rows,
        [{ name: '26-1183', vial: null, kind: null }, { name: '26-1184', vial: null, kind: null }]);
    t.eq(SL.parseCsv('Sample,Vial\n26-1,5\n').rows, [{ name: '26-1', vial: 5, kind: null }]);
    t.eq(SL.parseCsv('Vial,Lab ID\n5,26-1\n').rows, [{ name: '26-1', vial: 5, kind: null }]);
    t.eq(SL.parseCsv('Vial,Kind\n5,qc\n').rows.length, 2);   // no Lab-ID column: not a header
    // header rule: an unambiguous Lab ID name, or "Sample" with another column name on the line
    t.eq(SL.parseCsv('Sample\n26-1\n').rows, [{ name: 'Sample', vial: null, kind: null }, { name: '26-1', vial: null, kind: null }]);
    t.eq(SL.parseCsv('Customer,Lab ID\nAcme,26-1\n').rows, [{ name: '26-1', vial: null, kind: null }]);
    t.eq(SL.parseCsv('26-1183,sample\n').rows, [{ name: '26-1183', vial: null, kind: null }]);
    t.eq(SL.parseCsv('Sample,Kind\n26-1,qc\n').rows, [{ name: '26-1', vial: null, kind: 'qc' }]);
    t.eq(SL.parseCsv('Customer,Sample,Vial\nAcme,26-1,5\n').rows, [{ name: '26-1', vial: 5, kind: null }]);
    // the 200-row cap counts every data line, kept or not (as Python does)
    const lines201 = Array.from({ length: 201 }, (_, i) => 'S' + i + ',,' + (i === 5 ? 'bogus' : ''));
    t.eq(SL.parseCsv('Lab ID,Vial,Kind\n' + lines201.join('\n')), { rows: [],
        errors: ['The file has 201 rows; a sequence holds at most 200 runs. Nothing was added.'] });
    t.eq(SL.parseCsv('Sample,Sample\n26-1\n').rows, [{ name: 'Sample', vial: null, kind: null }, { name: '26-1', vial: null, kind: null }]);
    // over 200 rows: no rows, only the error
    t.eq(SL.parseCsv(Array.from({ length: 201 }, (_, i) => 'S' + i).join('\n')),
        { rows: [], errors: ['The file has 201 rows; a sequence holds at most 200 runs. Nothing was added.'] });

    // hubClock: a naive time keeps its digits; a Z or +-hh:mm stamp is an instant, shown local.
    // The zone is forced away from UTC so a shift would fail here.
    const tzWas = process.env.TZ;
    process.env.TZ = 'Pacific/Auckland';
    try {
        t.eq(SL.hubClock('2026-12-01 13:05:00'), '1:05 pm');
        t.eq(SL.hubClock('2026-12-01T13:05:00Z'), SL.clock12(Date.parse('2026-12-01T13:05:00Z')));
        t.eq(SL.hubClock('2026-12-01T13:05:00Z'), '2:05 am');            // NZDT is UTC+13
        t.eq(SL.hubClock('2026-12-01T13:05:00+02:00'), '12:05 am');
        t.eq(SL.hubClock('2026-12-01T13:05:00.250-05:00'), '7:05 am');
    } finally {
        if (tzWas === undefined) delete process.env.TZ; else process.env.TZ = tzWas;
    }

    // ── the shared case file (lane P): Python and JS agree on every case ──
    if (!fs.existsSync(CASES)) {
        throw new Error('tests/fixtures/chemstation/assign_vials_cases.json is missing: merge lane P first');
    }
    const cases = JSON.parse(fs.readFileSync(CASES, 'utf8'));
    if (!Array.isArray(cases) || cases.length < 5) throw new Error('assign_vials_cases.json holds too few cases');
    for (const c of cases) {
        let got;
        try { got = SL.assignVials(c.rows, c.settings); } catch (e) { throw new Error(c.name + ': ' + e.message); }
        try { t.eq(got, caseExpect(c)); } catch (e) { throw new Error('case "' + c.name + '": ' + e.message); }
    }

    // ── the shared CSV cases (lane P): parseCsv and splitPaste match Python's, exactly ──
    const CSV = path.join(__dirname, '..', 'fixtures', 'chemstation', 'csv_cases.json');
    if (!fs.existsSync(CSV)) throw new Error('tests/fixtures/chemstation/csv_cases.json is missing: merge lane P first');
    const csvCases = JSON.parse(fs.readFileSync(CSV, 'utf8'));
    if (!csvCases.parse_csv || csvCases.parse_csv.length < 20 || !csvCases.split_paste || csvCases.split_paste.length < 5) {
        throw new Error('csv_cases.json holds too few cases');
    }
    for (const c of csvCases.parse_csv) {
        try { t.eq(SL.parseCsv(c.input), c.expect); } catch (e) { throw new Error('parse_csv case "' + c.name + '": ' + e.message); }
    }
    for (const c of csvCases.split_paste) {
        try { t.eq(SL.splitPaste(c.input), c.expect); } catch (e) { throw new Error('split_paste case "' + c.name + '": ' + e.message); }
    }
    // the size limits, built here (Python refuses them too): a text over 1,000,000 characters
    t.eq(SL.parseCsv('A'.repeat(1000001)), { rows: [], errors: ['The file is too large (more than 1,000,000 characters).'] });
    t.eq(SL.parseCsv(null), { rows: [], errors: ['The file is not text.'] });

    // ── v10.5.1: sample range expansion (4438-4442 -> 5 samples) ──────────
    t.eq(SL.expandSampleToken('4438-4442').names, ['4438', '4439', '4440', '4441', '4442']);
    t.eq(SL.expandSampleToken('4438-4442').expanded, true);
    t.eq(SL.expandSampleToken('44569-44575').names, ['44569', '44570', '44571', '44572', '44573', '44574', '44575']);
    t.eq(SL.expandSampleToken('4438 - 4440').names, ['4438', '4439', '4440']);
    t.eq(SL.expandSampleToken('0438-0441').names, ['0438', '0439', '0440', '0441']);
    t.eq(SL.expandSampleToken('999-1002').names, ['999', '1000', '1001', '1002']);
    // Explicit separators: "..", " to ", en-dash
    t.eq(SL.expandSampleToken('4438..4440').names, ['4438', '4439', '4440']);
    t.eq(SL.expandSampleToken('4438 to 4440').names, ['4438', '4439', '4440']);
    t.eq(SL.expandSampleToken('4438–4440').names, ['4438', '4439', '4440']);
    // Prefixed ranges (full prefix or shorthand suffix)
    t.eq(SL.expandSampleToken('26-1183..1185').names, ['26-1183', '26-1184', '26-1185']);
    t.eq(SL.expandSampleToken('26-1183..26-1185').names, ['26-1183', '26-1184', '26-1185']);
    t.eq(SL.expandSampleToken('120826-44569..44571').names, ['120826-44569', '120826-44570', '120826-44571']);
    t.eq(SL.expandSampleToken('120826-44569-120826-44571').names, ['120826-44569', '120826-44570', '120826-44571']);
    t.eq(SL.expandSampleToken('120826-44569-44571').names, ['120826-44569', '120826-44570', '120826-44571']);
    // Single hyphenated Lab IDs MUST NEVER be expanded
    for (const single of ['26-1183', '26-30', '120826-44518', '010826-44518', '010826-144518', '2026-44518', 'AF26', 'Tank 4 Diesel']) {
        const res = SL.expandSampleToken(single);
        t.eq(res.names, [single]);
        t.eq(res.expanded, false);
        t.eq(res.error, null);
    }
    // Reversed explicit range and oversized range report clear errors
    t.eq(SL.expandSampleToken('4442..4438').names, []);
    t.eq(!!SL.expandSampleToken('4442..4438').error, true);
    t.eq(SL.expandSampleToken('4438-4700').names, []);
    t.eq(/at most 200/.test(SL.expandSampleToken('4438-4700').error), true);
    // Mixed input with commas and line breaks
    const mixed = SL.expandSampleInput('4438-4440, 26-1183\n4450..4451');
    t.eq(mixed.names, ['4438', '4439', '4440', '26-1183', '4450', '4451']);
    t.eq(mixed.expandedCount, 2);
    t.eq(mixed.errors, []);
    // Live preview text: quiet on single IDs, informative on ranges and errors
    t.eq(SL.rangePreviewText('26-1183'), { text: '', bad: false });
    t.eq(SL.rangePreviewText('120826-44518'), { text: '', bad: false });
    t.eq(SL.rangePreviewText('4438-4442'), { text: '4438–4442 → 5 samples (Enter to add)', bad: false });
    t.eq(SL.rangePreviewText('4438-4442, 4450'), { text: '6 samples ready (Enter to add)', bad: false });
    t.eq(SL.rangePreviewText('4442..4438').bad, true);
};
