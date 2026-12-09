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
    const LAB_ID_NAMES = ['lab id', 'labid', 'lab_id', 'sample id'];
    const COLUMN_NAMES = LAB_ID_NAMES.concat(['vial', 'kind']);     // not "sample" itself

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

    /** A typed vial that is a saved blank/qc/cal vial of a kind other than `kind`. */
    function reservedFor(vial, kind, s) {
        const owners = Object.keys(REUSABLE).filter(k => s[REUSABLE[k]] === vial);
        return owners.length > 0 && !owners.includes(kind);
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
                out.push({ vial: r.vial, pinned: true,
                          problem: !inTray(r.vial, tray) ? 'over-tray' : reservedFor(r.vial, r.kind, s) ? 'reserved' : null });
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
            if (reservedFor(typed, kind, s)) return [typed, 'reserved'];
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

    const MAX_CELL = 1000;
    const MAX_TEXT = 1000000;
    // only spaces and tabs are trimmed (Python: str.strip(" \t")); a NBSP or a control character stays
    const trim = (s) => s.replace(/^[ \t]+|[ \t]+$/g, '');
    const lenOf = (s) => (s.length > 1000000 ? Array.from(s).length : s.length);   // Python counts code points

    /** sequence_rules.split_paste: a leading BOM dropped, split on CR, LF, comma,
        semicolon and tab; trimmed of spaces and tabs; empties dropped. */
    function splitPaste(text) {
        if (typeof text !== 'string') return [];
        const src = text.charCodeAt(0) === 0xFEFF ? text.slice(1) : text;
        return src.split(/[\r\n,;\t]/).map(trim).filter(Boolean);
    }

    // ── v10.5.1: sample range expansion (e.g. 4438-4442 -> 5 samples) ──────
    // Safely expands numeric ranges while NEVER mangling hyphenated single Lab IDs
    // such as "26-1183" (2-digit year prefix) or "120826-44518" (date prefix > ID).
    const EXPLICIT_RANGE_RE = /^(.+?)(?:\s*\.\.\s*|\s+to\s+|\s*[–—]\s*)(.+)$/i;
    const SAME_PREFIX_HYPHEN_RE = /^([A-Za-z0-9_.]*-)(\d+)-\1(\d+)$/;
    const PREFIXED_SHORT_HYPHEN_RE = /^([A-Za-z0-9_.]*-)(\d{3,})-(\d{3,})$/;
    const BARE_HYPHEN_RANGE_RE = /^(\d{3,})\s*-\s*(\d{3,})$/;
    const TRAILING_NUM_RE = /^(.*?)(\d+)$/;
    const BARE_ERROR_CEIL = 2000;

    function _expandBounds(prefix, ls, rs, raw, maxExpand) {
        const a = parseInt(ls, 10);
        const b = parseInt(rs, 10);
        if (!Number.isSafeInteger(a) || !Number.isSafeInteger(b)) {
            return { names: [raw], expanded: false, label: '', error: null };
        }
        if (b < a) {
            return { names: [], expanded: false, label: '',
                     error: 'Range "' + raw + '" goes backwards (' + ls + ' to ' + rs + ').' };
        }
        const count = b - a + 1;
        if (count > maxExpand) {
            return { names: [], expanded: false, label: '',
                     error: 'Range "' + raw + '" has ' + count + ' samples (at most ' + maxExpand + ').' };
        }
        const pad = ls.length > 1 && ls[0] === '0' ? Math.max(ls.length, rs.length) : 0;
        const names = [];
        for (let n = a; n <= b; n++) {
            const digits = pad ? String(n).padStart(pad, '0') : String(n);
            names.push(prefix + digits);
        }
        return {
            names,
            expanded: count > 1,
            label: names[0] + '–' + names[names.length - 1],
            error: null,
        };
    }

    function _looksLikeHyphenBounds(ls, rs) {
        const a = parseInt(ls, 10);
        const b = parseInt(rs, 10);
        if (!(a < b)) return false;
        if (ls.length === rs.length) return true;
        // Power-of-10 crossing without leading zero, e.g. 999-1002
        return rs.length === ls.length + 1 && ls[0] !== '0';
    }

    /** Expand one Lab ID or sample range token into {names, expanded, label, error}. */
    function expandSampleToken(token, maxExpand) {
        const cap = Number.isInteger(maxExpand) && maxExpand > 0 ? maxExpand : MAX_RUNS;
        const raw = typeof token === 'string' ? trim(token) : '';
        if (!raw) return { names: [], expanded: false, label: '', error: null };

        // 1. Explicit range separators: "..", " to ", en/em dash
        const em = EXPLICIT_RANGE_RE.exec(raw);
        if (em) {
            const left = trim(em[1]);
            const right = trim(em[2]);
            const ml = TRAILING_NUM_RE.exec(left);
            const mr = TRAILING_NUM_RE.exec(right);
            if (ml && mr && (mr[1] === ml[1] || mr[1] === '')) {
                return _expandBounds(ml[1], ml[2], mr[2], raw, cap);
            }
        }

        // 2. Repeated-prefix hyphen range: 120826-44569-120826-44575 or 26-1183-26-1187
        const sp = SAME_PREFIX_HYPHEN_RE.exec(raw);
        if (sp) {
            const a = parseInt(sp[2], 10);
            const b = parseInt(sp[3], 10);
            if (a < b) return _expandBounds(sp[1], sp[2], sp[3], raw, cap);
        }

        // 3. Shorthand prefixed hyphen range: 120826-44569-44575 or 26-1183-1187
        const ps = PREFIXED_SHORT_HYPHEN_RE.exec(raw);
        if (ps && _looksLikeHyphenBounds(ps[2], ps[3])) {
            const count = parseInt(ps[3], 10) - parseInt(ps[2], 10) + 1;
            if (count <= BARE_ERROR_CEIL) return _expandBounds(ps[1], ps[2], ps[3], raw, cap);
        }

        // 4. Bare numeric hyphen range: 4438-4442, 44569-44575, 0438-0442, 999-1002
        const bh = BARE_HYPHEN_RANGE_RE.exec(raw);
        if (bh && _looksLikeHyphenBounds(bh[1], bh[2])) {
            const count = parseInt(bh[2], 10) - parseInt(bh[1], 10) + 1;
            if (count <= BARE_ERROR_CEIL) return _expandBounds('', bh[1], bh[2], raw, cap);
        }

        return { names: [raw], expanded: false, label: '', error: null };
    }

    /** Split typed/pasted input (preserving splitPaste rules) and expand any sample ranges. */
    function expandSampleInput(text, maxExpand) {
        const cap = Number.isInteger(maxExpand) && maxExpand > 0 ? maxExpand : MAX_RUNS;
        const tokens = splitPaste(text);
        const names = [];
        const rangeLabels = [];
        const errors = [];
        let expandedCount = 0;
        for (const tok of tokens) {
            const res = expandSampleToken(tok, cap);
            if (res.error) {
                errors.push(res.error);
                continue;
            }
            if (res.expanded) {
                expandedCount += 1;
                if (res.label) rangeLabels.push(res.label);
            }
            for (const n of res.names) names.push(n);
        }
        return { names, expandedCount, rangeLabels, errors };
    }

    /** Live inline preview text for the scan box while typing a range (quiet for single IDs). */
    function rangePreviewText(text, maxExpand) {
        const parsed = expandSampleInput(text, maxExpand);
        if (parsed.errors.length) return { text: parsed.errors[0], bad: true };
        if (!parsed.expandedCount) return { text: '', bad: false };
        const n = parsed.names.length;
        const noun = n === 1 ? 'sample' : 'samples';
        if (parsed.expandedCount === 1 && parsed.rangeLabels.length === 1 && splitPaste(text).length === 1) {
            return { text: parsed.rangeLabels[0] + ' → ' + n + ' ' + noun + ' (Enter to add)', bad: false };
        }
        return { text: n + ' ' + noun + ' ready (Enter to add)', bad: false };
    }

    /** The records Python's csv.reader gives (excel dialect): RFC 4180 quotes, a
        doubled quote inside quotes, text after a closing quote joins the cell, a
        quote inside an unquoted cell is literal, a line break inside quotes stays,
        an unclosed quote runs to the end, every unquoted CR / LF / CRLF ends a
        record (a blank line is an empty record). */
    function csvRecords(src) {
        const records = [];
        let cells = [];
        let field = '';
        // START_RECORD, START_FIELD, IN_FIELD, IN_QUOTED, QUOTE_IN_QUOTED
        let state = 'START_RECORD';
        const endRecord = () => { cells.push(field); records.push(cells); cells = []; field = ''; state = 'START_RECORD'; };
        const eol = (i) => (src[i] === '\r' && src[i + 1] === '\n' ? i + 1 : i);
        for (let i = 0; i < src.length; i++) {
            const c = src[i];
            const nl = c === '\n' || c === '\r';
            switch (state) {
            case 'START_RECORD':
                if (nl) { records.push([]); i = eol(i); break; }
                state = 'START_FIELD';
                i -= 1;                    // reread this character as the start of a field
                break;
            case 'START_FIELD':
                if (nl) { endRecord(); i = eol(i); }
                else if (c === '"') state = 'IN_QUOTED';
                else if (c === ',') { cells.push(field); field = ''; }
                else { field += c; state = 'IN_FIELD'; }
                break;
            case 'IN_FIELD':
                if (nl) { endRecord(); i = eol(i); }
                else if (c === ',') { cells.push(field); field = ''; state = 'START_FIELD'; }
                else field += c;
                break;
            case 'IN_QUOTED':
                if (c === '"') state = 'QUOTE_IN_QUOTED';
                else field += c;
                break;
            default:                       // QUOTE_IN_QUOTED
                if (c === '"') { field += '"'; state = 'IN_QUOTED'; }
                else if (c === ',') { cells.push(field); field = ''; state = 'START_FIELD'; }
                else if (nl) { endRecord(); i = eol(i); }
                else { field += c; state = 'IN_FIELD'; }
            }
        }
        if (state !== 'START_RECORD') endRecord();   // the last record, or an unclosed quote
        return records;
    }

    /** sequence_rules.parse_csv: {rows: [{name, vial, kind}], errors: [str]}. Pinned by
        tests/fixtures/chemstation/csv_cases.json (the same cases run in Python). */
    function parseCsv(text) {
        if (typeof text !== 'string') return { rows: [], errors: ['The file is not text.'] };
        if (lenOf(text) > MAX_TEXT) return { rows: [], errors: ['The file is too large (more than 1,000,000 characters).'] };
        const records = csvRecords(text.charCodeAt(0) === 0xFEFF ? text.slice(1) : text);
        for (let n = 1; n <= records.length; n++) {
            if (records[n - 1].some(c => lenOf(c) > MAX_CELL && Array.from(c).length > MAX_CELL)) {
                return { rows: [], errors: ['Row ' + n + ': a cell is longer than ' + MAX_CELL + ' characters. Nothing was added.'] };
            }
        }
        let numbered = records.map((cells, i) => ({ n: i + 1, cells: cells.map(trim) }))
            .filter(r => r.cells.some(c => c !== ''));
        let nameAt = 0;
        let vialAt = -1;
        let kindAt = -1;
        if (numbered.length) {
            const first = numbered[0].cells.map(c => c.toLowerCase());
            let header = first.findIndex(c => LAB_ID_NAMES.includes(c));
            if (header < 0 && first.includes('sample')) {
                const at = first.indexOf('sample');
                if (first.some((c, i) => i !== at && COLUMN_NAMES.includes(c))) header = at;
            }
            if (header >= 0) {
                nameAt = header;
                vialAt = first.indexOf('vial');
                kindAt = first.indexOf('kind');
                numbered = numbered.slice(1);
            }
        }
        if (numbered.length > MAX_RUNS) {
            return { rows: [], errors: ['The file has ' + numbered.length + ' rows; a sequence holds at most ' + MAX_RUNS +
                                        ' runs. Nothing was added.'] };
        }
        const rows = [];
        const errors = [];
        for (const r of numbered) {
            const cell = (k) => (k >= 0 && k < r.cells.length ? r.cells[k] : '');
            const name = cell(nameAt);
            if (!name) { errors.push('Row ' + r.n + ': no Lab ID.'); continue; }
            const vt = cell(vialAt);
            const kind = cell(kindAt).toLowerCase();
            if (vt && !/^[0-9]{1,4}$/.test(vt)) { errors.push('Row ' + r.n + ': the vial must be a whole number.'); continue; }
            if (kind && !RUN_KINDS.includes(kind)) {
                errors.push('Row ' + r.n + ': the kind must be one of ' + RUN_KINDS.join(', ') + '.');
                continue;
            }
            rows.push({ name, vial: vt ? parseInt(vt, 10) : null, kind: kind || null });
        }
        if (!rows.length && !errors.length) errors.push('The file has no Lab IDs.');
        return { rows, errors };
    }

    // ── clocks ─────────────────────────────────────────────────────────────
    const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    const pad2 = (n) => String(n).padStart(2, '0');

    function ampm(h, m) {
        return (h % 12 || 12) + ':' + pad2(m) + ' ' + (h < 12 ? 'am' : 'pm');
    }

    /** "1:38 pm": an instant (ms) in this browser's local time; '' for none. */
    function clock12(ms) {
        if (typeof ms !== 'number' || !Number.isFinite(ms)) return '';
        const d = new Date(ms);
        return ampm(d.getHours(), d.getMinutes());
    }

    /** "10:41 am" from a naive hub-local time's own digits (never through Date). */
    function hubClock(text) {
        const str = String(text === null || text === undefined ? '' : text).trim();
        // a stamp that names its zone (Z or +-hh:mm) is an instant: shown in local time
        if (/^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})$/i.test(str)) {
            return clock12(Date.parse(str.replace(' ', 'T').replace(/\s+/g, '')));
        }
        const m = /^\d{4}-\d{2}-\d{2}[ T](\d{2}):(\d{2})/.exec(str);
        return m ? ampm(parseInt(m[1], 10), parseInt(m[2], 10)) : '';
    }

    /** clock12, with "tomorrow " or "Dec 3, " when it is not today. */
    function whenText(ms, nowMs) {
        const c = clock12(ms);
        if (!c) return '';
        const d = new Date(ms);
        const n = new Date(nowMs);
        const day = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
        const diff = Math.round((day(d) - day(n)) / 86400000);
        if (diff === 0) return c;
        if (diff === 1) return 'tomorrow ' + c;
        return MONTHS[d.getMonth()] + ' ' + d.getDate() + ', ' + c;
    }

    function durationText(minutes) {
        const m = Math.max(0, Math.round(minutes));
        if (m < 60) return '~' + m + ' min';
        return '~' + Math.floor(m / 60) + ' h ' + pad2(m % 60) + ' min';
    }

    /** Minutes per run: the given cycle, else eta.DEFAULT_CYCLE_MIN. */
    function cycleOf(minutes) {
        return typeof minutes === 'number' && Number.isFinite(minutes) && minutes > 0 ? minutes : DEFAULT_CYCLE_MIN;
    }

    /** The builder's duration: {big: "~2 h 05 min", small: "8 runs · done ~1:38 pm if started now"}. */
    function buildDuration(n, perRunMin, nowMs) {
        if (!n) return { big: '', small: 'No runs yet' };
        const mins = n * cycleOf(perRunMin);
        return { big: durationText(mins),
                 small: n + ' run' + (n === 1 ? '' : 's') + ' · done ~' + whenText(nowMs + mins * 60000, nowMs) + ' if started now' };
    }

    // ── builder rows ───────────────────────────────────────────────────────
    /** The name ChemStation gets (spec §7): a sample's Lab ID, "Blank", LEM's
        QC sample name ('' until LEM names one: a made-up name would never be
        judged), the GC's CAL name, a test's typed name. */
    function nameFor(row, ctx) {
        const c = ctx || {};
        if (row.kind === 'blank') return 'Blank';
        if (row.kind === 'qc') return c.qcName || '';
        if (row.kind === 'cal') return c.calName || 'CAL';
        return String(row.typed === null || row.typed === undefined ? '' : row.typed).trim();
    }

    /** Builder rows -> the draft's runs ({name, kind, vial}), as the routes take them. */
    function draftRuns(rows, ctx) {
        return (rows || []).map(r => ({ name: nameFor(r, ctx), kind: r.kind, vial: isVial(r.vial) ? r.vial : null }));
    }

    /** A saved draft's runs -> builder rows (only a pinned vial is typed). */
    function rowsFromRuns(runs) {
        return (Array.isArray(runs) ? runs : [])
            .filter(r => r && r.state !== 'removed')
            .slice().sort((a, b) => (a.position || 0) - (b.position || 0))
            .map(r => ({ typed: String(r.name || ''), kind: RUN_KINDS.includes(r.kind) ? r.kind : 'sample',
                         vial: r.vial_pinned && isVial(r.vial) ? r.vial : null }));
    }

    /** A new draft starts with a Blank and the QC sample (D9). */
    function startRows(ctx) {
        return [{ typed: 'Blank', kind: 'blank', vial: null },
                { typed: (ctx && ctx.qcName) || '', kind: 'qc', vial: null }];
    }

    /** POST /api/sequences/check's body. */
    function checkBody(iid, rows, method, ctx) {
        return { instrument_id: iid, runs: draftRuns(rows, ctx), method: method || null };
    }

    // ── the insert point: `at` = the index new rows go in at; null = the end ──
    function addRows(rows, add, at) {
        const n = rows.length;
        const pos = at === null || at === undefined || at >= n ? n : Math.max(0, at);
        const next = rows.slice(0, pos).concat(add, rows.slice(pos));
        return { rows: next, at: pos === n ? null : pos + add.length };
    }

    function removeRow(rows, index, at) {
        const next = rows.slice(0, index).concat(rows.slice(index + 1));
        let pos = at === undefined ? null : at;
        if (pos !== null && index < pos) pos -= 1;
        if (pos !== null && pos >= next.length) pos = null;
        return { rows: next, at: pos };
    }

    function moveRow(rows, from, to, at) {
        const pos0 = at === undefined ? null : at;
        if (from === to || from < 0 || to < 0 || from >= rows.length || to >= rows.length) {
            return { rows: rows.slice(), at: pos0 };
        }
        const next = rows.slice();
        const moved = next.splice(from, 1)[0];
        next.splice(to, 0, moved);
        let pos = pos0;
        if (pos !== null) {
            if (from < pos && to >= pos) pos -= 1;
            else if (from >= pos && to < pos) pos += 1;
        }
        return { rows: next, at: pos };
    }

    /** "+" on row `index`: new rows go right below it (null when that is the end). */
    function insertBelow(index, n) {
        return index + 1 >= n ? null : index + 1;
    }

    function markerText(at) {
        return at === null || at === undefined ? 'New Lab IDs go to the end of the run order.'
            : 'New Lab IDs go after row ' + at + '.';
    }

    /** A vial typed in a row: '' unpins it, a whole number from 1 pins it. */
    function parseVialInput(text, traySize) {
        const v = String(text === null || text === undefined ? '' : text).trim();
        if (!v) return { vial: null };
        if (/^\d+$/.test(v) && parseInt(v, 10) >= 1) return { vial: parseInt(v, 10) };
        return { error: 'A vial is a whole number from 1 to ' + (traySize || SETTINGS_DEFAULTS.tray_size) + '.' };
    }

    function _byRow(list) {
        const m = new Map();
        for (const n of Array.isArray(list) ? list : []) {
            if (n && Number.isInteger(n.row) && !m.has(n.row)) m.set(n.row, String(n.message || ''));
        }
        return m;
    }

    /** One {text, bad} per row: a vial problem, the server's error, the
        same Lab ID twice, the server's note (check: POST /api/sequences/check). */
    const NO_QC_NAME = 'LEM names no QC sample for this GC yet';

    function rowNotes(rows, assigned, settings, check, ctx) {
        const s = withDefaults(settings);
        const RESERVED_WORDS = { blank: 'the Blank vial: only a Blank can go there', qc: 'the QC vial: only the QC can go there',
                                 cal: 'the CAL vial: only the CAL can go there' };
        const owner = (v) => Object.keys(REUSABLE).find(k => s[REUSABLE[k]] === v) || 'qc';
        const errors = _byRow(check && check.errors);
        const notes = _byRow(check && check.notes);
        const key = (r) => String(r.typed || '').trim().toLowerCase();
        const seen = new Map();
        rows.forEach((r, i) => {
            if (r.kind !== 'sample' || !key(r)) return;
            if (!seen.has(key(r))) seen.set(key(r), []);
            seen.get(key(r)).push(i + 1);
        });
        return rows.map((r, i) => {
            const a = assigned[i] || {};
            if (a.problem === 'clash') return { text: 'vial ' + a.vial + ' is used twice', bad: true };
            if (a.problem === 'reserved') return { text: 'vial ' + a.vial + ' is ' + RESERVED_WORDS[owner(a.vial)], bad: true };
            if (a.problem === 'over-tray') return { text: 'no vial ' + a.vial + ' (tray has ' + s.tray_size + ')', bad: true };
            if (a.problem === 'no-vial') return { text: 'no free vial left on the tray', bad: true };
            if (r.kind === 'qc' && ctx && !nameFor(r, ctx)) return { text: NO_QC_NAME, bad: true };
            if (errors.has(i)) return { text: errors.get(i), bad: true };
            if (r.kind === 'sample' && key(r)) {
                const others = seen.get(key(r)).filter(n => n !== i + 1);
                if (others.length) return { text: 'also row ' + others.join(', '), bad: false };
            }
            if (notes.has(i)) return { text: notes.get(i), bad: false };
            return { text: '', bad: false };
        });
    }

    /** The builder's tray: one {vial, state, title} per vial 1..tray_size;
        state empty|loaded|blank|qc|cal|clash. */
    function builderTray(rows, assigned, settings, ctx) {
        const s = withDefaults(settings);
        const on = new Map();
        assigned.forEach((a, i) => {
            if (!a || a.vial === null) return;
            if (!on.has(a.vial)) on.set(a.vial, []);
            on.get(a.vial).push(i);
        });
        const out = [];
        for (let v = 1; v <= s.tray_size; v++) {
            const idx = on.get(v) || [];
            if (!idx.length) { out.push({ vial: v, state: 'empty', title: 'Vial ' + v + ': empty' }); continue; }
            const kind = rows[idx[0]].kind;
            const state = idx.some(i => assigned[i].problem === 'clash' || assigned[i].problem === 'reserved') ? 'clash'
                : (kind === 'blank' || kind === 'qc' || kind === 'cal') ? kind : 'loaded';
            out.push({ vial: v, state, title: 'Vial ' + v + ': ' + idx.map(i => nameFor(rows[i], ctx)).join(', ') });
        }
        return out;
    }

    /** "7 runs · 3 vials pinned by hand" (a Blank/QC/CAL typed on its own saved vial is not "by hand"). */
    function countText(rows, settings) {
        const s = withDefaults(settings);
        const pinned = rows.filter(r => isVial(r.vial) && !(reusableKey(r.kind) && s[reusableKey(r.kind)] === r.vial)).length;
        const runs = rows.length + ' run' + (rows.length === 1 ? '' : 's');
        if (!pinned) return runs + ' · vials follow the run order';
        return runs + ' · ' + pinned + ' vial' + (pinned === 1 ? '' : 's') + ' pinned by hand';
    }

    /** {ok, why}: the first thing that stops "Check & start", in the order a person fixes them. */
    function canStart(rows, assigned, method, check, ctx) {
        if (!rows.length) return { ok: false, why: 'Add at least one run.' };
        if (rows.length > MAX_RUNS) return { ok: false, why: 'A sequence holds at most ' + MAX_RUNS + ' runs.' };
        const blank = rows.findIndex(r => (r.kind === 'sample' || r.kind === 'test') && !String(r.typed || '').trim());
        if (blank >= 0) return { ok: false, why: 'Row ' + (blank + 1) + ' has no ' + (rows[blank].kind === 'test' ? 'name.' : 'Lab ID.') };
        if (assigned.some(a => a && a.problem)) return { ok: false, why: 'Fix the vials marked in red first.' };
        if (ctx && rows.some(r => r.kind === 'qc' && !nameFor(r, ctx))) {
            return { ok: false, why: NO_QC_NAME + ": choose its LEM machine on the instrument page, or set the machine's QC sample in LEM." };
        }
        if (!method) return { ok: false, why: 'Choose a method.' };
        const errs = check && Array.isArray(check.errors) ? check.errors : [];
        if (check && check.ok === false && errs.length) {
            const e = errs[0];
            return { ok: false, why: Number.isInteger(e.row) ? 'Row ' + (e.row + 1) + ': ' + e.message : String(e.message) };
        }
        return { ok: true, why: '' };
    }

    /** Natural ascending comparison for Lab IDs (low to high): numeric chunks
        compare as integers so 999 < 1000 and 26-99 < 26-100; text chunks compare
        case-insensitively with exact spelling as a deterministic tiebreak. */
    function compareLabId(a, b) {
        const sa = String(a || '');
        const sb = String(b || '');
        const pa = sa.split(/(\d+)/).filter(Boolean);
        const pb = sb.split(/(\d+)/).filter(Boolean);
        const len = Math.min(pa.length, pb.length);
        for (let i = 0; i < len; i++) {
            const da = /^\d+$/.test(pa[i]);
            const db = /^\d+$/.test(pb[i]);
            if (da !== db) return da ? -1 : 1;
            if (da) {
                const na = parseInt(pa[i], 10);
                const nb = parseInt(pb[i], 10);
                if (na !== nb) return na < nb ? -1 : 1;
            } else {
                const la = pa[i].toLowerCase();
                const lb = pb[i].toLowerCase();
                if (la !== lb) return la < lb ? -1 : 1;
            }
        }
        if (pa.length !== pb.length) return pa.length - pb.length;
        return sa === sb ? 0 : (sa < sb ? -1 : 1);
    }

    /** LabVision's samples for a day -> the drawer's items, always low to high; greyed (off) with why. */
    function labvisionItems(samples, rows) {
        const on = new Set((rows || []).filter(r => r.kind === 'sample').map(r => String(r.typed || '').trim().toLowerCase()));
        return (Array.isArray(samples) ? samples : [])
            .filter(s => s && typeof s.lab_id === 'string' && s.lab_id.trim())
            .map(s => {
                const id = s.lab_id.trim();
                const off = on.has(id.toLowerCase()) ? 'already on this rack' : (s.already_run ? String(s.already_run) : null);
                return { lab_id: id, customer: s.customer ? String(s.customer) : '', logged: hubClock(s.logged_at), off };
            })
            .sort((a, b) => compareLabId(a.lab_id, b.lab_id));
    }

    /** Insert a QC row ({name: qcName, kind: 'qc', vial: null}) after every `everyN`
        consecutive `sample` runs. Resets the sample counter whenever an existing `qc`
        row is encountered, never inserts duplicate back-to-back QCs, and inserts a
        trailing QC when the last streak reaches `everyN` (unless opts.trailing === false). */
    function insertQcEvery(rows, everyN, qcName, opts) {
        const list = Array.isArray(rows) ? rows : [];
        const n = typeof everyN === 'number'
            ? everyN
            : (typeof everyN === 'string' && /^\d+$/.test(everyN.trim()) ? parseInt(everyN.trim(), 10) : NaN);
        if (!Number.isInteger(n) || n < 1 || !list.length) return list.slice();
        const label = typeof qcName === 'string' && qcName.trim() ? qcName.trim() : 'QC';
        const trailing = !(opts && opts.trailing === false);
        const out = [];
        let samples = 0;
        for (let i = 0; i < list.length; i++) {
            const r = list[i];
            out.push(r);
            if (!r || typeof r !== 'object') continue;
            if (r.kind === 'qc') {
                samples = 0;
                continue;
            }
            if (r.kind === 'sample') {
                samples += 1;
                if (samples >= n) {
                    const next = i + 1 < list.length ? list[i + 1] : null;
                    if (next && next.kind === 'qc') continue;
                    const hasMoreSamples = list.slice(i + 1).some(x => x && x.kind === 'sample');
                    if (hasMoreSamples || trailing) {
                        out.push({ name: label, kind: 'qc', vial: null });
                        samples = 0;
                    }
                }
            }
        }
        return out;
    }

    const api = {
        RUN_KINDS, REUSABLE, MAX_RUNS, DEFAULT_CYCLE_MIN, SETTINGS_DEFAULTS,
        isVial, withDefaults, assignVials, vialForInsert, insertVials,
        splitPaste, expandSampleToken, expandSampleInput, rangePreviewText, parseCsv,
        clock12, hubClock, whenText, durationText, cycleOf, buildDuration,
        nameFor, draftRuns, rowsFromRuns, startRows, checkBody,
        addRows, removeRow, moveRow, insertBelow, markerText, parseVialInput,
        rowNotes, builderTray, countText, canStart, compareLabId, labvisionItems,
        insertQcEvery,
    };
    root.GCSequenceLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
