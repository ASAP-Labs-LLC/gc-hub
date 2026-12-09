/* sequence_builder.js (v9 lane U): the sequence builder, a sheet over the run
   page (spec §7, §16; the approved builder-v2 mockup): the run order and the
   scan box in one panel, Upload CSV, From LabVision (a drawer by date; v9.6:
   with the person's own LabVision sign-in, asked for in the drawer), vial
   cells (typing pins a vial; clearing unpins), + to add below a row, × to
   remove, drag or arrow keys on the grip to reorder, the tray beside (a row
   lights its vial), the duration and "done ~… if started now", Check & start,
   Save draft, Discard.

   Two modes: "draft" (the GC's one draft, saved on the server as it changes
   once the page is unlocked; until then "Not saved to the hub yet" and Save
   draft, with a copy in this tab's sessionStorage) and "add" (new runs for a
   started sequence: vials are frozen, so a new run takes a vial no run of the
   sequence has used). Rules are lane J's GCSequenceLogic; refusals are worded
   by GCRunView.refusalText. window.GCBuilder.open(opts):
     {mode, iid, gcName, draftId, seqId, used: [vials], settings, qcName,
      calName, gcState: {text, tone}, cycleMin, onDone(reason)}
   Every string is set with textContent. */
(function () {
    'use strict';
    const S = window.GCShell;
    const SL = window.GCSequenceLogic;
    const RV = window.GCRunView;
    const C = window.GCConfirm;
    const LV = window.LVTests;
    const h = S.h;
    const $ = (id) => document.getElementById(id);
    const enc = encodeURIComponent;
    const STORE = 'gc.builder.';
    const KIND_OPTIONS = SL.RUN_KINDS.map(k => [k, RV.kindLabel(k)]);

    let o = null;
    let rows = [];
    let at = null;
    let method = null;
    let methods = [];
    let check = null;
    let cycleMin = null;
    let saved = 'local';
    let saveError = '';
    let problems = [];
    let hlVial = null;
    let saveTimer = null;
    let savePending = false;          // a change not yet sent (scheduleSave .. postDraft)
    let offerClose = false;           // a save on Close failed: "Close without saving" is offered
    let fromCopy = false;             // the rows came from this tab's copy, not the hub
    let saving = null;                // the save in flight (a promise)
    let checkTimer = null;
    let checkSeq = 0;
    let dragFrom = null;
    let closing = false;
    let bSelected = new Set();        // v10.5.1: selected builder row indices for bulk delete
    let bLastSel = null;              // Shift-click anchor in builder table
    let editingLab = null;            // index currently inline-editing its Lab ID (null = none)
    let editingDraft = null;          // unsaved typed text preserved across background render()
    let rerendering = false;          // suppresses focusout caused by tbody.replaceChildren()

    const dlg = $('builder');
    if (!dlg) return;
    const ctx = () => ({ qcName: o.qcName, calName: o.calName });
    const draftMode = () => o && o.mode === 'draft';
    const assigned = () => (draftMode() ? SL.assignVials(rows, o.settings) : SL.insertVials(rows, o.used, o.settings));

    // ── this tab's copy of an unsaved draft (never a password) ──────────────
    function readCopy() {
        try {
            const v = JSON.parse(window.sessionStorage.getItem(STORE + o.iid) || 'null');
            if (!v || !Array.isArray(v.rows)) return null;
            const ok = v.rows.filter(r => r && typeof r.typed === 'string' && SL.RUN_KINDS.includes(r.kind))
                .map(r => ({ typed: r.typed, kind: r.kind, vial: SL.isVial(r.vial) ? r.vial : null }));
            return ok.length ? { rows: ok, method: typeof v.method === 'string' ? v.method : null } : null;
        } catch (_e) { return null; }
    }
    function writeCopy() {
        if (!draftMode()) return;
        try { window.sessionStorage.setItem(STORE + o.iid, JSON.stringify({ rows, method })); } catch (_e) { /* storage off */ }
    }
    function dropCopy() {
        try { window.sessionStorage.removeItem(STORE + o.iid); } catch (_e) { /* storage off */ }
    }

    // ── open / close ────────────────────────────────────────────────────────
    async function open(opts) {
        o = opts;
        rows = [];
        at = null;
        check = null;
        problems = [];
        saved = 'local';
        saveError = '';
        savePending = false;
        saving = null;
        offerClose = false;
        fromCopy = false;
        bSelected = new Set();
        bLastSel = null;
        editingLab = null;
        cycleMin = typeof opts.cycleMin === 'number' ? opts.cycleMin : null;
        method = (opts.settings && opts.settings.default_method) || null;
        $('b-title').textContent = opts.gcName + ' · ' + (draftMode() ? 'New sequence' : 'Add runs to the sequence');
        $('b-start').textContent = draftMode() ? 'Check & start' : 'Add runs';
        for (const id of ['b-save', 'b-discard', 'b-clear']) $(id).hidden = !draftMode();
        $('b-place-wrap').hidden = draftMode();
        $('b-gc-state').textContent = opts.gcState ? opts.gcState.text : '';
        $('b-gc-state').title = opts.gcState ? opts.gcState.text : '';
        $('b-drawer').hidden = true;
        $('b-scan').value = '';
        updateRangePreview();
        resetLabVisionState();
        // a GET that can't reach the hub: the sheet still opens, and says what it could not read
        const unread = [];
        const getOr = async (path, what) => {
            try { return await S.getJSON(path); } catch (e) {
                unread.push(what + " could not be read: the hub can't be reached (" + ((e && e.message) || 'no answer') + ').');
                return { status: 0, body: null };
            }
        };
        const m = await getOr('/api/instruments/' + enc(opts.iid) + '/chemstation/methods', "The GC's methods");
        methods = m.status === 200 && m.body && Array.isArray(m.body.methods) ? m.body.methods : [];
        if (draftMode()) {
            if (opts.draftId !== null && opts.draftId !== undefined) {
                const d = await getOr('/api/sequences/' + opts.draftId, 'The saved draft');
                if (d.status === 200 && d.body) {
                    rows = SL.rowsFromRuns(d.body.runs);
                    // no QC name from LEM now: keep the one the draft was saved with
                    const q = (d.body.runs || []).find(x => x && x.kind === 'qc' && typeof x.name === 'string' && x.name);
                    if (!o.qcName && q) o.qcName = q.name;
                    method = (d.body.sequence && d.body.sequence.method) || method;
                    saved = 'saved';
                }
            }
            // this tab's copy is changes the hub has not got (a save drops it): it wins
            const copy = readCopy();
            if (copy) {
                rows = copy.rows;
                method = copy.method || method;
                saved = 'local';
                fromCopy = true;
            } else if (!rows.length) rows = SL.startRows(ctx());
        }
        problems = unread;
        renderMethod();
        renderLegend();
        render();
        closing = false;
        if (!dlg.open) dlg.showModal();
        $('b-scan').focus();
        if (draftMode()) {
            if (saved !== 'saved') scheduleSave();
            scheduleCheck(0);
        }
    }

    const CLOSE_TEXT = "The hub can't be reached, so the draft is not saved. Close without saving keeps a copy " +
                       'in this tab: the builder offers it back when you open it again.';

    /** Close; a change waiting to be saved (the page unlocked) is saved first. A save
        that fails keeps the sheet open once, saying so, with Save again and "Close
        without saving"; a second × or Escape closes too: never a sheet that can't close. */
    async function close() {
        if (offerClose) { closeWithoutSaving(); return; }
        if (draftMode() && (savePending || saving)) {
            clearTimeout(saveTimer);
            const ok = saving ? await saving : (unlocked() ? await saveDraft() : true);
            if (!ok && saved === 'error') {
                offerClose = true;
                problems = [CLOSE_TEXT];
                render();
                return;
            }
        }
        closing = true;
        if (dlg.open) dlg.close();
    }

    /** Close as it is: this tab's copy (sessionStorage) keeps the rows for next time. */
    function closeWithoutSaving() {
        clearTimeout(saveTimer);
        clearTimeout(checkTimer);
        writeCopy();
        closing = true;
        if (dlg.open) dlg.close();
    }

    // ── render ──────────────────────────────────────────────────────────────
    function renderMethod() {
        const sel = $('b-method');
        const list = methods.slice();
        if (method && !list.includes(method)) list.unshift(method);
        if (!list.length) {
            sel.replaceChildren(h('option', { value: '', text: "No methods from the GC PC yet" }));
            sel.disabled = true;
            return;
        }
        sel.disabled = !draftMode();
        sel.replaceChildren(...list.map(n => h('option', { value: n, text: n })));
        if (!method) method = list[0];
        sel.value = method;
    }

    function renderLegend() {
        const items = [['empty', 'Empty'], ['loaded', 'Sample / test'], ['blank', 'Blank'], ['qc', 'QC'], ['cal', 'CAL'], ['clash', 'Two runs, one vial']];
        $('b-legend').replaceChildren(...items.map(([state, label]) => h('li', {},
            window.GCTray.swatch(state, ['blank', 'qc', 'cal'].includes(state) ? state : null), h('span', { text: label }))));
        const s = o.settings;
        $('b-help').textContent = (draftMode()
            ? 'CSV: one Lab ID per line, or columns Lab ID with optional Vial and Kind. '
            : 'Vials are frozen once a sequence starts: a new run takes a vial no run of it has used. ') +
            'Blank, QC and CAL use ' + o.gcName + "'s saved vials (" + s.blank_vial + ', ' + s.qc_vial + ', ' + s.cal_vial + ').';
    }

    function kindSelect(kind, i) {
        return h('select', { className: 'kind-sel', 'data-k': i, 'aria-label': 'Kind of row ' + (i + 1) },
            ...KIND_OPTIONS.map(([k, label]) => h('option', { value: k, text: label, selected: k === kind ? true : null })));
    }

    function markerRow(middle) {
        return h('tr', { className: 'marker' }, h('td', { colspan: 8 }, h('div', { className: 'marker-line' },
            h('span', { text: '▸ New rows go here' }),
            middle ? h('button', { type: 'button', 'data-end': '1', text: 'add at the end instead' }) : null)));
    }

    function rowEl(r, i, a, note) {
        const pinned = SL.isVial(r.vial);
        const bad = !!(a && a.problem);
        const isSel = bSelected.has(i);
        const editable = r.kind === 'sample' || r.kind === 'test';
        const labText = SL.nameFor(r, ctx()) || '—';
        let labCell;
        if (editable && editingLab === i) {
            const val = editingDraft !== null ? editingDraft : String(r.typed || '');
            labCell = h('td', { className: 'lab' },
                h('input', { type: 'text', className: 'lab-in', 'data-lab-in': i, value: val,
                             'aria-label': 'Edit Lab ID for row ' + (i + 1), autocomplete: 'off', spellcheck: 'false' }));
        } else if (editable) {
            labCell = h('td', { className: 'lab editable', 'data-edit-lab': i, title: 'Click to edit Lab ID', text: labText });
        } else {
            labCell = h('td', { className: 'lab', text: labText });
        }
        return h('tr', { 'data-i': i, 'data-vial': a && SL.isVial(a.vial) ? a.vial : null,
                         'data-testid': 'builder-row', className: isSel ? 'b-selected' : null },
            h('td', {}, h('span', { className: 'row-ctrl' },
                h('input', { type: 'checkbox', 'data-bsel': i, checked: isSel ? true : null,
                             'aria-label': 'Select row ' + (i + 1) }),
                h('button', { type: 'button', className: 'grip', 'data-grip': i, draggable: 'true',
                              'aria-label': 'Move row ' + (i + 1) + ' (arrow keys)',
                              title: 'Drag, or use the arrow keys, to move it', text: '⋮⋮' }))),
            h('td', { className: 'num', text: String(i + 1) }),
            h('td', {}, h('input', { type: 'text', inputmode: 'numeric', 'data-v': i, 'data-testid': 'builder-vial',
                                     className: 'vial-in' + (pinned ? ' set' : '') + (bad ? ' clash' : ''),
                                     value: a && a.vial !== null && a.vial !== undefined ? String(a.vial) : '',
                                     'aria-label': 'Vial for row ' + (i + 1),
                                     title: pinned ? 'Pinned: clear it to follow the run order' : 'Follows the run order: type a number to pin it' })),
            labCell,
            h('td', {}, kindSelect(r.kind, i)),
            h('td', { className: 'b-note' + (note.bad ? ' bad' : ''), text: note.text }),
            h('td', {}, h('button', { type: 'button', className: 'icon', 'data-ins': i, 'aria-label': 'Add below row ' + (i + 1), title: 'Add below this row', text: '+' })),
            h('td', {}, h('button', { type: 'button', className: 'icon', 'data-del': i, 'aria-label': 'Remove row ' + (i + 1), title: 'Remove', text: '×' })));
    }

    function renderSelectionBar() {
        const bar = $('b-sel-bar');
        const quick = dlg.querySelector('.b-quick-adds');
        if (!bar) return;
        // Prune out-of-range indices
        for (const idx of Array.from(bSelected)) {
            if (idx < 0 || idx >= rows.length) bSelected.delete(idx);
        }
        const n = bSelected.size;
        bar.hidden = n === 0;
        if (quick) quick.hidden = n > 0;
        if (n > 0) {
            $('b-sel-count').textContent = n + ' selected';
            $('b-sel-del').textContent = 'Remove selected (' + n + ')';
        }
    }

    function render() {
        const a = assigned();
        const notes = SL.rowNotes(rows, a, o.settings, check, ctx());
        let savedSel = null;
        if (editingLab !== null) {
            const cur = $('b-rows').querySelector('input[data-lab-in="' + editingLab + '"]');
            if (cur) {
                editingDraft = cur.value;
                savedSel = [cur.selectionStart, cur.selectionEnd];
            }
        }
        const body = [];
        rows.forEach((r, i) => {
            if (at !== null && i === at) body.push(markerRow(true));
            body.push(rowEl(r, i, a[i], notes[i]));
        });
        if (at === null) body.push(markerRow(false));
        rerendering = true;
        try {
            $('b-rows').replaceChildren(...body);
            if (editingLab !== null) {
                const inp = $('b-rows').querySelector('input[data-lab-in="' + editingLab + '"]');
                if (inp) {
                    inp.focus();
                    if (savedSel && savedSel[0] !== null) inp.setSelectionRange(savedSel[0], savedSel[1]);
                    else inp.select();
                } else {
                    editingLab = null;
                    editingDraft = null;
                }
            }
        } finally {
            rerendering = false;
        }
        const where = [h('span', { text: SL.markerText(at) })];
        if (at !== null) where.push(h('button', { type: 'button', 'data-end': '1', text: 'Back to the end' }));
        $('b-where').replaceChildren(...where);
        renderSelectionBar();
        $('b-count').textContent = SL.countText(rows, o.settings);
        renderPlace();
        renderTray(a);
        renderDuration();
        renderProblems();
        renderSaved();
    }

    // v10.5.0: "Before the next waiting run" is offered only when every added row is a
    // blank or a test run (the hub refuses others at the front)
    const FRONT_ONLY = 'Only blanks and test runs can go before the next waiting run.';
    function frontOk() { return !draftMode() && RV.frontInsertOk(rows); }
    function renderPlace() {
        if (draftMode()) return;
        const sel = $('b-place');
        const opt = sel.querySelector('option[value="front"]');
        const ok = frontOk();
        if (opt) { opt.disabled = !ok; opt.hidden = !ok; }
        $('b-place-wrap').title = ok ? '' : FRONT_ONLY;
        if (!ok && sel.value === 'front') { sel.value = 'end'; scheduleCheck(0); }
    }
    const placeFront = () => $('b-place').value === 'front' && frontOk();

    // v9.6: the round tray (GCTray, the Run page's own), not turned: nothing is injecting here
    let trayView = null;
    function renderTray(a) {
        const cells = SL.builderTray(rows, a, o.settings, ctx());
        const used = new Set(draftMode() ? [] : o.used);
        if (!trayView) trayView = window.GCTray.create($('b-tray'), { label: 'The tray as this sequence fills it' });
        trayView.draw({ size: SL.withDefaults(o.settings).tray_size, current: null, cells: cells.map(c => {
            const loadedBefore = c.state === 'empty' && used.has(c.vial);
            const state = loadedBefore ? 'loaded' : c.state;
            const title = loadedBefore ? 'Vial ' + c.vial + ': a run of this sequence' : c.title;
            return { vial: c.vial, state, kind: ['blank', 'qc', 'cal'].includes(state) ? state : null, text: title,
                     lines: [title.replace(/^Vial \d+: /, '')] };
        }) });
        trayView.highlight(hlVial);
    }

    function renderDuration() {
        const cyc = cycleMin !== null ? cycleMin : (check && typeof check.cycle_minutes === 'number' ? check.cycle_minutes : null);
        if (draftMode()) {
            const d = SL.buildDuration(rows.length, cyc, Date.now());
            $('b-dur').textContent = d.big;
            $('b-dur-small').textContent = d.small;
        } else {
            $('b-dur').textContent = rows.length ? SL.durationText(rows.length * SL.cycleOf(cyc)) : '';
            $('b-dur-small').textContent = rows.length + ' new run' + (rows.length === 1 ? '' : 's');
        }
    }

    function renderProblems() {
        const global = draftMode() && check && Array.isArray(check.errors)
            ? check.errors.filter(e => e && !Number.isInteger(e.row)).map(e => String(e.message)) : [];
        const all = problems.concat(global.filter(g => !problems.includes(g)));
        $('b-problems').hidden = !all.length;
        $('b-problems').replaceChildren(...all.map(p => h('li', { text: p })));
    }

    function renderSaved() {
        if (!draftMode()) { $('b-saved').textContent = ''; return; }
        const words = { saved: 'Saved to the hub', saving: 'Saving…',
                        local: fromCopy ? "This tab's copy: not saved to the hub yet" : 'Not saved to the hub yet',
                        error: 'Not saved: ' + saveError };
        $('b-saved').textContent = words[saved] || '';
        $('b-save').hidden = saved === 'saved' || saved === 'saving';
        $('b-save').textContent = saved === 'error' ? 'Save again' : 'Save draft';
        $('b-close-anyway').hidden = !offerClose;
    }

    function highlight(vial) {
        if (vial === hlVial) return;
        hlVial = vial;
        if (trayView) trayView.highlight(vial);
    }

    // ── changes ─────────────────────────────────────────────────────────────
    function changed() {
        problems = offerClose ? [CLOSE_TEXT] : [];
        writeCopy();
        render();
        scheduleSave();
        scheduleCheck();
    }

    /** true when the rows were added. */
    function addRows(newRows, what) {
        if (!newRows.length) return false;
        if (rows.length + newRows.length > SL.MAX_RUNS) {
            problems = ['A sequence holds at most ' + SL.MAX_RUNS + ' runs: nothing was added.'];
            render();
            return false;
        }
        const next = SL.addRows(rows, newRows, at);
        rows = next.rows;
        at = next.at;
        S.toast(what || ('Added ' + newRows.length + ' run' + (newRows.length === 1 ? '' : 's') + '.'));
        changed();
        return true;
    }

    function addNames(names, what) {
        addRows(names.map(n => ({ typed: n, kind: 'sample', vial: null })), what);
    }

    function updateRangePreview() {
        const el = $('b-range-preview');
        if (!el) return;
        const p = SL.rangePreviewText($('b-scan').value);
        el.textContent = p.text;
        el.className = 'b-range-preview' + (p.bad ? ' bad' : '');
        el.hidden = !p.text;
    }

    function submitScanText(text, clearInput) {
        const parsed = SL.expandSampleInput(text);
        if (parsed.errors.length) {
            problems = parsed.errors.slice();
            render();
            return false;
        }
        if (clearInput) {
            $('b-scan').value = '';
            updateRangePreview();
        }
        if (!parsed.names.length) return false;
        let what = null;
        if (parsed.expandedCount === 1 && parsed.rangeLabels.length === 1 && SL.splitPaste(text).length === 1) {
            what = 'Added ' + parsed.names.length + ' samples (' + parsed.rangeLabels[0] + ').';
        }
        return addNames(parsed.names, what);
    }

    const unlocked = () => !!(window.GCAdminUnlock && window.GCAdminUnlock.page && window.GCAdminUnlock.page.get());

    function scheduleSave() {
        if (!draftMode()) return;
        saved = 'local';
        savePending = true;
        renderSaved();
        clearTimeout(saveTimer);
        saveTimer = setTimeout(() => { if (unlocked()) saveDraft(); }, 800);
    }

    /** One save at a time: a second call while one is out waits for it, then saves again. */
    function saveDraft() {
        const run = async () => {
            if (saving) await saving;
            clearTimeout(saveTimer);
            savePending = false;
            saved = 'saving';
            renderSaved();
            return postDraft();
        };
        const p = run();
        saving = p;
        p.finally(() => { if (saving === p) saving = null; });
        return p;
    }

    async function postDraft() {
        let r;
        try {
            r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft',
                                  { runs: SL.draftRuns(rows, ctx()), method: method || null }, { quiet: true });
        } catch (_e) {
            saved = 'error';
            saveError = "the hub can't be reached.";
            savePending = true;
            renderSaved();
            return false;
        }
        if (!r || r.status === 403) { saved = 'local'; savePending = true; renderSaved(); return false; }
        if (r.status === 200) {
            saved = 'saved';
            fromCopy = false;
            if (offerClose) { offerClose = false; problems = problems.filter(x => x !== CLOSE_TEXT); render(); }
            if (r.body && r.body.sequence && Number.isInteger(r.body.sequence.id)) o.draftId = r.body.sequence.id;
            dropCopy();
            renderSaved();
            return true;
        }
        saved = 'error';
        saveError = r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('the hub answered HTTP ' + r.status));
        savePending = true;
        renderSaved();
        return false;
    }

    function scheduleCheck(ms) {
        if (!draftMode() && !rows.length) return;
        clearTimeout(checkTimer);
        checkTimer = setTimeout(runCheck, ms === undefined ? 500 : ms);
    }

    /** What /api/sequences/check is asked: the draft's rows; for "Add runs", the
        sequence's runs (o.existing, their own vials) with the new ones in their
        place (offset), each new row on the vial it will get. */
    function checkPayload() {
        if (draftMode()) return { body: SL.checkBody(o.iid, rows, method, ctx()), offset: 0 };
        const ex = o.existing || [];
        const firstWaiting = ex.findIndex(r => r.state === 'waiting');
        const at = placeFront() && firstWaiting >= 0 ? firstWaiting : ex.length;
        const a = assigned();
        const fresh = rows.map((r, i) => ({ name: SL.nameFor(r, ctx()), kind: r.kind, vial: a[i] && SL.isVial(a[i].vial) ? a[i].vial : null }));
        const old = ex.map(r => ({ name: r.name, kind: r.kind, vial: SL.isVial(r.vial) ? r.vial : null }));
        return { body: { instrument_id: o.iid, method: o.method || null, runs: old.slice(0, at).concat(fresh, old.slice(at)) }, offset: at };
    }

    /** "Add runs": only what the check says about the new rows (renumbered from 0). */
    function newRowsOnly(res, offset) {
        const n = rows.length;
        const pick = (list) => (Array.isArray(list) ? list : [])
            .filter(e => e && Number.isInteger(e.row) && e.row >= offset && e.row < offset + n)
            .map(e => ({ row: e.row - offset, message: e.message }));
        const errors = pick(res.errors);
        return { ok: !errors.length, errors, notes: pick(res.notes) };
    }

    async function runCheck() {
        const mine = ++checkSeq;
        const ask = checkPayload();
        try {
            const r = await fetch('/api/sequences/check', {
                method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(ask.body) });
            const res = await window.GCSession.readJson(r);
            if (mine !== checkSeq || !o) return;
            check = res.status === 200 && res.body ? (draftMode() ? res.body : newRowsOnly(res.body, ask.offset)) : null;
            if (!check && res.body && res.body.error) problems = [String(res.body.error)];
        } catch (_e) {
            if (mine !== checkSeq) return;
            check = null;
        }
        render();
    }

    async function startSequence() {
        problems = [];
        const local = SL.canStart(rows, assigned(), method, null, ctx());
        if (!local.ok) { problems = [local.why]; render(); return; }
        clearTimeout(checkTimer);
        await runCheck();
        const c = SL.canStart(rows, assigned(), method, check, ctx());
        if (!c.ok) { problems = [c.why]; render(); return; }
        if (saved !== 'saved' && !(await saveDraft())) {
            if (saved === 'error') { problems = ['Not saved: ' + saveError]; render(); }
            return;
        }
        const r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft/start', {}, { quiet: true });
        if (!r || r.status === 403) return;
        if (r.status === 200) {
            dropCopy();
            S.toast('Started: ' + o.gcName + "'s PC asks for the first vial within a minute.");
            close();
            return;
        }
        problems = [r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'))];
        render();
    }

    async function addToSequence() {
        problems = [];
        const a = assigned();
        if (!rows.length) { problems = ['Add at least one run.']; render(); return; }
        if (a.some(x => x.problem)) { problems = ['Fix the vials marked in red first.']; render(); return; }
        const blank = rows.findIndex(r => (r.kind === 'sample' || r.kind === 'test') && !String(r.typed || '').trim());
        if (blank >= 0) { problems = ['Row ' + (blank + 1) + ' has no name.']; render(); return; }
        const noQc = SL.canStart(rows, a, o.method || 'method', null, ctx());
        if (!noQc.ok) { problems = [noQc.why]; render(); return; }
        // the hub's check first: a problem shows on its row and nothing is sent
        clearTimeout(checkTimer);
        await runCheck();
        if (check && check.errors.length) {
            const e = check.errors[0];
            problems = ['Row ' + (e.row + 1) + ': ' + e.message];
            render();
            return;
        }
        const r = await S.adminPost('/api/admin/sequences/' + o.seqId + '/runs',
            { insert: { rows: SL.draftRuns(rows, ctx()), front: placeFront() } }, { quiet: true });
        if (!r || r.status === 403) return;
        if (r.status === 200) {
            S.toast(rows.length + ' run' + (rows.length === 1 ? '' : 's') + ' added.');
            close();
            return;
        }
        problems = [r.status === 409 ? RV.refusalText(r.body) : ((r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.'))];
        render();
    }

    async function discard() {
        const a = await C.ask({ title: 'Discard this draft?', danger: true, ok: 'Discard', text: 'Its runs are deleted. Nothing has run.' });
        if (!a) return;
        // no save may follow (or race) a discard: it would bring the draft back
        clearTimeout(saveTimer);
        savePending = false;
        if (saving) await saving;
        dropCopy();
        if (o.draftId !== null && o.draftId !== undefined) {
            let r;
            try {
                r = await S.adminPost('/api/admin/instruments/' + enc(o.iid) + '/draft/discard', {}, { quiet: true });
            } catch (e) {
                problems = ["Not discarded: the hub can't be reached (" + ((e && e.message) || 'no answer') + ').'];
                render();
                return;
            }
            if (!r || r.status === 403) return;
            if (r.status !== 200 && r.status !== 404) {
                problems = [(r.body && r.body.error) || ('The hub answered HTTP ' + r.status + '.')];
                render();
                return;
            }
        }
        S.toast('Draft discarded.');
        offerClose = false;
        closing = true;
        if (dlg.open) dlg.close();
    }

    // ── LabVision by date / range (v10.5.1 redesigned compact drawer) ──────
    function today() {
        const t = window.GCLive && window.GCLive.serverToday && window.GCLive.serverToday();
        if (t) return t;
        const d = new Date();
        return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
    }

    function isoDaysAgo(daysAgo) {
        const base = today();
        const parts = base.split('-').map(n => parseInt(n, 10));
        const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] - daysAgo));
        return dt.getUTCFullYear() + '-' + String(dt.getUTCMonth() + 1).padStart(2, '0') + '-' + String(dt.getUTCDate()).padStart(2, '0');
    }

    function shortDayLabel(isoText) {
        if (typeof isoText !== 'string') return '';
        const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(isoText.trim());
        if (!m) return '';
        const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
        const mon = months[parseInt(m[2], 10) - 1] || '';
        return mon ? mon + ' ' + parseInt(m[3], 10) : '';
    }

    // v9.6: LabVision lists its samples only for the person's own sign-in. The hub
    // keeps it for the hub session; when there is none (the break-glass, a hub
    // restart) or LabVision ended it, the drawer says so and signs in right here
    // (POST /api/labvision/sign-in: the hub session stays as it is), then asks again.
    // v10.2: per-GC chosen tests (GET/POST /api/instruments/<iid>/labvision/tests)
    // and LabVision's test list (GET /api/labvision/tests), pure parts in LVTests.
    // v10.5.1: date-range presets, Lab ID filter, Ready-only toggle, Shift-click
    // range select, compact single-line test badges, and automatic alias expansion.
    let lvScan = null;
    let lvBusy = false;
    let lvChoice = null;
    let lvSeq = 0;
    let lvRangeMode = '2d';           // 'today' | 'yesterday' | '2d' | '7d' | 'custom'
    let lvCustomDate = '';
    let lvFind = '';
    let lvHideOff = false;
    let lvLastBody = null;
    let lvChecked = new Set();
    let lvLastClickId = null;
    let lvtSeq = 0;
    let lvtItems = [];
    let lvtPicked = new Set();
    let lvtTouched = false;
    let lvtSaving = false;
    let lvtSaveErr = '';
    let lvtFind = '';
    let lvtOnlyPicked = false;

    function currentTests() {
        return (lvChoice && Array.isArray(lvChoice.tests) && lvChoice.tests.length) ? lvChoice.tests : null;
    }
    function renderTestsButton() {
        const btn = $('lv-tests-btn');
        if (!btn || !LV) return;
        const tests = currentTests();
        btn.textContent = LV.buttonText(tests);
        btn.setAttribute('aria-label', LV.buttonLabel(tests, o && (o.gcName || o.iid)));
    }
    function lvDateBounds() {
        const t = today();
        if (lvRangeMode === 'today') return { start: t, end: t };
        if (lvRangeMode === 'yesterday') { const y = isoDaysAgo(1); return { start: y, end: y }; }
        if (lvRangeMode === '7d') return { start: isoDaysAgo(6), end: t };
        if (lvRangeMode === 'custom' && lvCustomDate) return { start: lvCustomDate, end: lvCustomDate };
        return { start: isoDaysAgo(1), end: t };  // default '2d': Yesterday + Today
    }
    function syncPresetButtons() {
        dlg.querySelectorAll('.lv-preset').forEach(btn => {
            btn.setAttribute('aria-pressed', btn.dataset.lvRange === lvRangeMode ? 'true' : 'false');
        });
        const bounds = lvDateBounds();
        if ($('lv-date')) $('lv-date').value = bounds.end;
    }
    function resetLabVisionState() {
        lvChoice = null;
        lvLastBody = null;
        lvChecked = new Set();
        lvLastClickId = null;
        lvFind = '';
        lvHideOff = false;
        lvRangeMode = '2d';
        lvCustomDate = '';
        lvSeq += 1;
        lvtSeq += 1;
        lvtSaving = false;
        lvtOnlyPicked = false;
        const lvDlg = $('lv-tests-dialog');
        if (lvDlg && lvDlg.open) lvDlg.close();
        if ($('lv-saved-line')) {
            $('lv-saved-line').textContent = '';
            $('lv-saved-line').hidden = true;
        }
        if ($('lv-summary')) $('lv-summary').textContent = '';
        if ($('lv-find')) $('lv-find').value = '';
        if ($('lv-hide-off')) $('lv-hide-off').checked = false;
        renderTestsButton();
    }
    async function loadLabVisionChoice() {
        if (!o) return null;
        const iid = o.iid;
        try {
            const r = await S.getJSON('/api/instruments/' + enc(iid) + '/labvision/tests');
            if (!o || o.iid !== iid) return null;
            if (r.status === 200 && r.body && Array.isArray(r.body.tests)) {
                lvChoice = r.body;
                renderTestsButton();
                return lvChoice;
            }
        } catch (_e) { /* keep existing button text */ }
        return lvChoice;
    }
    function lvSay(text, bad) {
        $('lv-msg').textContent = text || '';
        $('lv-msg').className = 'lv-msg' + (bad ? ' err' : '');
    }
    function showSignIn(why, signIn, focusCard) {
        const box = $('lv-signin');
        const can = !!(signIn && signIn.can_sign_in);
        box.hidden = false;
        $('lv-why').textContent = why;
        $('lv-card').hidden = !can;
        $('lv-form').hidden = !can;
        if (can && !lvScan && window.GCCardScan) {
            lvScan = window.GCCardScan.attach({ card: $('lv-card'), scope: box, onCard: (code) => lvSignIn({ code }) });
        }
        if (can && focusCard) $('lv-card').focus();
    }
    function hideSignIn() {
        $('lv-signin').hidden = true;
        lvSay('');
    }
    async function lvSignIn(body) {
        if (lvBusy) return;
        lvBusy = true;
        $('lv-go').disabled = true;
        lvSay('Signing in to LabVision…');
        try {
            const r = await fetch('/api/labvision/sign-in', {
                method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(body) });
            const j = (await window.GCSession.readJson(r)).body || {};
            if (r.ok && !j.error) {
                hideSignIn();
                S.toast('Signed in to LabVision as ' + (j.name || 'you') + '.');
                loadLabVision();
                return;
            }
            lvSay(j.error || ('The hub answered HTTP ' + r.status + '.'), true);
        } catch (e) {
            lvSay("The hub can't be reached (" + ((e && e.message) || 'no answer') + '). Try again.', true);
        } finally {
            lvBusy = false;
            $('lv-go').disabled = false;
        }
    }

    function updateLvFooter() {
        const boxes = Array.from($('lv-list').querySelectorAll('input[data-lv]:not([disabled])'));
        const visChecked = boxes.filter(b => b.checked).length;
        const allEl = $('lv-all');
        if (allEl) {
            allEl.disabled = boxes.length === 0;
            allEl.checked = boxes.length > 0 && visChecked === boxes.length;
            allEl.indeterminate = visChecked > 0 && visChecked < boxes.length;
        }
        const addBtn = $('lv-add');
        if (addBtn) {
            const n = lvChecked.size;
            addBtn.textContent = n > 0 ? 'Add ' + n : 'Add';
            addBtn.disabled = n === 0;
        }
    }

    function renderLabVisionList() {
        const list = $('lv-list');
        const body = lvLastBody;
        if (!body) {
            if ($('lv-summary')) $('lv-summary').textContent = '';
            updateLvFooter();
            return;
        }
        const activeTests = (Array.isArray(body.tests) && body.tests.length)
            ? body.tests : (currentTests() || (LV ? LV.DEFAULT : ['D2887']));
        const expandedTests = Array.isArray(body.expanded_tests) ? body.expanded_tests : [];
        const rawByLab = new Map();
        for (const s of (Array.isArray(body.samples) ? body.samples : [])) {
            if (s && typeof s.lab_id === 'string') {
                rawByLab.set(s.lab_id.trim().toLowerCase(), s);
            }
        }
        const allItems = SL.labvisionItems(body.samples, rows);
        const readyIds = new Set(allItems.filter(it => !it.off).map(it => it.lab_id));
        // Drop any checked ID that is no longer available/ready
        for (const id of Array.from(lvChecked)) {
            if (!readyIds.has(id)) lvChecked.delete(id);
        }
        const readyCount = readyIds.size;
        const q = lvFind.trim().toLowerCase();
        const visible = allItems.filter(it => {
            if (lvHideOff && it.off) return false;
            if (q && it.lab_id.toLowerCase().indexOf(q) === -1) return false;
            return true;
        });

        const summaryEl = $('lv-summary');
        if (summaryEl) {
            if (!allItems.length) {
                summaryEl.textContent = '0 samples';
            } else if (visible.length !== allItems.length) {
                summaryEl.textContent = 'Showing ' + visible.length + ' of ' + allItems.length + ' · ' + readyCount + ' ready';
            } else {
                summaryEl.textContent = allItems.length + (allItems.length === 1 ? ' sample' : ' samples') + ' · ' + readyCount + ' ready';
            }
            summaryEl.title = expandedTests.length
                ? 'Includes ' + expandedTests.length + ' merged LabVision test ' + (expandedTests.length === 1 ? 'alias' : 'aliases') + '.'
                : '';
        }

        if (!allItems.length) {
            const bounds = lvDateBounds();
            const baseMsg = LV ? LV.emptyListText(activeTests) : 'No matching samples were logged.';
            list.replaceChildren(h('li', { className: 'empty',
                text: bounds.start !== bounds.end ? baseMsg.replace('that day', 'in that range') : baseMsg }));
            updateLvFooter();
            return;
        }
        if (!visible.length) {
            list.replaceChildren(h('li', { className: 'empty',
                text: q ? 'No Lab ID matches "' + lvFind.trim() + '".' : 'All samples in this range are already added or run.' }));
            updateLvFooter();
            return;
        }

        const bounds = lvDateBounds();
        const multiDay = bounds.start !== bounds.end;
        list.replaceChildren(...visible.map(it => {
            const raw = rawByLab.get(it.lab_id.toLowerCase()) || {};
            const sum = LV ? LV.summarizeSampleTests(raw.tests, activeTests, expandedTests) : { badge: '', title: '' };
            const isChecked = !it.off && lvChecked.has(it.lab_id);
            const rightTags = [];
            if (raw.rerun) rightTags.push(h('span', { className: 'lv-tag addon', text: 'Add-on', title: 'Pending add-on or re-run test in LabVision' }));
            if (raw.resulted && !it.off) rightTags.push(h('span', { className: 'lv-tag', text: 'Resulted', title: 'Already has a result recorded in LabVision' }));
            if (sum.badge) rightTags.push(h('span', { className: 'lv-tag', text: sum.badge, title: sum.title }));

            const whenLabel = multiDay && raw.logged_at
                ? shortDayLabel(raw.logged_at)
                : (it.logged || '');
            const whenTitle = raw.logged_at ? 'Logged ' + raw.logged_at : '';
            const subText = it.off ? (whenLabel ? it.off + ' · ' + whenLabel : it.off) : '';

            return h('li', {}, h('label', {
                className: (it.off ? 'off' : '') + (isChecked ? ' checked' : ''),
                title: [sum.title || it.lab_id, whenTitle].filter(Boolean).join(' — '),
            },
                h('input', { type: 'checkbox', 'data-lv': it.lab_id, disabled: it.off ? true : null, checked: isChecked ? true : null }),
                h('span', { className: 'lv-row-main' },
                    h('span', { className: 'lv-row-line' },
                        h('span', { className: 'lv-id', text: it.lab_id }),
                        !it.off && whenLabel ? h('span', { className: 'lv-when', text: whenLabel }) : null,
                        rightTags.length ? h('span', { className: 'lv-row-right' }, ...rightTags) : null),
                    subText ? h('span', { className: 'sub', text: subText }) : null)));
        }));
        updateLvFooter();
    }

    async function loadLabVision(opened) {
        const mine = ++lvSeq;
        const iid = o ? o.iid : '';
        const list = $('lv-list');
        lvLastBody = null;
        if ($('lv-summary')) $('lv-summary').textContent = '';
        list.replaceChildren(h('li', { className: 'empty', text: 'Asking LabVision…' }));
        updateLvFooter();
        const bounds = lvDateBounds();
        let r;
        try {
            const qs = (bounds.start === bounds.end
                ? 'date=' + enc(bounds.start)
                : 'start=' + enc(bounds.start) + '&end=' + enc(bounds.end))
                + (iid ? '&instrument=' + enc(iid) : '');
            r = await S.getJSON('/api/labvision/samples?' + qs);
        } catch (e) {
            if (mine !== lvSeq) return;
            list.replaceChildren(h('li', { className: 'empty', text: "The hub can't be reached (" + ((e && e.message) || 'no answer') +
                                                                      '). Scan or paste the Lab IDs instead.' }));
            return;
        }
        if (mine !== lvSeq || !o || o.iid !== iid) return;
        const body = r.body || {};
        if (r.status === 200 && Array.isArray(body.tests) && body.tests.length) {
            if (!lvChoice) {
                lvChoice = { instrument_id: iid, tests: body.tests.slice(), saved: false, by: null, at: null };
                renderTestsButton();
            }
        }
        if (r.status === 200 && body.sign_in) {
            // the words say why; a list kept from earlier still shows under them
            showSignIn(String(body.error || 'Sign in to LabVision to see its samples.'), body.sign_in, opened === true);
            if (!(body.samples || []).length) {
                list.replaceChildren(h('li', { className: 'empty', text: body.sign_in.can_sign_in
                    ? 'Its samples show here once you are signed in. Or scan or paste the Lab IDs instead.'
                    : 'Scan or paste the Lab IDs instead.' }));
                return;
            }
        } else hideSignIn();
        if (r.status !== 200 || (body.error && !body.sign_in)) {
            list.replaceChildren(h('li', { className: 'empty', text: body.error ? String(body.error)
                : "LabVision didn't answer (HTTP " + r.status + '). Scan or paste the Lab IDs instead.' }));
            return;
        }
        lvLastBody = body;
        renderLabVisionList();
    }

    function openLabVision() {
        lvChecked = new Set();
        lvLastClickId = null;
        lvFind = '';
        if ($('lv-find')) $('lv-find').value = '';
        if ($('lv-hide-off')) $('lv-hide-off').checked = lvHideOff;
        syncPresetButtons();
        $('lv-all').checked = false;
        if ($('lv-saved-line')) {
            $('lv-saved-line').textContent = '';
            $('lv-saved-line').hidden = true;
        }
        renderTestsButton();
        $('b-drawer').hidden = false;
        if ($('lv-find')) $('lv-find').focus(); else $('lv-date').focus();
        loadLabVisionChoice();
        loadLabVision(true);
    }

    // ── LabVision tests picker popup (v10.2, v10.5.1) ──────────────────────
    function renderPickerState() {
        if (!LV) return;
        const st = LV.choiceState(Array.from(lvtPicked));
        $('lvt-count').textContent = st.text;
        const err = lvtSaveErr || st.error || '';
        $('lvt-err').textContent = err;
        $('lvt-err').hidden = !err;
        $('lvt-save').disabled = !st.ok || lvtSaving;
    }

    function visiblePickerItems() {
        if (!LV) return [];
        let shown = LV.filterItems(lvtItems, lvtFind);
        if (lvtOnlyPicked) shown = shown.filter(it => lvtPicked.has(it.name));
        return shown;
    }

    function renderPickerList() {
        if (!LV) return;
        const list = $('lvt-list');
        const active = document.activeElement;
        const activeName = (active && active.closest && active.closest('#lvt-list') && active.type === 'checkbox')
            ? active.value : null;
        $('lvt-find-wrap').hidden = !LV.showFind(lvtItems.length);
        const shown = visiblePickerItems();
        if (!shown.length && (lvtFind.trim() || lvtOnlyPicked)) {
            list.replaceChildren(h('li', { className: 'empty',
                text: lvtFind.trim() ? LV.noMatchText(lvtFind.trim()) : 'No tests selected.' }));
            return;
        }
        list.replaceChildren(...shown.map(it => {
            const miss = LV.missingText(it);
            return h('li', {}, h('label', {},
                h('input', { type: 'checkbox', value: it.name, checked: lvtPicked.has(it.name) ? true : null }),
                h('span', {},
                    h('span', { className: 'lvt-name', text: it.name }),
                    miss ? h('span', { className: 'lvt-miss', text: miss }) : null)));
        }));
        if (activeName !== null) {
            const same = Array.from(list.querySelectorAll('input[type="checkbox"]')).find(cb => cb.value === activeName);
            if (same) same.focus();
        }
    }

    function closeTestsPicker() {
        const lvDlg = $('lv-tests-dialog');
        if (lvDlg && lvDlg.open) lvDlg.close();
        if ($('lv-tests-btn') && !$('b-drawer').hidden) $('lv-tests-btn').focus();
    }

    async function openTestsPicker() {
        const lvDlg = $('lv-tests-dialog');
        if (!lvDlg || !LV || !o) return;
        const mine = ++lvtSeq;
        const iid = o.iid;
        const gcLabel = o.gcName || o.iid;
        lvtTouched = false;
        lvtSaving = false;
        lvtSaveErr = '';
        lvtFind = '';
        lvtOnlyPicked = false;
        $('lvt-find').value = '';
        if ($('lvt-only-picked')) $('lvt-only-picked').checked = false;
        $('lvt-title').textContent = 'LabVision tests for ' + gcLabel;
        const initialSaved = (lvChoice && Array.isArray(lvChoice.tests) && lvChoice.tests.length)
            ? lvChoice.tests.slice() : LV.DEFAULT.slice();
        lvtPicked = new Set(initialSaved);
        lvtItems = LV.pickerItems(null, initialSaved, false);
        $('lvt-who').textContent = LV.savedText(lvChoice, gcLabel);
        const loadingNote = LV.noteText(null, null);
        $('lvt-note').textContent = loadingNote;
        $('lvt-note').hidden = !loadingNote;
        renderPickerList();
        renderPickerState();
        if (!lvDlg.open) {
            if (typeof lvDlg.showModal === 'function') lvDlg.showModal(); else lvDlg.setAttribute('open', '');
        }
        const firstBox = $('lvt-list').querySelector('input[type="checkbox"]');
        (firstBox || $('lvt-cancel')).focus();

        const choiceP = S.getJSON('/api/instruments/' + enc(iid) + '/labvision/tests')
            .catch(() => ({ status: 0, body: null }));
        const availP = S.getJSON('/api/labvision/tests')
            .then(r => {
                if (r.status === 200) return { ans: r.body || null, netErr: null };
                if (r.body && r.body.error) return { ans: r.body, netErr: null };
                return { ans: null, netErr: 'The hub answered HTTP ' + r.status + '.' };
            })
            .catch(e => ({ ans: null, netErr: "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').' }));

        const [cRes, aRes] = await Promise.all([choiceP, availP]);
        if (mine !== lvtSeq || !o || o.iid !== iid || !lvDlg.open) return;

        let savedNow = initialSaved;
        if (cRes.status === 200 && cRes.body && Array.isArray(cRes.body.tests)) {
            lvChoice = cRes.body;
            savedNow = lvChoice.tests.slice();
            renderTestsButton();
            if (!lvtTouched) lvtPicked = new Set(savedNow);
        }
        $('lvt-who').textContent = LV.savedText(lvChoice, gcLabel);

        const note = LV.noteText(aRes.ans, aRes.netErr);
        $('lvt-note').textContent = note;
        $('lvt-note').hidden = !note;
        const ok = LV.listRead(aRes.ans);
        lvtItems = LV.pickerItems(ok ? aRes.ans.tests : null, savedNow, ok);
        renderPickerList();
        renderPickerState();
    }

    async function saveTestsPicker(ev) {
        ev.preventDefault();
        if (lvtSaving || !LV || !o) return;
        const picked = Array.from(lvtPicked);
        const c = LV.clean(picked);
        if (c.error) { lvtSaveErr = c.error; renderPickerState(); return; }
        const currentSaved = (lvChoice && Array.isArray(lvChoice.tests)) ? lvChoice.tests : LV.DEFAULT;
        if (LV.sameChoice(c.tests, currentSaved)) {
            closeTestsPicker();
            return;
        }
        lvtSaving = true;
        lvtSaveErr = '';
        renderPickerState();
        const iid = o.iid;
        const gcLabel = o.gcName || o.iid;
        try {
            const r = await fetch('/api/instruments/' + enc(iid) + '/labvision/tests', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
                body: JSON.stringify(LV.postBody(picked)),
            });
            const res = await window.GCSession.readJson(r);
            if (!o || o.iid !== iid) return;
            if (res.status === 200 && res.body && Array.isArray(res.body.tests)) {
                lvChoice = res.body;
                renderTestsButton();
                const line = LV.savedLine(gcLabel, res.body.tests);
                if ($('lv-saved-line')) {
                    $('lv-saved-line').textContent = line;
                    $('lv-saved-line').title = res.body.tests.join(', ');
                    $('lv-saved-line').hidden = false;
                }
                S.toast(line);
                lvtSaving = false;
                closeTestsPicker();
                loadLabVision(false);
                return;
            }
            lvtSaveErr = (res.body && res.body.error) || ('The hub answered HTTP ' + res.status + '.');
        } catch (e) {
            lvtSaveErr = "The hub can't be reached (" + ((e && e.message) || 'no answer') + ').';
        } finally {
            lvtSaving = false;
            renderPickerState();
        }
    }

    // ── wiring ──────────────────────────────────────────────────────────────
    const scan = $('b-scan');
    scan.addEventListener('input', updateRangePreview);
    scan.addEventListener('keydown', (ev) => {
        if (ev.key !== 'Enter') return;
        ev.preventDefault();
        submitScanText(scan.value, true);
    });
    scan.addEventListener('paste', (ev) => {
        const text = (ev.clipboardData && ev.clipboardData.getData('text/plain')) || '';
        if (!/[\r\n,;\t]/.test(text)) return;
        ev.preventDefault();
        submitScanText(text, false);
    });

    // Quick-insert Blank / QC / CAL buttons
    if ($('b-add-blank')) $('b-add-blank').addEventListener('click', () => {
        if (!o) return;
        addRows([{ typed: 'Blank', kind: 'blank', vial: null }], 'Added a Blank.');
    });
    if ($('b-add-qc')) $('b-add-qc').addEventListener('click', () => {
        if (!o) return;
        addRows([{ typed: o.qcName || '', kind: 'qc', vial: null }], 'Added the QC sample.');
    });
    if ($('b-add-cal')) $('b-add-cal').addEventListener('click', () => {
        if (!o) return;
        addRows([{ typed: o.calName || 'CAL', kind: 'cal', vial: null }], 'Added the CAL standard.');
    });

    // Builder multi-select bulk actions
    if ($('b-sel-clear')) $('b-sel-clear').addEventListener('click', () => {
        bSelected.clear();
        bLastSel = null;
        render();
    });
    if ($('b-sel-del')) $('b-sel-del').addEventListener('click', () => {
        if (!bSelected.size) return;
        const idxs = Array.from(bSelected).sort((a, b) => b - a);
        let nextRows = rows.slice();
        let nextAt = at;
        for (const idx of idxs) {
            const res = SL.removeRow(nextRows, idx, nextAt);
            nextRows = res.rows;
            nextAt = res.at;
        }
        rows = nextRows;
        at = nextAt;
        const removed = idxs.length;
        bSelected.clear();
        bLastSel = null;
        editingLab = null;
        S.toast('Removed ' + removed + ' row' + (removed === 1 ? '' : 's') + '.');
        changed();
    });

    $('b-csv-btn').addEventListener('click', () => $('b-csv').click());
    $('b-csv').addEventListener('change', () => {
        const input = $('b-csv');
        const file = input.files && input.files[0];
        if (!file) return;
        const reader = new FileReader();
        reader.onload = () => {
            // parseCsv refuses a whole file (over 200 rows, a cell over 1000 characters, too
            // large) with rows [] and one error, and drops a bad row with its own error
            const parsed = SL.parseCsv(String(reader.result || ''));
            const errs = parsed.errors.map(e => file.name + ': ' + e);
            if (!parsed.rows.length) {
                problems = errs.length ? errs : [file.name + ': no Lab IDs were found.'];
                render();
            } else if (addRows(parsed.rows.map(r => ({ typed: r.name, kind: r.kind || 'sample', vial: r.vial })),
                               'CSV ' + file.name + ': ' + parsed.rows.length + ' row' + (parsed.rows.length === 1 ? '' : 's') + ' added.')
                       && errs.length) {
                problems = errs;
                render();
            }
            input.value = '';
        };
        reader.readAsText(file);
    });

    $('b-lv-btn').addEventListener('click', openLabVision);
    const bTools = $('b-tools') || dlg.querySelector('.b-tools');
    if (bTools && !$('b-autoqc-btn')) {
        const autoQcSelect = h('select', {
            id: 'b-autoqc-every',
            className: 'b-autoqc-sel',
            'data-testid': 'builder-autoqc-every',
            'aria-label': 'Auto-QC every N samples',
            title: 'Insert a QC after this many consecutive samples',
        },
            h('option', { value: '10', text: 'Auto-QC: every 10' }),
            h('option', { value: '15', text: 'Auto-QC: every 15' }),
            h('option', { value: '20', text: 'Auto-QC: every 20' }));
        const autoQcBtn = h('button', {
            type: 'button',
            className: 'btn btn-sm',
            id: 'b-autoqc-btn',
            'data-testid': 'builder-autoqc-btn',
            text: 'Insert QCs',
        });
        autoQcBtn.addEventListener('click', () => {
            if (!o) return;
            const everyN = parseInt(autoQcSelect.value, 10) || 10;
            const nextRaw = SL.insertQcEvery(rows, everyN, o.qcName || 'QC');
            const added = nextRaw.length - rows.length;
            if (!added) {
                S.toast('No QC runs needed for every ' + everyN + ' samples.');
                return;
            }
            if (nextRaw.length > SL.MAX_RUNS) {
                problems = ['A sequence holds at most ' + SL.MAX_RUNS + ' runs: nothing was added.'];
                render();
                return;
            }
            rows = nextRaw.map(r => (typeof r.typed === 'string'
                ? r
                : { typed: o.qcName || '', kind: r.kind, vial: r.vial }));
            at = null;
            bSelected.clear();
            S.toast('Inserted ' + added + ' QC run' + (added === 1 ? '' : 's') + ' (every ' + everyN + ' samples).');
            changed();
        });
        bTools.append(autoQcSelect, autoQcBtn);
    }

    // LabVision drawer controls
    if ($('lv-tests-btn')) $('lv-tests-btn').addEventListener('click', openTestsPicker);
    if ($('lvt-cancel')) $('lvt-cancel').addEventListener('click', closeTestsPicker);
    if ($('lvt-form')) $('lvt-form').addEventListener('submit', saveTestsPicker);
    if ($('lvt-find')) $('lvt-find').addEventListener('input', () => { lvtFind = $('lvt-find').value; renderPickerList(); });
    if ($('lvt-only-picked')) $('lvt-only-picked').addEventListener('change', () => {
        lvtOnlyPicked = $('lvt-only-picked').checked;
        renderPickerList();
    });
    if ($('lvt-sel-vis')) $('lvt-sel-vis').addEventListener('click', () => {
        if (!LV) return;
        lvtTouched = true;
        lvtSaveErr = '';
        let capped = false;
        for (const it of visiblePickerItems()) {
            if (lvtPicked.has(it.name)) continue;
            if (lvtPicked.size >= LV.MAX_TESTS) { capped = true; break; }
            lvtPicked.add(it.name);
        }
        if (capped) S.toast('Selected up to ' + LV.MAX_TESTS + ' tests (the maximum).');
        renderPickerList();
        renderPickerState();
    });
    if ($('lvt-clr-vis')) $('lvt-clr-vis').addEventListener('click', () => {
        lvtTouched = true;
        lvtSaveErr = '';
        for (const it of visiblePickerItems()) lvtPicked.delete(it.name);
        renderPickerList();
        renderPickerState();
    });
    if ($('lvt-list')) $('lvt-list').addEventListener('change', (ev) => {
        const cb = ev.target;
        if (!cb || cb.type !== 'checkbox') return;
        lvtTouched = true;
        lvtSaveErr = '';
        if (cb.checked) lvtPicked.add(cb.value); else lvtPicked.delete(cb.value);
        renderPickerState();
    });
    if ($('lv-tests-dialog')) $('lv-tests-dialog').addEventListener('cancel', (ev) => {
        ev.preventDefault();
        closeTestsPicker();
    });

    dlg.querySelectorAll('.lv-preset').forEach(btn => {
        btn.addEventListener('click', () => {
            lvRangeMode = btn.dataset.lvRange || '2d';
            lvCustomDate = '';
            lvChecked.clear();
            lvLastClickId = null;
            syncPresetButtons();
            loadLabVision(false);
        });
    });
    $('lv-date').addEventListener('change', () => {
        const picked = $('lv-date').value;
        if (!picked) return;
        lvRangeMode = 'custom';
        lvCustomDate = picked;
        lvChecked.clear();
        lvLastClickId = null;
        syncPresetButtons();
        loadLabVision(false);
    });
    if ($('lv-find')) $('lv-find').addEventListener('input', () => {
        lvFind = $('lv-find').value;
        renderLabVisionList();
    });
    if ($('lv-hide-off')) $('lv-hide-off').addEventListener('change', () => {
        lvHideOff = $('lv-hide-off').checked;
        renderLabVisionList();
    });
    $('lv-list').addEventListener('click', (ev) => {
        const cb = ev.target;
        if (!cb || cb.type !== 'checkbox' || cb.disabled || !cb.dataset.lv) return;
        const id = cb.dataset.lv;
        const want = cb.checked;
        if (ev.shiftKey && lvLastClickId && lvLastClickId !== id) {
            const boxes = Array.from($('lv-list').querySelectorAll('input[data-lv]:not([disabled])'));
            const ids = boxes.map(b => b.dataset.lv);
            const a = ids.indexOf(lvLastClickId);
            const b = ids.indexOf(id);
            if (a >= 0 && b >= 0) {
                const lo = Math.min(a, b);
                const hi = Math.max(a, b);
                for (let k = lo; k <= hi; k++) {
                    boxes[k].checked = want;
                    if (want) lvChecked.add(ids[k]); else lvChecked.delete(ids[k]);
                    const lbl = boxes[k].closest('label');
                    if (lbl) lbl.classList.toggle('checked', want);
                }
            }
        } else {
            if (want) lvChecked.add(id); else lvChecked.delete(id);
            const lbl = cb.closest('label');
            if (lbl) lbl.classList.toggle('checked', want);
        }
        lvLastClickId = id;
        updateLvFooter();
    });
    $('lv-form').addEventListener('submit', (ev) => {
        ev.preventDefault();
        if (lvScan) lvScan.flush();
        const user = $('lv-user').value.trim();
        const pw = $('lv-pass').value;
        if (!user || !pw) { lvSay('Enter your LabLink username and password, or tap your card.', true); return; }
        $('lv-pass').value = '';
        lvSignIn({ username: user, password: pw });
    });
    for (const id of ['lv-close', 'lv-cancel']) $(id).addEventListener('click', () => { $('b-drawer').hidden = true; $('b-lv-btn').focus(); });
    $('lv-all').addEventListener('change', () => {
        const want = $('lv-all').checked;
        $('lv-list').querySelectorAll('input[data-lv]:not([disabled])').forEach(b => {
            b.checked = want;
            if (want) lvChecked.add(b.dataset.lv); else lvChecked.delete(b.dataset.lv);
            const lbl = b.closest('label');
            if (lbl) lbl.classList.toggle('checked', want);
        });
        updateLvFooter();
    });
    $('lv-add').addEventListener('click', () => {
        // Add in LabVision's natural ascending order even if user filtered while picking
        const ordered = lvLastBody
            ? SL.labvisionItems(lvLastBody.samples, rows).map(it => it.lab_id).filter(id => lvChecked.has(id))
            : Array.from(lvChecked);
        if (!ordered.length) return;
        lvChecked.clear();
        $('b-drawer').hidden = true;
        addNames(ordered);
    });

    function commitLabEdit(idx, value) {
        if (rerendering || editingLab !== idx) return;
        editingLab = null;
        editingDraft = null;
        if (idx < 0 || idx >= rows.length) { render(); return; }
        const trimmed = String(value || '').trim();
        if (trimmed && trimmed !== rows[idx].typed) {
            rows[idx] = Object.assign({}, rows[idx], { typed: trimmed });
            changed();
        } else {
            render();
        }
    }

    const tbody = $('b-rows');
    tbody.addEventListener('click', (ev) => {
        const selCb = ev.target.closest('input[data-bsel]');
        if (selCb) {
            const idx = +selCb.dataset.bsel;
            const want = selCb.checked;
            if (ev.shiftKey && bLastSel !== null && bLastSel !== idx) {
                const lo = Math.min(bLastSel, idx);
                const hi = Math.max(bLastSel, idx);
                for (let k = lo; k <= hi; k++) {
                    if (want) bSelected.add(k); else bSelected.delete(k);
                }
            } else {
                if (want) bSelected.add(idx); else bSelected.delete(idx);
            }
            bLastSel = idx;
            render();
            return;
        }
        const editCell = ev.target.closest('td[data-edit-lab]');
        if (editCell) {
            editingLab = +editCell.dataset.editLab;
            editingDraft = null;
            render();
            return;
        }
        const t = ev.target.closest('button');
        if (!t) return;
        if (t.dataset.del !== undefined) {
            const next = SL.removeRow(rows, +t.dataset.del, at);
            rows = next.rows;
            at = next.at;
            bSelected.clear();
            editingLab = null;
            changed();
        } else if (t.dataset.ins !== undefined) {
            at = SL.insertBelow(+t.dataset.ins, rows.length);
            render();
            scan.focus();
        } else if (t.dataset.end !== undefined) {
            at = null;
            render();
        }
    });
    $('b-where').addEventListener('click', (ev) => { if (ev.target.closest('button[data-end]')) { at = null; render(); } });
    tbody.addEventListener('change', (ev) => {
        const t = ev.target;
        if (t.dataset.v !== undefined) {
            const i = +t.dataset.v;
            const p = SL.parseVialInput(t.value, o.settings.tray_size);
            if (p.error) { problems = ['Row ' + (i + 1) + ': ' + p.error]; render(); return; }
            rows[i] = Object.assign({}, rows[i], { vial: p.vial });
            changed();
        } else if (t.dataset.k !== undefined) {
            const i = +t.dataset.k;
            rows[i] = Object.assign({}, rows[i], { kind: t.value });
            if (editingLab === i) editingLab = null;
            changed();
        }
    });
    tbody.addEventListener('focusout', (ev) => {
        if (rerendering) return;
        const inp = ev.target;
        if (inp && inp.dataset && inp.dataset.labIn !== undefined) {
            commitLabEdit(+inp.dataset.labIn, inp.value);
        }
    });
    tbody.addEventListener('mouseover', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (tr) highlight(tr.dataset.vial ? +tr.dataset.vial : null);
    });
    tbody.addEventListener('mouseleave', () => highlight(null));
    tbody.addEventListener('focusin', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (tr) highlight(tr.dataset.vial ? +tr.dataset.vial : null);
        if (ev.target.classList && ev.target.classList.contains('vial-in')) ev.target.select();
    });
    tbody.addEventListener('keydown', (ev) => {
        const labInp = ev.target.closest && ev.target.closest('input[data-lab-in]');
        if (labInp) {
            if (ev.key === 'Enter') {
                ev.preventDefault();
                ev.stopPropagation();
                commitLabEdit(+labInp.dataset.labIn, labInp.value);
            } else if (ev.key === 'Escape') {
                ev.preventDefault();
                ev.stopPropagation();
                editingLab = null;
                editingDraft = null;
                render();
            }
            return;
        }
        const g = ev.target.closest('.grip');
        if (!g || (ev.key !== 'ArrowUp' && ev.key !== 'ArrowDown')) return;
        ev.preventDefault();
        const from = +g.dataset.grip;
        const to = from + (ev.key === 'ArrowUp' ? -1 : 1);
        if (to < 0 || to >= rows.length) return;
        const next = SL.moveRow(rows, from, to, at);
        rows = next.rows;
        at = next.at;
        bSelected.clear();
        changed();
        const moved = tbody.querySelector('[data-grip="' + to + '"]');
        if (moved) moved.focus();
    });
    tbody.addEventListener('dragstart', (ev) => {
        const g = ev.target.closest('.grip');
        if (!g) { ev.preventDefault(); return; }
        dragFrom = +g.dataset.grip;
        ev.dataTransfer.effectAllowed = 'move';
        ev.dataTransfer.setData('text/plain', String(dragFrom));
        g.closest('tr').classList.add('dragging');
    });
    tbody.addEventListener('dragover', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (dragFrom === null || !tr) return;
        ev.preventDefault();
        tbody.querySelectorAll('tr.drop-above').forEach(x => x.classList.remove('drop-above'));
        tr.classList.add('drop-above');
    });
    tbody.addEventListener('drop', (ev) => {
        const tr = ev.target.closest('tr[data-i]');
        if (dragFrom === null || !tr) return;
        ev.preventDefault();
        const next = SL.moveRow(rows, dragFrom, +tr.dataset.i, at);
        dragFrom = null;
        rows = next.rows;
        at = next.at;
        bSelected.clear();
        changed();
    });
    tbody.addEventListener('dragend', () => { dragFrom = null; render(); });

    $('b-method').addEventListener('change', () => { method = $('b-method').value || null; changed(); });
    $('b-place').addEventListener('change', () => scheduleCheck(0));      // the new rows' place changes what the check sees
    $('b-clear').addEventListener('click', () => { rows = rows.filter(r => r.kind !== 'sample'); at = null; bSelected.clear(); editingLab = null; changed(); });
    $('b-save').addEventListener('click', () => saveDraft());
    $('b-close-anyway').addEventListener('click', closeWithoutSaving);
    $('b-start').addEventListener('click', () => (draftMode() ? startSequence() : addToSequence()));
    $('b-discard').addEventListener('click', discard);
    $('b-close').addEventListener('click', () => close());
    // Escape: the same close (a pending save first), never the dialog's own
    dlg.addEventListener('cancel', (ev) => { ev.preventDefault(); close(); });
    dlg.addEventListener('close', () => {
        clearTimeout(saveTimer);
        clearTimeout(checkTimer);
        const lvDlg = $('lv-tests-dialog');
        if (lvDlg && lvDlg.open) lvDlg.close();
        const done = o && o.onDone;
        if (done) done(closing ? 'closed' : 'escape');
    });

    window.GCBuilder = { open, close };
})();
