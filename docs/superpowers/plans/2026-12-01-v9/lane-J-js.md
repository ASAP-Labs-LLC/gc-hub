# Lane J: JS logic — v9.0.0 plan

Part of `../2026-12-01-v9-chemstation-bridge.md`; read its §0 rules and contracts first.

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development (recommended) or superpowers:executing-plans. Steps use checkbox (`- [ ]`) syntax. Work in your own worktree off `feat/chemstation-bridge` (superpowers:using-git-worktrees). TDD: every "Expected: FAIL" step is run.

**Goal:** three pure, DOM-free browser modules (window globals + `module.exports`, the `static/js/ladder.js` style) that lane U's pages call: `sequence_logic.js` (the builder's rules, mirroring `sequence_rules.py` §3.3), `run_view.js` (the run page's view model: vial states, timeline, ETA text, gate wording, run rows, the QC-only card) and `run_setup_logic.js` (the run setup checklist wording). Node-tested by `node tests/js/run.js`.

**Load order in a page** (each module finds the ones before it on `window`, or `require`s them in node): `ui_logic.js` (layout) → `sequence_logic.js` → `run_setup_logic.js` → `run_view.js`.

## Contract notes

1. **The shared case file comes from lane P.** `tests/fixtures/chemstation/assign_vials_cases.json` (`[{"name","settings","rows","expect"}]`, `expect` = the exact list `assign_vials` returns: `[{"vial","pinned","problem"}]`) is written by lane P. `tests/js/sequence_logic.test.js` fails loudly ("merge lane P first") when it is missing; it never skips. If lane P's `expect` uses another shape, adapt only `caseExpect()` in that test. The JS also has its own inline cases, so Task J1's inline part is red/green without the file; Task J1 Step 5 needs lane P's file merged into this branch (`git merge feat/chemstation-bridge` after P lands).
2. **`assign_vials` details the master leaves open**, as lane P settled them (its contract note 9 and the case file): a row is *typed* when its `vial` is not null; a typed vial that is not a whole number from 1 to `tray_size` (0, `"5"`, `true`, 101) is kept as typed, pinned, `over-tray`; a reusable kind's saved vial outside the tray is `over-tray`; `over-tray` wins over `clash` (only rows with no problem can clash); `vialForInsert` throws on a typed vial that is not a whole number (Python's `ValueError`, the route's 400) and answers `over-tray` below 1. `settings` missing a key takes `cs_settings.DEFAULTS` (`tray_size` 100, `blank_vial` 1, `qc_vial` 2, `cal_vial` 100). The case file wins over this note if they ever differ.
3. **`parseCsv` is not pinned by a shared case file** (only `assign_vials` is). The JS rules, written out in Task J2: RFC 4180 quotes (`""` escapes, line breaks inside quotes), a UTF-8 BOM dropped, blank records skipped, header recognised by a cell in `lab id, labid, lab_id, sample id, sample` (case-insensitive, trimmed), optional `vial` and `kind` columns; a line with no Lab ID, a vial that is not a whole number ≥ 1, or an unknown kind is an error naming the line (the row is dropped for no Lab ID; the bad cell becomes `null` otherwise); more than 200 rows adds an error. The server re-checks everything at check and start (`check_runs`), so a difference between the two parsers can only refuse a draft, never start a wrong run. The integration critic compares `parse_csv` and `parseCsv` on lane P's and this lane's CSV cases.
4. **View shapes (master §6 names the functions, not the fields).** The JSON is read in exactly four adapter functions, the only code that names raw API fields: `GCRunView.fromSequenceView` (`GET /api/sequences/<id>`), `fromQcView` (`GET /api/instruments/<iid>/qc`), `fromChemstation` (`GET /api/instruments/<iid>/chemstation`) and `GCRunSetupLogic.fromChecklist` (`GET /api/instruments/<iid>/run-setup`). They follow lane H's "Answers lane H serves" list (`lane-H-hub.md`, end of its contract notes): the sequence view's `rack`, `agent_live`, `sequence.instrument_name` and `lease`; the QC view's `failed`, `verdicts`, `samples_before_fail`, `batch`, `cal_runs`, `calibration` (lane H's H20 was not written when this plan was, so `fromQcView` also takes `trigger`, `samples_before`, `qc_name`, `last_pass_at` and a batch given as a bare list, and derives the QC's name and the last passing QC from `verdicts`); the chemstation answer's `block, age_s, live, state, since, time_in_state_s` (no settings: those come from the run-setup answer's `settings`, so `gcStateText` takes them as an argument); the run-setup answer's `trial` (null or `{until, by}`), `trial_allowed`, `control_enabled`, `settings`. Lane U pins every field against the booted hub (its Task U1); a name that still differs is fixed in these four functions and their tests, nothing else.
5. **Server notes and errors from `POST /api/sequences/check`** carry `row` as the 0-based index into the `runs` list sent (`check_runs` enumerates the list it is given). `rowNotes` reads them that way.
6. **Times.** UTC ISO stamps (`started_at`, `finish_at`, …) are shown in the browser's local time as `h:mm am/pm` (`clock12`). Injection times (naive hub-local `YYYY-MM-DD HH:MM:SS` or `…THH:MM:SS`) are shown from their own digits (`hubClock`), never through `Date`, so a browser in another time zone shows the hub's clock. `fromSequenceView` keeps `skewMs` (the view's optional `now` minus the browser's clock when it was read) so a page can count ETA and "N min left" on the hub's clock; absent `now` means 0.
7. **Cycle minutes.** `plannedStarts`/`runStatus` need the per-run cycle; lane H's view carries `eta.estimate`'s dict (`finish_at, minutes_left, on_hold, hold_reason, was_due_at`), not the cycle, so `cycleFromEta` reads it back exactly: `minutes_left` = the run in flight's time left + one cycle per waiting run (spec §13), solved for the cycle; an `eta.cycle_minutes` wins when present; on hold or none → `eta.DEFAULT_CYCLE_MIN` (20). The top bar's finish time is always the server's `eta.finish_at`. `skewMs` stays 0 unless a view carries `now`.
8. **"Ran before a failed QC" on the tray** is derived from the sequence's own runs by position (an ended `sample`/`test` run after the last passing QC and before a failed one). The QC card's list of samples before the fail is the server's (`samples_before`, spec §9's wider rule across sequences).

9. **Spec rev 3, D17 (the lease; coordinator's change of 2026-12-01).** When the hub can't be reached, the GC runs on up to and including the next QC from a lease the last `go` gave it. This lane reads two new fields: a run's `offline` (1 when it ran while the hub was unreachable: the run list and the timeline block say "ran while the hub was unreachable") and the sequence view's `lease` (`{through_run_id, through_vial, run_ids, expires_at}` or null; `leaseText` → "GC-2 can't reach the hub. It may run on its own up to vial 14 (AF26), then waits."; every run in `run_ids` gets "may run on its own", and its Remove/Move are disabled with the reason). The run-edit refusal reason `leased` reads "The GC may already be running this; wait until it checks in." (`refusalText`). Lane H confirms: the view's `lease` is non-null only while the GC PC is silent and the lease is unexpired, so the page shows the lease banner exactly when it is present.

10. **ChemStation's own name for the GC (coordinator's patch).** A new setting `cs_settings.cs_inst_name` holds ChemStation's `_InstName$`; the hub sends it (or the display name when unset) as a go's `instrument_name`, and the agent refuses vials when it differs from what ChemStation reports. Run setup item 2 may carry `action: "use-cs-name"` when the names differ: `GCRunSetupLogic.csNameView` words the "Use '<name>'" button and why, and `CS_NAME_LABEL` labels item 4's new field. `fromChecklist` keeps each item's `action`.

## Files

- Create: `static/js/sequence_logic.js` (`window.GCSequenceLogic`)
- Create: `static/js/run_setup_logic.js` (`window.GCRunSetupLogic`)
- Create: `static/js/run_view.js` (`window.GCRunView`)
- Test (create): `tests/js/sequence_logic.test.js`, `tests/js/run_setup_logic.test.js`, `tests/js/run_view.test.js`
- Modify: `tests/js/run.js` (the three tests added to its explicit list)
- Read only: `tests/fixtures/chemstation/assign_vials_cases.json` (lane P)

---

### Task J1: `sequence_logic.js`: vials (`assignVials`, `vialForInsert`, `insertVials`)

**Files:** Create `static/js/sequence_logic.js`, `tests/js/sequence_logic.test.js`; Modify `tests/js/run.js`.

- [ ] **Step 1: Write the failing test.** Create `tests/js/sequence_logic.test.js`:

```js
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
```

- [ ] **Step 2: Add it to the runner.** In `tests/js/run.js`, append `'./sequence_logic.test.js'` to the end of the `tests` array (after `'./learn_logic.test.js'`):

```js
const tests = ['./report_payload.test.js', './flagrules.test.js', './restart.test.js', './qbench_api.test.js', './samples.test.js', './instruments.test.js', './instrument_filter.test.js', './comments.test.js', './ladder.test.js', './diagnostics.test.js', './lem_machines.test.js', './session.test.js', './hub_admin.test.js', './report_zip.test.js', './distill_view.test.js', './live.test.js', './live_poller.test.js', './deeplink.test.js', './ui_logic.test.js', './live_adapter.test.js', './purge.test.js', './live_tasks.test.js', './sample_order.test.js', './running_now.test.js', './admin_unlock.test.js', './hub_admin_view.test.js', './admin_page.test.js', './calibration.test.js', './backfill.test.js', './samples_router.test.js', './samples_logic.test.js', './samples_curve.test.js', './compare_logic.test.js', './report_queue.test.js', './results_logic.test.js', './settings_logic.test.js', './notifications_panel.test.js', './learn_logic.test.js', './sequence_logic.test.js'];
```

- [ ] **Step 3: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./sequence_logic.test.js` with `Cannot find module '../../static/js/sequence_logic.js'`; every other file PASS; exit code 1.

- [ ] **Step 4: Write the module's vial part.** Create `static/js/sequence_logic.js` (Task J3 and J4 add to it; this is its first complete form):

```js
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

    const api = {
        RUN_KINDS, REUSABLE, MAX_RUNS, DEFAULT_CYCLE_MIN, SETTINGS_DEFAULTS,
        isVial, withDefaults, assignVials, vialForInsert, insertVials,
    };
    root.GCSequenceLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 5: Run it.**

Run: `node tests/js/run.js`
Expected, without lane P's case file on the branch: every inline assertion passes and the file then FAILs with `assign_vials_cases.json is missing: merge lane P first`. Merge lane P (`git merge feat/chemstation-bridge` once P is merged there), run again. Expected: `PASS ./sequence_logic.test.js`, exit 0. If a case fails, read its `name`: the JS changes, never the case file (Python and JS are both held to it; a case you believe wrong goes back to lane P's builder).

- [ ] **Step 6: Commit.**

```bash
git add static/js/sequence_logic.js tests/js/sequence_logic.test.js tests/js/run.js
git commit -m "v9 J: sequence_logic vial rules (assignVials, vialForInsert, insertVials)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J2: `sequence_logic.js`: paste splitting and CSV (`splitPaste`, `parseCsv`)

**Files:** Modify `static/js/sequence_logic.js`, `tests/js/sequence_logic.test.js`.

- [ ] **Step 1: Write the failing test.** In `tests/js/sequence_logic.test.js`, insert this block right before the line `    // ── the shared case file (lane P): Python and JS agree on every case ──`:

```js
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

```

- [ ] **Step 2: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./sequence_logic.test.js` with `SL.splitPaste is not a function`.

- [ ] **Step 3: Implement.** In `static/js/sequence_logic.js`, add these constants right after the line `const SETTINGS_DEFAULTS = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };`:

```js
    const HEADER_NAMES = ['lab id', 'labid', 'lab_id', 'sample id', 'sample'];
```

then add these functions right before the line `    const api = {`:

```js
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

```

and replace the `const api = {…};` block with:

```js
    const api = {
        RUN_KINDS, REUSABLE, MAX_RUNS, DEFAULT_CYCLE_MIN, SETTINGS_DEFAULTS,
        isVial, withDefaults, assignVials, vialForInsert, insertVials,
        splitPaste, parseCsv,
    };
```

- [ ] **Step 4: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./sequence_logic.test.js`; exit 0.

- [ ] **Step 5: Commit.**

```bash
git add static/js/sequence_logic.js tests/js/sequence_logic.test.js
git commit -m "v9 J: sequence_logic paste splitting and CSV (RFC 4180, header, vial, kind)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J3: `sequence_logic.js`: the builder model (rows, insert point, notes, tray, duration)

**Files:** Modify `static/js/sequence_logic.js`, `tests/js/sequence_logic.test.js`.

- [ ] **Step 1: Write the failing test.** In `tests/js/sequence_logic.test.js`, insert this block right before the line `    // ── the shared case file (lane P): Python and JS agree on every case ──`:

```js
    // ── clocks: local h:mm am/pm; injection times from their own digits ────
    const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime();     // Dec d 2026, this machine's zone
    t.eq(SL.clock12(at(1, 0, 5)), '12:05 am');
    t.eq(SL.clock12(at(1, 12, 0)), '12:00 pm');
    t.eq(SL.clock12(at(1, 13, 38)), '1:38 pm');
    t.eq(SL.clock12(at(1, 11, 34)), '11:34 am');
    t.eq(SL.clock12(NaN), '');
    t.eq(SL.hubClock('2026-12-01 13:05:00'), '1:05 pm');
    t.eq(SL.hubClock('2026-12-01T10:41:00'), '10:41 am');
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
    t.eq(SL.nameFor({ typed: 'x', kind: 'qc' }, {}), 'QC');
    t.eq(SL.nameFor({ typed: 'x', kind: 'cal' }, ctx), 'D2887 Cal Std');
    t.eq(SL.nameFor({ typed: 'x', kind: 'cal' }), 'CAL');
    t.eq(SL.nameFor({ typed: 'Leak check', kind: 'test' }, ctx), 'Leak check');
    t.eq(SL.draftRuns([{ typed: ' 26-1 ', kind: 'sample', vial: null }, { typed: 'x', kind: 'blank', vial: 1 }], ctx),
        [{ name: '26-1', kind: 'sample', vial: null }, { name: 'Blank', kind: 'blank', vial: 1 }]);
    t.eq(SL.startRows(ctx), [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: 'AF26', kind: 'qc', vial: null }]);
    t.eq(SL.startRows({}), [{ typed: 'Blank', kind: 'blank', vial: null }, { typed: 'QC', kind: 'qc', vial: null }]);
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

    // ── LabVision by date: greyed with why (on this rack: here; already run: the hub's words) ──
    t.eq(SL.labvisionItems([
        { lab_id: '26-1189', customer: 'Coastal', logged_at: '2026-12-01 08:12:00' },
        { lab_id: '26-1186', customer: 'North', logged_at: '2026-12-01T10:05:00' },
        { lab_id: '26-1180', customer: 'Harbor', logged_at: '2026-12-01 07:55:00', already_run: 'run on GC-1 today 10:14' },
        { lab_id: '' }, null], [{ typed: '26-1186', kind: 'sample', vial: null }]), [
        { lab_id: '26-1189', customer: 'Coastal', logged: '8:12 am', off: null },
        { lab_id: '26-1186', customer: 'North', logged: '10:05 am', off: 'already on this rack' },
        { lab_id: '26-1180', customer: 'Harbor', logged: '7:55 am', off: 'run on GC-1 today 10:14' }]);

```

- [ ] **Step 2: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./sequence_logic.test.js` with `SL.clock12 is not a function`.

- [ ] **Step 3: Implement.** In `static/js/sequence_logic.js`, add these functions right before the line `    const api = {`:

```js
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
        const m = /^\d{4}-\d{2}-\d{2}[ T](\d{2}):(\d{2})/.exec(String(text === null || text === undefined ? '' : text));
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
        QC sample name, the GC's CAL name, a test's typed name. */
    function nameFor(row, ctx) {
        const c = ctx || {};
        if (row.kind === 'blank') return 'Blank';
        if (row.kind === 'qc') return c.qcName || 'QC';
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
                { typed: (ctx && ctx.qcName) || 'QC', kind: 'qc', vial: null }];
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
    function rowNotes(rows, assigned, settings, check) {
        const s = withDefaults(settings);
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
            if (a.problem === 'over-tray') return { text: 'no vial ' + a.vial + ' (tray has ' + s.tray_size + ')', bad: true };
            if (a.problem === 'no-vial') return { text: 'no free vial left on the tray', bad: true };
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
            const state = idx.some(i => assigned[i].problem === 'clash') ? 'clash'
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
    function canStart(rows, assigned, method, check) {
        if (!rows.length) return { ok: false, why: 'Add at least one run.' };
        if (rows.length > MAX_RUNS) return { ok: false, why: 'A sequence holds at most ' + MAX_RUNS + ' runs.' };
        const blank = rows.findIndex(r => (r.kind === 'sample' || r.kind === 'test') && !String(r.typed || '').trim());
        if (blank >= 0) return { ok: false, why: 'Row ' + (blank + 1) + ' has no ' + (rows[blank].kind === 'test' ? 'name.' : 'Lab ID.') };
        if (assigned.some(a => a && a.problem)) return { ok: false, why: 'Fix the vials marked in red first.' };
        if (!method) return { ok: false, why: 'Choose a method.' };
        const errs = check && Array.isArray(check.errors) ? check.errors : [];
        if (check && check.ok === false && errs.length) {
            const e = errs[0];
            return { ok: false, why: Number.isInteger(e.row) ? 'Row ' + (e.row + 1) + ': ' + e.message : String(e.message) };
        }
        return { ok: true, why: '' };
    }

    /** LabVision's samples for a day -> the drawer's items; greyed (off) with why. */
    function labvisionItems(samples, rows) {
        const on = new Set((rows || []).filter(r => r.kind === 'sample').map(r => String(r.typed || '').trim().toLowerCase()));
        return (Array.isArray(samples) ? samples : [])
            .filter(s => s && typeof s.lab_id === 'string' && s.lab_id.trim())
            .map(s => {
                const id = s.lab_id.trim();
                const off = on.has(id.toLowerCase()) ? 'already on this rack' : (s.already_run ? String(s.already_run) : null);
                return { lab_id: id, customer: s.customer ? String(s.customer) : '', logged: hubClock(s.logged_at), off };
            });
    }

```

and replace the `const api = {…};` block with:

```js
    const api = {
        RUN_KINDS, REUSABLE, MAX_RUNS, DEFAULT_CYCLE_MIN, SETTINGS_DEFAULTS,
        isVial, withDefaults, assignVials, vialForInsert, insertVials,
        splitPaste, parseCsv,
        clock12, hubClock, whenText, durationText, cycleOf, buildDuration,
        nameFor, draftRuns, rowsFromRuns, startRows, checkBody,
        addRows, removeRow, moveRow, insertBelow, markerText, parseVialInput,
        rowNotes, builderTray, countText, canStart, labvisionItems,
    };
```

- [ ] **Step 4: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./sequence_logic.test.js`; exit 0. Run it once more with another zone to prove the clocks are local and the injection times are not: `TZ=Pacific/Auckland node tests/js/run.js` → the same PASS.

- [ ] **Step 5: Commit.**

```bash
git add static/js/sequence_logic.js tests/js/sequence_logic.test.js
git commit -m "v9 J: sequence_logic builder model (insert point, notes, tray, duration, LabVision)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J4: `run_setup_logic.js`: the run setup checklist's wording

**Files:** Create `static/js/run_setup_logic.js`, `tests/js/run_setup_logic.test.js`; Modify `tests/js/run.js`.

- [ ] **Step 1: Write the failing test.** Create `tests/js/run_setup_logic.test.js`:

```js
// run_setup_logic.js (v9.0.0 lane J): the run setup page's wording (spec §14):
// "6 of 10 done · next: …", each item's state and who, the trial's countdown,
// the remote-control switch, the trial's tries and the QC pairing rows.
const RS = require('../../static/js/run_setup_logic.js');
const U = require('../../static/js/ui_logic.js');

const at = (d, h, m) => new Date(2026, 11, d, h, m).getTime();
const iso = (ms) => new Date(ms).toISOString();

function item(n, done, extra) {
    return Object.assign({ item: n, title: RS.TITLES[n], done, detail: 'd' + n, who: 'admin', blocked_by: null, action: null }, extra || {});
}
const NOW = at(1, 14, 28);
const BODY = {
    items: [item(1, true, { who: 'admin here', done_by: 'Ryan C (10.0.0.5)', done_at: iso(at(1, 14, 10)) }),
            item(2, true, { who: 'automatic' }), item(3, true, { who: 'automatic' }), item(4, true),
            item(5, true, { who: 'automatic' }), item(6, true), item(7, false), item(8, false, { who: 'the person at the PC' }),
            item(9, false, { blocked_by: 8 }), item(10, false, { blocked_by: 9 })],
    done: 6, total: 10,
    trial: { open: false, until: null, by: null, tries: {} },
};

module.exports = (t) => {
    // ── titles and small words ────────────────────────────────────────────
    t.eq(RS.TITLES[7], 'Watch a week of runs');
    t.eq(RS.itemTitle(5), 'QC check matches LEM');
    t.eq(RS.itemTitle(42), 'Item 42');
    t.eq(RS.CONTROL_ITEMS, [1, 2, 3, 5, 8]);
    t.eq(RS.listText([7]), '7');
    t.eq(RS.listText([7, 8]), '7 and 8');
    t.eq(RS.listText([7, 8, 9]), '7, 8 and 9');
    t.eq(RS.listText(['90%', 'FBP']), '90% and FBP');
    t.eq(RS.listText([]), '');
    t.eq(RS.lowerFirst('Watch a week of runs'), 'watch a week of runs');
    t.eq(RS.lowerFirst('QC check matches LEM'), 'QC check matches LEM');
    t.eq(RS.lowerFirst('Alerts'), 'alerts');
    // a typed confirm: the GC's display name, trimmed, any case (the routes' rule)
    t.eq(RS.typedMatches('  gc-2 ', 'GC-2'), true);
    t.eq(RS.typedMatches('GC 2', 'GC-2'), false);
    t.eq(RS.typedMatches('', 'GC-2'), false);
    t.eq(RS.typedMatches('x', ''), false);

    // ── the checklist answer -> the page's model ──────────────────────────
    const cl = RS.fromChecklist(BODY, NOW);
    t.eq(cl.items.map(i => i.item), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
    t.eq([cl.done, cl.total], [6, 10]);
    t.eq(cl.trial, { open: false, until: null, by: null, tries: {} });
    t.eq(cl.items[0].done_by, 'Ryan C (10.0.0.5)');
    t.eq([cl.trialAllowed, cl.controlEnabled, cl.settings], [false, false, null]);
    t.eq(cl.items[1].action, null);
    // item 2's "Use '<name>'": ChemStation's own name for the GC differs from the one the hub sends
    const it2 = Object.assign(item(2, false), { action: 'use-cs-name' });
    t.eq(RS.fromChecklist({ items: [it2] }, NOW).items[0].action, 'use-cs-name');
    t.eq(RS.CS_NAME_LABEL, "ChemStation's name for this GC");
    t.eq(RS.csNameView(it2, { inst_name: ' GC 2 ' }, { cs_inst_name: null }, 'GC-2'), { name: 'GC 2', label: "Use 'GC 2'",
        text: "ChemStation calls this GC 'GC 2'; the hub sends 'GC-2', so the GC PC would refuse every vial. " +
              "Use ChemStation's name here, or rename the instrument in ChemStation." });
    t.eq(RS.csNameView(it2, { inst_name: 'GC 2' }, { cs_inst_name: 'GC2' }, 'GC-2').text.startsWith("ChemStation calls this GC 'GC 2'; the hub sends 'GC2',"), true);
    t.eq(RS.csNameView(Object.assign({}, it2, { action: null }), { inst_name: 'GC 2' }, {}, 'GC-2'), null);
    t.eq(RS.csNameView(it2, null, {}, 'GC-2'), null);
    t.eq(RS.csNameView(it2, { inst_name: '' }, {}, 'GC-2'), null);
    // lane H's answer: trial null or {until, by}; trial_allowed, control_enabled and the cs_settings
    const withS = RS.fromChecklist({ items: [], trial: null, trial_allowed: true, control_enabled: true,
                                     settings: { tray_size: 100 } }, NOW);
    t.eq([withS.trialAllowed, withS.controlEnabled, withS.settings, withS.trial.open], [true, true, { tray_size: 100 }, false]);
    // a title the server left out comes from TITLES; junk items are dropped; order by number
    const odd = RS.fromChecklist({ items: [{ item: 2, done: 'yes' }, null, { item: 1, title: 'Bridge on', done: true }] }, NOW);
    t.eq(odd.items.map(i => [i.item, i.title, i.done]), [[1, 'Bridge on', true], [2, 'ChemStation found', false]]);
    t.eq([odd.done, odd.total], [1, 10]);
    // a trial with an end time in the future is open even if `open` is absent
    const until = iso(at(1, 15, 10));
    t.eq(RS.fromChecklist({ items: [], trial: { until, by: 'Ryan C (10.0.0.5)' } }, NOW).trial.open, true);
    t.eq(RS.fromChecklist({ items: [], trial: { until: iso(at(1, 13, 0)) } }, NOW).trial.open, false);
    t.eq(RS.fromChecklist({ items: [], trial: { open: false, until } }, NOW).trial.open, false);

    // ── "6 of 10 done · next: watch a week of runs"; "Run setup · 6 of 10" ──
    t.eq(RS.summaryText(cl), '6 of 10 done · next: watch a week of runs');
    t.eq(RS.navText(cl), 'Run setup · 6 of 10');
    const all = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, true)), done: 10, total: 10 }, NOW);
    t.eq(RS.summaryText(all), '10 of 10 done · remote control is on');
    t.eq(RS.navText(null), 'Run setup');

    // ── each item's glyph: done, the current one, blocked, waiting ────────
    t.eq(RS.itemStates(cl.items), { 1: 'done', 2: 'done', 3: 'done', 4: 'done', 5: 'done', 6: 'done',
                                    7: 'current', 8: 'waiting', 9: 'blocked', 10: 'blocked' });

    // ── who: a tick's name and time, "checked … ago" for derived items, else who does it ──
    t.eq(RS.whoText(cl.items[0], NOW, NOW), 'ticked by Ryan C · ' + U.clockTime(iso(at(1, 14, 10)), NOW));
    t.eq(RS.whoText(cl.items[1], NOW, NOW - 4000), 'checked just now');
    t.eq(RS.whoText(cl.items[1], NOW, NOW - 64000), 'checked 1 min ago');
    t.eq(RS.whoText(cl.items[7], NOW, NOW), 'the person at the PC');

    // ── the trial: needs 1–8; open shows its countdown ────────────────────
    t.eq(RS.trialView(cl, NOW), { open: false, canStart: false, text: 'No trial running.', why: 'needs 7 and 8' });
    const ready = RS.fromChecklist(Object.assign({}, BODY, { items: BODY.items.map(i => (i.item <= 8 ? item(i.item, true) : i)) }), NOW);
    t.eq(RS.trialView(ready, NOW), { open: false, canStart: true, text: 'No trial running.', why: '' });
    const open = RS.fromChecklist(Object.assign({}, BODY, { trial: { open: true, until, by: 'Ryan C (10.0.0.5)', tries: {} } }), NOW);
    t.eq(RS.trialView(open, NOW), { open: true, canStart: false,
        text: 'Trial open · 42 min left (ends 3:10 pm) · started by Ryan C', why: '' });
    t.eq(RS.trialCountdown(iso(NOW + 30000), NOW), 'under a minute left');
    t.eq(RS.trialCountdown(iso(NOW - 1000), NOW), 'ended');
    t.eq(RS.trialCountdown(null, NOW), 'no end time');

    // ── item 10, the switch: locked until 1–9 are done ────────────────────
    t.eq(RS.controlView(cl, false), { on: false, canChange: false, text: 'Off · locked until 7, 8 and 9 are done' });
    const nine = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i < 9)), done: 9, total: 10 }, NOW);
    t.eq(RS.controlView(nine, false), { on: false, canChange: true, text: 'Off · ready to turn on' });
    t.eq(RS.controlView(nine, true), { on: true, canChange: true, text: 'On · turning it off stops control at once' });
    const eight = RS.fromChecklist({ items: Array.from({ length: 10 }, (_, i) => item(i + 1, i !== 8)), done: 9, total: 10 }, NOW);
    t.eq(RS.controlView(eight, false).text, 'Off · locked until 9 is done');

    // ── item 9: each control's last try ───────────────────────────────────
    const tries = { 'load-method': { state: 'done', at: iso(at(1, 14, 5)) },
                    abort: { state: 'refused', at: iso(at(1, 14, 7)), error: 'not confirmed on this ChemStation yet (phase 0)' } };
    t.eq(RS.tryRows({ tries }, NOW), [
        { op: 'load-method', label: 'Load a method', text: 'worked · ' + U.clockTime(iso(at(1, 14, 5)), NOW) },
        { op: 'run-vial', label: 'Run one vial', text: 'not tried yet' },
        { op: 'pause', label: 'Pause before the next', text: 'not tried yet' },
        { op: 'abort', label: 'Abort', text: 'refused · ' + U.clockTime(iso(at(1, 14, 7)), NOW) +
            ': not confirmed on this ChemStation yet (phase 0)' }]);

    // ── item 5: LEM's reading against the hub's, per target test ──────────
    t.eq(RS.pairingRows([
        { test: 'IBP', column: '2887 IBP', lem_value: 155.22, hub_raw: 155.22, hub_corrected: 156.1, state: 'matches', form: 'raw', matching_column: null },
        { test: '90% Recovery', column: '2887 T90', lem_value: 335.62, hub_raw: 334.0, hub_corrected: 335.62, state: 'matches', form: 'corrected', matching_column: null },
        { test: 'FBP', column: '2887 T95', lem_value: 364.82, hub_raw: 350.1, hub_corrected: 351.0, state: 'differs', form: null, matching_column: '2887 FBP' },
        { test: '50% Recovery', column: '2887 T50', lem_value: 251.76, hub_raw: null, hub_corrected: null, state: 'unknown', form: null, matching_column: null }]), [
        { test: 'IBP', column: '2887 IBP', lem: '155.22', hub: '155.22', state: 'matches', text: 'matches (as read)' },
        { test: '90% Recovery', column: '2887 T90', lem: '335.62', hub: '335.62', state: 'matches', text: 'matches (with correction)' },
        { test: 'FBP', column: '2887 T95', lem: '364.82', hub: '350.10', state: 'differs', text: 'differs · 2887 FBP matches' },
        { test: '50% Recovery', column: '2887 T50', lem: '251.76', hub: '—', state: 'unknown', text: 'no run in the hub yet' }]);
    t.eq(RS.pairingRows(null), []);
};
```

- [ ] **Step 2: Add it to the runner.** In `tests/js/run.js`, append `'./run_setup_logic.test.js'` to the end of the `tests` array (after `'./sequence_logic.test.js'`).

- [ ] **Step 3: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./run_setup_logic.test.js` with `Cannot find module '../../static/js/run_setup_logic.js'`.

- [ ] **Step 4: Implement.** Create `static/js/run_setup_logic.js`:

```js
/* run_setup_logic.js (v9.0.0 lane J): the run setup page's wording (spec
   §14): the ten items' titles, "6 of 10 done · next: …", each item's glyph
   and who, the supervised trial's countdown, the remote-control switch,
   each control's last try and the QC pairing rows. The server derives every
   item (run_setup_rules.items); this only words it.

   No DOM: window.GCRunSetupLogic, module.exports for node
   (tests/js/run_setup_logic.test.js). Needs GCSequenceLogic (clock12) and
   GCUi (actorName, clockTime, relTime) loaded first. */
(function (root) {
    'use strict';
    const SL = root.GCSequenceLogic || (typeof require !== 'undefined' ? require('./sequence_logic.js') : null);
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const TITLES = {
        1: 'Bridge on', 2: 'ChemStation found', 3: 'Status reads right', 4: 'Tray and vials',
        5: 'QC check matches LEM', 6: 'Alerts', 7: 'Watch a week of runs', 8: 'Allowed at the PC',
        9: 'Try each control once, with someone at the PC', 10: 'Remote control on',
    };
    const CONTROL_ITEMS = [1, 2, 3, 5, 8];           // run_setup_rules.CONTROL_ITEMS
    const TRIAL_NEEDS = [1, 2, 3, 4, 5, 6, 7, 8];
    const SWITCH_NEEDS = [1, 2, 3, 4, 5, 6, 7, 8, 9];
    const TRY_OPS = [['load-method', 'Load a method'], ['run-vial', 'Run one vial'],
                     ['pause', 'Pause before the next'], ['abort', 'Abort']];

    function itemTitle(n) { return TITLES[n] || ('Item ' + n); }

    /** "7", "7 and 8", "7, 8 and 9" (numbers or words). */
    function listText(list) {
        const a = (list || []).map(String);
        if (!a.length) return '';
        if (a.length === 1) return a[0];
        return a.slice(0, -1).join(', ') + ' and ' + a[a.length - 1];
    }

    /** "Watch a week …" -> "watch a week …"; an acronym ("QC check …") stays. */
    function lowerFirst(title) {
        const s = String(title || '');
        if (s.length > 1 && s[1] !== s[1].toUpperCase()) return s[0].toLowerCase() + s.slice(1);
        return s;
    }

    /** A typed confirm against the GC's display name (trimmed, any case). */
    function typedMatches(typed, name) {
        const a = String(typed || '').trim().toLowerCase();
        const b = String(name || '').trim().toLowerCase();
        return !!a && !!b && a === b;
    }

    const str = (v) => (typeof v === 'string' && v ? v : null);

    /** GET /api/instruments/<iid>/run-setup -> {items, done, total, trial}.
        Reads (lane H run_setup.checklist): items[].{item, title, done, detail, who,
        blocked_by, action (e.g. "use-cs-name" on item 2), done_by?, done_at?}, done, total, trial (null, or {until, by,
        open?, tries?}), trial_allowed, control_enabled, settings (cs_settings). */
    function fromChecklist(body, nowMs) {
        const b = body && typeof body === 'object' ? body : {};
        const items = (Array.isArray(b.items) ? b.items : [])
            .filter(i => i && Number.isInteger(i.item))
            .map(i => ({
                item: i.item, title: str(i.title) || itemTitle(i.item), done: i.done === true,
                detail: typeof i.detail === 'string' ? i.detail : '', who: typeof i.who === 'string' ? i.who : '',
                blocked_by: Number.isInteger(i.blocked_by) ? i.blocked_by : null, action: str(i.action),
                done_by: str(i.done_by), done_at: str(i.done_at),
            }))
            .sort((x, y) => x.item - y.item);
        const t = b.trial && typeof b.trial === 'object' ? b.trial : {};
        const until = str(t.until);
        const end = until ? Date.parse(until) : NaN;
        const open = t.open === true || (t.open === undefined && Number.isFinite(end) && end > nowMs);
        return {
            items,
            done: Number.isInteger(b.done) ? b.done : items.filter(i => i.done).length,
            total: Number.isInteger(b.total) ? b.total : 10,
            trial: { open, until, by: str(t.by), tries: t.tries && typeof t.tries === 'object' ? t.tries : {} },
            trialAllowed: b.trial_allowed === true,
            controlEnabled: b.control_enabled === true,
            settings: b.settings && typeof b.settings === 'object' && !Array.isArray(b.settings) ? b.settings : null,
        };
    }

    function _find(items, n) { return (items || []).find(i => i.item === n) || null; }
    function _missing(items, needs) { return needs.filter(n => !(_find(items, n) || {}).done); }

    function summaryText(cl) {
        const next = cl.items.find(i => !i.done);
        return cl.done + ' of ' + cl.total + ' done' + (next ? ' · next: ' + lowerFirst(next.title) : ' · remote control is on');
    }

    /** The instrument page's link: "Run setup · 6 of 10". */
    function navText(cl) {
        return cl ? 'Run setup · ' + cl.done + ' of ' + cl.total : 'Run setup';
    }

    /** {item: done|current|blocked|waiting}: current = the first item neither done nor blocked. */
    function itemStates(items) {
        const out = {};
        let current = false;
        for (const i of items) {
            if (i.done) out[i.item] = 'done';
            else if (i.blocked_by !== null) out[i.item] = 'blocked';
            else if (!current) { out[i.item] = 'current'; current = true; }
            else out[i.item] = 'waiting';
        }
        return out;
    }

    /** The right-hand column: a tick's name and time, "checked … ago" for a
        derived item (checkedAtMs = when the page read it), else who does it. */
    function whoText(item, nowMs, checkedAtMs) {
        if (item.done && item.done_by) {
            const when = item.done_at ? U.clockTime(item.done_at, nowMs) : '';
            return 'ticked by ' + U.actorName(item.done_by) + (when ? ' · ' + when : '');
        }
        if (item.who === 'automatic') return 'checked ' + (U.relTime(new Date(checkedAtMs).toISOString(), nowMs) || 'just now');
        return item.who;
    }

    function trialCountdown(until, nowMs) {
        const end = Date.parse(until || '');
        if (!Number.isFinite(end)) return 'no end time';
        const s = Math.round((end - nowMs) / 1000);
        if (s <= 0) return 'ended';
        if (s < 60) return 'under a minute left';
        return Math.ceil(s / 60) + ' min left (ends ' + SL.clock12(end) + ')';
    }

    /** Item 9's trial line and whether "Start a 60-minute trial" is allowed (items 1–8). */
    function trialView(cl, nowMs) {
        const t = cl.trial;
        if (t.open) {
            const who = U.actorName(t.by);
            return { open: true, canStart: false, text: 'Trial open · ' + trialCountdown(t.until, nowMs) + (who ? ' · started by ' + who : ''), why: '' };
        }
        const missing = _missing(cl.items, TRIAL_NEEDS);
        return { open: false, canStart: missing.length === 0, text: 'No trial running.', why: missing.length ? 'needs ' + listText(missing) : '' };
    }

    /** Item 10's switch: locked until 1–9 are done; turning it off is always allowed. */
    function controlView(cl, controlEnabled) {
        if (controlEnabled) return { on: true, canChange: true, text: 'On · turning it off stops control at once' };
        const missing = _missing(cl.items, SWITCH_NEEDS);
        if (missing.length) {
            return { on: false, canChange: false, text: 'Off · locked until ' + listText(missing) + (missing.length === 1 ? ' is' : ' are') + ' done' };
        }
        return { on: false, canChange: true, text: 'Off · ready to turn on' };
    }

    const TRY_WORDS = { done: 'worked', refused: 'refused', failed: 'failed', expired: 'expired', cancelled: 'cancelled' };

    /** Item 9: each control's last try. */
    function tryRows(trial, nowMs) {
        const tries = trial && trial.tries && typeof trial.tries === 'object' ? trial.tries : {};
        return TRY_OPS.map(([op, label]) => {
            const t = tries[op];
            if (!t || typeof t !== 'object') return { op, label, text: 'not tried yet' };
            const when = U.clockTime(t.at || t.finished_at || t.issued_at || '', nowMs);
            const why = t.error || t.detail;
            const word = TRY_WORDS[t.state] || String(t.state || 'tried');
            return { op, label, text: word + (when ? ' · ' + when : '') + ((t.state === 'refused' || t.state === 'failed') && why ? ': ' + why : '') };
        });
    }

    const CS_NAME_LABEL = "ChemStation's name for this GC";

    /** Item 2's "Use '<name>'" (action "use-cs-name"): ChemStation's own name for the
        GC (_InstName$, the block's inst_name) differs from the one the hub sends
        (cs_settings.cs_inst_name, else the GC's display name). {name, label, text} or null. */
    function csNameView(item, block, settings, gcName) {
        if (!item || item.action !== 'use-cs-name') return null;
        const name = block && typeof block.inst_name === 'string' ? block.inst_name.trim() : '';
        if (!name) return null;
        const sent = (settings && typeof settings.cs_inst_name === 'string' && settings.cs_inst_name) || gcName || '';
        return { name, label: "Use '" + name + "'",
                 text: "ChemStation calls this GC '" + name + "'; the hub sends '" + sent + "', so the GC PC would refuse every vial. " +
                       "Use ChemStation's name here, or rename the instrument in ChemStation." };
    }

    function _fmt2(v) { return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(2) : '—'; }

    /** Item 5: qc_gate.pairing_check rows -> the table. */
    function pairingRows(pairing) {
        return (Array.isArray(pairing) ? pairing : []).filter(p => p && typeof p === 'object').map(p => {
            const hub = p.form === 'corrected' ? p.hub_corrected : p.hub_raw;
            let text;
            if (p.state === 'matches') text = 'matches (' + (p.form === 'corrected' ? 'with correction' : 'as read') + ')';
            else if (p.state === 'differs') text = 'differs' + (p.matching_column ? ' · ' + p.matching_column + ' matches' : '');
            else text = 'no run in the hub yet';
            return { test: String(p.test || ''), column: p.column ? String(p.column) : '—', lem: _fmt2(p.lem_value),
                     hub: _fmt2(hub), state: String(p.state || 'unknown'), text };
        });
    }

    const api = {
        TITLES, CONTROL_ITEMS, TRIAL_NEEDS, SWITCH_NEEDS, TRY_OPS, CS_NAME_LABEL,
        itemTitle, listText, lowerFirst, typedMatches, fromChecklist, summaryText, navText, itemStates,
        whoText, trialCountdown, trialView, controlView, tryRows, pairingRows, csNameView,
    };
    root.GCRunSetupLogic = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 5: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./run_setup_logic.test.js` and every other file PASS; exit 0.

- [ ] **Step 6: Commit.**

```bash
git add static/js/run_setup_logic.js tests/js/run_setup_logic.test.js tests/js/run.js
git commit -m "v9 J: run_setup_logic (checklist wording, trial countdown, control switch, pairing rows)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J5: `run_view.js`: the sequence view, the tray, the timeline, progress and ETA

**Files:** Create `static/js/run_view.js`, `tests/js/run_view.test.js`; Modify `tests/js/run.js`.

- [ ] **Step 1: Write the failing test.** Create `tests/js/run_view.test.js` (Tasks J6 and J7 add blocks before its last line):

```js
// run_view.js (v9.0.0 lane J): the run page's view model (spec §13, §16):
// vial states from runs and verdicts, timeline blocks, the ETA and progress
// text, the gate's reason codes in plain sentences, run rows and their way
// out, the QC-only card, the lease (spec rev 3, D17).
const RV = require('../../static/js/run_view.js');

const NOW = new Date(2026, 11, 1, 11, 34).getTime();
const MIN = 60000;
const iso = (ms) => new Date(ms).toISOString();
const S = { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 };
function run(id, pos, kind, state, vial, extra) {
    return Object.assign({ id, position: pos, kind, state, vial,
        name: kind === 'qc' ? 'AF26' : kind === 'blank' ? 'Blank' : '26-' + id,
        verdict: null, resolution: null, resolved_by: null, started_at: null, ended_at: null, offline: false }, extra || {});
}
const pass = { outcome: 'pass', reason: 'every cut in limits', cuts: [] };
const fail = { outcome: 'fail', reason: '90% Recovery read 329.1, limits 331.5-338.3', cuts: [] };

// A: running. 1 blank done, 2 QC passed, 3 done, 4 injecting (12 min in), 5-7 waiting, 8 removed.
const A = [run(1, 1, 'blank', 'ended', 1, { started_at: iso(NOW - 70 * MIN), ended_at: iso(NOW - 52 * MIN) }),
           run(2, 2, 'qc', 'ended', 2, { verdict: pass, started_at: iso(NOW - 52 * MIN), ended_at: iso(NOW - 34 * MIN) }),
           run(3, 3, 'sample', 'ended', 3, { started_at: iso(NOW - 30 * MIN), ended_at: iso(NOW - 12 * MIN) }),
           run(4, 4, 'sample', 'running', 4, { started_at: iso(NOW - 12 * MIN) }),
           run(5, 5, 'sample', 'waiting', 5), run(6, 6, 'qc', 'waiting', 2), run(7, 7, 'sample', 'waiting', 6),
           run(8, 8, 'sample', 'removed', 7)];
// B: a QC failed. 3 and 4 ran before it; 7 needs a person; 8 failed but was skipped.
const B = [run(1, 1, 'blank', 'ended', 1), run(2, 2, 'qc', 'ended', 2, { verdict: pass }),
           run(3, 3, 'sample', 'ended', 3), run(4, 4, 'test', 'ended', 4), run(5, 5, 'qc', 'ended', 2, { verdict: fail }),
           run(6, 6, 'sample', 'waiting', 5), run(7, 7, 'sample', 'failed', 6),
           run(8, 8, 'sample', 'skipped', 8, { resolution: 'skip' })];

module.exports = (t) => {
    // ── the view's adapter: the only place GET /api/sequences/<id>'s field names are read ──
    const v = RV.fromSequenceView({
        sequence: { id: 7, state: 'running', instrument_name: 'GC-2' },
        rack: { tray_size: 100, blank_vial: 1, qc_vial: 2, cal_vial: 100 }, agent_live: false,
        runs: [run(2, 2, 'qc', 'ended', 2, { verdict: 'junk', offline: 1 }), run(1, 1, 'blank', 'ended', 1), null],
        gate: { decision: 'hold', reason: 'waiting-qc', run_id: 2, item: null, late: false },
        eta: { finish_at: null, on_hold: false, cycle_minutes: 18.5 },
        lease: { through_run_id: 2, through_vial: 2, run_ids: [1, 2, 'x'], expires_at: iso(NOW + 30 * MIN) },
        now: iso(NOW + 5000) }, NOW);
    t.eq(v.sequence, { id: 7, state: 'running', instrument_name: 'GC-2' });
    t.eq([v.instrumentName, v.agentLive, v.rack.qc_vial], ['GC-2', false, 2]);
    t.eq(v.runs.map(r => [r.id, r.verdict, r.offline]), [[1, null, false], [2, null, true]]);
    t.eq(v.gate.reason, 'waiting-qc');
    t.eq(v.eta.cycle_minutes, 18.5);
    t.eq(v.lease, { through_run_id: 2, through_vial: 2, run_ids: [1, 2], expires_at: iso(NOW + 30 * MIN) });
    t.eq(v.skewMs, 5000);
    t.eq(RV.fromSequenceView(null, NOW), { sequence: null, runs: [], gate: null, eta: null, lease: null, skewMs: 0,
                                           rack: null, agentLive: null, instrumentName: null });
    // the per-run cycle: the eta's own, else read back from minutes_left (eta.estimate's sum), else 20
    t.eq(RV.cycleFromEta({ cycle_minutes: 15 }, A, NOW), 15);
    t.eq(RV.cycleFromEta({ minutes_left: 60, on_hold: false }, A, NOW), 18);          // (18-12) + 3 x 18
    t.eq(RV.cycleFromEta({ minutes_left: 54 }, A.filter(r => r.state !== 'running'), NOW), 18);
    t.eq(RV.cycleFromEta({ on_hold: true, minutes_left: null }, A, NOW), 20);
    t.eq(RV.cycleFromEta(null, A, NOW), 20);
    t.eq(RV.isActive('paused'), true);
    t.eq(RV.isActive('draft'), false);
    t.eq(RV.kindLabel('cal'), 'CAL');
    t.eq(RV.kindLabel('qc'), 'QC');

    // ── "ran before a failed QC": after the last passing QC, before the failed one ──
    t.eq([...RV.beforeFailIds(B)].sort(), [3, 4]);
    t.eq([...RV.beforeFailIds(A)], []);

    // ── the tray: one cell per vial, the state from its runs, the kind's ring ──
    const tray = RV.vialStates(A, S, { qcOnly: false });
    t.eq(tray.length, 100);
    t.eq(tray[0], { vial: 1, state: 'done', kind: 'blank', title: 'Vial 1: Blank · done', runIds: [1] });
    t.eq(tray[1], { vial: 2, state: 'waiting', kind: 'qc', title: 'Vial 2: AF26 · loaded, waiting', runIds: [2, 6] });
    t.eq(tray[3], { vial: 4, state: 'running', kind: 'sample', title: 'Vial 4: 26-4 · injecting now', runIds: [4] });
    t.eq(tray[4].state, 'waiting');
    t.eq(tray[6], { vial: 7, state: 'empty', kind: null, title: 'Vial 7: empty', runIds: [] });   // removed run
    t.eq(RV.vialStates(A, S, { qcOnly: true })[4].state, 'qc-only-wait');
    t.eq(RV.vialStates(A, S, { qcOnly: true })[1].state, 'waiting');      // the QC itself may run
    const bt = RV.vialStates(B, S, { qcOnly: true });
    t.eq(bt.slice(0, 8).map(c => c.state), ['done', 'qc-fail', 'before-fail', 'before-fail', 'qc-only-wait', 'problem', 'empty', 'done']);
    t.eq(RV.vialStates([], { tray_size: 12 }, {}).length, 12);
    t.eq(RV.LEGEND.map(l => l.label), ['Empty', 'Loaded, waiting', 'Blank', 'QC', 'CAL', 'Injecting now', 'Done',
        'Ran before a failed QC', 'Failed QC', 'Waiting (QC only)', 'Needs a person']);

    // ── planned starts: after the run in flight, one cycle apart; none on hold; samples wait in QC only ──
    const starts = (m) => Array.from(m.entries()).map(([id, at]) => [id, (at - NOW) / MIN]);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: false, qcOnly: false })), [[5, 6], [6, 24], [7, 42]]);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: true, qcOnly: false })), []);
    t.eq(starts(RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18, onHold: false, qcOnly: true })), [[6, 6]]);
    t.eq(starts(RV.plannedStarts([run(9, 1, 'sample', 'waiting', 3)], { nowMs: NOW, cycleMin: null })), [[9, 0]]);
    // a run past its cycle: the next one starts "now", never in the past
    t.eq(starts(RV.plannedStarts([run(1, 1, 'sample', 'running', 3, { started_at: iso(NOW - 40 * MIN) }),
                                  run(2, 2, 'sample', 'waiting', 4)], { nowMs: NOW, cycleMin: 18 })), [[2, 0]]);

    // ── timeline: one block per run in order (removed left out) ───────────
    const blocks = RV.timelineBlocks(A, { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: false, lease: null });
    t.eq(blocks.map(b => b.id), [1, 2, 3, 4, 5, 6, 7]);
    t.eq(blocks.map(b => b.state), ['done', 'done', 'done', 'running', 'waiting', 'waiting', 'waiting']);
    t.eq(blocks.map(b => b.label), ['B', 'QC', '', '', '', 'QC', '']);
    t.eq(blocks[4].start, NOW + 6 * MIN);
    t.eq(blocks[4].end, NOW + 24 * MIN);
    t.eq(blocks[3].title, '#4 · 26-4 · Sample · running since ' + RV.clock12(NOW - 12 * MIN));
    t.eq(blocks[0].title, '#1 · Blank · Blank · ended ' + RV.clock12(NOW - 52 * MIN));
    t.eq(blocks[5].title, '#6 · AF26 · QC · starts ~' + RV.clock12(NOW + 24 * MIN));
    const bb = RV.timelineBlocks(B, { nowMs: NOW, cycleMin: 18, qcOnly: true, onHold: true, lease: null });
    t.eq(bb.map(b => b.state), ['done', 'done', 'before-fail', 'before-fail', 'qc-fail', 'qc-only-wait', 'problem', 'skipped']);
    t.eq(bb[5].title, '#6 · 26-6 · Sample · waits');
    // D17: a run that ran offline, and a run the lease lets the GC start on its own
    const lease = { through_run_id: 6, through_vial: 2, run_ids: [5, 6], expires_at: null };
    const lb = RV.timelineBlocks(A.map(r => (r.id === 3 ? Object.assign({}, r, { offline: true }) : r)),
                                 { nowMs: NOW, cycleMin: 18, qcOnly: false, onHold: false, lease });
    t.eq(lb[2].title, '#3 · 26-3 · Sample · ended ' + RV.clock12(NOW - 12 * MIN) + ' · ran while the hub was unreachable');
    t.eq(lb[4].title, '#5 · 26-5 · Sample · starts ~' + RV.clock12(NOW + 6 * MIN) + ' · may run on its own');
    t.eq(lb[4].leased, true);
    t.eq(lb[2].offline, true);

    // ── the line under it ─────────────────────────────────────────────────
    t.eq(RV.timelineCaption(blocks, { finish_at: iso(NOW + 60 * MIN), on_hold: false }, NOW),
        'now 11:34 am → next QC ~11:58 am → last run ends ~12:34 pm');
    t.eq(RV.timelineCaption(blocks, { on_hold: true }, NOW), 'now 11:34 am → on hold');
    t.eq(RV.timelineCaption([], null, NOW), 'now 11:34 am');

    // ── progress and the ETA ──────────────────────────────────────────────
    t.eq(RV.progress(A), { total: 7, done: 3, current: 1, left: 3 });
    t.eq(RV.progressText(A), '4 of 7 runs · 3 left');
    const running = { sequence: { state: 'running' }, runs: A, eta: { finish_at: iso(NOW + 60 * MIN), on_hold: false }, gate: null };
    t.eq(RV.etaText(running, NOW), { big: 'done ~12:34 pm', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: { on_hold: true, was_due_at: iso(NOW + 60 * MIN) } }), NOW),
        { big: 'on hold', small: 'was ~12:34 pm · a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: { on_hold: true } }), NOW), { big: 'on hold', small: 'a new time when it resumes' });
    t.eq(RV.etaText(Object.assign({}, running, { eta: {} }), NOW), { big: 'no estimate yet', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText({ sequence: { state: 'finished', ended_at: iso(NOW) }, runs: A, eta: null }, NOW),
        { big: 'finished 11:34 am', small: '4 of 7 runs · 3 left' });
    t.eq(RV.etaText({ sequence: { state: 'cancelled' }, runs: [], eta: null }, NOW), { big: 'cancelled', small: '0 of 0 runs · 0 left' });
    t.eq(RV.etaText(null, NOW), { big: '', small: '' });

    // ── the top bar's pills ───────────────────────────────────────────────
    t.eq(RV.statePill(null), { text: 'No sequence running', tone: '' });
    t.eq(RV.statePill(running), { text: 'Running vial 4', tone: 'run' });
    const held = { sequence: { state: 'running' }, runs: B.slice(0, 5), gate: { reason: 'waiting-qc' } };
    t.eq(RV.statePill(held), { text: 'Held · waiting for the QC result', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'running' }, runs: [], gate: { reason: 'go' } }), { text: 'Running', tone: 'run' });
    t.eq(RV.statePill({ sequence: { state: 'paused' }, runs: A, gate: null }), { text: 'Paused', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'starting' }, runs: [], gate: null }), { text: 'Starting · waiting for the GC PC', tone: 'held' });
    t.eq(RV.statePill({ sequence: { state: 'finished' }, runs: [], gate: null }), { text: 'Finished', tone: 'final' });
    t.eq(RV.runningPill(A), 'Running 26-4 · vial 4');
    t.eq(RV.runningPill(B), null);

    // ── D17: the lease banner and its runs ────────────────────────────────
    t.eq(RV.leaseText({ through_run_id: 6, through_vial: 14, run_ids: [5, 6] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to vial 14 (AF26), then waits.");
    t.eq(RV.leaseText({ through_run_id: 99, through_vial: 14, run_ids: [] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to vial 14, then waits.");
    t.eq(RV.leaseText({ through_run_id: null, through_vial: null, run_ids: [] }, A, 'GC-2'),
        "GC-2 can't reach the hub. It may run on its own up to the next QC, then waits.");
    t.eq(RV.leaseText(null, A, 'GC-2'), '');
    t.eq(RV.isLeased(A[4], lease), true);
    t.eq(RV.isLeased(A[6], lease), false);
    t.eq(RV.isLeased(A[4], null), false);
    // J6 and J7 add their blocks above this line
};
```

- [ ] **Step 2: Add it to the runner.** In `tests/js/run.js`, append `'./run_view.test.js'` to the end of the `tests` array (after `'./run_setup_logic.test.js'`).

- [ ] **Step 3: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./run_view.test.js` with `Cannot find module '../../static/js/run_view.js'`.

- [ ] **Step 4: Implement.** Create `static/js/run_view.js`:

```js
/* run_view.js (v9.0.0 lane J): the run page's view model (spec §13, §16;
   layout C): the hub's sequence view -> vial states, timeline blocks, the
   ETA and progress text, the top bar's pills, the lease (spec rev 3, D17);
   Tasks J6 and J7 add the gate's sentences, run rows and the QC-only card.

   The adapters (fromSequenceView here, fromQcView and fromChemstation in J7)
   are the only code that reads the hub's field names. No DOM:
   window.GCRunView, module.exports for node (tests/js/run_view.test.js).
   Needs GCSequenceLogic, GCRunSetupLogic and GCUi loaded first. Every
   string from here is set with textContent. */
(function (root) {
    'use strict';
    const SL = root.GCSequenceLogic || (typeof require !== 'undefined' ? require('./sequence_logic.js') : null);
    const RS = root.GCRunSetupLogic || (typeof require !== 'undefined' ? require('./run_setup_logic.js') : null);
    const U = root.GCUi || (typeof require !== 'undefined' ? require('./ui_logic.js') : null);

    const ACTIVE = ['starting', 'running', 'paused'];
    const IN_FLIGHT = ['starting', 'running'];
    const NEEDS_PERSON = ['failed', 'refused', 'unknown'];
    const KIND_LABELS = { sample: 'Sample', test: 'Test', qc: 'QC', blank: 'Blank', cal: 'CAL' };
    const BLOCK_LABELS = { qc: 'QC', cal: 'CAL', blank: 'B' };
    const STATE_WORDS = {
        empty: 'empty', waiting: 'loaded, waiting', running: 'injecting now', done: 'done',
        'before-fail': 'ran before a failed QC', 'qc-fail': 'failed QC', 'qc-only-wait': 'waiting (QC only)',
        problem: 'needs a person', skipped: 'skipped',
    };
    // the tray's legend, in spec §13's order (state, kind ring, words)
    const LEGEND = [
        { state: 'empty', kind: null, label: 'Empty' }, { state: 'waiting', kind: 'sample', label: 'Loaded, waiting' },
        { state: 'waiting', kind: 'blank', label: 'Blank' }, { state: 'waiting', kind: 'qc', label: 'QC' },
        { state: 'waiting', kind: 'cal', label: 'CAL' }, { state: 'running', kind: 'sample', label: 'Injecting now' },
        { state: 'done', kind: 'sample', label: 'Done' }, { state: 'before-fail', kind: 'sample', label: 'Ran before a failed QC' },
        { state: 'qc-fail', kind: 'qc', label: 'Failed QC' }, { state: 'qc-only-wait', kind: 'sample', label: 'Waiting (QC only)' },
        { state: 'problem', kind: 'sample', label: 'Needs a person' },
    ];
    const MARK_WORDS = { offline: 'ran while the hub was unreachable', leased: 'may run on its own' };
    const HOLD_WORDS = {
        'waiting-qc': 'waiting for the QC result', 'no-limits': "can't judge the QC", 'qc-only': 'QC only',
        'needs-a-person': 'needs a person', 'control-off': 'remote control off', paused: 'paused',
        'nothing-to-run': 'nothing waiting', 'run-in-progress': 'a run in progress', stopped: 'ended',
    };

    const clock12 = (ms) => SL.clock12(ms);
    function ms(text) {
        const v = Date.parse(typeof text === 'string' ? text : '');
        return Number.isFinite(v) ? v : null;
    }
    function kindLabel(kind) { return KIND_LABELS[kind] || 'Sample'; }
    function isActive(state) { return ACTIVE.includes(state); }
    function verdictOf(r) { return r && r.verdict && typeof r.verdict.outcome === 'string' ? r.verdict.outcome : null; }
    function inFlight(runs) { return (runs || []).find(r => IN_FLIGHT.includes(r.state)) || null; }
    function visible(runs) { return (runs || []).filter(r => r.state !== 'removed'); }

    function _lease(l) {
        if (!l || typeof l !== 'object') return null;
        return {
            through_run_id: Number.isInteger(l.through_run_id) ? l.through_run_id : null,
            through_vial: Number.isInteger(l.through_vial) ? l.through_vial : null,
            run_ids: (Array.isArray(l.run_ids) ? l.run_ids : []).filter(Number.isInteger),
            expires_at: typeof l.expires_at === 'string' ? l.expires_at : null,
        };
    }

    /** GET /api/sequences/<id> -> {sequence, runs, gate, eta, lease, skewMs}.
        Reads (lane H sequences.view): sequence.{id, instrument_id, instrument_name, state,
        method, started_at, ended_at, paused_at, paused_by, pause_reason, qc_only_carrier};
        rack.{tray_size, blank_vial, qc_vial, cal_vial}; agent_live; runs[].{id, position, vial, vial_pinned,
        name, kind, state, state_detail, batch_id, added_in_qc_only, started_at, ended_at,
        sample_id, resolution, resolved_by, offline, verdict.{outcome, reason, cuts, at,
        injection_dt}}; gate.{decision, reason, run_id, item, late}; eta.{finish_at,
        minutes_left, on_hold, hold_reason, was_due_at, cycle_minutes}; lease.{through_run_id,
        through_vial, run_ids, expires_at}; now (the hub's clock, optional). */
    function fromSequenceView(body, readAtMs) {
        const b = body && typeof body === 'object' ? body : {};
        const runs = (Array.isArray(b.runs) ? b.runs : [])
            .filter(r => r && typeof r === 'object')
            .map(r => Object.assign({}, r, {
                verdict: r.verdict && typeof r.verdict === 'object' ? r.verdict : null,
                offline: r.offline === 1 || r.offline === true,
            }))
            .sort((x, y) => (x.position || 0) - (y.position || 0));
        const server = ms(b.now);
        const seq = b.sequence && typeof b.sequence === 'object' ? b.sequence : null;
        return {
            sequence: seq,
            runs,
            gate: b.gate && typeof b.gate === 'object' ? b.gate : null,
            eta: b.eta && typeof b.eta === 'object' ? b.eta : null,
            lease: _lease(b.lease),
            skewMs: server !== null && typeof readAtMs === 'number' ? server - readAtMs : 0,
            rack: b.rack && typeof b.rack === 'object' ? b.rack : null,
            agentLive: b.agent_live === true ? true : (b.agent_live === false ? false : null),
            instrumentName: seq && typeof seq.instrument_name === 'string' ? seq.instrument_name : null,
        };
    }

    /** Minutes per run for the row times: the eta's cycle_minutes when given,
        else read back from eta.estimate's minutes_left (= the run in flight's
        time left + one cycle per waiting run), else eta.DEFAULT_CYCLE_MIN. */
    function cycleFromEta(eta, runs, nowMs) {
        if (eta && typeof eta.cycle_minutes === 'number' && eta.cycle_minutes > 0) return eta.cycle_minutes;
        const left = eta && typeof eta.minutes_left === 'number' && Number.isFinite(eta.minutes_left) ? eta.minutes_left : null;
        if (left === null || eta.on_hold) return SL.DEFAULT_CYCLE_MIN;
        const n = (runs || []).filter(r => r.state === 'waiting').length;
        const cur = inFlight(runs);
        const st = cur ? ms(cur.started_at) : null;
        if (st !== null) {
            const e = Math.max(0, (nowMs - st) / 60000);
            const c = (left + e) / (n + 1);
            if (c >= e && c > 0) return c;
        }
        return n > 0 && left > 0 ? left / n : SL.DEFAULT_CYCLE_MIN;
    }

    /** Ended sample/test runs after the last passing QC and before a failed one (by position). */
    function beforeFailIds(runs) {
        const list = visible(runs);
        const out = new Set();
        list.forEach((r, k) => {
            if (r.kind !== 'qc' || verdictOf(r) !== 'fail') return;
            for (let i = k - 1; i >= 0; i--) {
                const p = list[i];
                if (p.kind === 'qc' && verdictOf(p) === 'pass') break;
                if ((p.kind === 'sample' || p.kind === 'test') && p.state === 'ended') out.add(p.id);
            }
        });
        return out;
    }

    function _runState(r, before, qcOnly) {
        if (IN_FLIGHT.includes(r.state)) return 'running';
        if (r.kind === 'qc' && verdictOf(r) === 'fail') return 'qc-fail';
        if (NEEDS_PERSON.includes(r.state) && !r.resolution) return 'problem';
        if (before.has(r.id)) return 'before-fail';
        if (r.state === 'waiting') return qcOnly && r.kind === 'sample' ? 'qc-only-wait' : 'waiting';
        if (r.state === 'skipped') return 'skipped';
        return 'done';
    }

    const PRIORITY = ['running', 'qc-fail', 'problem', 'before-fail', 'qc-only-wait', 'waiting', 'done', 'skipped'];

    /** The tray: one {vial, state, kind, title, runIds} per vial 1..tray_size. */
    function vialStates(runs, settings, opts) {
        const s = SL.withDefaults(settings);
        const qcOnly = !!(opts && opts.qcOnly);
        const before = beforeFailIds(runs);
        const on = new Map();
        for (const r of visible(runs)) {
            if (!Number.isInteger(r.vial)) continue;
            if (!on.has(r.vial)) on.set(r.vial, []);
            on.get(r.vial).push(r);
        }
        const out = [];
        for (let v = 1; v <= s.tray_size; v++) {
            const list = on.get(v) || [];
            if (!list.length) { out.push({ vial: v, state: 'empty', kind: null, title: 'Vial ' + v + ': empty', runIds: [] }); continue; }
            const states = list.map(r => _runState(r, before, qcOnly));
            let state = PRIORITY.find(p => states.includes(p));
            if (state === 'skipped') state = 'done';
            const ring = list.find(r => r.kind === 'blank' || r.kind === 'qc' || r.kind === 'cal');
            const names = Array.from(new Set(list.map(r => r.name)));
            out.push({ vial: v, state, kind: ring ? ring.kind : list[0].kind,
                       title: 'Vial ' + v + ': ' + names.join(', ') + ' · ' + STATE_WORDS[state], runIds: list.map(r => r.id) });
        }
        return out;
    }

    /** When each waiting run should start: after the run in flight, one cycle
        apart (never in the past); none while on hold; samples wait in QC only. */
    function plannedStarts(runs, o) {
        const out = new Map();
        if (o.onHold) return out;
        const cyc = SL.cycleOf(o.cycleMin) * 60000;
        let at = o.nowMs;
        const cur = inFlight(runs);
        if (cur) {
            const st = ms(cur.started_at);
            at = st === null ? o.nowMs + cyc : Math.max(o.nowMs, st + cyc);
        }
        for (const r of runs || []) {
            if (r.state !== 'waiting') continue;
            if (o.qcOnly && r.kind === 'sample') continue;
            out.set(r.id, at);
            at += cyc;
        }
        return out;
    }

    function isLeased(run, lease) {
        return !!(lease && run && lease.run_ids.includes(run.id));
    }

    /** One block per run in order (removed left out): {id, kind, label, state,
        start, end, title, offline, leased}. o = {nowMs, cycleMin, qcOnly, onHold, lease}. */
    function timelineBlocks(runs, o) {
        const list = visible(runs);
        const before = beforeFailIds(list);
        const starts = plannedStarts(list, o);
        const cyc = SL.cycleOf(o.cycleMin) * 60000;
        return list.map(r => {
            const state = _runState(r, before, !!o.qcOnly);
            let start = ms(r.started_at);
            if (start === null && starts.has(r.id)) start = starts.get(r.id);
            let end = ms(r.ended_at);
            if (end === null && start !== null) end = start + cyc;
            let when;
            if (IN_FLIGHT.includes(r.state)) when = start !== null ? 'running since ' + clock12(start) : 'running';
            else if (r.state === 'waiting') when = starts.has(r.id) ? 'starts ~' + clock12(starts.get(r.id)) : 'waits';
            else if (ms(r.ended_at) !== null) when = 'ended ' + clock12(ms(r.ended_at));
            else when = STATE_WORDS[state];
            const leased = isLeased(r, o.lease);
            const marks = (r.offline ? ' · ' + MARK_WORDS.offline : '') + (leased ? ' · ' + MARK_WORDS.leased : '');
            return { id: r.id, kind: r.kind, label: BLOCK_LABELS[r.kind] || '', state, start, end,
                     title: '#' + r.position + ' · ' + r.name + ' · ' + kindLabel(r.kind) + ' · ' + when + marks,
                     offline: !!r.offline, leased };
        });
    }

    /** "now 11:34 am → next QC ~11:58 am → last run ends ~12:34 pm". */
    function timelineCaption(blocks, eta, nowMs) {
        const parts = ['now ' + clock12(nowMs)];
        if (eta && eta.on_hold) { parts.push('on hold'); return parts.join(' → '); }
        const qc = (blocks || []).find(b => b.kind === 'qc' && b.state === 'waiting' && b.start !== null);
        if (qc) parts.push('next QC ~' + clock12(qc.start));
        const fin = eta ? ms(eta.finish_at) : null;
        if (fin !== null) parts.push('last run ends ~' + SL.whenText(fin, nowMs));
        return parts.join(' → ');
    }

    function progress(runs) {
        const list = visible(runs);
        const done = list.filter(r => r.state === 'ended' || r.state === 'skipped').length;
        const current = list.filter(r => IN_FLIGHT.includes(r.state)).length;
        return { total: list.length, done, current, left: list.length - done - current };
    }

    function progressText(runs) {
        const p = progress(runs);
        return (p.done + p.current) + ' of ' + p.total + ' runs · ' + p.left + ' left';
    }

    /** The top bar's ETA: {big: "done ~3:55 pm", small: "9 of 40 runs · 31 left"}. */
    function etaText(view, nowMs) {
        const seq = view && view.sequence;
        if (!seq) return { big: '', small: '' };
        if (seq.state === 'finished') {
            const end = ms(seq.ended_at);
            return { big: 'finished' + (end !== null ? ' ' + SL.whenText(end, nowMs) : ''), small: progressText(view.runs) };
        }
        if (seq.state === 'cancelled') return { big: 'cancelled', small: progressText(view.runs) };
        if (!isActive(seq.state)) return { big: '', small: '' };
        const eta = view.eta || {};
        if (eta.on_hold) {
            const was = ms(eta.was_due_at);
            return { big: 'on hold', small: (was !== null ? 'was ~' + SL.whenText(was, nowMs) + ' · ' : '') + 'a new time when it resumes' };
        }
        const fin = ms(eta.finish_at);
        if (fin !== null) return { big: 'done ~' + SL.whenText(fin, nowMs), small: progressText(view.runs) };
        return { big: 'no estimate yet', small: progressText(view.runs) };
    }

    /** {text, tone}: tone '' | run | held | final (the page's pill classes). */
    function statePill(view) {
        const seq = view && view.sequence;
        if (!seq || seq.state === 'draft') return { text: 'No sequence running', tone: '' };
        if (seq.state === 'starting') return { text: 'Starting · waiting for the GC PC', tone: 'held' };
        if (seq.state === 'paused') return { text: 'Paused', tone: 'held' };
        if (seq.state === 'finished') return { text: 'Finished', tone: 'final' };
        if (seq.state === 'cancelled') return { text: 'Cancelled', tone: '' };
        const cur = inFlight(view.runs);
        if (cur) return { text: 'Running vial ' + cur.vial, tone: 'run' };
        const reason = view.gate && view.gate.reason;
        if (reason && reason !== 'go' && HOLD_WORDS[reason]) return { text: 'Held · ' + HOLD_WORDS[reason], tone: 'held' };
        return { text: 'Running', tone: 'run' };
    }

    /** "Running 26-1187 · vial 9", or null when nothing is in flight. */
    function runningPill(runs) {
        const cur = inFlight(runs);
        return cur ? 'Running ' + cur.name + ' · vial ' + cur.vial : null;
    }

    /** D17: "GC-2 can't reach the hub. It may run on its own up to vial 14 (AF26), then waits." */
    function leaseText(lease, runs, gcName) {
        if (!lease) return '';
        const r = (runs || []).find(x => x.id === lease.through_run_id);
        const upTo = lease.through_vial === null ? 'the next QC'
            : 'vial ' + lease.through_vial + (r ? ' (' + r.name + ')' : '');
        return (gcName || 'This GC') + " can't reach the hub. It may run on its own up to " + upTo + ', then waits.';
    }

    const api = {
        ACTIVE, IN_FLIGHT, NEEDS_PERSON, LEGEND, STATE_WORDS, MARK_WORDS, HOLD_WORDS,
        clock12, kindLabel, isActive, verdictOf, fromSequenceView, beforeFailIds, vialStates,
        plannedStarts, isLeased, timelineBlocks, timelineCaption, progress, progressText, etaText,
        statePill, runningPill, leaseText, cycleFromEta,
    };
    root.GCRunView = api;
    if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
```

- [ ] **Step 5: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./run_view.test.js` and every other file PASS; exit 0.

- [ ] **Step 6: Commit.**

```bash
git add static/js/run_view.js tests/js/run_view.test.js tests/js/run.js
git commit -m "v9 J: run_view tray, timeline, progress, ETA, pills and the lease (D17)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J6: `run_view.js`: the gate in plain sentences, run rows and their way out

**Files:** Modify `static/js/run_view.js`, `tests/js/run_view.test.js`.

- [ ] **Step 1: Write the failing test.** In `tests/js/run_view.test.js`, insert this block right before the line `    // J6 and J7 add their blocks above this line`:

```js
    // ── J6: every Decision.reason (master §3.4) in a plain sentence, with its way out ──
    t.eq(RV.REASONS, ['stopped', 'control-off', 'paused', 'run-in-progress', 'needs-a-person',
                      'waiting-qc', 'no-limits', 'qc-only', 'nothing-to-run', 'go']);
    const RA = A.concat([run(9, 9, 'sample', 'failed', 6, { state_detail: 'not ready for 12 min' }),
                         run(10, 10, 'sample', 'unknown', 8)]);
    const ctxG = { gcName: 'GC-2', runs: RA, nowMs: NOW,
                   sequence: { state: 'paused', paused_by: 'Ryan C (10.0.0.5)', paused_at: iso(NOW - 28 * MIN), pause_reason: 'qc-failed' } };
    for (const reason of RV.REASONS) {
        const g = RV.gateSentence({ decision: reason === 'go' ? 'go' : 'hold', reason, run_id: 2, item: 5 }, ctxG);
        if (!g.text) throw new Error('no sentence for ' + reason);
    }
    t.eq(RV.gateSentence({ reason: 'qc-only' }, ctxG), { text: 'Customer samples wait: GC-2 is QC only', tone: 'bad', action: 'qc-only' });
    t.eq(RV.gateSentence({ reason: 'go', run_id: 5 }, ctxG), { text: 'Starting the next vial.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'stopped' }, ctxG), { text: 'This sequence has ended: nothing more will start.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'control-off', item: 5 }, ctxG),
        { text: 'Remote control is off for GC-2: run setup item 5 (QC check matches LEM) is not done.', tone: 'warn', action: 'setup' });
    t.eq(RV.gateSentence({ reason: 'control-off', item: null }, ctxG),
        { text: 'Remote control is off for GC-2. Turn it on in Run setup.', tone: 'warn', action: 'setup' });
    t.eq(RV.gateSentence({ reason: 'paused' }, ctxG),
        { text: 'Paused by Ryan C at ' + RV.clock12(NOW - 28 * MIN) + ': a QC failed. Resume when the cause is cleared.', tone: 'warn', action: 'resume' });
    t.eq(RV.gateSentence({ reason: 'paused' }, Object.assign({}, ctxG, { sequence: { state: 'paused', pause_reason: 'changing the liner' } })).text,
        'Paused: changing the liner. Resume when the cause is cleared.');
    t.eq(RV.gateSentence({ reason: 'run-in-progress', run_id: 4 }, ctxG),
        { text: 'Vial 4 (26-4) is running. The next vial starts when it ends.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'run-in-progress', run_id: null }, ctxG).text, 'A run is in progress. The next vial starts when it ends.');
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 9 }, ctxG),
        { text: 'Vial 6 (26-9) needs a person: it did not start (not ready for 12 min). Retry it or skip it.', tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'needs-a-person', run_id: 10 }, ctxG).text,
        'Vial 8 (26-10) needs a person: its outcome is unknown (the GC PC restarted while it ran). Retry it, skip it, or say it ran.');
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 2, late: false }, ctxG),
        { text: 'Waiting for the QC result of vial 2 (AF26) before the next vial.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 2, late: true }, ctxG),
        { text: 'The QC result of vial 2 (AF26) is late. Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'no-limits', run_id: 2 }, ctxG),
        { text: "Can't judge the QC of vial 2 (AF26): LEM's limits are missing, incomplete or over 24 hours old. Re-run QC or treat it as failed.",
          tone: 'bad', action: 'resolve' });
    t.eq(RV.gateSentence({ reason: 'nothing-to-run' }, ctxG), { text: 'Nothing left to run.', tone: 'info', action: null });
    t.eq(RV.gateSentence({ reason: 'mystery' }, ctxG), { text: 'The hub is holding the next vial (mystery).', tone: 'warn', action: null });
    t.eq(RV.gateSentence({ reason: 'waiting-qc', run_id: 99 }, ctxG).text, 'Waiting for the QC result of a run before the next vial.');
    t.eq(RV.gateSentence(null, ctxG), { text: '', tone: '', action: null });

    // why a sequence paused: the hub's codes in words; a person's own reason as typed
    t.eq(RV.pauseReasonText('stuck'), 'the GC was stuck');
    t.eq(RV.pauseReasonText('external-run'), 'a run was started at the PC');
    t.eq(RV.pauseReasonText('agent-offline'), 'the GC PC stopped answering');
    t.eq(RV.pauseReasonText('changing the liner'), 'changing the liner');
    t.eq(RV.pauseReasonText(null), '');

    // ── a run row's status (the run list) ─────────────────────────────────
    const rctx = { nowMs: NOW, starts: RV.plannedStarts(A, { nowMs: NOW, cycleMin: 18 }), cycleMin: 18, qcOnly: false,
                   gate: { reason: 'waiting-qc', run_id: 12, late: true }, lease: null };
    t.eq(RV.runStatus(A[4], rctx), { text: 'starts ~' + RV.clock12(NOW + 6 * MIN), tone: '', marks: [] });
    t.eq(RV.runStatus(run(11, 11, 'sample', 'waiting', 9), Object.assign({}, rctx, { qcOnly: true })),
        { text: 'waits (QC only)', tone: 'held', marks: [] });
    t.eq(RV.runStatus(run(11, 11, 'sample', 'waiting', 9), rctx).text, 'waiting');
    t.eq(RV.runStatus(A[3], rctx), { text: 'running · 6 min left', tone: 'run', marks: [] });
    t.eq(RV.runStatus(run(4, 4, 'sample', 'running', 4, { started_at: iso(NOW - 40 * MIN) }), rctx).text, 'running · ending soon');
    t.eq(RV.runStatus(run(4, 4, 'sample', 'starting', 4), rctx), { text: 'starting', tone: 'run', marks: [] });
    t.eq(RV.runStatus(A[2], rctx), { text: 'done ' + RV.clock12(NOW - 12 * MIN), tone: '', marks: [] });
    t.eq(RV.runStatus(A[1], rctx), { text: 'passed', tone: 'final', marks: [] });
    t.eq(RV.runStatus(B[4], rctx), { text: 'failed · 90% Recovery read 329.1, limits 331.5-338.3', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(12, 12, 'qc', 'ended', 2, { verdict: { outcome: 'no-verdict', reason: "LEM's limits for AF26 are incomplete" } }), rctx),
        { text: "no verdict · LEM's limits for AF26 are incomplete", tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(12, 12, 'qc', 'ended', 2), rctx), { text: 'result late', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(13, 13, 'qc', 'ended', 2), rctx), { text: 'waiting for its result', tone: 'held', marks: [] });
    t.eq(RV.runStatus(RA[8], rctx), { text: 'it did not start (not ready for 12 min)', tone: 'error', marks: [] });
    t.eq(RV.runStatus(run(9, 9, 'sample', 'failed', 6, { resolution: 'skip', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text, 'skipped by Ryan C');
    t.eq(RV.runStatus(run(9, 9, 'sample', 'unknown', 6, { resolution: 'ran', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text, 'ran (marked by Ryan C)');
    t.eq(RV.runStatus(run(9, 9, 'qc', 'ended', 2, { resolution: 'rerun-qc' }), rctx).text, 'no result · QC re-run');
    t.eq(RV.runStatus(run(9, 9, 'qc', 'ended', 2, { resolution: 'treat-as-failed', resolved_by: 'Ryan C (10.0.0.5)' }), rctx).text,
        'treated as failed by Ryan C');
    t.eq(RV.runStatus(run(9, 9, 'sample', 'skipped', 6), rctx).text, 'skipped');
    // D17 marks: ran offline; may run on its own under the lease
    t.eq(RV.runStatus(Object.assign({}, A[2], { offline: true }), rctx).marks, ['ran while the hub was unreachable']);
    t.eq(RV.runStatus(A[4], Object.assign({}, rctx, { lease: { run_ids: [5] } })).marks, ['may run on its own']);

    // ── the way out on a row (spec §10: every hold has one) ───────────────
    const actx = { seqState: 'running', gate: { reason: 'waiting-qc', run_id: 12, late: true }, lease: null };
    t.eq(RV.runActions(RA[8], actx), [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }]);
    t.eq(RV.runActions(RA[9], actx), [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }, { action: 'ran', label: 'It ran' }]);
    const rerun = [{ action: 'rerun-qc', label: 'Re-run QC' }, { action: 'treat-as-failed', label: 'Treat as failed', confirm: true }];
    t.eq(RV.runActions(run(12, 12, 'qc', 'ended', 2, { verdict: { outcome: 'no-verdict' } }), actx), rerun);
    t.eq(RV.runActions(run(12, 12, 'qc', 'ended', 2), actx), rerun);                         // late
    t.eq(RV.runActions(run(13, 13, 'qc', 'ended', 2), actx), []);                            // not late yet
    t.eq(RV.runActions(A[1], actx), []);                                                     // a passed QC is never resolved by hand
    t.eq(RV.runActions(A[4], actx), [{ action: 'remove', label: 'Remove' }]);
    t.eq(RV.runActions(A[4], Object.assign({}, actx, { lease: { run_ids: [5] } })),
        [{ action: 'remove', label: 'Remove', disabled: true, why: 'The GC may run this on its own until it checks in.' }]);
    t.eq(RV.runActions(A[4], Object.assign({}, actx, { seqState: 'finished' })), []);
    t.eq(RV.runActions(run(9, 9, 'sample', 'failed', 6, { resolution: 'skip' }), actx), []);
    t.eq(RV.canMove(A[4], actx), { ok: true, why: '' });
    t.eq(RV.canMove(A[4], Object.assign({}, actx, { lease: { run_ids: [5] } })),
        { ok: false, why: 'The GC may run this on its own until it checks in.' });
    t.eq(RV.canMove(A[3], actx), { ok: false, why: 'Only waiting runs move.' });

    // a refused edit: the reason code in words (D17's "leased"), else the hub's own words
    t.eq(RV.refusalText({ error: 'run 5 is leased', reason: 'leased' }), 'The GC may already be running this; wait until it checks in.');
    t.eq(RV.refusalText({ error: 'Nothing to move.', reason: 'bad' }), 'Nothing to move.');
    t.eq(RV.refusalText(null), 'The hub refused that.');

    // ── QC cuts against LEM's limits ──────────────────────────────────────
    t.eq(['IBP', '90% Recovery', 'AF26, 90% Recovery', 'FBP', '5 % recovery', 'Density'].map(RV.shortCut),
        ['IBP', '90%', '90%', 'FBP', '5%', 'Density']);
    t.eq(RV.cutRows({ cuts: [{ test: 'IBP', value: 154.8, low: 148.15, high: 161.87, ok: true },
                             { test: '90% Recovery', value: 329.1, low: 331.48, high: 338.32, ok: false },
                             { test: 'FBP', value: null, raw: null, low: 358.96, high: 368.2, ok: false }] }), [
        { test: 'IBP', value: '154.8', limits: '148.15 – 161.87', ok: true },
        { test: '90%', value: '329.1', limits: '331.48 – 338.32', ok: false },
        { test: 'FBP', value: 'no value', limits: '358.96 – 368.20', ok: false }]);
    t.eq(RV.cutRows(null), []);

```

- [ ] **Step 2: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./run_view.test.js` with `Expected values to be strictly deep-equal` on `RV.REASONS` (undefined).

- [ ] **Step 3: Implement.** In `static/js/run_view.js`, add these functions right before the line `    const api = {`:

```js
    // ── the gate in plain sentences (master §3.4 Decision.reason) ──────────
    const REASONS = ['stopped', 'control-off', 'paused', 'run-in-progress', 'needs-a-person',
                     'waiting-qc', 'no-limits', 'qc-only', 'nothing-to-run', 'go'];
    const PAUSE_WORDS = {
        'qc-failed': 'a QC failed', stuck: 'the GC was stuck', error: 'ChemStation reported an error',
        'no-injection': 'a vial did not inject', 'external-run': 'a run was started at the PC',
        restarted: "the GC PC's agent restarted mid-run", refused: 'the GC PC refused to start a vial',
        failed: 'a vial did not start', unknown: "a run's outcome is unknown",
        'agent-offline': 'the GC PC stopped answering', 'no-chemstation': 'ChemStation was closed', person: 'paused by hand',
    };
    const LEASED_WHY = 'The GC may run this on its own until it checks in.';

    function pauseReasonText(code) {
        if (code === null || code === undefined || code === '') return '';
        return PAUSE_WORDS[code] || String(code);
    }

    function cap(s) { return s ? s[0].toUpperCase() + s.slice(1) : s; }

    function problemWords(run) {
        const base = !run ? 'it needs a decision'
            : run.state === 'refused' ? 'the GC PC refused to start it'
            : run.state === 'unknown' ? 'its outcome is unknown (the GC PC restarted while it ran)'
            : 'it did not start';
        return base + (run && run.state_detail ? ' (' + run.state_detail + ')' : '');
    }

    /** {text, tone: info|warn|bad, action: null|setup|resume|resolve|qc-only}.
        ctx = {gcName, runs, sequence, nowMs}. */
    function gateSentence(gate, ctx) {
        if (!gate || typeof gate !== 'object') return { text: '', tone: '', action: null };
        const c = ctx || {};
        const gc = c.gcName || 'this GC';
        const run = gate.run_id !== null && gate.run_id !== undefined ? (c.runs || []).find(r => r.id === gate.run_id) : null;
        const which = run ? 'vial ' + run.vial + ' (' + run.name + ')' : 'a run';
        switch (gate.reason) {
        case 'go': return { text: 'Starting the next vial.', tone: 'info', action: null };
        case 'stopped': return { text: 'This sequence has ended: nothing more will start.', tone: 'info', action: null };
        case 'control-off': {
            const item = Number.isInteger(gate.item) ? gate.item : null;
            return { text: item ? 'Remote control is off for ' + gc + ': run setup item ' + item + ' (' + RS.itemTitle(item) + ') is not done.'
                                : 'Remote control is off for ' + gc + '. Turn it on in Run setup.',
                     tone: 'warn', action: 'setup' };
        }
        case 'paused': {
            const s = c.sequence || {};
            const who = U.actorName(s.paused_by);
            const at = ms(s.paused_at);
            const why = pauseReasonText(s.pause_reason);
            return { text: 'Paused' + (who ? ' by ' + who : '') + (at !== null ? ' at ' + clock12(at) : '') + (why ? ': ' + why : '') +
                           '. Resume when the cause is cleared.', tone: 'warn', action: 'resume' };
        }
        case 'run-in-progress':
            return { text: (run ? cap(which) + ' is running.' : 'A run is in progress.') + ' The next vial starts when it ends.',
                     tone: 'info', action: null };
        case 'needs-a-person':
            return { text: cap(which) + ' needs a person: ' + problemWords(run) + '. ' +
                           (run && run.state === 'unknown' ? 'Retry it, skip it, or say it ran.' : 'Retry it or skip it.'),
                     tone: 'bad', action: 'resolve' };
        case 'waiting-qc':
            return gate.late
                ? { text: 'The QC result of ' + which + ' is late. Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' }
                : { text: 'Waiting for the QC result of ' + which + ' before the next vial.', tone: 'info', action: null };
        case 'no-limits':
            return { text: "Can't judge the QC of " + which + ": LEM's limits are missing, incomplete or over 24 hours old. " +
                           'Re-run QC or treat it as failed.', tone: 'bad', action: 'resolve' };
        case 'qc-only': return { text: 'Customer samples wait: ' + gc + ' is QC only', tone: 'bad', action: 'qc-only' };
        case 'nothing-to-run': return { text: 'Nothing left to run.', tone: 'info', action: null };
        default: return { text: 'The hub is holding the next vial (' + String(gate.reason) + ').', tone: 'warn', action: null };
        }
    }

    const RESOLVED_WORDS = { retry: 'sent back to retry', skip: 'skipped', ran: 'ran (marked by %)',
                             'rerun-qc': 'no result · QC re-run', 'treat-as-failed': 'treated as failed' };

    function _resolvedText(run) {
        const who = U.actorName(run.resolved_by);
        const words = RESOLVED_WORDS[run.resolution] || String(run.resolution);
        if (words.includes('%')) return who ? words.replace('%', who) : words.replace(' (marked by %)', '');
        return words + (who ? ' by ' + who : '');
    }

    function runMarks(run, lease) {
        const out = [];
        if (run.offline) out.push(MARK_WORDS.offline);
        if (isLeased(run, lease)) out.push(MARK_WORDS.leased);
        return out;
    }

    /** A run row's status: {text, tone: ''|run|final|held|error, marks: [str]}.
        ctx = {nowMs, starts (plannedStarts), cycleMin, qcOnly, gate, lease}. */
    function runStatus(run, ctx) {
        const c = ctx || {};
        const marks = runMarks(run, c.lease);
        const out = (text, tone) => ({ text, tone, marks });
        if (run.state === 'waiting') {
            if (c.starts && c.starts.has(run.id)) return out('starts ~' + clock12(c.starts.get(run.id)), '');
            if (c.qcOnly && run.kind === 'sample') return out('waits (QC only)', 'held');
            return out('waiting', '');
        }
        if (run.state === 'starting') return out('starting', 'run');
        if (run.state === 'running') {
            const st = ms(run.started_at);
            if (st === null) return out('running', 'run');
            const left = Math.round(SL.cycleOf(c.cycleMin) - (c.nowMs - st) / 60000);
            return out(left > 0 ? 'running · ' + left + ' min left' : 'running · ending soon', 'run');
        }
        if (run.resolution) return out(_resolvedText(run), '');
        if (NEEDS_PERSON.includes(run.state)) return out(problemWords(run), 'error');
        if (run.state === 'skipped') return out('skipped', '');
        if (run.state === 'removed') return out('removed', '');
        if (run.kind === 'qc') {
            const v = verdictOf(run);
            if (v === 'pass') return out('passed', 'final');
            if (v === 'fail') return out('failed · ' + (run.verdict.reason || 'outside LEM\'s limits'), 'error');
            if (v === 'no-verdict') return out('no verdict · ' + (run.verdict.reason || "LEM's limits are missing"), 'error');
            const late = c.gate && c.gate.late && c.gate.run_id === run.id;
            return late ? out('result late', 'error') : out('waiting for its result', 'held');
        }
        const end = ms(run.ended_at);
        return out(end !== null ? 'done ' + clock12(end) : 'done', '');
    }

    /** The row's way out (spec §10): [{action, label, confirm?, disabled?, why?}].
        ctx = {seqState, gate, lease}. A QC is never passed by hand. */
    function runActions(run, ctx) {
        const c = ctx || {};
        if (!run || run.resolution) return [];
        if (NEEDS_PERSON.includes(run.state)) {
            const out = [{ action: 'retry', label: 'Retry' }, { action: 'skip', label: 'Skip' }];
            if (run.state === 'unknown') out.push({ action: 'ran', label: 'It ran' });
            return out;
        }
        if (run.kind === 'qc' && run.state === 'ended') {
            const v = verdictOf(run);
            const late = v === null && c.gate && c.gate.late && c.gate.run_id === run.id;
            if (v === 'no-verdict' || late) {
                return [{ action: 'rerun-qc', label: 'Re-run QC' }, { action: 'treat-as-failed', label: 'Treat as failed', confirm: true }];
            }
            return [];
        }
        if (run.state === 'waiting' && isActive(c.seqState)) {
            return isLeased(run, c.lease) ? [{ action: 'remove', label: 'Remove', disabled: true, why: LEASED_WHY }]
                : [{ action: 'remove', label: 'Remove' }];
        }
        return [];
    }

    /** May a waiting run be dragged to a new place? */
    function canMove(run, ctx) {
        const c = ctx || {};
        if (!run || run.state !== 'waiting' || !isActive(c.seqState)) return { ok: false, why: 'Only waiting runs move.' };
        if (isLeased(run, c.lease)) return { ok: false, why: LEASED_WHY };
        return { ok: true, why: '' };
    }

    /** A 409 {error, reason} from a run edit, in words. */
    function refusalText(body) {
        if (body && body.reason === 'leased') return 'The GC may already be running this; wait until it checks in.';
        return body && body.error ? String(body.error) : 'The hub refused that.';
    }

    /** "90% Recovery" -> "90%"; the part after the last comma; others as they are. */
    function shortCut(test) {
        const tail = String(test || '').split(',').pop().trim();
        const m = /^(\d+)\s*%\s*recovery$/i.exec(tail);
        return m ? m[1] + '%' : tail;
    }

    function _num(v, digits) { return typeof v === 'number' && Number.isFinite(v) ? v.toFixed(digits) : null; }

    /** A verdict's cuts for the banner: [{test, value, limits, ok}]. */
    function cutRows(verdict) {
        const cuts = verdict && Array.isArray(verdict.cuts) ? verdict.cuts : [];
        return cuts.filter(c => c && typeof c === 'object').map(c => {
            const low = _num(c.low, 2);
            const high = _num(c.high, 2);
            return { test: shortCut(c.test), value: _num(c.value, 1) || 'no value',
                     limits: low !== null && high !== null ? low + ' – ' + high : '—', ok: c.ok === true };
        });
    }

```

and replace the `const api = {…};` block with:

```js
    const api = {
        ACTIVE, IN_FLIGHT, NEEDS_PERSON, LEGEND, STATE_WORDS, MARK_WORDS, HOLD_WORDS, REASONS,
        clock12, kindLabel, isActive, verdictOf, fromSequenceView, beforeFailIds, vialStates,
        plannedStarts, isLeased, timelineBlocks, timelineCaption, progress, progressText, etaText,
        statePill, runningPill, leaseText, cycleFromEta,
        pauseReasonText, gateSentence, runMarks, runStatus, runActions, canMove, refusalText, shortCut, cutRows,
    };
```

- [ ] **Step 4: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./run_view.test.js`; exit 0.

- [ ] **Step 5: Commit.**

```bash
git add static/js/run_view.js tests/js/run_view.test.js
git commit -m "v9 J: run_view gate sentences, run rows and their way out, refusals, cuts

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

### Task J7: `run_view.js`: the QC-only card, the GC's live state, the instrument card's run line

**Files:** Modify `static/js/run_view.js`, `tests/js/run_view.test.js`.

- [ ] **Step 1: Write the failing test.** In `tests/js/run_view.test.js`, insert this block right before the line `    // J6 and J7 add their blocks above this line`:

```js
    // ── J7: GET /api/instruments/<iid>/qc's adapter ──────────────────────
    const cut = (test, value, ok) => ({ test, value, low: 331.48, high: 338.32, ok });
    const trig = { outcome: 'fail', qc_name: 'AF26', injection_dt: '2026-12-01 13:05:00', at: iso(NOW),
                   cuts: [cut('IBP', 154.8, true), cut('90% Recovery', 329.1, false)] };
    const q = (id, outcome, extra) => run(id, id, 'qc', outcome ? 'ended' : 'running', 2,
        Object.assign({ batch_id: 'b1', started_at: iso(NOW - (60 - id) * MIN),
                        verdict: outcome ? { outcome, cuts: [cut('90% Recovery', outcome === 'pass' ? 334.8 + (id - 41) * 0.3 : 329.0, outcome === 'pass')] } : null },
                      extra || {}));
    const before = Array.from({ length: 9 }, (_, i) => ({ sample_id: 200 + i, lab_id: '26-' + (1183 + i), injection_dt: '2026-12-01 11:0' + i + ':00' }));
    const qcBody = {
        qc_only: { since: iso(NOW - 90 * MIN), by: 'QC check', reason: 'qc-failed' }, qc_only_ended_at: null,
        lem_uid: 'gc2-agilent-8890', limits: { fetched_at: iso(NOW), age_s: 30, source: 'live' },
        failed: trig,
        verdicts: [trig, { outcome: 'pass', qc_name: 'AF26', injection_dt: '2026-12-01 10:41:00' },
                   { outcome: 'pass', qc_name: 'AF26', injection_dt: '2026-12-01 08:02:00' }],
        batch: { batch_id: 'b1', runs: [q(41, 'pass'), q(42, 'pass'), q(43, null, { started_at: iso(NOW - 9 * MIN) })] },
        cal_runs: [run(31, 31, 'cal', 'ended', 100, { started_at: iso(NOW - 80 * MIN), sample_id: 501 }),
                   run(32, 32, 'cal', 'ended', 100, { started_at: iso(NOW - 60 * MIN), sample_id: 502 }),
                   run(33, 33, 'cal', 'waiting', 100)],
        calibration: { sample_id: 502, saved_by: 'Ryan C (10.0.0.5)', saved_at: iso(NOW - 40 * MIN) },
        samples_before_fail: before, pairing: [], can_end: false, end_reason: 'every QC in the batch has to pass' };
    const qv = RV.fromQcView(qcBody);
    t.eq(qv.qcOnly, { since: iso(NOW - 90 * MIN), by: 'QC check', reason: 'qc-failed' });
    t.eq([qv.qcName, qv.lemUid, qv.lastPassAt, qv.canEnd], ['AF26', 'gc2-agilent-8890', '2026-12-01 10:41:00', false]);
    t.eq(qv.batch.id, 'b1');
    t.eq(qv.batch.runs.length, 3);
    t.eq(qv.calRuns.map(r => r.id), [31, 32, 33]);
    t.eq(qv.calibration.sample_id, 502);
    t.eq(qv.samplesBefore.length, 9);
    t.eq(qv.trigger, trig);
    // the other spellings (a batch as a bare list, trigger, samples_before, qc_name, last_pass_at) read the same
    const alt = RV.fromQcView({ batch: [q(41, 'pass')], trigger: trig, samples_before: before.slice(0, 1),
                                qc_name: 'XQ', last_pass_at: '2026-12-01 09:00:00',
                                calibration: { sample_id: 7, by: 'Ryan C (10.0.0.5)', at: iso(NOW) } });
    t.eq([alt.batch.runs.length, alt.batch.id, alt.qcName, alt.lastPassAt, alt.samplesBefore.length],
        [1, null, 'XQ', '2026-12-01 09:00:00', 1]);
    t.eq(alt.calibration, { sample_id: 7, saved_by: 'Ryan C (10.0.0.5)', saved_at: iso(NOW) });
    t.eq(RV.fromQcView(null), { qcOnly: null, qcOnlyEndedAt: null, qcName: null, lemUid: null, limits: null, trigger: null,
        lastPassAt: null, batch: null, calRuns: [], calibration: null, samplesBefore: [], pairing: [], canEnd: false, endReason: null });

    // ── the banner: the failed cuts against LEM's limits (spec §11) ───────
    t.eq(RV.bannerView(qv, { gcName: 'GC-2' }), {
        title: 'AF26 failed (90% cut): GC-2 is QC only until someone ends it',
        body: 'Only blanks, CAL, QC and test runs can run; customer samples wait. The 9 samples run between the last good QC (10:41 am) and this one need checking.',
        cutsHead: 'AF26 · 1:05 pm', cuts: RV.cutRows(trig) });
    const two = Object.assign({}, qv, { trigger: Object.assign({}, trig, { cuts: [cut('90% Recovery', 1, false), cut('FBP', 1, false)] }),
                                        samplesBefore: before.slice(0, 1), lastPassAt: null });
    t.eq(RV.bannerView(two, { gcName: 'GC-2' }).title, 'AF26 failed (90% and FBP cuts): GC-2 is QC only until someone ends it');
    t.eq(RV.bannerView(two, { gcName: 'GC-2' }).body,
        'Only blanks, CAL, QC and test runs can run; customer samples wait. The 1 sample run between the last good QC and this one needs checking.');
    const byHand = Object.assign({}, qv, { trigger: null, qcOnly: { since: iso(NOW), by: 'Ryan C (10.0.0.5)', reason: 'oven drift' } });
    t.eq(RV.bannerView(byHand, { gcName: 'GC-2' }), { title: 'GC-2 is QC only until someone ends it',
        body: 'Only blanks, CAL, QC and test runs can run; customer samples wait. Started by Ryan C: oven drift.', cutsHead: '', cuts: [] });
    t.eq(RV.bannerView(Object.assign({}, qv, { qcOnly: null }), { gcName: 'GC-2' }), null);
    t.eq(RV.focusTest(qv), '90% Recovery');
    t.eq(RV.focusTest(byHand), null);

    // ── "Get GC-2 back to green": calibrate (optional) → QC → end ─────────
    // CAL 3 waiting keeps stage 1 "on"; with only the two ended CALs it is done
    t.eq(RV.stagesView(qv).map(s => s.state), ['on', 'on', 'todo']);
    const qv2 = Object.assign({}, qv, { calRuns: qv.calRuns.slice(0, 2) });
    t.eq(RV.stagesView(qv2), [{ n: 1, label: 'Calibrate', note: 'optional, repeat', state: 'done' },
                             { n: 2, label: 'QC', note: '', state: 'on' }, { n: 3, label: 'End QC only', note: '', state: 'todo' }]);
    const fresh = Object.assign({}, qv, { calRuns: [], batch: null });
    t.eq(RV.stagesView(fresh).map(s => s.state), ['todo', 'on', 'todo']);
    t.eq(RV.stagesView(Object.assign({}, fresh, { calRuns: [run(33, 33, 'cal', 'running', 100)] })).map(s => s.state), ['on', 'todo', 'todo']);
    const allPass = Object.assign({}, qv2, { batch: { id: 'b1', runs: [q(41, 'pass'), q(42, 'pass'), q(43, 'pass')] } });
    t.eq(RV.stagesView(allPass).map(s => s.state), ['done', 'done', 'on']);

    t.eq(RV.endView(qv), { ok: false, text: 'Every QC in the last batch has to pass: 2 of 3 so far. Ending it is logged with your name.' });
    t.eq(RV.endView(fresh), { ok: false, text: 'Run a QC batch first: every QC in it has to pass.' });
    t.eq(RV.endView(Object.assign({}, qv, { batch: { id: 'b1', runs: [q(41, 'pass'), q(42, 'fail')] } })),
        { ok: false, text: 'A QC in the last batch did not pass: calibrate or run another batch.' });
    t.eq(RV.endView(allPass), { ok: true, text: 'All 3 QCs in the last batch passed. Ending it is logged with your name.' });
    t.eq(RV.endView(Object.assign({}, qv, { batch: { id: 'b2', runs: [q(41, 'pass')] } })),
        { ok: true, text: 'The QC in the last batch passed. Ending it is logged with your name.' });

    // the CAL runs: time, peaks, which is the GC's calibration now, Open on the Calibration page
    t.eq(RV.calRowsView(qv, { iid: 'gc2', gcName: 'GC-2', nowMs: NOW }), [
        { label: 'CAL 1', time: RV.clock12(NOW - 80 * MIN), peaks: 'peaks not saved', current: false, href: '/calibration?instrument=gc2&sample=501' },
        { label: 'CAL 2', time: RV.clock12(NOW - 60 * MIN), peaks: 'saved ' + RV.clock12(NOW - 40 * MIN) + " by Ryan C · GC-2's calibration now",
          current: true, href: '/calibration?instrument=gc2&sample=502' },
        { label: 'CAL 3', time: '', peaks: 'waiting', current: false, href: null }]);
    t.eq(RV.calRowsView(Object.assign({}, qv, { calRuns: [run(34, 34, 'cal', 'ended', 100)] }), { iid: 'gc 2', gcName: 'GC-2', nowMs: NOW }),
        [{ label: 'CAL 1', time: '', peaks: 'result not in the hub yet', current: false, href: null }]);

    // the QC batch: each run's result, the cut that failed before shown
    t.eq(RV.batchRowsView(qv, { qcName: 'AF26', nowMs: NOW, cycleMin: 18, focusTest: '90% Recovery' }), [
        { label: 'AF26 1', time: RV.clock12(NOW - 19 * MIN), result: 'passed · 90% 334.8', tone: 'final' },
        { label: 'AF26 2', time: RV.clock12(NOW - 18 * MIN), result: 'passed · 90% 335.1', tone: 'final' },
        { label: 'AF26 3', time: 'running', result: '~9 min left', tone: 'run' }]);
    t.eq(RV.batchRowsView(Object.assign({}, qv, { batch: { id: 'b', runs: [q(41, 'fail'), q(42, 'no-verdict'), run(44, 44, 'qc', 'ended', 2), run(45, 45, 'qc', 'waiting', 2)] } }),
                          { qcName: 'AF26', nowMs: NOW, cycleMin: 18, focusTest: null }).map(r => [r.result, r.tone]),
        [['failed', 'error'], ['no verdict', 'error'], ['waiting for its result', 'held'], ['waiting', '']]);
    t.eq(RV.batchRowsView(fresh, { qcName: 'AF26', nowMs: NOW }), []);

    // the samples that ran before the failed QC (the hub's list, spec §9)
    t.eq(RV.beforeView(qv), { count: 9, title: 'The 9 samples before the failed QC',
        text: '26-1183 … 26-1191 · their results are kept and marked "ran before a failed QC".' });
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: before.slice(0, 2) })).text,
        '26-1183, 26-1184 · their results are kept and marked "ran before a failed QC".');
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: before.slice(0, 1) })).title, 'The sample before the failed QC');
    t.eq(RV.beforeView(Object.assign({}, qv, { samplesBefore: [] })),
        { count: 0, title: 'No samples before the failed QC', text: 'No customer samples ran between the last good QC and the failed one.' });

    // ── the GC's live state (GET /api/instruments/<iid>/chemstation) ──────
    const csBody = { instrument_id: 'gc2', block: { bridge: 'ok', acq_status: 'STANDBY', method: 'SIMDISB.M', sample: null, abort_supported: false },
                     seen: iso(NOW), age_s: 4, live: true, state: 'STANDBY', since: '2026-12-01 11:22:00', time_in_state_s: 700 };
    const ON = { bridge_enabled: true };
    const cs = RV.fromChemstation(csBody, NOW);
    t.eq([cs.abortSupported, cs.live, cs.ageS, cs.timeInStateS, cs.state, cs.since],
        [false, true, 4, 700, 'STANDBY', '2026-12-01 11:22:00']);
    t.eq(RV.fromChemstation(null, NOW), { block: null, ageS: null, live: null, state: null, since: null,
                                          timeInStateS: null, abortSupported: false, readAt: NOW });
    t.eq(RV.durationWords(42), '42 s');
    t.eq(RV.durationWords(700), '11 min');
    t.eq(RV.durationWords(7500), '2 h 05 min');
    // settings = the GC's cs_settings (from GET …/run-setup); null = not known yet (no bridge check)
    t.eq(RV.gcStateText(cs, NOW + 20000, ON), { text: 'ChemStation STANDBY · method SIMDISB.M · for 12 min', tone: 'final' });
    t.eq(RV.gcStateText(cs, NOW + 20000, null).text, 'ChemStation STANDBY · method SIMDISB.M · for 12 min');
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: Object.assign({}, csBody.block, { acq_status: 'RUN', sample: '26-1187' }) }), NOW), NOW, ON),
        { text: 'ChemStation RUN · method SIMDISB.M · for 11 min · sample 26-1187', tone: 'final' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: Object.assign({}, csBody.block, { acq_status: 'ERROR' }) }), NOW), NOW, ON).tone, 'error');
    t.eq(RV.gcStateText(null, NOW, ON), { text: "No word yet from this GC's PC about ChemStation.", tone: 'held' });
    t.eq(RV.gcStateText(cs, NOW, { bridge_enabled: false }),
        { text: 'The ChemStation bridge is off for this GC: turn it on in Run setup.', tone: '' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: null }), NOW), NOW, ON),
        { text: "The GC PC hasn't reported ChemStation yet.", tone: 'held' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { live: false, age_s: 190 }), NOW), NOW, ON),
        { text: 'No word from the GC PC for 3 min.', tone: 'error' });
    t.eq(RV.gcStateText(RV.fromChemstation(Object.assign({}, csBody, { block: { bridge: 'no-chemstation' } }), NOW), NOW, ON),
        { text: 'ChemStation is not running on the GC PC.', tone: 'error' });

    // ── the instrument card's run line (an /api/instruments row's `chemstation`) ──
    t.eq(RV.cardText({ state: 'RUN', sequence_id: 7, gate_reason: 'run-in-progress', qc_only: false,
                       eta: { finish_at: iso(NOW + 60 * MIN) } }, NOW), 'sequence running · done ~12:34 pm');
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'qc-only', qc_only: true, eta: { on_hold: true } }, NOW), 'QC only · samples wait');
    t.eq(RV.cardText({ sequence_id: 7, gate_reason: 'paused', qc_only: false, eta: { on_hold: true } }, NOW), 'held · paused');
    t.eq(RV.cardText({ state: 'STANDBY', sequence_id: null, qc_only: false }, NOW), 'ChemStation STANDBY · no sequence');
    t.eq(RV.cardText({}, NOW), 'no sequence');
    t.eq(RV.cardText(null, NOW), '');

```

- [ ] **Step 2: Run it and see it fail.**

Run: `node tests/js/run.js`
Expected: FAIL `./run_view.test.js` with `RV.fromQcView is not a function`.

- [ ] **Step 3: Implement.** In `static/js/run_view.js`, add these functions right before the line `    const api = {`:

```js
    // ── the QC view (GET /api/instruments/<iid>/qc) and the QC-only card ───
    const strOrNull = (v) => (typeof v === 'string' && v ? v : null);
    const objOrNull = (v) => (v && typeof v === 'object' && !Array.isArray(v) ? v : null);
    const arrOf = (v) => (Array.isArray(v) ? v.filter(x => x && typeof x === 'object') : []);

    /** GET /api/instruments/<iid>/qc -> the card's model. Reads (lane H qc_check.view):
        qc_only.{since, by, reason}|null, qc_only_ended_at, failed (the verdict that
        started QC only: {outcome, qc_name, injection_dt, at, cuts}), verdicts[] (newest
        first: the last passing QC before `failed` and the QC's name come from them),
        samples_before_fail[].{sample_id, lab_id, injection_dt}, batch ({batch_id, runs}
        or a list of runs), cal_runs[] (runs with sample_id), calibration.{sample_id,
        saved_by|by, saved_at|at}, pairing[], limits, can_end?, end_reason?. Also takes
        trigger, samples_before, qc_name, last_pass_at, lem_uid when present. */
    function fromQcView(body) {
        const b = objOrNull(body) || {};
        const verdicts = arrOf(b.verdicts);
        const trigger = objOrNull(b.failed) || objOrNull(b.trigger);
        const raw = b.batch;
        const batch = Array.isArray(raw) ? { id: null, runs: arrOf(raw) }
            : objOrNull(raw) ? { id: raw.batch_id === undefined ? null : raw.batch_id, runs: arrOf(raw.runs) } : null;
        let lastPass = strOrNull(b.last_pass_at);
        if (!lastPass && trigger && typeof trigger.injection_dt === 'string') {
            const p = verdicts.find(v => v.outcome === 'pass' && typeof v.injection_dt === 'string' && v.injection_dt < trigger.injection_dt);
            lastPass = p ? p.injection_dt : null;
        }
        const cal = objOrNull(b.calibration);
        return {
            qcOnly: objOrNull(b.qc_only), qcOnlyEndedAt: strOrNull(b.qc_only_ended_at),
            qcName: strOrNull(b.qc_name) || (trigger && strOrNull(trigger.qc_name)) || (verdicts[0] && strOrNull(verdicts[0].qc_name)) || null,
            lemUid: strOrNull(b.lem_uid), limits: objOrNull(b.limits), trigger, lastPassAt: lastPass,
            batch, calRuns: arrOf(b.cal_runs),
            calibration: cal ? { sample_id: Number.isInteger(cal.sample_id) ? cal.sample_id : null,
                                 saved_by: strOrNull(cal.saved_by) || strOrNull(cal.by),
                                 saved_at: strOrNull(cal.saved_at) || strOrNull(cal.at) } : null,
            samplesBefore: arrOf(b.samples_before_fail || b.samples_before), pairing: arrOf(b.pairing),
            canEnd: b.can_end === true, endReason: strOrNull(b.end_reason),
        };
    }

    function _failedCuts(verdict) {
        return (verdict && Array.isArray(verdict.cuts) ? verdict.cuts : []).filter(c => c && c.ok !== true);
    }

    /** The test that failed in the verdict that started QC only (the batch rows show it). */
    function focusTest(qc) {
        const bad = qc && qc.trigger && qc.trigger.outcome === 'fail' ? _failedCuts(qc.trigger) : [];
        return bad.length ? String(bad[0].test) : null;
    }

    /** The QC-only banner: {title, body, cutsHead, cuts} or null when QC only is off. */
    function bannerView(qc, ctx) {
        if (!qc || !qc.qcOnly) return null;
        const gc = (ctx && ctx.gcName) || 'This GC';
        const body = 'Only blanks, CAL, QC and test runs can run; customer samples wait.';
        const t = qc.trigger;
        if (t && t.outcome === 'fail') {
            const name = qc.qcName || 'The QC';
            const bad = _failedCuts(t).map(c => shortCut(c.test));
            const n = qc.samplesBefore.length;
            const lastPass = SL.hubClock(qc.lastPassAt);
            const since = lastPass ? 'the last good QC (' + lastPass + ')' : 'the last good QC';
            return {
                title: name + ' failed' + (bad.length ? ' (' + RS.listText(bad) + ' cut' + (bad.length === 1 ? '' : 's') + ')' : '') +
                       ': ' + gc + ' is QC only until someone ends it',
                body: body + (n ? ' The ' + n + ' sample' + (n === 1 ? '' : 's') + ' run between ' + since + ' and this one need' +
                                  (n === 1 ? 's' : '') + ' checking.' : ''),
                cutsHead: name + ' · ' + (SL.hubClock(t.injection_dt) || clock12(ms(t.at))),
                cuts: cutRows(t),
            };
        }
        const who = U.actorName(qc.qcOnly.by) || 'someone';
        const why = pauseReasonText(qc.qcOnly.reason);
        return { title: gc + ' is QC only until someone ends it',
                 body: body + ' Started by ' + who + (why ? ': ' + why : '') + '.', cutsHead: '', cuts: [] };
    }

    const BUSY = ['waiting', 'starting', 'running'];

    /** {ok, text}: QC only ends only when every QC in the newest batch passed (spec §11). */
    function endView(qc) {
        const runs = qc && qc.batch ? qc.batch.runs : [];
        const n = runs.length;
        if (!n) return { ok: false, text: 'Run a QC batch first: every QC in it has to pass.' };
        const passed = runs.filter(r => verdictOf(r) === 'pass').length;
        if (passed === n) {
            return { ok: true, text: (n === 1 ? 'The QC in the last batch passed.' : 'All ' + n + ' QCs in the last batch passed.') +
                                     ' Ending it is logged with your name.' };
        }
        if (runs.some(r => verdictOf(r) === 'fail' || verdictOf(r) === 'no-verdict')) {
            return { ok: false, text: 'A QC in the last batch did not pass: calibrate or run another batch.' };
        }
        return { ok: false, text: 'Every QC in the last batch has to pass: ' + passed + ' of ' + n + ' so far. Ending it is logged with your name.' };
    }

    /** The card's three stages: done | on | todo. */
    function stagesView(qc) {
        const cal = qc ? qc.calRuns : [];
        const batch = qc && qc.batch ? qc.batch.runs : [];
        const calBusy = cal.some(r => BUSY.includes(r.state));
        const calDone = cal.some(r => r.state === 'ended');
        const end = endView(qc);
        return [
            { n: 1, label: 'Calibrate', note: 'optional, repeat', state: calBusy ? 'on' : (calDone ? 'done' : 'todo') },
            { n: 2, label: 'QC', note: '', state: end.ok ? 'done' : ((batch.length || !calBusy) ? 'on' : 'todo') },
            { n: 3, label: 'End QC only', note: '', state: end.ok ? 'on' : 'todo' },
        ];
    }

    /** The CAL runs since QC only began: time, peaks, the GC's calibration now, Open. */
    function calRowsView(qc, ctx) {
        const c = ctx || {};
        const cal = qc && qc.calibration;
        return (qc ? qc.calRuns : []).map((r, i) => {
            const start = ms(r.started_at);
            const isNow = !!(cal && r.sample_id !== null && r.sample_id !== undefined && cal.sample_id === r.sample_id);
            let peaks;
            if (isNow) {
                const who = U.actorName(cal.saved_by);
                peaks = 'saved ' + clock12(ms(cal.saved_at)) + (who ? ' by ' + who : '') + ' · ' + (c.gcName || 'this GC') + "'s calibration now";
            } else if (r.state === 'ended') peaks = Number.isInteger(r.sample_id) ? 'peaks not saved' : 'result not in the hub yet';
            else peaks = BUSY.includes(r.state) ? (r.state === 'waiting' ? 'waiting' : 'running') : String(r.state);
            return { label: 'CAL ' + (i + 1), time: start !== null ? clock12(start) : '', peaks, current: isNow,
                     href: Number.isInteger(r.sample_id)
                         ? '/calibration?instrument=' + encodeURIComponent(c.iid || '') + '&sample=' + r.sample_id : null };
        });
    }

    /** The newest QC batch: each run's time and result (the cut that failed before, when known). */
    function batchRowsView(qc, ctx) {
        const c = ctx || {};
        const name = c.qcName || 'QC';
        return (qc && qc.batch ? qc.batch.runs : []).map((r, i) => {
            const label = name + ' ' + (i + 1);
            const start = ms(r.started_at);
            if (IN_FLIGHT.includes(r.state)) {
                const left = start === null ? null : Math.round(SL.cycleOf(c.cycleMin) - (c.nowMs - start) / 60000);
                return { label, time: 'running', result: left !== null && left > 0 ? '~' + left + ' min left' : 'ending soon', tone: 'run' };
            }
            const time = start !== null ? clock12(start) : '';
            if (r.state === 'waiting') return { label, time, result: 'waiting', tone: '' };
            const v = verdictOf(r);
            const focus = c.focusTest && r.verdict && Array.isArray(r.verdict.cuts)
                ? r.verdict.cuts.find(x => x && x.test === c.focusTest) : null;
            const tail = focus && typeof focus.value === 'number' ? ' · ' + shortCut(focus.test) + ' ' + focus.value.toFixed(1) : '';
            if (v === 'pass') return { label, time, result: 'passed' + tail, tone: 'final' };
            if (v === 'fail') return { label, time, result: 'failed' + tail, tone: 'error' };
            if (v === 'no-verdict') return { label, time, result: 'no verdict', tone: 'error' };
            return { label, time, result: 'waiting for its result', tone: 'held' };
        });
    }

    /** The samples that ran before the failed QC (the hub's list). */
    function beforeView(qc) {
        const list = qc ? qc.samplesBefore : [];
        const n = list.length;
        if (!n) return { count: 0, title: 'No samples before the failed QC', text: 'No customer samples ran between the last good QC and the failed one.' };
        const ids = list.map(s => String(s.lab_id || s.sample_id));
        const span = n <= 3 ? ids.join(', ') : ids[0] + ' … ' + ids[n - 1];
        return { count: n, title: n === 1 ? 'The sample before the failed QC' : 'The ' + n + ' samples before the failed QC',
                 text: span + ' · their results are kept and marked "ran before a failed QC".' };
    }

    // ── the GC's live state (GET /api/instruments/<iid>/chemstation) ──────
    /** -> {block, ageS, live, state, since, timeInStateS, abortSupported, readAt}.
        Reads (lane H): block (the agent's chemstation block), age_s, live, state,
        since, time_in_state_s. The GC's cs_settings come from GET …/run-setup. */
    function fromChemstation(body, readAtMs) {
        const b = objOrNull(body) || {};
        const block = objOrNull(b.block);
        const num = (v) => (typeof v === 'number' && Number.isFinite(v) ? v : null);
        return {
            block, ageS: num(b.age_s), live: b.live === true ? true : (b.live === false ? false : null),
            state: strOrNull(b.state), since: strOrNull(b.since), timeInStateS: num(b.time_in_state_s),
            abortSupported: !!(block && block.abort_supported === true), readAt: readAtMs,
        };
    }

    function durationWords(seconds) {
        const s = Math.max(0, Math.round(seconds));
        if (s < 60) return s + ' s';
        const m = Math.floor(s / 60);
        if (m < 60) return m + ' min';
        return Math.floor(m / 60) + ' h ' + String(m % 60).padStart(2, '0') + ' min';
    }

    const BRIDGE_WORDS = {
        disabled: "The bridge is off on the GC PC (its agent.json).", 'no-chemstation': 'ChemStation is not running on the GC PC.',
        'dde-error': "The GC PC can't talk to ChemStation (a DDE error).", 'cp-busy-stuck': 'ChemStation has been busy for over a minute.',
    };

    /** The GC's live state in one line: {text, tone: ''|final|held|error}.
        settings: the GC's cs_settings (null when not known yet: no bridge check). */
    function gcStateText(cs, nowMs, settings) {
        if (settings && settings.bridge_enabled !== true) {
            return { text: 'The ChemStation bridge is off for this GC: turn it on in Run setup.', tone: '' };
        }
        if (!cs) return { text: "No word yet from this GC's PC about ChemStation.", tone: 'held' };
        const b = cs.block;
        if (!b) return { text: "The GC PC hasn't reported ChemStation yet.", tone: 'held' };
        if (cs.live === false) return { text: 'No word from the GC PC for ' + durationWords(cs.ageS || 0) + '.', tone: 'error' };
        if (b.bridge !== 'ok') return { text: BRIDGE_WORDS[b.bridge] || 'The bridge reports ' + String(b.bridge) + '.', tone: 'error' };
        const parts = ['ChemStation ' + (b.acq_status || 'status unknown')];
        if (b.method) parts.push('method ' + b.method);
        if (cs.timeInStateS !== null) {
            const extra = typeof cs.readAt === 'number' ? Math.max(0, (nowMs - cs.readAt) / 1000) : 0;
            parts.push('for ' + durationWords(cs.timeInStateS + extra));
        }
        if (b.sample) parts.push('sample ' + b.sample);
        return { text: parts.join(' · '), tone: b.acq_status === 'ERROR' || b.acq_status === 'BREAK' ? 'error' : 'final' };
    }

    /** An instrument card's run line from its /api/instruments row's `chemstation`
        (cs_status.live_summary: {state, since, sequence_id, gate_reason, eta, qc_only}). */
    function cardText(s, nowMs) {
        if (!s || typeof s !== 'object') return '';
        const parts = [];
        if (s.qc_only) parts.push('QC only');
        if (s.sequence_id !== null && s.sequence_id !== undefined) {
            const r = s.gate_reason;
            if (!r || r === 'go' || r === 'run-in-progress') parts.push('sequence running');
            else if (r === 'qc-only') parts.push('samples wait');
            else parts.push('held · ' + (HOLD_WORDS[r] || String(r)));
            const fin = s.eta && !s.eta.on_hold ? ms(s.eta.finish_at) : null;
            if (fin !== null) parts.push('done ~' + SL.whenText(fin, nowMs));
        } else {
            if (s.state) parts.push('ChemStation ' + s.state);
            parts.push('no sequence');
        }
        return parts.join(' · ');
    }

```

and replace the `const api = {…};` block with:

```js
    const api = {
        ACTIVE, IN_FLIGHT, NEEDS_PERSON, LEGEND, STATE_WORDS, MARK_WORDS, HOLD_WORDS, REASONS,
        clock12, kindLabel, isActive, verdictOf, fromSequenceView, beforeFailIds, vialStates,
        plannedStarts, isLeased, timelineBlocks, timelineCaption, progress, progressText, etaText,
        statePill, runningPill, leaseText, cycleFromEta,
        pauseReasonText, gateSentence, runMarks, runStatus, runActions, canMove, refusalText, shortCut, cutRows,
        fromQcView, focusTest, bannerView, endView, stagesView, calRowsView, batchRowsView, beforeView,
        fromChemstation, durationWords, gcStateText, cardText,
    };
```

- [ ] **Step 4: Run it.**

Run: `node tests/js/run.js`
Expected: `PASS ./run_view.test.js` and every other file PASS; exit 0. Then `TZ=Asia/Kolkata node tests/js/run.js`: the same.

- [ ] **Step 5: Commit.**

```bash
git add static/js/run_view.js tests/js/run_view.test.js
git commit -m "v9 J: run_view QC-only card, the GC's live state, the instrument card's run line

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Lane done when

```bash
set -o pipefail
node tests/js/run.js                                   # every file PASS, exit 0 (sequence_logic, run_setup_logic, run_view included)
TZ=Pacific/Auckland node tests/js/run.js               # the same: clocks are local, injection times are the hub's digits
test -f tests/fixtures/chemstation/assign_vials_cases.json && node -e "
  const SL=require('./static/js/sequence_logic.js');
  const c=require('./tests/fixtures/chemstation/assign_vials_cases.json');
  console.log(c.length+' shared cases'); for (const x of c) require('assert').deepStrictEqual(SL.assignVials(x.rows,x.settings), x.expect);"
python -m pytest -p no:cacheprovider tests/test_ui_v31_static.py -q   # still green (no new HTML sinks anywhere)
git log --oneline feat/chemstation-bridge.. | grep -c "v9 J:"         # 7
```

## Self-review (against spec §13, §14, §16 and the mockups)

- §13 vial states: empty, loaded and waiting, blank (dashed ring), QC (thick ring), CAL, injecting now, done, ran before a failed QC (amber), failed QC (red), waiting in QC only (dashed amber), two runs on one vial (builder only: `builderTray` `clash`) → `vialStates` states + `kind` ring, `LEGEND`; plus `problem` (a run that needs a person), which §10 requires to be visible. Hovering a run row lights its vial: the cells carry `runIds` and the builder tray's cells their vial, so lane U can map both ways.
- §13 timeline: one block per run in order, "now", the next QC, the finish time → `timelineBlocks`, `timelineCaption`. ETA on hold shows "on hold" and the time it was due; `waiting-qc` is not a hold (the server's `eta.on_hold` decides) → `etaText`.
- §14: "6 of 10 · next: …" (`summaryText`), the instrument page's "Run setup · 6 of 10" (`navText`), who did what (`whoText`), the 60-minute trial needing 1–8 (`trialView`), the switch locked until 1–9 (`controlView`), each control's last try (`tryRows`), the pairing table (`pairingRows`), item 2's "Use '<ChemStation's name>'" (`csNameView`) and item 4's "ChemStation's name for this GC" (`CS_NAME_LABEL`).
- §16 pure logic list: `sequence_logic.js` (vials, clashes, CSV, paste splitting, insert point, duration) ✓; `run_view.js` (vial states, timeline blocks, ETA text, gate reason wording) ✓; `run_setup_logic.js` (checklist wording) ✓.
- Mockups: builder v2's "New Lab IDs go after row N", "also row N", "vial N is used twice", "no vial N (tray has 100)", "N runs · N vials pinned by hand", "done ~… if started now", LabVision greyed "already on this rack"; recovery v3's banner title and body, the stages, "2 of 3 so far", "saved 1:48 by Ryan · GC-2's calibration now", "passed · 90% 334.8"; run setup v2's "needs 7 and 8", "Off · locked until 7, 8 and 9 are done" — all reproduced word for word where the data allows.
- D17 (spec rev 3): `offline` marks, `lease` → `leaseText`/`isLeased`, Remove/Move disabled with the reason, `refusalText('leased')`.

## Critic brief

You review lane J blind: you get the diff of `static/js/sequence_logic.js`, `static/js/run_view.js`, `static/js/run_setup_logic.js`, their three tests and `tests/js/run.js`, the master plan (`docs/superpowers/plans/2026-12-01-v9-chemstation-bridge.md` §3.3, §3.4, §6) and the spec (§7, §10, §11, §13, §14, §16, rev 3 D17). Not the builder's summary. Answer each with a line of code or a test name:

1. Does `assignVials` follow §3.3 rule by rule, including the order (typed and reusable first, then the rest, clash last) and the reusable-on-saved-vial exception? Does the shared case file run in full, failing (not skipping) when missing?
2. Does `vialForInsert` freeze vials (a typed vial in `used` clashes unless it is a reusable kind on its saved vial)? Does `insertVials` count earlier new rows as used?
3. Is every `Decision.reason` (`stopped|control-off|paused|run-in-progress|needs-a-person|waiting-qc|no-limits|qc-only|nothing-to-run|go`) worded, with a way out (`action`) for every hold that needs a person (spec §10 "every hold has a way out")? Is `qc-only` exactly "Customer samples wait: GC-2 is QC only"?
4. Can any function offer a way to pass a QC by hand (spec §17)? (`runActions` on a passed, failed or late QC.)
5. Do the four adapters (`fromSequenceView`, `fromQcView`, `fromChemstation`, `fromChecklist`) survive null, arrays, wrong types and missing keys without throwing? Are they the only readers of raw field names?
6. Are injection times ever passed through `Date` (they are naive hub-local)? Are UTC stamps ever shown without converting?
7. Does any string built here put HTML together (it must not: the page uses textContent)? Any `innerHTML`, `eval`, `new Function`?
8. Do the tests pass under two time zones? Are there assertions that depend on the machine's zone in a way that could flake?
9. D17: is a leased run's Remove/Move refused with the reason, and is `leased` worded?
