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
    t.eq(SL.assignVials([row('blank'), row('sample', 1)], S), [V(1, false, 'clash'), V(1, true, 'clash')]);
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
    // a header row: the Lab ID column by name (any of five spellings), optional Vial and Kind
    t.eq(SL.parseCsv('Customer,Lab ID,Vial,Kind\nAcme,26-1183,,\nAcme,26-1184,20,sample\nX,AF26,,QC\n'),
        { rows: [{ name: '26-1183', vial: null, kind: null }, { name: '26-1184', vial: 20, kind: 'sample' },
                 { name: 'AF26', vial: null, kind: 'qc' }], errors: [] });
    for (const h of ['lab id', 'LabID', 'LAB_ID', ' Sample ID ', 'sample']) {
        t.eq(SL.parseCsv(h + '\n26-1\n').rows, [{ name: '26-1', vial: null, kind: null }]);
    }
    // RFC 4180 quotes: commas and line breaks inside quotes, "" for a quote; a BOM is dropped
    t.eq(SL.parseCsv('﻿Lab ID,Note\n"26-1183","a, b"\n"26-""9""","line\nbreak"\n').rows,
        [{ name: '26-1183', vial: null, kind: null }, { name: '26-"9"', vial: null, kind: null }]);
    // errors name the line; a line with no Lab ID is dropped, a bad cell becomes null
    t.eq(SL.parseCsv('Lab ID,Vial,Kind\n,4,\n26-1,0,\n26-2,x7,\n26-3,,standard\n'), {
        rows: [{ name: '26-1', vial: null, kind: null }, { name: '26-2', vial: null, kind: null },
               { name: '26-3', vial: null, kind: null }],
        errors: ['Line 2: no Lab ID.', 'Line 3: vial "0" is not a whole number from 1 up.',
                 'Line 4: vial "x7" is not a whole number from 1 up.',
                 'Line 5: kind "standard" is not one of sample, test, qc, blank, cal.'] });
    // more than 200 rows: every row comes back, with an error the builder refuses on
    const big = SL.parseCsv(Array.from({ length: 201 }, (_, i) => 'S' + i).join('\n'));
    t.eq(big.rows.length, 201);
    t.eq(big.errors, ['The file has 201 rows; a sequence holds at most 200.']);
    t.eq(SL.parseCsv(''), { rows: [], errors: ['The file has no Lab IDs.'] });
    t.eq(SL.parseCsv('Lab ID\n'), { rows: [], errors: ['The file has no Lab IDs.'] });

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
};
