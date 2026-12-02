/* sequence_logic.js (v9.0.0 lane J): the sequence builder's pure rules.

   Mirrors sequence_rules.py (master plan §3.3); the vial rules are pinned
   with Python by tests/fixtures/chemstation/assign_vials_cases.json.
   No DOM: window.GCSequenceLogic in the browser, module.exports in node
   (tests/js/sequence_logic.test.js). The page sets every string from here
   with textContent.

   A builder row is {typed, kind, vial}: `typed` is what was scanned or typed
   (a sample's Lab ID, a test's name), `kind` one of RUN_KINDS, `vial` the
   vial typed for it (pinned) or null (follows the run order). */
(function (root) {
    'use strict';

    const RUN_KINDS = ['sample', 'test', 'qc', 'blank', 'cal'];
    const REUSABLE = { blank: 'blank_vial', qc: 'qc_vial', cal: 'cal_vial' };
    const MAX_RUNS = 200;
    const DEFAULT_CYCLE_MIN = 20;                 // eta.DEFAULT_CYCLE_MIN
    const SETTINGS_DEFAULTS = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };
    const HEADER_NAMES = ['lab id', 'labid', 'lab_id', 'sample id', 'sample'];

    function isVial(v) { return typeof v === 'number' && Number.isInteger(v); }

    function reusableKey(kind) {
        return Object.prototype.hasOwnProperty.call(REUSABLE, kind) ? REUSABLE[kind] : null;
    }

    /** cs_settings.DEFAULTS' vial keys under the given settings. */
    function withDefaults(settings) {
        const s = Object.assign({}, SETTINGS_DEFAULTS);
        const given = settings && typeof settings === 'object' ? settings : {};
        for (const k of Object.keys(given)) if (given[k] !== undefined && given[k] !== null) s[k] = given[k];
        return s;
    }

    const isTyped = (r) => !!r && r.vial !== null && r.vial !== undefined;
    function inTray(v, tray) { return isVial(v) && v >= 1 && v <= tray; }

    /** sequence_rules.assign_vials: one {vial, pinned, problem} per row. */
    function assignVials(rows, settings) {
        const list = Array.isArray(rows) ? rows : [];
        const s = withDefaults(settings);
        const tray = s.tray_size;
        const held = new Set([s.blank_vial, s.qc_vial, s.cal_vial]);
        const typed = new Set(list.filter(r => isTyped(r) && isVial(r.vial)).map(r => r.vial));
        const out = [];
        let next = 1;
        for (const r of list) {
            const key = r ? reusableKey(r.kind) : null;
            if (isTyped(r)) {
                // rule 1: a typed vial is kept and pinned; not a whole number in the tray -> over-tray
                out.push({ vial: r.vial, pinned: true, problem: inTray(r.vial, tray) ? null : 'over-tray' });
            } else if (key) {
                // rule 2: an untyped reusable kind takes its saved vial
                out.push({ vial: s[key], pinned: false, problem: inTray(s[key], tray) ? null : 'over-tray' });
            } else {
                // rule 3: the lowest vial not typed by any row and not reserved
                while (next <= tray && (typed.has(next) || held.has(next))) next += 1;
                if (next > tray) out.push({ vial: null, pinned: false, problem: 'no-vial' });
                else { out.push({ vial: next, pinned: false, problem: null }); next += 1; }
            }
        }
        // rule 4: rows with no problem sharing a vial clash, unless all are one reusable kind on its saved vial
        const byVial = new Map();
        out.forEach((o, i) => {
            if (o.problem !== null) return;
            if (!byVial.has(o.vial)) byVial.set(o.vial, []);
            byVial.get(o.vial).push(i);
        });
        for (const [vial, idx] of byVial) {
            if (idx.length < 2) continue;
            const kind = list[idx[0]].kind;
            const key = reusableKey(kind);
            const fine = !!key && idx.every(i => list[i].kind === kind) && s[key] === vial;
            if (!fine) idx.forEach(i => { out[i].problem = 'clash'; });
        }
        return out;
    }

    /** sequence_rules.vial_for_insert: a run added after start (vials frozen). */
    function vialForInsert(kind, typed, used, settings) {
        const s = withDefaults(settings);
        const taken = used instanceof Set ? used : new Set(used || []);
        const key = reusableKey(kind);
        if (typed !== null && typed !== undefined) {
            if (!isVial(typed)) throw new Error('the vial must be a whole number');
            if (typed < 1 || typed > s.tray_size) return [typed, 'over-tray'];
            if (taken.has(typed) && !(key && s[key] === typed)) return [typed, 'clash'];
            return [typed, null];
        }
        if (key) return [s[key], null];
        const held = new Set([s.blank_vial, s.qc_vial, s.cal_vial]);
        for (let v = 1; v <= s.tray_size; v++) {
            if (!taken.has(v) && !held.has(v)) return [v, null];
        }
        return [null, 'no-vial'];
    }

    /** New rows for a started sequence, in order: each one's vial as
        vialForInsert gives it, counting the rows before it as used. */
    function insertVials(rows, used, settings) {
        const taken = new Set(used || []);
        return (rows || []).map(r => {
            const typed = isVial(r.vial) ? r.vial : null;
            const [vial, problem] = vialForInsert(r.kind, typed, taken, settings);
            if (vial !== null) taken.add(vial);
            return { vial, pinned: typed !== null, problem };
        });
    }

    /** sequence_rules.split_paste: one name per line, comma, semicolon or tab. */
    function splitPaste(text) {
        return String(text === null || text === undefined ? '' : text)
            .split(/[\r\n,;\t]+/).map(s => s.trim()).filter(Boolean);
    }

    /** RFC 4180 records: [{cells, line}] (line = the 1-based line it starts on). */
    function csvRecords(text) {
        const src = String(text === null || text === undefined ? '' : text).replace(/^﻿/, '');
        const records = [];
        let cells = [];
        let field = '';
        let quoted = false;
        let line = 1;
        let start = 1;
        let i = 0;
        while (i < src.length) {
            const c = src[i];
            if (quoted) {
                if (c === '"') {
                    if (src[i + 1] === '"') { field += '"'; i += 2; continue; }
                    quoted = false; i += 1; continue;
                }
                if (c === '\n') line += 1;
                field += c; i += 1; continue;
            }
            if (c === '"' && field === '') { quoted = true; i += 1; continue; }
            if (c === ',') { cells.push(field); field = ''; i += 1; continue; }
            if (c === '\r' || c === '\n') {
                cells.push(field);
                records.push({ cells, line: start });
                cells = []; field = '';
                if (c === '\r' && src[i + 1] === '\n') i += 1;
                i += 1; line += 1; start = line;
                continue;
            }
            field += c; i += 1;
        }
        if (field !== '' || cells.length) { cells.push(field); records.push({ cells, line: start }); }
        return records;
    }

    /** sequence_rules.parse_csv: {rows: [{name, vial, kind}], errors: [str]}. */
    function parseCsv(text) {
        const recs = csvRecords(text).filter(r => r.cells.some(c => c.trim() !== ''));
        const rows = [];
        const errors = [];
        let nameAt = 0;
        let vialAt = -1;
        let kindAt = -1;
        let body = recs;
        if (recs.length) {
            const head = recs[0].cells.map(c => c.trim().toLowerCase());
            const at = head.findIndex(c => HEADER_NAMES.includes(c));
            if (at >= 0) {
                nameAt = at;
                vialAt = head.indexOf('vial');
                kindAt = head.indexOf('kind');
                body = recs.slice(1);
            }
        }
        for (const r of body) {
            const cell = (k) => (k >= 0 && k < r.cells.length ? r.cells[k].trim() : '');
            const name = cell(nameAt);
            if (!name) { errors.push('Line ' + r.line + ': no Lab ID.'); continue; }
            let vial = null;
            const vt = cell(vialAt);
            if (vt) {
                if (/^\d+$/.test(vt) && parseInt(vt, 10) >= 1) vial = parseInt(vt, 10);
                else errors.push('Line ' + r.line + ': vial "' + vt + '" is not a whole number from 1 up.');
            }
            let kind = null;
            const kt = cell(kindAt);
            if (kt) {
                if (RUN_KINDS.includes(kt.toLowerCase())) kind = kt.toLowerCase();
                else errors.push('Line ' + r.line + ': kind "' + kt + '" is not one of ' + RUN_KINDS.join(', ') + '.');
            }
            rows.push({ name, vial, kind });
        }
        if (!rows.length && !errors.length) errors.push('The file has no Lab IDs.');
        if (rows.length > MAX_RUNS) {
            errors.push('The file has ' + rows.length + ' rows; a sequence holds at most ' + MAX_RUNS + '.');
        }
        return { rows, errors };
    }

    const api = {
        RUN_KINDS, REUSABLE, MAX_RUNS, DEFAULT_CYCLE_MIN, SETTINGS_DEFAULTS,
        isVial, withDefaults, assignVials, vialForInsert, insertVials,
        splitPaste, parseCsv,
    };
    root.GCSequenceLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
